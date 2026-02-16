# Musicboard Scraper

A set of Python scripts that save your Musicboard data to CSV files you can open in Excel, Google Sheets, or Numbers.

Three scripts are included:

| Script | What it saves |
|---|---|
| `scrape_musicboard.py` | Your full ratings history (artist, album, rating, date, review) |
| `scrape_listen_later.py` | Your Listen Later list (artist, album, year) |
| `scrape_lists.py` | All your custom lists (position, artist, album, year) |

---

## Before you start

You'll need two things installed on your Mac: **Python** and **Playwright** (a tool that lets Python control a web browser). If you've never done this before, don't worry — the steps below walk through everything.

### Step 1 — Check if Python is installed

1. Open **Terminal**. You can find it by pressing `⌘ Space`, typing `Terminal`, and hitting Enter.
2. Type the following and press Enter:
   ```
   python3 --version
   ```
3. If you see something like `Python 3.11.4`, you're good. If you see an error, download Python from [python.org](https://www.python.org/downloads/) and install it, then come back here.

### Step 2 — Download these scripts

Download this project as a ZIP file and unzip it somewhere easy to find, like your Desktop or Downloads folder. You should end up with a folder containing the `.py` script files.

### Step 3 — Navigate to the folder in Terminal

In Terminal, type `cd ` (with a space after it), then drag the folder from Finder into the Terminal window. The path will be filled in automatically. Press Enter.

It should look something like:
```
cd /Users/yourname/Downloads/musicboard-scraper
```

### Step 4 — Install dependencies

Copy and paste each of these lines into Terminal one at a time, pressing Enter after each:

```
pip3 install playwright
```
```
python3 -m playwright install chromium
```

The second command downloads a browser that the scripts use to load the Musicboard pages. It will take a minute.

> **Tip:** If `pip3` gives you an error, try `pip` instead.

---

## Running the scripts

### Save your ratings history

This scrapes all your album ratings, dates, and reviews into a single CSV file.

```
python3 scrape_musicboard.py --username YOUR_USERNAME
```

Replace `YOUR_USERNAME` with your Musicboard username (the part in your profile URL, e.g. `alexlawless`).

The output file will appear in `output/YOUR_USERNAME/musicboard_albums.csv`.

**Options:**
```
--output my_ratings.csv     Save to a different filename
--page-delay 2.0            Wait 2 seconds between pages (try this if you get errors)
```

---

### Save your Listen Later list

```
python3 scrape_listen_later.py --username YOUR_USERNAME
```

Output: `output/YOUR_USERNAME/musicboard_listen_later.csv`

---

### Save your custom lists

This auto-discovers all your lists and saves each one as its own CSV file inside `output/YOUR_USERNAME/lists/`.

```
python3 scrape_lists.py --username YOUR_USERNAME
```

Output: a `output/YOUR_USERNAME/lists/` folder containing one CSV per list, e.g.:
```
output/YOUR_USERNAME/lists/
  My Favourite Albums.csv
  Best of 2024.csv
  ...
```

To scrape just one specific list, use `--list` with the list's URL slug (the part after `/list/` in the URL):
```
python3 scrape_lists.py --username YOUR_USERNAME --list my-favourite-albums
```

---

## Opening the CSV files

Once a script finishes, find the `.csv` file in `output/YOUR_USERNAME/` (or inside `output/YOUR_USERNAME/lists/` for custom lists). You can:

- **Double-click** to open in Numbers (Mac's spreadsheet app)
- **Drag into Google Sheets** at [sheets.google.com](https://sheets.google.com)
- **Open in Excel** via File → Open

---

## Troubleshooting

### "The scripts aren't finding any data" or empty CSV

Run the Listen Later script again with the `--debug` flag:
```
python3 scrape_listen_later.py --username YOUR_USERNAME --debug
```

This creates `output/YOUR_USERNAME/debug/` containing:
- **Screenshots** of the pages as they were loaded
- **Network logs** showing every API call the page made
- **DOM snapshots** showing the structure of the page

These files make it much easier to figure out what's going wrong. If you're not sure how to interpret them, share the contents of `output/YOUR_USERNAME/debug/` and ask for help.

### "I can see the page loading but nothing is scraped"

Try adding `--no-headless` to show the browser window while the script runs:
```
python3 scrape_listen_later.py --username YOUR_USERNAME --no-headless --debug
```

### "pip3: command not found"

Try `pip` instead of `pip3`, or `python3 -m pip install playwright`.

### "python3: command not found"

Make sure Python is installed — see Step 1 above.

### Script seems to hang or takes forever

Your internet connection may be slow or the server is throttling requests. Try:
```
python3 scrape_musicboard.py --username YOUR_USERNAME --page-delay 3.0
```
This adds a 3-second pause between requests, which is gentler on the server.

---

## Notes

- These scripts only read your public profile data — they don't log in or modify anything.
- If Musicboard changes their website, the scripts may need to be updated.
- The `scrape_listen_later.py` script includes heavy debug output to help identify the right API endpoints. Once it works for you, the debug output can be turned off by simply not passing `--debug`.