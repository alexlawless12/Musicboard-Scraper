"""
Musicboard Album History Scraper
================================
Scrapes album ratings, reviews, and metadata from musicboard.app

SETUP (run these once):
    pip install playwright
    playwright install chromium

USAGE:
    python scrape_musicboard.py --username alexlawless
    python scrape_musicboard.py --username alexlawless --output musicboard_albums.csv
    python scrape_musicboard.py --username alexlawless --page-delay 2.0

OUTPUT:
    output/{username}/musicboard_albums.csv

HOW IT WORKS:
    Phase 1 — Uses Musicboard's ratings API to collect history entries
              (24 per page), then maps each entry to a review URL.
    Phase 2 — Uses Musicboard's reviews API to fetch the user's review text
              (avoids grabbing other users' reviews from album pages).
              (The history pages only show day+month with no artist.)
"""

import argparse
import csv
import math
import re
import time
import json
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from playwright.sync_api import sync_playwright

# ─── CONFIG ───────────────────────────────────────────────────────────────────
USERNAME             = "alexlawless"
BASE_URL             = f"https://musicboard.app/{USERNAME}"
DEFAULT_OUTPUT_FILE  = "musicboard_albums.csv"
OUTPUT_ROOT          = Path("output")
OUTPUT_FILE          = None
PAGE_DELAY           = 1.5   # seconds between page loads — adjust if you get blocked
DEBUG_DIR            = None  # saved HTML/screenshot when a page looks wrong
DEBUG_NETWORK       = False  # capture XHR/fetch responses during history pages
MAX_DEBUG_BODY_CHARS = 20000
API_BASE_URL        = "https://api.musicboard.app/v2"
API_PAGE_LIMIT      = 24
USER_UID            = None  # set this to skip auto-detection


# ─── PHASE 1: Collect rating data via API ─────────────────────────────────────
def get_user_uid(page):
    if USER_UID:
        return USER_UID

    url = f"{BASE_URL}/history?page=1"
    page.goto(url, wait_until="networkidle")
    page.wait_for_timeout(1500)
    html = page.content()
    match = re.search(r"musicboard://user/([a-f0-9-]+)", html, re.IGNORECASE)
    if not match:
        raise RuntimeError("Could not find user UID in history page HTML.")
    return match.group(1)


def fetch_ratings_page(user_uid, offset):
    params = {
        "content_type": "",
        "order_by": "-listened_at",
        "creator": user_uid,
        "limit": API_PAGE_LIMIT,
        "offset": offset,
        "genres__id": "",
        "styles__id": "",
        "release_date__lte": "",
        "release_date__gte": "",
        "record_type": "",
        "private": "",
        "speedup": "true",
    }
    url = f"{API_BASE_URL}/ratings/?{urlencode(params)}"
    req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fetch_review_from_slug(review_slug):
    params = {"url_slug": review_slug}
    url = f"{API_BASE_URL}/reviews/from_url_slug/?{urlencode(params)}"
    req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def normalize_review_text(review):
    description = (review.get("description") or "").strip()
    title = (review.get("title") or "").strip()
    if description:
        return description
    return None


def scrape_history_pages(page):
    """Collect rating entries from Musicboard's API."""
    ratings = []

    user_uid = get_user_uid(page)
    offset = 0
    page_num = 1
    total_pages = None

    while True:
        total_label = total_pages if total_pages is not None else "?"
        print(f"[Phase 1] History page {page_num}/{total_label} (API)...")
        page.debug_context["page_num"] = page_num
        page.debug_context["attempt"] = 1
        page.debug_context["response_index"] = 0

        data = fetch_ratings_page(user_uid, offset)
        results = data.get("results", [])
        if total_pages is None and data.get("count") is not None:
            total_pages = max(1, math.ceil(data["count"] / API_PAGE_LIMIT))

        ratings.extend(results)
        print(f"         → {len(results)} ratings | running total: {len(ratings)}")

        if not data.get("next") or not results:
            break

        offset += API_PAGE_LIMIT
        page_num += 1
        time.sleep(PAGE_DELAY)

    print(f"\n[Phase 1] Done. {len(ratings)} ratings collected.\n")
    return ratings


# ─── PHASE 2: Scrape each review page ─────────────────────────────────────────

def parse_rating(page):
    """
    The rating uses 10 half-star slots. Each visible star div has the class
    'stars_show__BABuS' (confirmed from HTML). Count them and divide by 2.

        10 filled → 5.0 stars
         5 filled → 2.5 stars
         0 filled → 0.0 stars
    """
    filled = page.evaluate("""
        () => {
            let count = 0;
            document.querySelectorAll('div[class*="stars_star__"]').forEach(div => {
                if (div.className.includes('stars_show__')) count++;
            });
            return count;
        }
    """)
    # If no star container found at all, return None
    total_star_divs = page.evaluate("""
        () => document.querySelectorAll('div[class*="stars_star__"]').length
    """)
    if total_star_divs == 0:
        return None
    return filled * 0.5


def extract_review_data(page, review_url):
    """
    Extract all fields from a single review page.
    Returns a dict with: artist, album_name, rating_date, rating, review_text
    """
    page.goto(review_url, wait_until="networkidle")
    page.wait_for_timeout(1500)

    # ── Grab a big text/structure dump in one JS call (minimizes round-trips) ──
    data = page.evaluate("""
    () => {
        const result = {};

        // --- ALBUM NAME & ARTIST ---
        // Typically the page title / og:title is "Album Name - Artist" or similar.
        // Also grab all heading text and all link texts pointing to /artist/ pages.
        result.ogTitle = (document.querySelector('meta[property="og:title"]') || {}).content || null;
        result.pageTitle = document.title || null;

        result.headings = Array.from(document.querySelectorAll('h1,h2,h3,h4,h5'))
            .map(h => h.textContent.trim())
            .filter(t => t.length > 0 && t.length < 200);

        // Artist links — musicboard links to /artist/{slug}/ pages
        result.artistLinks = Array.from(document.querySelectorAll('a[href*="/artist/"]'))
            .map(a => ({ href: a.getAttribute('href'), text: a.textContent.trim() }))
            .filter(a => a.text.length > 0);

        // --- DATE OF RATING ---
        // Look for date patterns anywhere in the page text
        result.allText = document.body.innerText;

        // --- REVIEW TEXT ---
        // Look for elements whose class contains "review" or "text" or "content"
        // with substantial length (likely the review body, not UI labels)
        result.reviewCandidates = [];
        document.querySelectorAll('[class*="review"], [class*="Review"], [class*="text"], [class*="Text"]').forEach(el => {
            const t = el.textContent.trim();
            if (t.length > 30 && t.length < 5000) {
                result.reviewCandidates.push({ text: t, cls: el.className.substring(0, 80) });
            }
        });

        return result;
    }
    """)

    album = { 'review_url': review_url }

    # ── Parse Artist ──────────────────────────────────────────────────────────
    if data['artistLinks']:
        # Prefer the first artist link text (most reliable)
        album['artist'] = data['artistLinks'][0]['text']
    else:
        # Fallback: extract from URL slug  /album/{album-slug}/{artist-slug}
        parts = review_url.rstrip('/').split('/')
        artist_slug = parts[-1] if len(parts) >= 2 else ''
        album['artist'] = artist_slug.replace('-', ' ').title()

    # ── Parse Album Name ──────────────────────────────────────────────────────
    if data['headings']:
        album['album_name'] = data['headings'][0]
    elif data['ogTitle']:
        # og:title often "Album - Artist", split on " - "
        album['album_name'] = data['ogTitle'].split(' - ')[0].strip()
    else:
        # Last fallback: URL slug
        parts = review_url.rstrip('/').split('/')
        album_slug = parts[-2] if len(parts) >= 3 else ''
        album['album_name'] = album_slug.replace('-', ' ').title()

    # ── Parse Rating ──────────────────────────────────────────────────────────
    album['rating'] = parse_rating(page)

    # ── Parse Rating Date ─────────────────────────────────────────────────────
    # Search the full page text for date patterns
    full_text = data['allText']
    date_match = (
        re.search(r'\b(\d{1,2})\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(\d{4})\b', full_text, re.IGNORECASE)
        or re.search(r'\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\s+(\d{1,2}),?\s+(\d{4})\b', full_text, re.IGNORECASE)
        or re.search(r'\b(\d{4})[-/](\d{1,2})[-/](\d{1,2})\b', full_text)
    )
    album['rating_date'] = date_match.group(0) if date_match else None

    # ── Parse Review Text ─────────────────────────────────────────────────────
    # Filter review candidates: reject anything that looks like navigation/chrome
    REJECT_PHRASES = ['sign in', 'sign up', 'log in', 'create account', 'navigation',
                      'cookie', 'privacy policy', 'terms of service']
    review_text = None
    for candidate in data['reviewCandidates']:
        t = candidate['text']
        if any(phrase in t.lower() for phrase in REJECT_PHRASES):
            continue
        # Prefer longer candidates (more likely to be actual review body)
        if review_text is None or len(t) > len(review_text):
            review_text = t
    album['review_text'] = review_text

    return album


def build_album_from_rating(rating):
    content = rating.get("content") or {}
    artist = (content.get("artist") or {}).get("name")
    album_name = content.get("title")

    rating_value = rating.get("rating")
    rating_stars = None
    if rating_value is not None:
        rating_stars = rating_value / 2

    rating_date = rating.get("listened_at") or rating.get("created_at")

    review_slug = rating.get("review_url_slug")
    if review_slug:
        review_url = f"https://musicboard.app{review_slug.rstrip('/')}"
    else:
        review_url = None

    return {
        "artist": artist,
        "album_name": album_name,
        "rating": rating_stars,
        "rating_date": rating_date,
        "review_text": None,
        "review_title": None,
        "review_url": review_url,
    }


def scrape_all_reviews(page, ratings):
    """Visit each review page and collect data. Prints progress."""
    albums = []
    total = len(ratings)

    for i, rating in enumerate(ratings, 1):
        api_album = build_album_from_rating(rating)
        base_album = dict(api_album)
        url = base_album.get("review_url")
        slug = url.rstrip('/').split('/')[-2] if url else "unknown"

        print(f"[Phase 2] {i}/{total} — {slug}", end='', flush=True)

        if rating.get("review_url_slug"):
            try:
                review = fetch_review_from_slug(rating["review_url_slug"])
                base_album["review_text"] = normalize_review_text(review)
                base_album["review_title"] = (review.get("title") or None)
                # Ensure the URL is the user's review URL
                if review.get("url_slug"):
                    base_album["review_url"] = f"https://musicboard.app{review['url_slug'].rstrip('/')}"
            except Exception as e:
                print(f"  ✗ ERROR: {e}")

        # Ensure API data wins for rating/date when available
        if api_album.get("rating") is not None:
            base_album["rating"] = api_album.get("rating")
        if api_album.get("rating_date") is not None:
            base_album["rating_date"] = api_album.get("rating_date")

        albums.append(base_album)
        print(f"  ✓ {base_album.get('artist', '?')} — {base_album.get('album_name', '?')} [{base_album.get('rating', '?')}★]")

    return albums


# ─── OUTPUT ───────────────────────────────────────────────────────────────────
def write_csv(albums):
    fieldnames = ['Artist', 'Album Name', 'Date of Rating', 'Rating', 'Review Title', 'Review Text', 'Review URL']

    output_path = Path(OUTPUT_FILE)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with open(output_path, 'w', newline='', encoding='utf-8') as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for a in albums:
            # Format rating: show as X.0 or X.5
            rating_str = ''
            if a.get('rating') is not None:
                rating_str = f"{a['rating']:.1f}"

            writer.writerow({
                'Artist':         a.get('artist') or '',
                'Album Name':     a.get('album_name') or '',
                'Date of Rating': a.get('rating_date') or '',
                'Rating':         rating_str,
                'Review Title':   a.get('review_title') or '',
                'Review Text':    a.get('review_text') or '',
                'Review URL':     a.get('review_url') or '',
            })

    print(f"\n✅ Written to {output_path}")


# ─── MAIN ─────────────────────────────────────────────────────────────────────
def main():
    global USERNAME, BASE_URL, OUTPUT_FILE, PAGE_DELAY, DEBUG_DIR, DEBUG_NETWORK, USER_UID
    parser = argparse.ArgumentParser(description="Musicboard album history scraper")
    parser.add_argument("--username", required=False, default=USERNAME, help="Musicboard username")
    parser.add_argument("--output", default=None, help="CSV output file path")
    parser.add_argument("--page-delay", type=float, default=PAGE_DELAY, help="Delay between API pages (seconds)")
    parser.add_argument("--debug-dir", default=None, help="Directory for debug output")
    parser.add_argument("--debug-network", action="store_true", help="Capture API responses to debug dir")
    parser.add_argument("--no-debug-network", action="store_true", help="Disable network debug capture")
    parser.add_argument("--user-uid", default=USER_UID, help="User UID (skip auto-detection)")
    parser.add_argument("--headless", action="store_true", help="Run browser headless")
    parser.add_argument("--no-headless", action="store_true", help="Run browser with UI")
    args = parser.parse_args()
    USERNAME = args.username
    BASE_URL = f"https://musicboard.app/{USERNAME}"
    if args.output:
        OUTPUT_FILE = args.output
    else:
        OUTPUT_FILE = str(OUTPUT_ROOT / USERNAME / DEFAULT_OUTPUT_FILE)
    PAGE_DELAY = args.page_delay
    if args.debug_dir:
        DEBUG_DIR = args.debug_dir
    else:
        DEBUG_DIR = str(OUTPUT_ROOT / USERNAME / "debug")
    USER_UID = args.user_uid
    if args.debug_network:
        DEBUG_NETWORK = True
    if args.no_debug_network:
        DEBUG_NETWORK = False

    print("=" * 65)
    print("  Musicboard Album History Scraper")
    print(f"  User: {USERNAME}")
    print("=" * 65 + "\n")

    def setup_debug_listeners(page):
        if not DEBUG_NETWORK:
            return

        def handle_response(response):
            ctx = page.debug_context
            if ctx.get("page_num") is None:
                return

            url = response.url
            if "musicboard.app" not in url:
                return

            # Focus on API-like responses for history data
            if not any(k in url for k in ["history", "review", "rating", "ratings", "feed", "timeline", "activity"]):
                if response.request.resource_type not in ("xhr", "fetch"):
                    return

            status = response.status
            headers = response.headers
            content_type = headers.get("content-type", "")
            ctx["response_index"] += 1
            base = f"history_page_{ctx['page_num']}_attempt_{ctx['attempt']}_resp_{ctx['response_index']}"
            debug_dir = Path(DEBUG_DIR)
            debug_dir.mkdir(parents=True, exist_ok=True)

            meta_path = debug_dir / f"{base}.meta.txt"
            meta_path.write_text(
                f"URL: {url}\n"
                f"Status: {status}\n"
                f"Resource: {response.request.resource_type}\n"
                f"Content-Type: {content_type}\n",
                encoding="utf-8",
            )

            try:
                body = response.text()
            except Exception:
                body = None

            if body:
                suffix = "json" if "json" in content_type else "txt"
                if "json" not in content_type and len(body) > MAX_DEBUG_BODY_CHARS:
                    body = body[:MAX_DEBUG_BODY_CHARS] + "\n... [truncated]"
                body_path = debug_dir / f"{base}.{suffix}"
                body_path.write_text(body, encoding="utf-8")

        def handle_request_failed(request):
            ctx = page.debug_context
            if ctx.get("page_num") is None:
                return
            url = request.url
            if "musicboard.app" not in url:
                return
            debug_dir = Path(DEBUG_DIR)
            debug_dir.mkdir(parents=True, exist_ok=True)
            base = f"history_page_{ctx['page_num']}_attempt_{ctx['attempt']}_request_failed"
            fail_path = debug_dir / f"{base}.txt"
            fail_path.write_text(
                f"URL: {url}\nFailure: {request.failure}\nResource: {request.resource_type}\n",
                encoding="utf-8",
            )

        page.on("response", handle_response)
        page.on("requestfailed", handle_request_failed)

    headless = True
    if args.headless:
        headless = True
    if args.no_headless:
        headless = False

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        page = browser.new_page()
        page.debug_context = {"page_num": None, "attempt": None, "response_index": 0}
        setup_debug_listeners(page)

        # Phase 1: collect rating entries via API
        ratings = scrape_history_pages(page)

        # Phase 2: visit each and extract data
        albums = scrape_all_reviews(page, ratings)

        browser.close()

    # Write CSV
    write_csv(albums)

    # Summary
    rated    = [a for a in albums if a.get('rating') is not None]
    reviewed = [a for a in albums if a.get('review_text')]
    missing  = [a for a in albums if not a.get('artist') or not a.get('album_name')]

    print(f"\n📊 Summary")
    print(f"   Total albums:        {len(albums)}")
    print(f"   With ratings:        {len(rated)}")
    print(f"   With review text:    {len(reviewed)}")
    if missing:
        print(f"   ⚠ Missing some data: {len(missing)} albums")
        print(f"     (check the CSV — these may need manual cleanup)")


if __name__ == "__main__":
    main()
