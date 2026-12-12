"""Seed company watchlist.

Each entry: {"source": "greenhouse"|"lever"|"ashby", "slug": "<board slug>", "name": "<display name>"}

These are real public ATS board slugs. The ingestion service fetches jobs from:
  - Greenhouse: https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true
  - Lever:      https://api.lever.co/v0/postings/{slug}?mode=json
  - Ashby:      https://api.ashbyhq.com/posting-api/job-board/{slug}

No API keys required.
"""

SEED_COMPANIES = [
    # Greenhouse boards
    {"source": "greenhouse", "slug": "airbnb", "name": "Airbnb"},
    {"source": "greenhouse", "slug": "stripe", "name": "Stripe"},
    {"source": "greenhouse", "slug": "databricks", "name": "Databricks"},
    {"source": "greenhouse", "slug": "figma", "name": "Figma"},
    {"source": "greenhouse", "slug": "notion", "name": "Notion"},
    {"source": "greenhouse", "slug": "plaid", "name": "Plaid"},
    {"source": "greenhouse", "slug": "coinbase", "name": "Coinbase"},
    {"source": "greenhouse", "slug": "duolingo", "name": "Duolingo"},
    {"source": "greenhouse", "slug": "instacart", "name": "Instacart"},
    {"source": "greenhouse", "slug": "reddit", "name": "Reddit"},
    {"source": "greenhouse", "slug": "robinhood", "name": "Robinhood"},
    {"source": "greenhouse", "slug": "doordash", "name": "DoorDash"},
    {"source": "greenhouse", "slug": "cloudflare", "name": "Cloudflare"},
    {"source": "greenhouse", "slug": "pinterest", "name": "Pinterest"},
    {"source": "greenhouse", "slug": "dropbox", "name": "Dropbox"},
    {"source": "greenhouse", "slug": "brex", "name": "Brex"},
    {"source": "greenhouse", "slug": "scaleai", "name": "Scale AI"},
    {"source": "greenhouse", "slug": "gusto", "name": "Gusto"},
    {"source": "greenhouse", "slug": "asana", "name": "Asana"},
    {"source": "greenhouse", "slug": "grammarly", "name": "Grammarly"},
    # Lever boards
    {"source": "lever", "slug": "spotify", "name": "Spotify"},
    {"source": "lever", "slug": "palantir", "name": "Palantir"},
    # Ashby boards
    {"source": "ashby", "slug": "openai", "name": "OpenAI"},
    {"source": "ashby", "slug": "ramp", "name": "Ramp"},
    {"source": "ashby", "slug": "linear", "name": "Linear"},
]
