"""
Musicboard Listen Later Scraper
===============================
Scrapes your Musicboard "Listen Later" list into a CSV.

SETUP (run once):
    pip install playwright
    playwright install chromium

USAGE:
    python scrape_listen_later.py --username alexlawless
    python scrape_listen_later.py --username alexlawless --debug

OUTPUT:
    output/{username}/musicboard_listen_later.csv  — the scraped data
    output/{username}/debug/                       — detailed debug files (when --debug is used)
      listen_later_api_*.json      — any API responses captured
      listen_later_dom.json        — full DOM snapshot of the page
      listen_later_screenshot.png  — screenshot of the page as rendered
      listen_later_network.txt     — log of every network request made
"""

import argparse
import csv
import json
import re
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from playwright.sync_api import sync_playwright

# ─── CONFIG ───────────────────────────────────────────────────────────────────
USERNAME            = "alexlawless"
DEFAULT_OUTPUT_FILE = "musicboard_listen_later.csv"
OUTPUT_ROOT         = Path("output")
OUTPUT_FILE         = None
DEBUG_DIR           = Path("debug")
PAGE_DELAY          = 1.5


def fetch_json(url: str) -> dict:
    req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


# ─── NETWORK SNIFFER ─────────────────────────────────────────────────────────
def attach_network_sniffer(page, debug: bool):
    """
    Intercepts every network request/response the page makes.
    In debug mode, saves JSON API responses to disk and prints a full log.
    Always returns a list of captured API responses for the script to use.
    """
    captured = []          # list of {"url": ..., "body": ...} dicts
    request_log = []       # list of strings for the network log file

    def on_request(request):
        line = f"→ {request.method} {request.url}"
        request_log.append(line)
        if debug:
            print(f"  [NET] {line}")

    def on_response(response):
        url = response.url
        status = response.status
        content_type = response.headers.get("content-type", "")
        line = f"← {status} {url} [{content_type}]"
        request_log.append(line)

        # We only care about JSON responses from musicboard's own domain
        if "musicboard.app" not in url:
            return
        if "json" not in content_type:
            return

        try:
            body_text = response.text()
            body = json.loads(body_text)
        except Exception as e:
            if debug:
                print(f"  [NET] Could not parse JSON from {url}: {e}")
            return

        entry = {"url": url, "body": body}
        captured.append(entry)

        if debug:
            print(f"  [API] Captured JSON from: {url}")
            # Print a pretty preview (first 500 chars)
            preview = json.dumps(body, indent=2)[:500]
            print(f"        Preview: {preview}{'...' if len(json.dumps(body)) > 500 else ''}")

            # Save to disk
            DEBUG_DIR.mkdir(parents=True, exist_ok=True)
            safe_name = re.sub(r'[^\w]', '_', url)[-80:]
            out_path = DEBUG_DIR / f"listen_later_api_{safe_name}.json"
            out_path.write_text(json.dumps(body, indent=2), encoding="utf-8")
            print(f"  [API] Saved to {out_path}")

    def on_request_failed(request):
        line = f"✗ FAILED {request.url} — {request.failure}"
        request_log.append(line)
        if debug:
            print(f"  [NET] {line}")

    page.on("request", on_request)
    page.on("response", on_response)
    page.on("requestfailed", on_request_failed)

    # Return a function to dump the log at the end
    def save_log():
        if debug:
            DEBUG_DIR.mkdir(parents=True, exist_ok=True)
            log_path = DEBUG_DIR / "listen_later_network.txt"
            log_path.write_text("\n".join(request_log), encoding="utf-8")
            print(f"\n[DEBUG] Full network log saved to {log_path}")

    return captured, save_log


# ─── DOM SNAPSHOT ─────────────────────────────────────────────────────────────
def take_dom_snapshot(page, debug: bool):
    """
    Dumps a structured snapshot of the page's DOM to help identify
    what selectors to use. Saves to debug/listen_later_dom.json.
    """
    snapshot = page.evaluate("""
    () => {
        const result = {};

        // All headings
        result.headings = Array.from(document.querySelectorAll('h1,h2,h3,h4,h5'))
            .map(h => ({ tag: h.tagName, text: h.textContent.trim(), cls: h.className }));

        // All links (href + text)
        result.links = Array.from(document.querySelectorAll('a[href]'))
            .map(a => ({ href: a.getAttribute('href'), text: a.textContent.trim().substring(0, 100) }))
            .filter(a => a.text.length > 0)
            .slice(0, 60);

        // All list-like containers
        result.lists = Array.from(document.querySelectorAll('ul, ol, [class*="list"], [class*="List"]'))
            .map(el => ({
                tag: el.tagName,
                cls: el.className.substring(0, 80),
                childCount: el.children.length,
                preview: el.textContent.trim().substring(0, 200)
            }))
            .filter(el => el.childCount > 0)
            .slice(0, 20);

        // All img alt texts (often contain album names)
        result.images = Array.from(document.querySelectorAll('img[alt]'))
            .map(img => ({ alt: img.getAttribute('alt'), src: img.getAttribute('src') }))
            .filter(img => img.alt && img.alt.length > 0)
            .slice(0, 40);

        // All elements with "album" or "artist" in their class
        result.albumElements = Array.from(
            document.querySelectorAll('[class*="album"],[class*="Album"],[class*="artist"],[class*="Artist"]')
        ).map(el => ({
            tag: el.tagName,
            cls: el.className.substring(0, 80),
            text: el.textContent.trim().substring(0, 150)
        })).slice(0, 30);

        // All <p> and <span> short text (potential artist/album/year labels)
        result.shortTexts = Array.from(document.querySelectorAll('p, span'))
            .map(el => ({ tag: el.tagName, cls: el.className.substring(0, 60), text: el.textContent.trim() }))
            .filter(el => el.text.length > 0 && el.text.length < 100)
            .slice(0, 60);

        // Meta tags
        result.metaTags = Array.from(document.querySelectorAll('meta'))
            .map(m => ({ name: m.getAttribute('name') || m.getAttribute('property'), content: m.getAttribute('content') }))
            .filter(m => m.name && m.content);

        // Full page text (truncated)
        result.fullText = document.body.innerText.substring(0, 3000);

        return result;
    }
    """)

    if debug:
        DEBUG_DIR.mkdir(parents=True, exist_ok=True)
        dom_path = DEBUG_DIR / "listen_later_dom.json"
        dom_path.write_text(json.dumps(snapshot, indent=2), encoding="utf-8")
        print(f"\n[DEBUG] DOM snapshot saved to {dom_path}")

        screenshot_path = DEBUG_DIR / "listen_later_screenshot.png"
        page.screenshot(path=str(screenshot_path), full_page=True)
        print(f"[DEBUG] Screenshot saved to {screenshot_path}")

        # Print a human-readable summary
        print("\n[DEBUG] ── DOM SUMMARY ─────────────────────────────────")
        print(f"  Headings ({len(snapshot['headings'])}):")
        for h in snapshot['headings'][:10]:
            print(f"    <{h['tag']}> {h['text']!r}  cls={h['cls']!r}")

        print(f"\n  Album/Artist elements ({len(snapshot['albumElements'])}):")
        for el in snapshot['albumElements'][:10]:
            print(f"    <{el['tag']}> cls={el['cls']!r}  text={el['text'][:80]!r}")

        print(f"\n  Images with alt text ({len(snapshot['images'])}):")
        for img in snapshot['images'][:10]:
            print(f"    alt={img['alt']!r}")

        print(f"\n  List containers ({len(snapshot['lists'])}):")
        for lst in snapshot['lists'][:5]:
            print(f"    <{lst['tag']}> cls={lst['cls']!r}  children={lst['childCount']}  preview={lst['preview'][:80]!r}")

        print(f"\n  Page text preview:\n{snapshot['fullText'][:800]}")
        print("[DEBUG] ───────────────────────────────────────────────\n")

    return snapshot


# ─── PARSE ENTRIES FROM API RESPONSES ────────────────────────────────────────
def extract_entries_from_api(captured: list, debug: bool) -> list:
    """
    Tries to find Listen Later album entries in captured API responses.
    Looks for any response that contains a list of objects with album data.
    Returns a list of raw entry dicts (or empty list if nothing found).
    """
    entries = []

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

    for capture in captured:
        url = capture["url"]
        body = capture["body"]

        if "/v2/wants/" not in url:
            continue

        if debug:
            print(f"\n[DEBUG] Analysing wants API response from: {url}")

        candidates = []
        if isinstance(body, dict):
            candidates = body.get("results") or []
            if debug:
                print(f"  Found list under key 'results' with {len(candidates)} items")
        elif isinstance(body, list):
            candidates = body
            if debug:
                print(f"  Found list with {len(candidates)} items")

        if not candidates:
            if debug:
                print("  No list of entries found in this response")
            continue

        # Check if the candidates look like album entries
        # (have at least a title or content field)
        album_like = [c for c in candidates if is_album_entry(c)]

        if debug:
            print(f"  {len(candidates)} candidates, {len(album_like)} look album-like")
            if album_like:
                print(f"  First entry keys: {list(album_like[0].keys())}")
                print(f"  First entry preview: {json.dumps(album_like[0])[:300]}")

        if album_like:
            entries.extend(album_like)

        # Follow pagination directly from the API until exhausted
        if isinstance(body, dict):
            next_url = body.get("next")
            page_num = 2
            while next_url:
                if debug:
                    print(f"  Fetching wants page {page_num}: {next_url}")
                page_data = fetch_json(next_url)
                page_results = page_data.get("results") or []
                page_album_like = [c for c in page_results if is_album_entry(c)]
                entries.extend(page_album_like)
                next_url = page_data.get("next")
                page_num += 1

    if debug:
        print(f"\n[DEBUG] Total album-like entries found across all API responses: {len(entries)}")

    return entries


# ─── PARSE ENTRIES FROM DOM ───────────────────────────────────────────────────
def extract_entries_from_dom(snapshot: dict, debug: bool) -> list:
    """
    Falls back to DOM parsing if the API approach didn't yield results.
    Uses the DOM snapshot to try to find album entries.
    """
    entries = []

    # Try to extract from image alt texts (album names) + nearby text
    for img in snapshot.get("images", []):
        alt = img.get("alt", "").strip()
        if alt and len(alt) > 1:
            entries.append({"album_name": alt, "source": "img_alt"})

    if debug:
        print(f"\n[DEBUG] DOM fallback: found {len(entries)} entries from image alt texts")

    return entries


# ─── NORMALIZE AN ENTRY ───────────────────────────────────────────────────────
def normalize_entry(entry: dict, debug: bool) -> dict:
    """
    Tries to extract artist, album name, and year from a raw API entry.
    Prints detailed debug info so you can see exactly what fields are present.
    """
    if debug:
        print(f"\n[DEBUG] Normalizing entry: {json.dumps(entry)[:400]}")

    album = {}

    # ── Album Name ──
    # Try common field names in order of preference
    content = entry.get("content") or entry.get("album") or entry
    album["album_name"] = (
        content.get("title")
        or content.get("name")
        or entry.get("title")
        or entry.get("name")
        or None
    )

    # ── Artist ──
    artist_obj = (
        content.get("artist")
        or content.get("artists")  # might be a list
        or entry.get("artist")
        or None
    )
    if isinstance(artist_obj, dict):
        album["artist"] = artist_obj.get("name") or artist_obj.get("title")
    elif isinstance(artist_obj, list) and artist_obj:
        # Take the first artist if it's a list
        first = artist_obj[0]
        album["artist"] = first.get("name") if isinstance(first, dict) else str(first)
    elif isinstance(artist_obj, str):
        album["artist"] = artist_obj
    else:
        album["artist"] = None

    # ── Year ──
    year_raw = (
        content.get("release_date")
        or content.get("year")
        or content.get("releaseDate")
        or entry.get("release_date")
        or entry.get("year")
        or None
    )
    if year_raw:
        # Extract just the year portion if it's a full date string
        year_match = re.search(r'\b((?:19|20)\d{2})\b', str(year_raw))
        album["year"] = year_match.group(1) if year_match else str(year_raw)
    else:
        album["year"] = None

    if debug:
        print(f"  → artist={album['artist']!r}  album={album['album_name']!r}  year={album['year']!r}")

    return album


# ─── WRITE CSV ───────────────────────────────────────────────────────────────
def write_csv(albums: list, output_file: str):
    fieldnames = ["Artist", "Album Name", "Year"]
    output_path = Path(output_file)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for a in albums:
            writer.writerow({
                "Artist":     a.get("artist") or "",
                "Album Name": a.get("album_name") or "",
                "Year":       a.get("year") or "",
            })
    print(f"\n✅ Written {len(albums)} entries to {output_path}")


# ─── MAIN ─────────────────────────────────────────────────────────────────────
def main():
    global USERNAME, OUTPUT_FILE, PAGE_DELAY, DEBUG_DIR

    parser = argparse.ArgumentParser(description="Scrape Musicboard Listen Later list")
    parser.add_argument("--username", default=USERNAME)
    parser.add_argument("--output", default=None)
    parser.add_argument("--page-delay", type=float, default=PAGE_DELAY)
    parser.add_argument("--debug", action="store_true",
                        help="Enable verbose debug output and save debug files to debug/")
    parser.add_argument("--no-headless", action="store_true",
                        help="Show the browser window (useful for visual debugging)")
    args = parser.parse_args()

    USERNAME   = args.username
    PAGE_DELAY = args.page_delay
    DEBUG_DIR  = OUTPUT_ROOT / USERNAME / "debug"
    if args.output:
        OUTPUT_FILE = args.output
    else:
        OUTPUT_FILE = str(OUTPUT_ROOT / USERNAME / DEFAULT_OUTPUT_FILE)
    debug       = args.debug

    print("=" * 60)
    print("  Musicboard Listen Later Scraper")
    print(f"  User: {USERNAME}")
    if debug:
        print(f"  Debug mode: ON — files will be saved to {DEBUG_DIR}/")
    print("=" * 60 + "\n")

    url = f"https://musicboard.app/{USERNAME}/wantlist"
    print(f"Loading: {url}")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=not args.no_headless)
        page = browser.new_page()

        # Attach network sniffer before navigating
        captured, save_log = attach_network_sniffer(page, debug)

        print("Waiting for page to fully render...")
        page.goto(url, wait_until="networkidle")
        page.wait_for_timeout(2500)  # extra wait for late API calls

        if debug:
            print(f"\n[DEBUG] Page title: {page.title()!r}")
            print(f"[DEBUG] Final URL:  {page.url!r}")
            print(f"[DEBUG] Captured {len(captured)} JSON API responses\n")

        # Take DOM snapshot (always, but only saves/prints details in debug mode)
        snapshot = take_dom_snapshot(page, debug)
        save_log()

        browser.close()

    # ── Try to build album list from API responses first ──
    print("\n── Parsing results ──────────────────────────────────────")
    raw_entries = extract_entries_from_api(captured, debug)

    if not raw_entries:
        print("⚠  No entries found in API responses. Falling back to DOM parsing.")
        raw_entries = extract_entries_from_dom(snapshot, debug)

    if not raw_entries:
        print("\n⚠  Could not find any album entries automatically.")
        print("   This likely means the page uses an API endpoint we haven't identified yet.")
        print("   Run with --debug to capture network traffic and DOM structure,")
        print("   then share the contents of the debug/ folder to identify the right endpoint.")
        return

    # Normalize all entries
    albums = [normalize_entry(e, debug) for e in raw_entries]
    albums = [a for a in albums if a.get("album_name") or a.get("artist")]  # drop blanks

    print(f"\nFound {len(albums)} albums in Listen Later list:")
    for a in albums[:10]:
        print(f"  {a.get('artist', '?')} — {a.get('album_name', '?')} ({a.get('year', '?')})")
    if len(albums) > 10:
        print(f"  ... and {len(albums) - 10} more")

    write_csv(albums, OUTPUT_FILE)

    # Summary
    missing = [a for a in albums if not a.get("artist") or not a.get("album_name") or not a.get("year")]
    if missing:
        print(f"\n⚠  {len(missing)} entries are missing some fields.")
        print("   Run with --debug to investigate, or check the CSV and fill in manually.")


if __name__ == "__main__":
    main()