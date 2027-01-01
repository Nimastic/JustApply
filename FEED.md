# Daily job feed

The Daily Scraper publishes [text_storage/listings.json](text_storage/listings.json) alongside its Telegram alert. Each snapshot contains the current public listings including internships and new graduate roles. It contains no applicant data. Consumers can pull this file without a Telegram token or a public webhook.

- `version` is 1. `generatedAt`, `firstSeen` and `lastSeen` are ISO 8601 timestamps in UTC. First seen describes discovery and can differ from the employer's publication date.
- Each entry in `jobs` contains `company`, `role`, `board`, `url`, optional `location`, `firstSeen` and `lastSeen`. The posting URL is the identifier. Two offices can have the same title.
- Public Greenhouse, Lever and Ashby APIs supply listing IDs for mapped employers in `boards.py`. Other boards contribute direct posting links found in rendered HTML. A title without a supported direct link can still appear in Telegram.
- A failed or empty scrape preserves previous entries for up to seven days with the old `lastSeen`. A successful structured board replaces that board’s postings. Partial HTML listings get a two-day grace period. Verify availability and individual eligibility before applying.
- The scheduled workflow already commits `text_storage/`. The first successful snapshot of a newly mapped API board establishes a quiet baseline. Telegram uses `alert.txt` and stays silent if there were no role changes.

Run `python -B -m unittest test_listings` for offline tests. Run `python -B daily_scraper.py --feed-only` for JSON on stdout from the public APIs, without Selenium, snapshot changes or Telegram. Full browser coverage uses `python daily_scraper.py`.
