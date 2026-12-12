from __future__ import annotations

import hashlib
import json
import re
from datetime import datetime, timezone
from typing import Any

import httpx

from ..config import settings

UA = "JobHunter/1.0 (+local)"


def _fingerprint(company: str, title: str, location: str, url: str) -> str:
    base = "|".join([
        (company or "").strip().lower(),
        _normalize_title(title),
        (location or "").strip().lower(),
        (url or "").strip().lower(),
    ])
    return hashlib.sha1(base.encode("utf-8")).hexdigest()


def _normalize_title(title: str) -> str:
    t = (title or "").lower().strip()
    t = re.sub(r"\([^)]*\)", " ", t)
    t = re.sub(r"[^a-z0-9]+", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t


def _infer_work_mode(location: str, text: str = "") -> str:
    blob = f"{location} {text}".lower()
    if "remote" in blob:
        if "hybrid" in blob:
            return "hybrid"
        return "remote"
    if "hybrid" in blob:
        return "hybrid"
    if "on-site" in blob or "onsite" in blob or "in office" in blob:
        return "onsite"
    return "unknown"


def _infer_employment_type(title: str, text: str = "") -> str:
    blob = f"{title} {text}".lower()
    if "intern" in blob or "internship" in blob:
        return "intern"
    if "co-op" in blob or "coop" in blob:
        return "co-op"
    if "contract" in blob:
        return "contract"
    if "part-time" in blob:
        return "part-time"
    return "full-time"


def _strip_html(html: str) -> str:
    if not html:
        return ""
    # very simple HTML to text
    text = re.sub(r"<br\s*/?>", "\n", html, flags=re.I)
    text = re.sub(r"</p>|</li>|</div>|</h\d>", "\n", text, flags=re.I)
    text = re.sub(r"<li[^>]*>", "- ", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("&nbsp;", " ").replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&#39;", "'").replace("&quot;", '"')
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n\n", text)
    return text.strip()


def _parse_dt(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        try:
            # milliseconds or seconds
            ts = float(value)
            if ts > 10_000_000_000:
                ts = ts / 1000.0
            return datetime.fromtimestamp(ts, tz=timezone.utc)
        except Exception:
            return None
    s = str(value).strip()
    if not s:
        return None
    # ISO formats
    for fmt in [None]:
        try:
            # fromisoformat handles most ISO
            cleaned = s.replace("Z", "+00:00")
            dt = datetime.fromisoformat(cleaned)
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            pass
    for fmt in ["%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"]:
        try:
            dt = datetime.strptime(s, fmt)
            return dt.replace(tzinfo=timezone.utc)
        except Exception:
            continue
    return None


class FetchResult:
    def __init__(self, jobs: list[dict[str, Any]], source: str, slug: str, error: str | None = None):
        self.jobs = jobs
        self.source = source
        self.slug = slug
        self.error = error


def fetch_greenhouse(slug: str, company_name: str | None = None) -> FetchResult:
    url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    try:
        with httpx.Client(timeout=20, headers={"User-Agent": UA}) as client:
            resp = client.get(url)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        return FetchResult([], "greenhouse", slug, error=str(e))

    company = company_name or slug.replace("-", " ").title()
    jobs = []
    for item in data.get("jobs", []):
        title = item.get("title") or ""
        location = ((item.get("location") or {}).get("name")) or ""
        desc_html = item.get("content") or ""
        desc = _strip_html(desc_html)
        absolute_url = item.get("absolute_url") or ""
        updated_at = _parse_dt(item.get("updated_at"))
        first_published = _parse_dt(item.get("first_published"))
        posted = first_published or updated_at
        job = {
            "source": "greenhouse",
            "source_id": str(item.get("id") or ""),
            "company": company,
            "company_slug": slug,
            "title": title,
            "location": location,
            "work_mode": _infer_work_mode(location, desc[:500]),
            "employment_type": _infer_employment_type(title, desc[:500]),
            "description": desc[:20000],
            "apply_url": absolute_url,
            "canonical_url": absolute_url,
            "salary_text": "",
            "posted_at": posted,
            "raw": item,
        }
        job["fingerprint"] = _fingerprint(job["company"], job["title"], job["location"], job["canonical_url"] or job["apply_url"])
        jobs.append(job)
    return FetchResult(jobs, "greenhouse", slug)


def fetch_lever(slug: str, company_name: str | None = None) -> FetchResult:
    url = f"https://api.lever.co/v0/postings/{slug}?mode=json"
    try:
        with httpx.Client(timeout=20, headers={"User-Agent": UA}) as client:
            resp = client.get(url)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        return FetchResult([], "lever", slug, error=str(e))

    company = company_name or slug.replace("-", " ").title()
    jobs = []
    if not isinstance(data, list):
        return FetchResult([], "lever", slug, error="Unexpected Lever response shape")
    for item in data:
        title = item.get("text") or ""
        categories = item.get("categories") or {}
        location = categories.get("location") or ""
        commitment = categories.get("commitment") or ""
        team = categories.get("team") or ""
        desc_parts = [item.get("descriptionPlain") or _strip_html(item.get("description") or "")]
        for lst_name in ["lists", "additional"]:
            # additionalPlain sometimes exists
            pass
        if item.get("additionalPlain"):
            desc_parts.append(item["additionalPlain"])
        elif item.get("additional"):
            desc_parts.append(_strip_html(item["additional"]))
        # lever lists
        for lst in item.get("lists") or []:
            name = lst.get("text") or ""
            content = _strip_html(lst.get("content") or "")
            if name or content:
                desc_parts.append(f"{name}\n{content}".strip())
        desc = "\n\n".join([p for p in desc_parts if p]).strip()
        hosted_url = item.get("hostedUrl") or item.get("applyUrl") or ""
        apply_url = item.get("applyUrl") or hosted_url
        posted = _parse_dt(item.get("createdAt"))
        workplace = categories.get("workplaceType") or ""
        job = {
            "source": "lever",
            "source_id": str(item.get("id") or ""),
            "company": company,
            "company_slug": slug,
            "title": title,
            "location": location,
            "work_mode": _infer_work_mode(f"{location} {workplace}", desc[:500]),
            "employment_type": _infer_employment_type(f"{title} {commitment}", desc[:500]),
            "description": desc[:20000],
            "apply_url": apply_url,
            "canonical_url": hosted_url or apply_url,
            "salary_text": "",
            "posted_at": posted,
            "raw": {"id": item.get("id"), "team": team, "commitment": commitment, "workplaceType": workplace},
        }
        job["fingerprint"] = _fingerprint(job["company"], job["title"], job["location"], job["canonical_url"] or job["apply_url"])
        jobs.append(job)
    return FetchResult(jobs, "lever", slug)


def fetch_ashby(slug: str, company_name: str | None = None) -> FetchResult:
    url = f"https://api.ashbyhq.com/posting-api/job-board/{slug}"
    try:
        with httpx.Client(timeout=20, headers={"User-Agent": UA}) as client:
            resp = client.get(url)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        return FetchResult([], "ashby", slug, error=str(e))

    company = company_name or slug.replace("-", " ").title()
    jobs = []
    for item in data.get("jobs", []):
        title = item.get("title") or ""
        location = item.get("location") or ""
        # ashby may have locationName
        if not location and isinstance(item.get("locationName"), str):
            location = item.get("locationName")
        desc = _strip_html(item.get("descriptionHtml") or item.get("descriptionPlain") or "")
        if not desc and item.get("descriptionPlain"):
            desc = item.get("descriptionPlain")
        apply_url = item.get("applyUrl") or item.get("jobUrl") or ""
        canonical = item.get("jobUrl") or apply_url
        posted = _parse_dt(item.get("publishedAt") or item.get("publishedDate"))
        is_remote = item.get("isRemote")
        work_mode = "remote" if is_remote else _infer_work_mode(location, desc[:500])
        employment = item.get("employmentType") or _infer_employment_type(title, desc[:500])
        job = {
            "source": "ashby",
            "source_id": str(item.get("id") or ""),
            "company": company,
            "company_slug": slug,
            "title": title,
            "location": location,
            "work_mode": work_mode,
            "employment_type": str(employment).lower(),
            "description": desc[:20000],
            "apply_url": apply_url,
            "canonical_url": canonical,
            "salary_text": "",
            "posted_at": posted,
            "raw": {"id": item.get("id"), "department": item.get("department"), "team": item.get("team")},
        }
        job["fingerprint"] = _fingerprint(job["company"], job["title"], job["location"], job["canonical_url"] or job["apply_url"])
        jobs.append(job)
    return FetchResult(jobs, "ashby", slug)


def fetch_jsearch(query: str, location: str = "", num_pages: int = 1) -> FetchResult:
    if not settings.jsearch_api_key:
        return FetchResult([], "jsearch", query, error="JSEARCH_API_KEY not configured")
    url = "https://jsearch.p.rapidapi.com/search"
    headers = {
        "User-Agent": UA,
        "X-RapidAPI-Key": settings.jsearch_api_key,
        "X-RapidAPI-Host": settings.jsearch_api_host,
    }
    params: dict[str, Any] = {"query": query, "page": "1", "num_pages": str(num_pages)}
    if location:
        params["query"] = f"{query} in {location}"
    try:
        with httpx.Client(timeout=25, headers=headers) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        return FetchResult([], "jsearch", query, error=str(e))

    jobs = []
    for item in data.get("data", []):
        title = item.get("job_title") or ""
        company = item.get("employer_name") or ""
        loc_parts = [p for p in [item.get("job_city"), item.get("job_state"), item.get("job_country")] if p]
        location_str = ", ".join(loc_parts) or (item.get("job_is_remote") and "Remote") or ""
        desc = item.get("job_description") or ""
        apply_url = item.get("job_apply_link") or item.get("job_google_link") or ""
        canonical = item.get("job_google_link") or apply_url
        posted = _parse_dt(item.get("job_posted_at_datetime_utc") or item.get("job_posted_at_timestamp"))
        is_remote = item.get("job_is_remote")
        work_mode = "remote" if is_remote else _infer_work_mode(location_str, desc[:500])
        emp = (item.get("job_employment_type") or "").lower()
        if "intern" in emp or "intern" in title.lower():
            emp_type = "intern"
        else:
            emp_type = emp or "full-time"
        salary_text = ""
        if item.get("job_min_salary") and item.get("job_max_salary"):
            salary_text = f"{item.get('job_min_salary')}-{item.get('job_max_salary')} {item.get('job_salary_period') or ''}".strip()
        job = {
            "source": "jsearch",
            "source_id": str(item.get("job_id") or ""),
            "company": company,
            "company_slug": company.lower().replace(" ", "-")[:60],
            "title": title,
            "location": location_str,
            "work_mode": work_mode,
            "employment_type": emp_type,
            "description": desc[:20000],
            "apply_url": apply_url,
            "canonical_url": canonical,
            "salary_text": salary_text,
            "posted_at": posted,
            "raw": {"job_id": item.get("job_id"), "publisher": item.get("job_publisher")},
        }
        job["fingerprint"] = _fingerprint(job["company"], job["title"], job["location"], job["canonical_url"] or job["apply_url"])
        jobs.append(job)
    return FetchResult(jobs, "jsearch", query)


def fetch_adzuna(query: str, country: str | None = None, page: int = 1) -> FetchResult:
    if not (settings.adzuna_app_id and settings.adzuna_app_key):
        return FetchResult([], "adzuna", query, error="ADZUNA_APP_ID/KEY not configured")
    ctry = country or settings.adzuna_country or "us"
    url = f"https://api.adzuna.com/v1/api/jobs/{ctry}/search/{page}"
    params = {
        "app_id": settings.adzuna_app_id,
        "app_key": settings.adzuna_app_key,
        "results_per_page": 30,
        "what": query,
        "content-type": "application/json",
    }
    try:
        with httpx.Client(timeout=25, headers={"User-Agent": UA}) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        return FetchResult([], "adzuna", query, error=str(e))

    jobs = []
    for item in data.get("results", []):
        title = item.get("title") or ""
        company = ((item.get("company") or {}).get("display_name")) or ""
        location = ((item.get("location") or {}).get("display_name")) or ""
        desc = item.get("description") or ""
        apply_url = item.get("redirect_url") or ""
        posted = _parse_dt(item.get("created"))
        salary_text = ""
        if item.get("salary_min") and item.get("salary_max"):
            salary_text = f"{int(item['salary_min'])}-{int(item['salary_max'])}"
        job = {
            "source": "adzuna",
            "source_id": str(item.get("id") or ""),
            "company": company,
            "company_slug": company.lower().replace(" ", "-")[:60],
            "title": title,
            "location": location,
            "work_mode": _infer_work_mode(location, desc[:500]),
            "employment_type": _infer_employment_type(title, desc[:500]),
            "description": desc[:20000],
            "apply_url": apply_url,
            "canonical_url": apply_url,
            "salary_text": salary_text,
            "posted_at": posted,
            "raw": {"id": item.get("id")},
        }
        job["fingerprint"] = _fingerprint(job["company"], job["title"], job["location"], job["canonical_url"] or job["apply_url"])
        jobs.append(job)
    return FetchResult(jobs, "adzuna", query)


def fetch_serpapi(query: str, location: str = "") -> FetchResult:
    if not settings.serpapi_api_key:
        return FetchResult([], "serpapi", query, error="SERPAPI_API_KEY not configured")
    url = "https://serpapi.com/search.json"
    params = {
        "engine": "google_jobs",
        "q": query,
        "api_key": settings.serpapi_api_key,
    }
    if location:
        params["location"] = location
    try:
        with httpx.Client(timeout=25, headers={"User-Agent": UA}) as client:
            resp = client.get(url, params=params)
            resp.raise_for_status()
            data = resp.json()
    except Exception as e:
        return FetchResult([], "serpapi", query, error=str(e))

    jobs = []
    for item in data.get("jobs_results", []):
        title = item.get("title") or ""
        company = item.get("company_name") or ""
        location_str = item.get("location") or ""
        desc = item.get("description") or ""
        apply_url = ""
        # try apply options
        for opt in item.get("apply_options") or []:
            if opt.get("link"):
                apply_url = opt["link"]
                break
        if not apply_url:
            apply_url = item.get("share_link") or ""
        posted = None  # serpapi gives relative times often
        ext = item.get("detected_extensions") or {}
        posted_str = ext.get("posted_at")
        work_mode = "remote" if ext.get("work_from_home") else _infer_work_mode(location_str, desc[:500])
        job = {
            "source": "serpapi",
            "source_id": str(item.get("job_id") or ""),
            "company": company,
            "company_slug": company.lower().replace(" ", "-")[:60],
            "title": title,
            "location": location_str,
            "work_mode": work_mode,
            "employment_type": _infer_employment_type(title, desc[:500]),
            "description": desc[:20000],
            "apply_url": apply_url,
            "canonical_url": apply_url,
            "salary_text": ext.get("salary") or "",
            "posted_at": posted,
            "raw": {"job_id": item.get("job_id"), "posted_at": posted_str},
        }
        job["fingerprint"] = _fingerprint(job["company"], job["title"], job["location"], job["canonical_url"] or job["apply_url"])
        jobs.append(job)
    return FetchResult(jobs, "serpapi", query)


def fetch_watchlist_company(entry: dict[str, Any]) -> FetchResult:
    source = (entry.get("source") or "").lower().strip()
    slug = (entry.get("slug") or "").strip()
    name = entry.get("name") or slug
    if not slug:
        return FetchResult([], source or "unknown", slug, error="Missing slug")
    if source == "greenhouse":
        return fetch_greenhouse(slug, name)
    if source == "lever":
        return fetch_lever(slug, name)
    if source == "ashby":
        return fetch_ashby(slug, name)
    return FetchResult([], source, slug, error=f"Unsupported source: {source}")
