from __future__ import annotations

import json
from datetime import datetime, timezone, timedelta
from typing import Any

from sqlmodel import Session, select

from ..models import UserProfile, JobListing, Application, ScanLog, utcnow
from .ingestion import fetch_watchlist_company, fetch_jsearch, fetch_adzuna, fetch_serpapi
from .llm import score_job_with_llm, extract_deadline
from ..config import settings

LOCKED_STATUSES = {"applied", "interviewing", "offer", "rejected", "archived"}


def _json_load(s: str, default):
    try:
        return json.loads(s) if s else default
    except Exception:
        return default


def _json_dump(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def get_or_create_profile(session: Session) -> UserProfile:
    profile = session.exec(select(UserProfile).order_by(UserProfile.id)).first()
    if profile:
        return profile
    profile = UserProfile(
        full_name="",
        email="",
        resume_json="{}",
        preferences_json=_json_dump(default_preferences()),
    )
    session.add(profile)
    session.commit()
    session.refresh(profile)
    return profile


def default_preferences() -> dict[str, Any]:
    from ..seed import SEED_COMPANIES

    return {
        "target_titles": ["Software Engineering Intern", "Software Engineer Intern", "Backend Intern", "Data Science Intern"],
        "target_season": "Summer 2027",
        "availability_start": "",
        "availability_end": "",
        "preferred_locations": ["Remote", "New York, NY", "San Francisco, CA"],
        "work_mode": "Remote/Hybrid/On-site",
        "min_compensation": "",
        "visa_sponsorship_required": False,
        "preferred_keywords": ["python", "react", "backend", "api"],
        "dealbreakers": "No unpaid roles. No roles requiring graduate degree. No senior/staff positions.",
        "company_watchlist": SEED_COMPANIES,
        "aggregator_queries": ["software engineering intern summer 2027", "data science intern summer 2027"],
        "aggregator_location": "United States",
    }


def run_discovery_scan(session: Session, trigger: str = "manual", progress_cb=None, log: ScanLog | None = None) -> ScanLog:
    if log is None:
        log = ScanLog(trigger=trigger, status="running", started_at=utcnow(), log_text="")
        session.add(log)
        session.commit()
        session.refresh(log)
    else:
        log.trigger = trigger
        log.status = "running"
        log.started_at = utcnow()
        log.log_text = ""
        session.add(log)
        session.commit()
        session.refresh(log)

    lines: list[str] = []
    errors: list[str] = []

    def emit(msg: str):
        ts = datetime.now().strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        lines.append(line)
        log.log_text = "\n".join(lines[-500:])
        session.add(log)
        session.commit()
        if progress_cb:
            try:
                progress_cb(line)
            except Exception:
                pass

    try:
        profile = get_or_create_profile(session)
        prefs = _json_load(profile.preferences_json, default_preferences())
        profile_data = _json_load(profile.resume_json, {})

        if not profile_data.get("skills") and not profile.resume_text:
            emit("Warning: no resume/profile data found. Scoring will use preferences only. Upload a resume on /profile for better matches.")

        watchlist = prefs.get("company_watchlist") or default_preferences()["company_watchlist"]
        # dedupe watchlist entries
        seen_watch = set()
        clean_watch = []
        for w in watchlist:
            key = f"{(w.get('source') or '').lower()}|{(w.get('slug') or '').lower()}"
            if key in seen_watch or not w.get("slug"):
                continue
            seen_watch.add(key)
            clean_watch.append(w)
        watchlist = clean_watch

        emit(f"Starting discovery scan. Watchlist: {len(watchlist)} companies.")

        all_jobs: list[dict[str, Any]] = []
        sources_scanned = 0

        # ATS watchlist
        for entry in watchlist:
            source = entry.get("source")
            slug = entry.get("slug")
            name = entry.get("name") or slug
            emit(f"Fetching {source} board: {name} ({slug})...")
            result = fetch_watchlist_company(entry)
            sources_scanned += 1
            if result.error:
                msg = f"  ! {source}/{slug} failed: {result.error}"
                emit(msg)
                errors.append(msg)
            else:
                emit(f"  -> {len(result.jobs)} jobs fetched")
                all_jobs.extend(result.jobs)

        # Aggregators (optional)
        queries = prefs.get("aggregator_queries") or []
        agg_location = prefs.get("aggregator_location") or ""
        if settings.jsearch_api_key and queries:
            for q in queries[:3]:
                emit(f"Fetching JSearch: '{q}'...")
                r = fetch_jsearch(q, location=agg_location)
                sources_scanned += 1
                if r.error:
                    errors.append(f"jsearch:{q}: {r.error}")
                    emit(f"  ! JSearch failed: {r.error}")
                else:
                    emit(f"  -> {len(r.jobs)} jobs fetched")
                    all_jobs.extend(r.jobs)
        if settings.adzuna_app_id and settings.adzuna_app_key and queries:
            for q in queries[:2]:
                emit(f"Fetching Adzuna: '{q}'...")
                r = fetch_adzuna(q)
                sources_scanned += 1
                if r.error:
                    errors.append(f"adzuna:{q}: {r.error}")
                    emit(f"  ! Adzuna failed: {r.error}")
                else:
                    emit(f"  -> {len(r.jobs)} jobs fetched")
                    all_jobs.extend(r.jobs)
        if settings.serpapi_api_key and queries:
            for q in queries[:2]:
                emit(f"Fetching SerpApi Google Jobs: '{q}'...")
                r = fetch_serpapi(q, location=agg_location)
                sources_scanned += 1
                if r.error:
                    errors.append(f"serpapi:{q}: {r.error}")
                    emit(f"  ! SerpApi failed: {r.error}")
                else:
                    emit(f"  -> {len(r.jobs)} jobs fetched")
                    all_jobs.extend(r.jobs)

        if not (settings.jsearch_api_key or (settings.adzuna_app_id and settings.adzuna_app_key) or settings.serpapi_api_key):
            emit("No aggregator API keys configured (optional). Using ATS boards only.")

        emit(f"Total fetched before dedupe: {len(all_jobs)}")

        # Dedupe within this run by fingerprint
        by_fp: dict[str, dict[str, Any]] = {}
        for j in all_jobs:
            fp = j.get("fingerprint")
            if not fp:
                continue
            if fp not in by_fp:
                by_fp[fp] = j
            else:
                # prefer richer description / ATS source over aggregator
                existing = by_fp[fp]
                if len(j.get("description") or "") > len(existing.get("description") or ""):
                    by_fp[fp] = j
        deduped = list(by_fp.values())
        emit(f"After in-run dedupe: {len(deduped)} unique jobs")

        # Upsert jobs into DB
        new_jobs = 0
        updated_jobs = 0
        for j in deduped:
            existing = session.exec(select(JobListing).where(JobListing.fingerprint == j["fingerprint"])).first()
            if existing:
                # update metadata but keep record
                existing.source = existing.source or j.get("source", "")
                existing.source_id = existing.source_id or j.get("source_id", "")
                existing.company = j.get("company") or existing.company
                existing.company_slug = j.get("company_slug") or existing.company_slug
                existing.title = j.get("title") or existing.title
                existing.location = j.get("location") or existing.location
                existing.work_mode = j.get("work_mode") or existing.work_mode
                existing.employment_type = j.get("employment_type") or existing.employment_type
                # prefer longer description
                if len(j.get("description") or "") >= len(existing.description or ""):
                    existing.description = j.get("description") or existing.description
                existing.apply_url = j.get("apply_url") or existing.apply_url
                existing.canonical_url = j.get("canonical_url") or existing.canonical_url
                existing.salary_text = j.get("salary_text") or existing.salary_text
                if j.get("posted_at") and not existing.posted_at:
                    existing.posted_at = j["posted_at"]
                existing.raw_json = _json_dump(j.get("raw") or {})
                existing.updated_at = utcnow()
                session.add(existing)
                updated_jobs += 1
            else:
                row = JobListing(
                    fingerprint=j["fingerprint"],
                    source=j.get("source", ""),
                    source_id=j.get("source_id", ""),
                    company=j.get("company", ""),
                    company_slug=j.get("company_slug", ""),
                    title=j.get("title", ""),
                    location=j.get("location", ""),
                    work_mode=j.get("work_mode", "unknown"),
                    employment_type=j.get("employment_type", ""),
                    description=j.get("description", "") or "",
                    apply_url=j.get("apply_url", "") or "",
                    canonical_url=j.get("canonical_url", "") or "",
                    salary_text=j.get("salary_text", "") or "",
                    posted_at=j.get("posted_at"),
                    raw_json=_json_dump(j.get("raw") or {}),
                )
                session.add(row)
                new_jobs += 1
        session.commit()
        emit(f"DB upsert: {new_jobs} new listings, {updated_jobs} updated listings.")

        # Now score/filter and create Application records
        emit("Scoring and filtering jobs against your profile...")
        # Consider jobs that don't have an application for this profile, or have an unlocked application
        all_listings = session.exec(select(JobListing)).all()
        new_matches = 0
        scored_count = 0
        skipped_locked = 0

        for listing in all_listings:
            app = session.exec(
                select(Application).where(Application.job_id == listing.id, Application.profile_id == profile.id)
            ).first()

            if app and app.status in LOCKED_STATUSES:
                skipped_locked += 1
                continue

            # Hard filters
            reject_reason = hard_filter(listing, prefs)
            if reject_reason:
                # If it was previously tracked as new/saved but now hard-filtered (e.g. expired), archive it
                if app and app.status in {"new", "saved"}:
                    app.status = "archived"
                    app.notes = (app.notes + f"\n[auto] Archived: {reject_reason}").strip()
                    app.updated_at = utcnow()
                    session.add(app)
                continue

            # Score (only if no score yet, or if it's a new match; rescore new/saved to refresh)
            should_score = (app is None) or (app.status in {"new", "saved"})
            if should_score:
                job_dict = {
                    "title": listing.title,
                    "company": listing.company,
                    "location": listing.location,
                    "work_mode": listing.work_mode,
                    "description": listing.description,
                    "posted_at": listing.posted_at.isoformat() if listing.posted_at else None,
                    "apply_url": listing.apply_url,
                }
                result = score_job_with_llm(profile_data, prefs, job_dict)
                scored_count += 1

                # Extract deadline - prefer LLM result, fall back to heuristic
                deadline_iso = result.get("deadline_iso")
                deadline_at = None
                if deadline_iso:
                    try:
                        deadline_at = datetime.fromisoformat(str(deadline_iso)).replace(tzinfo=timezone.utc)
                    except Exception:
                        deadline_at = None
                # also try to parse from description if missing
                if not deadline_at:
                    d_iso, d_text, d_rolling = extract_deadline(listing.description or "")
                    if d_iso:
                        try:
                            deadline_at = datetime.fromisoformat(d_iso).replace(tzinfo=timezone.utc)
                        except Exception:
                            deadline_at = None
                    if not result.get("deadline_text"):
                        result["deadline_text"] = d_text
                        result["is_rolling"] = d_rolling
                if deadline_at:
                    listing.deadline_at = deadline_at
                    listing.deadline_text = result.get("deadline_text") or f"Closes {deadline_at.date().isoformat()}"
                    listing.is_rolling = False
                else:
                    listing.is_rolling = bool(result.get("is_rolling", True))
                    listing.deadline_text = result.get("deadline_text") or "Rolling — Apply ASAP"
                session.add(listing)

                if not app:
                    app = Application(
                        job_id=listing.id,
                        profile_id=profile.id,
                        status="new",
                        match_score=result.get("match_score"),
                        why_fit_json=_json_dump(result.get("why_fit") or []),
                        missing_keywords_json=_json_dump(result.get("missing_keywords") or []),
                        tailored_bullets_json=_json_dump(result.get("tailored_bullets") or []),
                        scored_at=utcnow(),
                    )
                    session.add(app)
                    new_matches += 1
                else:
                    # update score but NEVER reset status for tracked apps (and it's not locked here)
                    app.match_score = result.get("match_score")
                    app.why_fit_json = _json_dump(result.get("why_fit") or [])
                    app.missing_keywords_json = _json_dump(result.get("missing_keywords") or [])
                    app.tailored_bullets_json = _json_dump(result.get("tailored_bullets") or [])
                    app.scored_at = utcnow()
                    app.updated_at = utcnow()
                    session.add(app)

                # commit in batches
                if scored_count % 25 == 0:
                    session.commit()
                    emit(f"  ... scored {scored_count} jobs so far")

        session.commit()
        emit(f"Scoring complete. Scored: {scored_count}. New matches: {new_matches}. Locked (preserved): {skipped_locked}.")

        log.status = "success"
        log.finished_at = utcnow()
        log.sources_scanned = sources_scanned
        log.total_fetched = len(all_jobs)
        log.new_jobs = new_jobs
        log.updated_jobs = updated_jobs
        log.new_matches = new_matches
        log.errors_json = _json_dump(errors)
        log.log_text = "\n".join(lines[-500:])
        session.add(log)
        session.commit()
        session.refresh(log)
        emit("Scan finished successfully.")
        return log

    except Exception as e:
        errors.append(str(e))
        lines.append(f"[ERROR] {e}")
        log.status = "error"
        log.finished_at = utcnow()
        log.errors_json = _json_dump(errors)
        log.log_text = "\n".join(lines[-500:])
        session.add(log)
        session.commit()
        session.refresh(log)
        return log


def hard_filter(listing: JobListing, prefs: dict[str, Any]) -> str | None:
    """Return a reason string if the job should be excluded, else None."""
    title = (listing.title or "").lower()
    desc = (listing.description or "").lower()
    location = (listing.location or "").lower()
    work_mode = (listing.work_mode or "").lower()

    # Expired deadline
    if listing.deadline_at:
        now = datetime.now(timezone.utc)
        if listing.deadline_at < now - timedelta(days=1):
            return "Deadline passed"

    # Seniority filter (internship-focused app)
    senior_terms = [
        "senior", "staff", "principal", "lead engineer", "engineering manager",
        "director", "head of", "vp ", "vice president", "architect",
    ]
    # allow "lead" in some intern contexts? rare, but be safe
    for term in senior_terms:
        if term in title:
            # exception: "leadership intern" etc.
            if "intern" in title and term == "lead":
                continue
            return f"Seniority mismatch ({term})"

    # Must look like an internship/early-career role IF preferences indicate internship targets
    target_titles = [t.lower() for t in prefs.get("target_titles", []) if t]
    wants_intern = any("intern" in t for t in target_titles)
    if wants_intern:
        is_intern_role = ("intern" in title) or ("internship" in title) or ("co-op" in title) or ("coop" in title) or ("new grad" in title) or ("university" in title) or ("student" in title) or ("summer 202" in title) or ("summer 202" in desc[:500].lower())
        # also allow if title contains target tokens like "junior" when not senior
        if not is_intern_role:
            # check if it's clearly a full-time experienced role
            experienced_signals = ["5+ years", "7+ years", "10+ years", "minimum 5 years", "minimum 7 years"]
            if any(s in desc for s in experienced_signals):
                return "Not an internship/early-career role"
            # If the target titles are very specific to intern and title has no intern signal, be conservative
            # but don't over-filter: keep if title has "engineer" and mentions summer/university in desc
            has_summer_signal = "summer" in desc[:1000] or "intern" in desc[:1000]
            if not has_summer_signal and "intern" not in title:
                # soft filter: only reject if clearly not a student role
                # keep it if it's ambiguous (better to show than hide) but mark by score
                pass

    # Work mode / location filter
    pref_mode = (prefs.get("work_mode") or "").lower()
    pref_locations = [l.lower().strip() for l in prefs.get("preferred_locations", []) if l]
    wants_remote = "remote" in pref_mode
    wants_onsite = "on-site" in pref_mode or "onsite" in pref_mode or "hybrid" in pref_mode

    if pref_locations:
        location_ok = False
        if "remote" in location or "remote" in work_mode:
            location_ok = True if (wants_remote or not pref_mode) else False
        if any(pl in location for pl in pref_locations):
            location_ok = True
        if any(pl == "remote" for pl in pref_locations) and ("remote" in location or "remote" in work_mode):
            location_ok = True
        # if user specified locations but none match and it's not remote-friendly for them
        if not location_ok and not wants_remote and location:
            # only hard-filter if we have a clear location mismatch
            # be lenient: if location is empty/unknown, don't filter
            if location and location not in {"", "unknown", "n/a"}:
                # check if any preferred location token appears
                if not any(pl.split(",")[0].strip() in location for pl in pref_locations if pl):
                    return "Location mismatch"

    # Visa sponsorship hard filter
    if prefs.get("visa_sponsorship_required"):
        no_sponsor_phrases = [
            "no sponsorship", "not provide sponsorship", "cannot sponsor", "will not sponsor",
            "must be authorized to work", "without sponsorship", "not eligible for sponsorship",
            "no visa sponsorship",
        ]
        if any(p in desc for p in no_sponsor_phrases):
            return "Does not offer visa sponsorship"

    # Dealbreakers keyword filter (simple)
    dealbreakers = (prefs.get("dealbreakers") or "").lower()
    if "no unpaid" in dealbreakers or "unpaid" in dealbreakers:
        if "unpaid" in title or "unpaid" in desc[:500]:
            return "Dealbreaker: unpaid"

    return None
