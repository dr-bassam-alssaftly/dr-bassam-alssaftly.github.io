#!/usr/bin/env python3
"""
Automated Academic Publications Sync for Dr. Bassam Mahmoud Al-Ssaftly
Fetches verified works from ORCID Public API v3.0 and OpenAlex API,
deduplicates by DOI/title, injects SEO-friendly static HTML cards into
index.html between <!-- AUTO-PUBLICATIONS-START --> and <!-- AUTO-PUBLICATIONS-END -->,
and updates <lastmod> in sitemap.xml when changes occur.

Uses Python standard library only (no external pip dependencies required).
"""

import datetime
import html
import json
import re
import urllib.error
import urllib.request
from pathlib import Path

ORCID_ID = "0009-0002-0102-279X"
ORCID_API_URL = f"https://pub.orcid.org/v3.0/{ORCID_ID}/works"
OPENALEX_API_URL = (
    f"https://api.openalex.org/works"
    f"?filter=author.orcid:https://orcid.org/{ORCID_ID}"
    f"&sort=publication_year:desc&per-page=100"
)
USER_AGENT = (
    "DrBassamAlSsaftlyPortfolioSync/1.0 "
    "(https://dr-bassam-alssaftly.github.io/; mailto:BassamAlssaftly@tartous-univ.edu.sy)"
)

REPO_ROOT = Path(__file__).resolve().parent.parent
INDEX_PATH = REPO_ROOT / "index.html"
SITEMAP_PATH = REPO_ROOT / "sitemap.xml"

START_MARKER = "<!-- AUTO-PUBLICATIONS-START -->"
END_MARKER = "<!-- AUTO-PUBLICATIONS-END -->"


def fetch_json(url: str, accept: str = "application/json") -> dict | None:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": accept,
            "User-Agent": USER_AGENT,
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, json.JSONDecodeError) as exc:
        print(f"[WARN] Failed to fetch {url}: {exc}")
        return None


def normalize_doi(raw: str | None) -> str:
    if not raw:
        return ""
    doi = raw.strip()
    doi = re.sub(r"^https?://(dx\.)?doi\.org/", "", doi, flags=re.IGNORECASE)
    return doi.strip().lower()


def normalize_title(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = re.sub(r"<[^>]+>", "", raw)
    cleaned = re.sub(r"[^a-z0-9\u0600-\u06ff]+", " ", cleaned.lower())
    return re.sub(r"\s+", " ", cleaned).strip()


def format_work_type(raw_type: str | None) -> str:
    if not raw_type:
        return "Scholarly Work"
    mapping = {
        "journal-article": "Journal Article",
        "article": "Journal Article",
        "preprint": "Preprint / Working Paper",
        "working-paper": "Working Paper",
        "dataset": "Open Dataset",
        "book": "Book",
        "book-chapter": "Book Chapter",
        "conference-paper": "Conference Paper",
        "report": "Technical Report",
        "dissertation": "Dissertation",
        "other": "Scholarly Work",
    }
    key = raw_type.strip().lower().replace("_", "-")
    return mapping.get(key, key.replace("-", " ").title())


def parse_orcid_works() -> list[dict]:
    data = fetch_json(ORCID_API_URL, accept="application/vnd.orcid+json")
    if not data:
        return []

    works = []
    for group in data.get("group", []):
        summaries = group.get("work-summary", [])
        if not summaries:
            continue
        summary = summaries[0]

        title_obj = (summary.get("title") or {}).get("title") or {}
        title = (title_obj.get("value") or "").strip()
        if not title:
            continue

        pub_date = summary.get("publication-date") or {}
        year_str = ((pub_date.get("year") or {}).get("value") or "").strip()
        month_str = ((pub_date.get("month") or {}).get("value") or "01").strip().zfill(2)
        day_str = ((pub_date.get("day") or {}).get("value") or "01").strip().zfill(2)
        year = int(year_str) if year_str.isdigit() else 0
        sort_date = f"{year:04d}-{month_str}-{day_str}" if year else "0000-00-00"

        journal_obj = summary.get("journal-title") or {}
        venue = (journal_obj.get("value") or "").strip()
        work_type = format_work_type(summary.get("type"))

        doi = ""
        url = ""
        for ext in (summary.get("external-ids") or {}).get("external-id", []):
            ext_type = (ext.get("external-id-type") or "").lower()
            ext_val = (ext.get("external-id-value") or "").strip()
            ext_url = ((ext.get("external-id-url") or {}).get("value") or "").strip()
            if ext_type == "doi" and ext_val:
                doi = normalize_doi(ext_val)
                url = f"https://doi.org/{doi}"
                break
            if not url and ext_url:
                url = ext_url

        if not url:
            url = ((summary.get("url") or {}).get("value") or "").strip()

        works.append(
            {
                "title": title,
                "year": year,
                "sort_date": sort_date,
                "venue": venue or "ORCID Verified Record",
                "type": work_type,
                "doi": doi,
                "url": url,
                "source": "ORCID",
            }
        )
    return works


def parse_openalex_works() -> list[dict]:
    data = fetch_json(OPENALEX_API_URL)
    if not data:
        return []

    works = []
    for item in data.get("results", []):
        title = (item.get("display_name") or item.get("title") or "").strip()
        if not title:
            continue

        year = item.get("publication_year") or 0
        pub_date = (item.get("publication_date") or "").strip()
        sort_date = pub_date if re.match(r"^\d{4}-\d{2}-\d{2}$", pub_date) else f"{year:04d}-01-01"

        doi = normalize_doi(item.get("doi"))
        url = f"https://doi.org/{doi}" if doi else (item.get("id") or "")

        primary_loc = item.get("primary_location") or {}
        source_obj = primary_loc.get("source") or {}
        venue = (source_obj.get("display_name") or "").strip() or "OpenAlex Indexed Work"
        work_type = format_work_type(item.get("type"))

        works.append(
            {
                "title": title,
                "year": int(year) if str(year).isdigit() else 0,
                "sort_date": sort_date,
                "venue": venue,
                "type": work_type,
                "doi": doi,
                "url": url,
                "source": "OpenAlex",
            }
        )
    return works


def merge_and_deduplicate(orcid_works: list[dict], openalex_works: list[dict]) -> list[dict]:
    merged: dict[str, dict] = {}
    title_index: dict[str, str] = {}

    for work in orcid_works + openalex_works:
        doi_key = f"doi:{work['doi']}" if work["doi"] else ""
        title_key = f"title:{normalize_title(work['title'])}"

        existing_key = None
        if doi_key and doi_key in merged:
            existing_key = doi_key
        elif title_key in title_index:
            existing_key = title_index[title_key]
        elif title_key in merged:
            existing_key = title_key

        if existing_key:
            cur = merged[existing_key]
            # Enrich missing fields
            if not cur["doi"] and work["doi"]:
                cur["doi"] = work["doi"]
                cur["url"] = f"https://doi.org/{work['doi']}"
            if cur["venue"] in ("ORCID Verified Record", "OpenAlex Indexed Work") and work["venue"] not in (
                "ORCID Verified Record",
                "OpenAlex Indexed Work",
            ):
                cur["venue"] = work["venue"]
            if work["source"] not in cur["source"]:
                cur["source"] = f"{cur['source']} + {work['source']}"
            if work["sort_date"] > cur["sort_date"]:
                cur["sort_date"] = work["sort_date"]
                cur["year"] = max(cur["year"], work["year"])
        else:
            key = doi_key or title_key
            merged[key] = work
            title_index[title_key] = key

    results = list(merged.values())
    results.sort(key=lambda w: (w["year"], w["sort_date"], w["title"].lower()), reverse=True)
    return results


def render_html_block(works: list[dict]) -> str:
    today_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    if not works:
        return (
            f'          <p class="text-sm text-slate-500">'
            f"Last checked {today_utc} UTC — no external records returned."
            f"</p>"
        )

    lines = [
        f'          <p class="text-xs text-slate-500 mb-3">'
        f'Synced automatically on <span class="font-mono font-semibold text-navy-900">{today_utc} UTC</span> '
        f'· <span class="font-semibold text-navy-900">{len(works)}</span> verified records from ORCID &amp; OpenAlex.'
        f"</p>",
        '          <div class="space-y-3">',
    ]

    for work in works:
        safe_title = html.escape(work["title"])
        safe_venue = html.escape(work["venue"])
        safe_type = html.escape(work["type"])
        safe_source = html.escape(work["source"])
        year_label = str(work["year"]) if work["year"] else "n.d."

        if work["doi"]:
            safe_doi = html.escape(work["doi"])
            link_html = (
                f'<a href="https://doi.org/{safe_doi}" target="_blank" rel="noopener noreferrer" '
                f'class="inline-flex items-center gap-1 text-xs font-mono font-semibold text-gold-700 hover:text-navy-900 underline decoration-gold-400">'
                f"DOI: {safe_doi}</a>"
            )
        elif work["url"]:
            safe_url = html.escape(work["url"])
            link_html = (
                f'<a href="{safe_url}" target="_blank" rel="noopener noreferrer" '
                f'class="inline-flex items-center gap-1 text-xs font-semibold text-gold-700 hover:text-navy-900 underline decoration-gold-400">'
                f"View Record</a>"
            )
        else:
            link_html = '<span class="text-xs text-slate-400">Indexed Record</span>'

        lines.append(
            f'            <article class="bg-white rounded-xl border border-slate-200 p-4 hover:border-gold-400 transition">'
            f'<div class="flex flex-wrap items-center justify-between gap-2 mb-1.5">'
            f'<span class="inline-flex items-center px-2.5 py-0.5 rounded-full text-[11px] font-semibold bg-navy-900/5 text-navy-800">{safe_type}</span>'
            f'<span class="text-xs font-mono text-slate-500">{year_label} · {safe_source}</span>'
            f"</div>"
            f'<h4 class="font-serif text-sm sm:text-base font-bold text-navy-900 leading-snug mb-1">{safe_title}</h4>'
            f'<div class="flex flex-wrap items-center justify-between gap-2 text-xs text-slate-600">'
            f"<span>{safe_venue}</span>"
            f"{link_html}"
            f"</div>"
            f"</article>"
        )

    lines.append("          </div>")
    return "\n".join(lines)


def update_index_html(rendered_block: str) -> bool:
    if not INDEX_PATH.exists():
        raise FileNotFoundError(f"Could not find {INDEX_PATH}")

    original = INDEX_PATH.read_text(encoding="utf-8")
    pattern = re.compile(
        rf"({re.escape(START_MARKER)})(.*?)({re.escape(END_MARKER)})",
        flags=re.DOTALL,
    )
    if not pattern.search(original):
        raise ValueError(f"Markers {START_MARKER} / {END_MARKER} not found in index.html")

    updated = pattern.sub(
        lambda m: f"{m.group(1)}\n{rendered_block}\n          {m.group(3)}",
        original,
        count=1,
    )
    if updated == original:
        print("[INFO] index.html is already up to date.")
        return False

    INDEX_PATH.write_text(updated, encoding="utf-8")
    print("[OK] index.html updated successfully.")
    return True


def update_sitemap() -> None:
    if not SITEMAP_PATH.exists():
        return
    today_utc = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
    content = SITEMAP_PATH.read_text(encoding="utf-8")
    updated = re.sub(
        r"<lastmod>[^<]+</lastmod>",
        f"<lastmod>{today_utc}</lastmod>",
        content,
    )
    if updated != content:
        SITEMAP_PATH.write_text(updated, encoding="utf-8")
        print(f"[OK] sitemap.xml <lastmod> updated to {today_utc}.")


def main() -> None:
    print(f"[INFO] Syncing publications for ORCID {ORCID_ID}...")
    orcid_works = parse_orcid_works()
    openalex_works = parse_openalex_works()
    print(f"[INFO] Retrieved {len(orcid_works)} from ORCID, {len(openalex_works)} from OpenAlex.")

    merged = merge_and_deduplicate(orcid_works, openalex_works)
    print(f"[INFO] Total deduplicated works: {len(merged)}")

    if not merged:
        print("[WARN] Both APIs returned 0 records; skipping file modification to protect existing content.")
        return

    rendered = render_html_block(merged)
    changed = update_index_html(rendered)
    if changed:
        update_sitemap()


if __name__ == "__main__":
    main()
