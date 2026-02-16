"""
Musicboard User Lists Scraper
==============================
Auto-discovers all of a user's custom lists on Musicboard and scrapes
each one into its own CSV file.

USAGE:
    python scrape_lists.py --username alexlawless
    python scrape_lists.py --username alexlawless --list my-list-slug  (scrape one list only)

OUTPUT:
    output/{username}/lists/          — one CSV per list
      My Favourite Albums.csv
      Best of 2024.csv
      ...
"""

import argparse
import csv
import json
import re
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

# ─── CONFIG ───────────────────────────────────────────────────────────────────
USERNAME    = "alexlawless"
OUTPUT_ROOT        = Path("output")
OUTPUT_DIR          = Path("lists")
PAGE_DELAY          = 1.5
API_BASE_URL        = "https://api.musicboard.app/v2"
LISTS_PAGE_LIMIT    = 16
LIST_CONTENT_LIMIT  = 25


# ─── API HELPERS ──────────────────────────────────────────────────────────────
def fetch_json(url):
    req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def get_user_uid(username: str) -> str:
    params = {"username": username}
    url = f"{API_BASE_URL}/users/from_username/?{urlencode(params)}"
    data = fetch_json(url)
    uid = data.get("uid")
    if not uid:
        raise RuntimeError("Could not resolve user UID.")
    return uid


def fetch_lists_page(user_uid: str, offset: int) -> dict:
    params = {
        "limit": LISTS_PAGE_LIMIT,
        "offset": offset,
        "limit_content": 10,
        "order_by": "-created_at",
        "creator": user_uid,
        "pinned": "",
        "title": "",
        "has_reports": "",
        "private": "",
        "speedup": "true",
    }
    url = f"{API_BASE_URL}/lists/?{urlencode(params)}"
    return fetch_json(url)


def fetch_list_page_by_slug(url_slug: str, offset_content: int) -> dict:
    params = {
        "url_slug": url_slug,
        "limit_content": LIST_CONTENT_LIMIT,
        "offset_content": offset_content,
    }
    url = f"{API_BASE_URL}/lists/from_url_slug/?{urlencode(params)}"
    return fetch_json(url)


# ─── DISCOVER LISTS ───────────────────────────────────────────────────────────
def discover_lists(username: str) -> list:
    user_uid = get_user_uid(username)
    discovered = []
    offset = 0

    while True:
        data = fetch_lists_page(user_uid, offset)
        results = data.get("results") or []
        for item in results:
            url_slug = item.get("url_slug") or ""
            name = item.get("title") or item.get("name") or url_slug
            desc = item.get("description") or ""
            if url_slug:
                slug = url_slug.strip("/").split("/")[-1]
                list_url = f"https://musicboard.app{url_slug}"
                entry = {
                    "slug": slug,
                    "name": str(name),
                    "description": str(desc),
                    "url": list_url,
                    "url_slug": url_slug,
                }
                if not any(d["slug"] == slug for d in discovered):
                    discovered.append(entry)

        if not data.get("next") or not results:
            break

        offset += LISTS_PAGE_LIMIT
        time.sleep(PAGE_DELAY)

    print(f"\n[Discovery] Found {len(discovered)} list(s):")
    for lst in discovered:
        print(f"  • {lst['name']!r} → {lst['url']}")

    return discovered


# ─── PARSE ENTRIES FROM API ───────────────────────────────────────────────────
def extract_entries_from_list_payload(payload: dict) -> list:
    def is_album_entry(entry: dict) -> bool:
        if not isinstance(entry, dict):
            return False
        content = entry.get("content")
        if not isinstance(content, dict):
            return False
        content_type = content.get("type")
        if content_type == "album":
            return True
        url_slug = content.get("url_slug") or ""
        if isinstance(url_slug, str) and url_slug.startswith("/album/"):
            return True
        return bool(content.get("title") and content.get("artist"))

    list_connections = payload.get("list_connections") or {}
    results = list_connections.get("results") or []
    return [entry for entry in results if is_album_entry(entry)]


# ─── NORMALIZE ENTRY ──────────────────────────────────────────────────────────
def normalize_entry(entry: dict, position: int) -> dict:
    content = entry.get("content") or entry.get("album") or entry

    # Album name
    album_name = (
        content.get("title") or content.get("name")
        or entry.get("title") or entry.get("name") or None
    )

    # Artist
    artist_obj = (
        content.get("artist") or content.get("artists")
        or entry.get("artist") or None
    )
    if isinstance(artist_obj, dict):
        artist = artist_obj.get("name") or artist_obj.get("title")
    elif isinstance(artist_obj, list) and artist_obj:
        first = artist_obj[0]
        artist = first.get("name") if isinstance(first, dict) else str(first)
    elif isinstance(artist_obj, str):
        artist = artist_obj
    else:
        artist = None

    # Year
    year_raw = (
        content.get("release_date") or content.get("year")
        or content.get("releaseDate") or entry.get("release_date")
        or entry.get("year") or None
    )
    if year_raw:
        year_match = re.search(r'\b((?:19|20)\d{2})\b', str(year_raw))
        year = year_match.group(1) if year_match else str(year_raw)
    else:
        year = None

    result = {
        "position": position,
        "artist": artist,
        "album_name": album_name,
        "year": year,
    }

    return result


# ─── SCRAPE ONE LIST ──────────────────────────────────────────────────────────
def scrape_list(lst: dict) -> list:
    """
    Scrapes a single list page. Returns list of normalized album dicts.
    """
    url = lst["url"]
    slug = lst["slug"]
    name = lst["name"]
    safe_slug = re.sub(r"[^\w]", "_", slug)
    label = f"list_{safe_slug[:40]}"

    print(f"\n── Scraping list: {name!r}")
    print(f"   URL: {url}")

    albums = []
    seen_keys = set()
    offset_content = 0
    url_slug = lst.get("url_slug") or f"/{USERNAME}/list/{slug}/"

    while True:
        payload = fetch_list_page_by_slug(url_slug, offset_content)
        raw_entries = extract_entries_from_list_payload(payload)
        if not raw_entries:
            break

        page_new = 0
        for entry in raw_entries:
            album = normalize_entry(entry, len(albums) + 1)
            if not (album.get("album_name") or album.get("artist")):
                continue
            key = (
                (album.get("artist") or "").lower(),
                (album.get("album_name") or "").lower(),
                str(album.get("year") or "")
            )
            if key in seen_keys:
                continue
            seen_keys.add(key)
            albums.append(album)
            page_new += 1

        if page_new == 0:
            break

        offset_content += LIST_CONTENT_LIMIT
        time.sleep(PAGE_DELAY)

    print(f"   → {len(albums)} albums found")
    for a in albums[:5]:
        print(f"     #{a['position']}: {a.get('artist', '?')} — {a.get('album_name', '?')} ({a.get('year', '?')})")
    if len(albums) > 5:
        print(f"     ... and {len(albums) - 5} more")

    return albums


# ─── WRITE CSV ───────────────────────────────────────────────────────────────
def write_list_csv(albums: list, list_name: str, description: str):
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    # Sanitize list name for use as filename
    safe_name = re.sub(r'[^\w\s\-]', '', list_name).strip()[:80] or "list"
    output_path = OUTPUT_DIR / f"{safe_name}.csv"

    fieldnames = ["Position", "Artist", "Album Name", "Year"]
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        # Write list metadata as a comment header
        f.write(f"# List: {list_name}\n")
        if description:
            f.write(f"# Description: {description}\n")
        writer.writeheader()
        for a in albums:
            writer.writerow({
                "Position":   a.get("position") or "",
                "Artist":     a.get("artist") or "",
                "Album Name": a.get("album_name") or "",
                "Year":       a.get("year") or "",
            })

    print(f"   ✅ Written to {output_path}")
    return output_path


# ─── MAIN ─────────────────────────────────────────────────────────────────────
def main():
    global USERNAME, PAGE_DELAY, OUTPUT_DIR

    parser = argparse.ArgumentParser(description="Scrape Musicboard user lists")
    parser.add_argument("--username", default=USERNAME)
    parser.add_argument("--list", dest="list_slug", default=None,
                        help="Scrape a single list by slug (e.g. 'my-favourite-albums')")
    parser.add_argument("--page-delay", type=float, default=PAGE_DELAY)
    args = parser.parse_args()

    USERNAME   = args.username
    PAGE_DELAY = args.page_delay
    OUTPUT_DIR = OUTPUT_ROOT / USERNAME / "lists"

    print("=" * 60)
    print("  Musicboard User Lists Scraper")
    print(f"  User: {USERNAME}")
    print("=" * 60 + "\n")

    # ── Single list mode ──
    if args.list_slug:
        slug = args.list_slug.strip('/')
        lst = {
            "slug": slug,
            "name": slug.replace('-', ' ').title(),
            "description": "",
            "url": f"https://musicboard.app/{USERNAME}/list/{slug}/",
            "url_slug": f"/{USERNAME}/list/{slug}/",
        }
        albums = scrape_list(lst)
        if albums:
            write_list_csv(albums, lst["name"], lst["description"])
        return

    # ── Auto-discover all lists ──
    lists = discover_lists(USERNAME)

    if not lists:
        print("\nNo lists found.")
        return

    # Scrape each list
    all_results = {}
    for lst in lists:
        time.sleep(PAGE_DELAY)
        albums = scrape_list(lst)
        all_results[lst["name"]] = albums

    # Write one CSV per list
    print("\n── Writing CSVs ─────────────────────────────────────────")
    for lst in lists:
        name = lst["name"]
        albums = all_results.get(name, [])
        if albums:
            write_list_csv(albums, name, lst.get("description", ""))
        else:
            print(f"  ⚠  {name!r}: no albums found, skipping CSV")

    # Final summary
    print(f"\n📊 Summary")
    print(f"   Lists discovered: {len(lists)}")
    for lst in lists:
        count = len(all_results.get(lst['name'], []))
        print(f"   • {lst['name']!r}: {count} albums")

if __name__ == "__main__":
    main()