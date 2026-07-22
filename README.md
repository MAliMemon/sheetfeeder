# SheetFeeder

A config-driven scraping pipeline: point it at a YAML file describing a
website, and it scrapes the data, cleans it with pandas, validates every row
with pydantic, dedupes against local history, and upserts the result into a
Google Sheet (or a CSV file, with zero setup).

```
sources/*.yaml  →  engine (static/playwright)  →  cleaning + validation
                                                          │
                                          SQLite history ─┤
                                                          ▼
                                        Google Sheets  or  out/*.csv
```

## What it does

- Reads one or more **source configs** (`sources/*.yaml`) — each one fully
  describes a scraper: URLs, which engine to render pages with, pagination
  rules, CSS selectors mapped to output fields, and where the results go.
- Fetches pages **politely**: robots.txt is checked before every request,
  requests are rate-limited and retried with exponential backoff, a custom
  User-Agent is sent, and — because the whole pipeline runs single-threaded
  and sequential — there is never more than one in-flight request per
  domain.
- **Cleans** the scraped rows with pandas: prices become floats, ratings
  become ints, whitespace/unicode gets normalized, and duplicate rows within
  a single run are dropped.
- **Validates** every row against a per-source pydantic model built from the
  YAML config. Rows that fail (missing required fields, wrong types) are
  written to `out/rejected/<source>_rejected.csv` with the reason, instead
  of silently corrupting your sheet.
- **Dedupes against history**: a SQLite database remembers a hash of each
  row's natural key across runs, so re-running a scraper updates existing
  records instead of piling up duplicates.
- **Syncs to Google Sheets** in upsert mode — new rows are appended,
  existing rows (matched by natural key) are updated in place — and writes
  a `_meta` tab with the last run time and per-source stats.
- **Falls back to CSV** automatically if no Google credentials are
  configured, so the demo works out of the box.

## Quickstart (no credentials needed)

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# Playwright's browser binary is only needed for playwright-engine sources
# (the quotes_toscrape_js demo below):
python -m playwright install chromium

sheetfeeder validate-config
sheetfeeder run --all
```

With no `GOOGLE_SHEET_ID` / `GOOGLE_SERVICE_ACCOUNT_JSON` set, this writes:

- `out/Books.csv` — 1000 books scraped from every category on
  books.toscrape.com, with title/price/rating/availability/category.
- `out/Quotes.csv` — quotes scraped from quotes.toscrape.com (static HTML,
  via httpx + BeautifulSoup).
- `out/QuotesJS.csv` — the same site's JS-rendered version
  (quotes.toscrape.com/js/), scraped via Playwright, to demonstrate the
  second engine.
- `out/_meta.csv` — one row per source: last run time, rows
  scraped/added/updated/rejected, and status.
- `out/rejected/<source>_rejected.csv` — only created if a source produces
  rows that fail validation.

Run it again and you'll see `rows_added: 0` / `rows_updated: <N>` in the
summary table — that's the upsert + dedupe logic doing its job.

Other commands:

```bash
sheetfeeder run --source books_toscrape   # run just one source
sheetfeeder validate-config               # lint sources/*.yaml, no scraping
sheetfeeder history                       # past runs, from SQLite
sheetfeeder scheduler --interval-minutes 60   # built-in scheduler, or use cron
```

Scheduling via cron instead:

```cron
0 * * * * cd /path/to/webscrapper && .venv/bin/sheetfeeder run --all >> logs/cron.log 2>&1
```

Or use the included GitHub Actions workflow (`.github/workflows/scrape.yml`),
which runs on a daily schedule and works with either Sheets secrets or the
CSV fallback.

## Google Sheets setup

1. In [Google Cloud Console](https://console.cloud.google.com/), create (or
   pick) a project and enable the **Google Sheets API** and **Google Drive
   API**.
2. Create a **Service Account** (IAM & Admin → Service Accounts), then
   create a JSON key for it and download it.
3. Create a Google Sheet, and **share it** with the service account's email
   address (looks like `sheetfeeder@your-project.iam.gserviceaccount.com`)
   with Editor access.
4. Copy `.env.example` to `.env` and fill in:
   - `GOOGLE_SHEET_ID` — the ID from the sheet's URL
     (`https://docs.google.com/spreadsheets/d/<THIS_PART>/edit`).
   - `GOOGLE_SERVICE_ACCOUNT_JSON` — either the path to the downloaded JSON
     key file, or the JSON contents inline (useful for CI secrets).
5. Run `sheetfeeder run --all` — SheetFeeder will create a tab per source
   (named by `sheet_tab` in each config) plus a `_meta` tab, and keep them
   upserted on every run.

If credentials are missing or invalid, SheetFeeder logs a warning and falls
back to CSV output automatically — it never crashes the whole run over
Sheets connectivity.

## Adding a new source (under 5 minutes)

Say you want to scrape a blog's listing page. Create
`sources/my_blog.yaml`:

```yaml
name: my_blog
engine: static                 # or "playwright" if content needs JS
start_urls:
  - "https://example-blog.test/posts"

item_selector: "article.post"  # one element per row

pagination:
  next_selector: "a.next-page" # omit `pagination:` entirely for single-page sources
  max_pages: 20

fields:
  headline:
    selector: "h2.title"
    value_from: text
  url:
    selector: "h2.title a"
    value_from: attr
    attr: href
  published:
    selector: "time"
    value_from: attr
    attr: datetime

natural_key: ["url"]           # what makes a row unique, for upsert/dedupe
sheet_tab: "Blog Posts"

validation:
  required: ["headline", "url"]
  types:
    headline: str
    url: str
    published: str
```

Then:

```bash
sheetfeeder validate-config     # confirms selectors/types parse correctly
sheetfeeder run --source my_blog
```

That's the whole workflow — no Python code required for a typical source.
Two things worth knowing:

- **`link_discovery`** (see `sources/books_toscrape.yaml`) is an optional
  block for sites where a field's value (e.g. "category") is only implied
  by which listing page an item came from, not present on the item itself.
  It crawls a set of links first and tags every item found under each one.
- **`cleaning`** (see either demo source) lets you declare `price_fields`
  (strip currency symbols → float), a `rating_map` (e.g. `Three` → `3`),
  and `strip_fields` for an extra whitespace-normalization pass.

## Running tests

```bash
pytest tests/ -v
```

Tests run entirely offline against saved HTML fixtures in `tests/fixtures/`
— they don't hit the network, so they're safe for CI and fast to iterate on.
They cover selector/pagination/link-discovery parsing, pandas cleaning
rules (type coercion, normalization, in-batch dedupe), SQLite dedupe/history
logic, and config validation.

## Ethics and legality

SheetFeeder is built to scrape responsibly by default, but the tool doesn't
make a scrape legal or polite on its own — you're responsible for how you
point it:

- **Check the site's Terms of Service** before scraping anything beyond the
  two sandbox demo sites included here (both books.toscrape.com and
  quotes.toscrape.com exist specifically to be scraped for
  practice/testing).
- **robots.txt is checked by default** (`respect_robots: true`); don't
  disable it unless you've separately confirmed you're allowed to fetch the
  page.
- **Rate-limit and identify yourself.** Configs default to a real delay
  between requests and a descriptive User-Agent — don't crank the delay
  down or spoof a browser UA to evade a site's own rate limiting.
- **Don't scrape personal data** (emails, phone numbers, private profiles)
  without a lawful basis; data-protection law (GDPR, CCPA, etc.) applies to
  scraped data just as it does to any other collection method.
- **Prefer an official API** if the site offers one — it's more stable and
  more clearly permitted than scraping HTML.
- This tool is meant for **structured public data** (catalogs, listings,
  public posts) — not for bypassing paywalls, logins, or CAPTCHAs.

## Sample output

<!-- Replace with real screenshots once you've run against your own sheet:
     ![Books tab](docs/screenshots/books-tab.png)
     ![_meta tab](docs/screenshots/meta-tab.png) -->

Running `sheetfeeder run --all` with no credentials configured produces
`out/Books.csv`, `out/Quotes.csv`, `out/QuotesJS.csv`, and `out/_meta.csv` —
open any of them to see the shape of the output before wiring up a real
sheet.

## Project structure

```
sheetfeeder/
  cli.py                 typer app: run / validate-config / history / scheduler
  config.py               pydantic schema + loader for sources/*.yaml
  crawler.py               selector/pagination/link-discovery parsing, engine-agnostic
  cleaning.py             pandas cleaning + pydantic row validation + in-batch dedupe
  models.py                dynamic per-source pydantic row model builder
  sheets.py                Google Sheets upsert + CSV fallback + _meta writer
  state.py                 SQLite: run history + natural-key dedupe cache
  engines/
    base.py                 robots.txt + rate limiting + retry/backoff (shared)
    static.py                httpx + BeautifulSoup
    playwright_engine.py     Playwright (sync API) for JS-rendered pages
sources/
  books_toscrape.yaml       static engine, link discovery, pagination
  quotes_toscrape.yaml      static engine, pagination, multi-value fields
  quotes_toscrape_js.yaml   playwright engine, same site rendered client-side
tests/
  fixtures/*.html           saved HTML used by the offline selector tests
.github/workflows/scrape.yml   scheduled GitHub Actions run
.env.example
```
