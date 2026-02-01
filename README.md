Musicboard Album History Scraper
================================
Scrapes a user's Musicboard album history (ratings + review titles/text) into a CSV.

Features
--------
- Fetches history via Musicboard's ratings API (no fragile HTML parsing).
- Fetches review title/body via the user's review slug (avoids other users' reviews).
- CSV output with artist, album, rating, rating date, review title, review text, review URL.

Setup
-----
1) Install Python deps:
   python3 -m pip install -r requirements.txt

2) Install Playwright browsers:
   python3 -m playwright install

Usage
-----
Basic:
  python scrape_musicboard.py --username alexlawless

Custom output:
  python scrape_musicboard.py --username alexlawless --output musicboard_albums.csv

Tune pacing:
  python scrape_musicboard.py --username alexlawless --page-delay 2.0

Show browser (for debugging):
  python scrape_musicboard.py --username alexlawless --no-headless

Options
-------
--username         Musicboard username (required for public profiles)
--output           CSV output path (default: musicboard_albums.csv)
--page-delay       Delay between API pages in seconds (default: 1.5)
--user-uid         User UID to skip auto-detection
--debug-dir        Directory for debug output
--debug-network    Capture API responses in debug dir (off by default)
--no-debug-network Disable network debug capture
--headless         Force headless browser
--no-headless      Show browser UI

Notes
-----
- If you see partial data or empty results, increase --page-delay.
- Review text is pulled only from the user's review URL slug.
  This avoids accidental scraping of top reviews from other users.

