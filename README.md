# Job Hunter — AI Internship & Summer Job Tracker

A full-stack local web app that parses your resume once, discovers matching internships/summer roles from real public ATS boards, scores them against your profile with an LLM (or a built-in heuristic fallback), and tracks your application pipeline in a persistent dashboard.

## What it does

- **Resume upload (PDF/DOCX/TXT):** extracts text and parses skills, education, experience, projects, and domains into structured JSON.
- **Preference memory:** saves target roles, season, locations, work mode, compensation, visa sponsorship needs, dealbreakers, and a company watchlist.
- **Real job discovery (no mock data):**
  - Pulls live listings from public ATS APIs:
    - Greenhouse: `https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true`
    - Lever: `https://api.lever.co/v0/postings/{slug}?mode=json`
    - Ashby: `https://api.ashbyhq.com/posting-api/job-board/{slug}`
  - Optional aggregator integrations (when keys are configured): JSearch (RapidAPI), Adzuna, SerpApi Google Jobs.
  - Dedupes jobs across sources/runs using a fingerprint of company + normalized title + location + URL.
- **AI fit scoring:** scores each job (0–100), explains “why it fits”, lists missing keywords/gaps, suggests tailored resume bullets, and extracts application deadlines.
- **Pipeline dashboard:** New Matches / Saved / Applied / Interviewing / Offer / Rejected tabs, KPI summary, upcoming-deadline strip, job detail drawer with notes.
- **Memory rule:** once a job is moved to Applied/Interviewing/Offer/Rejected/Archived, future scans never reset its status or move it back to New Matches.

## Tech stack

- **Backend:** FastAPI + SQLModel (SQLite)
- **Frontend:** Jinja2 templates + vanilla JS + Tailwind-inspired custom UI (`/static/app.css`)
- **LLM providers (configurable):** OpenAI, Anthropic, Gemini, or `mock` (deterministic heuristic, no key required)
- **Scheduling:** APScheduler (optional background daily scan)

## Project structure

```text
job-hunter/
  app/
    main.py                 # FastAPI app + page routes
    config.py               # env/config
    db.py                   # SQLite engine/session
    models.py               # SQLModel schemas (UserProfile, JobListing, Application, ScanLog)
    seed.py                 # 25 seeded real ATS company slugs
    routers/
      api.py                # JSON API endpoints
    services/
      resume.py             # resume text extraction + heuristic parsing
      llm.py                # LLM parsing/scoring + heuristic fallback
      ingestion.py          # Greenhouse/Lever/Ashby + optional aggregators
      discovery.py          # scan orchestration, hard filters, scoring, memory rule
    templates/
      dashboard.html        # command center UI
      profile.html          # resume upload + preferences UI
    static/
      app.css               # styles
  data/                     # SQLite DB + uploads (created at runtime)
  .env.example
  requirements.txt
  README.md
```

## Quick start (Windows / PowerShell)

```powershell
cd job-hunter
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# optional: configure LLM/aggregator keys
Copy-Item .env.example .env
# then edit .env

uvicorn app.main:app --reload --port 8000
```

Open:
- Dashboard: http://localhost:8000/
- Profile: http://localhost:8000/profile

## Environment variables

See `.env.example` for the full list. Key ones:

- `LLM_PROVIDER=mock|openai|anthropic|gemini` (default: `mock`, works with no keys)
- `OPENAI_API_KEY` / `OPENAI_MODEL`
- `ANTHROPIC_API_KEY` / `ANTHROPIC_MODEL`
- `GEMINI_API_KEY` / `GEMINI_MODEL`
- `JSEARCH_API_KEY` (optional aggregator)
- `ADZUNA_APP_ID` / `ADZUNA_APP_KEY` (optional aggregator)
- `SERPAPI_API_KEY` (optional aggregator)
- `ENABLE_BACKGROUND_SCAN=true` to run a daily scheduled scan

## How to use

1. **Go to Profile** (`/profile`).
2. Upload your resume (PDF/DOCX). Confirm the parsed profile looks right.
3. Set your target roles, season, locations, work mode, visa requirement, and dealbreakers.
4. Review/edit the company watchlist (25 real ATS boards are pre-seeded).
5. Click **Save Profile**.
6. Go to **Dashboard** (`/`) and click **Run Discovery Scan**.
7. Review **New Matches**, open a job to see the AI fit breakdown and tailored bullet suggestions.
8. Move jobs through the pipeline (`Saved` → `Applied` → `Interviewing` → `Offer` / `Rejected`). Future scans will remember these statuses.

## Notes on scoring & filtering

- **Hard filters:** expired deadlines, senior/staff titles, location mismatch (when preferences specify), visa sponsorship mismatches (when required), and obvious dealbreakers (e.g., unpaid).
- **Scoring:** combines role/title match, skill overlap, preference keywords, location/work-mode fit, and internship signals. LLM mode produces richer explanations; mock mode is deterministic and works offline.
- **Deadlines:** extracted from job descriptions when present; otherwise marked `Rolling — Apply ASAP`.

## Seeded companies (works out of the box)

The default watchlist includes 25 real public ATS boards across Greenhouse, Lever, and Ashby (Airbnb, Stripe, Databricks, Figma, Notion, Plaid, Coinbase, Duolingo, Instacart, Reddit, Robinhood, DoorDash, Cloudflare, Pinterest, Dropbox, Brex, Scale AI, Gusto, Asana, Grammarly, Spotify, Palantir, OpenAI, Ramp, Linear). You can edit this list in the Profile page.

## API endpoints (for debugging)

- `GET /api/profile` / `POST /api/profile` / `POST /api/profile/resume`
- `POST /api/scan` / `GET /api/scan/latest` / `GET /api/scan/{id}`
- `GET /api/jobs` / `GET /api/jobs/{id}`
- `PATCH /api/jobs/{id}/status` / `PATCH /api/jobs/{id}/notes`
- `GET /api/stats` / `GET /api/deadlines`
