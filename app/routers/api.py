from __future__ import annotations

import json
import os
import shutil
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, BackgroundTasks
from fastapi.responses import JSONResponse
from sqlmodel import Session, select, col

from ..db import get_session, engine
from ..models import UserProfile, JobListing, Application, ScanLog, utcnow
from ..config import BASE_DIR, settings
from ..services.resume import extract_text_from_file
from ..services.llm import parse_resume_with_llm
from ..services.discovery import get_or_create_profile, default_preferences, run_discovery_scan, LOCKED_STATUSES

router = APIRouter(prefix="/api")


def _json_load(s: str, default):
    try:
        return json.loads(s) if s else default
    except Exception:
        return default


def _json_dump(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, default=str)


def _profile_to_dict(p: UserProfile) -> dict:
    return {
        "id": p.id,
        "full_name": p.full_name,
        "email": p.email,
        "resume_filename": p.resume_filename,
        "resume_text_preview": (p.resume_text or "")[:500],
        "resume_text_length": len(p.resume_text or ""),
        "resume": _json_load(p.resume_json, {}),
        "preferences": _json_load(p.preferences_json, default_preferences()),
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "updated_at": p.updated_at.isoformat() if p.updated_at else None,
    }


@router.get("/profile")
def get_profile(session: Session = Depends(get_session)):
    p = get_or_create_profile(session)
    return _profile_to_dict(p)


@router.post("/profile")
async def save_profile(request_body: dict, session: Session = Depends(get_session)):
    p = get_or_create_profile(session)
    # basic fields
    if "full_name" in request_body:
        p.full_name = str(request_body.get("full_name") or "")
    if "email" in request_body:
        p.email = str(request_body.get("email") or "")

    # preferences
    if "preferences" in request_body and isinstance(request_body["preferences"], dict):
        prefs = _json_load(p.preferences_json, default_preferences())
        incoming = request_body["preferences"]
        # merge known keys
        for k, v in incoming.items():
            prefs[k] = v
        # normalize some fields
        if isinstance(prefs.get("target_titles"), str):
            prefs["target_titles"] = [t.strip() for t in prefs["target_titles"].split(",") if t.strip()]
        if isinstance(prefs.get("preferred_locations"), str):
            prefs["preferred_locations"] = [t.strip() for t in prefs["preferred_locations"].split(",") if t.strip()]
        if isinstance(prefs.get("preferred_keywords"), str):
            prefs["preferred_keywords"] = [t.strip() for t in prefs["preferred_keywords"].split(",") if t.strip()]
        if isinstance(prefs.get("aggregator_queries"), str):
            prefs["aggregator_queries"] = [t.strip() for t in prefs["aggregator_queries"].split(",") if t.strip()]
        # normalize watchlist
        wl = prefs.get("company_watchlist")
        if isinstance(wl, str):
            # accept lines like "greenhouse:airbnb:Airbnb"
            entries = []
            for line in wl.splitlines():
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                parts = [x.strip() for x in line.split("|")]
                if len(parts) == 3:
                    entries.append({"source": parts[0].lower(), "slug": parts[1], "name": parts[2]})
                elif len(parts) == 2:
                    entries.append({"source": parts[0].lower(), "slug": parts[1], "name": parts[1]})
                else:
                    # assume greenhouse slug
                    entries.append({"source": "greenhouse", "slug": line, "name": line})
            prefs["company_watchlist"] = entries
        p.preferences_json = _json_dump(prefs)

    # allow direct resume_json edits (advanced)
    if "resume" in request_body and isinstance(request_body["resume"], dict):
        p.resume_json = _json_dump(request_body["resume"])

    p.updated_at = utcnow()
    session.add(p)
    session.commit()
    session.refresh(p)
    return {"ok": True, "profile": _profile_to_dict(p)}


@router.post("/profile/resume")
async def upload_resume(file: UploadFile = File(...), session: Session = Depends(get_session)):
    filename = file.filename or "resume"
    ext = Path(filename).suffix.lower()
    if ext not in {".pdf", ".docx", ".txt", ".md"}:
        raise HTTPException(status_code=400, detail="Please upload a PDF, DOCX, TXT, or MD file.")

    uploads_dir = BASE_DIR / "data" / "uploads"
    uploads_dir.mkdir(parents=True, exist_ok=True)
    dest = uploads_dir / f"{uuid.uuid4().hex}_{filename}"
    content = await file.read()
    if len(content) > 10 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="File too large (max 10MB).")
    dest.write_bytes(content)

    try:
        text = extract_text_from_file(str(dest), filename)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Could not extract text: {e}")

    if not text or len(text.strip()) < 30:
        raise HTTPException(status_code=400, detail="Could not extract enough text from the resume. Try a different file.")

    parsed = parse_resume_with_llm(text)

    p = get_or_create_profile(session)
    p.resume_filename = filename
    p.resume_text = text
    p.resume_json = _json_dump(parsed)
    # auto-fill name/email if empty
    if not p.full_name and parsed.get("name"):
        p.full_name = str(parsed.get("name"))
    if not p.email and parsed.get("email"):
        p.email = str(parsed.get("email"))
    p.updated_at = utcnow()
    session.add(p)
    session.commit()
    session.refresh(p)

    return {
        "ok": True,
        "message": "Resume uploaded and parsed.",
        "profile": _profile_to_dict(p),
    }


@router.post("/scan")
def trigger_scan(background_tasks: BackgroundTasks, session: Session = Depends(get_session)):
    # Create a log row up front so we can return its ID and poll it.
    log = ScanLog(trigger="manual", status="queued", started_at=utcnow(), log_text="[queued] Scan requested...")
    session.add(log)
    session.commit()
    session.refresh(log)
    scan_id = log.id

    def _run(scan_id: int):
        with Session(engine) as s:
            existing = s.get(ScanLog, scan_id)
            try:
                run_discovery_scan(s, trigger="manual", log=existing)
            except Exception as e:
                # ensure the log is marked failed
                existing = s.get(ScanLog, scan_id)
                if existing:
                    existing.status = "error"
                    existing.finished_at = utcnow()
                    existing.log_text = (existing.log_text or "") + f"\n[ERROR] {e}"
                    s.add(existing)
                    s.commit()

    thread = threading.Thread(target=_run, args=(scan_id,), daemon=True)
    thread.start()

    return {"ok": True, "scan_id": scan_id, "status": "queued"}


@router.get("/scan/latest")
def get_latest_scan(session: Session = Depends(get_session)):
    log = session.exec(select(ScanLog).order_by(ScanLog.id.desc())).first()
    if not log:
        return {"ok": True, "scan": None}
    return {"ok": True, "scan": _scan_to_dict(log)}


@router.get("/scan/{scan_id}")
def get_scan(scan_id: int, session: Session = Depends(get_session)):
    log = session.get(ScanLog, scan_id)
    if not log:
        raise HTTPException(status_code=404, detail="Scan not found")
    return {"ok": True, "scan": _scan_to_dict(log)}


def _scan_to_dict(log: ScanLog) -> dict:
    return {
        "id": log.id,
        "started_at": log.started_at.isoformat() if log.started_at else None,
        "finished_at": log.finished_at.isoformat() if log.finished_at else None,
        "status": log.status,
        "trigger": log.trigger,
        "sources_scanned": log.sources_scanned,
        "total_fetched": log.total_fetched,
        "new_jobs": log.new_jobs,
        "updated_jobs": log.updated_jobs,
        "new_matches": log.new_matches,
        "errors": _json_load(log.errors_json, []),
        "log_text": log.log_text or "",
    }


def _job_to_card(job: JobListing, app: Application | None) -> dict:
    status = app.status if app else "discovered"
    score = app.match_score if app else None
    deadline_at = job.deadline_at.isoformat() if job.deadline_at else None
    posted_at = job.posted_at.isoformat() if job.posted_at else None
    # countdown
    days_left = None
    if job.deadline_at:
        delta = job.deadline_at - datetime.now(timezone.utc)
        days_left = delta.days
    return {
        "id": job.id,
        "company": job.company,
        "company_slug": job.company_slug,
        "title": job.title,
        "location": job.location,
        "work_mode": job.work_mode,
        "employment_type": job.employment_type,
        "apply_url": job.apply_url,
        "canonical_url": job.canonical_url,
        "salary_text": job.salary_text,
        "posted_at": posted_at,
        "deadline_at": deadline_at,
        "deadline_text": job.deadline_text or ("Rolling — Apply ASAP" if job.is_rolling else ""),
        "is_rolling": job.is_rolling,
        "days_left": days_left,
        "status": status,
        "match_score": score,
        "scored_at": app.scored_at.isoformat() if (app and app.scored_at) else None,
        "notes": (app.notes if app else "") or "",
        "source": job.source,
    }


@router.get("/jobs")
def list_jobs(
    status: str = "all",
    q: str = "",
    sort: str = "score_desc",
    min_score: int = 0,
    source: str = "",
    work_mode: str = "",
    limit: int = 200,
    session: Session = Depends(get_session),
):
    profile = get_or_create_profile(session)
    # join-like fetch
    jobs = session.exec(select(JobListing).order_by(JobListing.id.desc())).all()
    apps = session.exec(select(Application).where(Application.profile_id == profile.id)).all()
    app_by_job = {a.job_id: a for a in apps}

    cards = []
    for job in jobs:
        app = app_by_job.get(job.id)
        card = _job_to_card(job, app)

        # status filter
        st = card["status"]
        if status == "new":
            if st != "new":
                continue
        elif status == "saved":
            if st != "saved":
                continue
        elif status == "applied":
            if st != "applied":
                continue
        elif status == "interviewing":
            if st != "interviewing":
                continue
        elif status == "offer":
            if st != "offer":
                continue
        elif status == "rejected":
            if st not in {"rejected", "archived"}:
                continue
        elif status == "all":
            # hide archived by default in "all"? show everything
            pass
        elif status == "tracked":
            if st not in {"saved", "applied", "interviewing", "offer"}:
                continue

        # only show jobs that have an application record (i.e. were matched/scored) in main feeds
        # except "all"
        if status != "all" and app is None:
            continue

        # search
        if q:
            qq = q.lower()
            blob = f"{card['company']} {card['title']} {card['location']} {card['work_mode']}".lower()
            if qq not in blob:
                continue

        # min score
        if min_score and (card["match_score"] is None or card["match_score"] < min_score):
            continue

        # source filter
        if source and card["source"] != source:
            continue

        # work mode filter
        if work_mode and card["work_mode"] != work_mode:
            continue

        cards.append(card)

    # sort
    def sort_key(c):
        score = c["match_score"] if c["match_score"] is not None else -1
        deadline = c["deadline_at"] or "9999-12-31"
        posted = c["posted_at"] or ""
        if sort == "score_desc":
            return (-score, deadline, posted[::-1] if posted else "")
        if sort == "score_asc":
            return (score, deadline)
        if sort == "deadline_asc":
            # rolling/no deadline goes last
            if c["is_rolling"] or not c["deadline_at"]:
                return ("1", "9999-12-31", -score)
            return ("0", c["deadline_at"], -score)
        if sort == "posted_desc":
            return (posted, -score)
        if sort == "company_asc":
            return (c["company"].lower(), -score)
        return (-score, deadline)

    if sort == "posted_desc":
        cards.sort(key=lambda c: (c["posted_at"] or ""), reverse=True)
    else:
        cards.sort(key=sort_key)

    return {"ok": True, "jobs": cards[:limit], "total": len(cards)}


@router.get("/jobs/{job_id}")
def get_job(job_id: int, session: Session = Depends(get_session)):
    profile = get_or_create_profile(session)
    job = session.get(JobListing, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    app = session.exec(
        select(Application).where(Application.job_id == job.id, Application.profile_id == profile.id)
    ).first()

    card = _job_to_card(job, app)
    card["description"] = job.description or ""
    card["why_fit"] = _json_load(app.why_fit_json, []) if app else []
    card["missing_keywords"] = _json_load(app.missing_keywords_json, []) if app else []
    card["tailored_bullets"] = _json_load(app.tailored_bullets_json, []) if app else []
    card["raw"] = _json_load(job.raw_json, {})
    return {"ok": True, "job": card}


@router.patch("/jobs/{job_id}/status")
def update_job_status(job_id: int, body: dict, session: Session = Depends(get_session)):
    profile = get_or_create_profile(session)
    job = session.get(JobListing, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    status = (body.get("status") or "").strip().lower()
    allowed = {"new", "saved", "applied", "interviewing", "offer", "rejected", "archived"}
    if status not in allowed:
        raise HTTPException(status_code=400, detail=f"Invalid status. Allowed: {sorted(allowed)}")

    app = session.exec(
        select(Application).where(Application.job_id == job.id, Application.profile_id == profile.id)
    ).first()
    if not app:
        app = Application(job_id=job.id, profile_id=profile.id, status=status)
    app.status = status
    app.updated_at = utcnow()
    if status == "applied" and not app.applied_at:
        app.applied_at = utcnow()
    session.add(app)
    session.commit()
    session.refresh(app)
    return {"ok": True, "job_id": job_id, "status": app.status}


@router.patch("/jobs/{job_id}/notes")
def update_job_notes(job_id: int, body: dict, session: Session = Depends(get_session)):
    profile = get_or_create_profile(session)
    job = session.get(JobListing, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    notes = str(body.get("notes") or "")
    app = session.exec(
        select(Application).where(Application.job_id == job.id, Application.profile_id == profile.id)
    ).first()
    if not app:
        app = Application(job_id=job.id, profile_id=profile.id, status="saved", notes=notes)
    else:
        app.notes = notes
    app.updated_at = utcnow()
    session.add(app)
    session.commit()
    return {"ok": True, "job_id": job_id}


@router.get("/stats")
def get_stats(session: Session = Depends(get_session)):
    profile = get_or_create_profile(session)
    jobs = session.exec(select(JobListing)).all()
    apps = session.exec(select(Application).where(Application.profile_id == profile.id)).all()
    app_by_job = {a.job_id: a for a in apps}

    now = datetime.now(timezone.utc)
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    week_end = now + timedelta(days=7)

    new_matches_today = 0
    upcoming_deadlines = 0
    applied_count = 0
    interviewing_count = 0
    offer_count = 0
    saved_count = 0
    new_count = 0

    for a in apps:
        if a.status == "new":
            new_count += 1
            if a.created_at and a.created_at >= today_start:
                new_matches_today += 1
            # also count scored today as "new match today"
            if a.scored_at and a.scored_at >= today_start and a.created_at < today_start:
                new_matches_today += 1
        elif a.status == "saved":
            saved_count += 1
        elif a.status == "applied":
            applied_count += 1
        elif a.status == "interviewing":
            interviewing_count += 1
        elif a.status == "offer":
            offer_count += 1

    # upcoming deadlines among tracked jobs (new/saved/applied/interviewing) with deadline in next 7 days
    for job in jobs:
        a = app_by_job.get(job.id)
        if not a or a.status in {"rejected", "archived", "offer"}:
            continue
        if job.deadline_at and now <= job.deadline_at <= week_end:
            upcoming_deadlines += 1

    return {
        "ok": True,
        "stats": {
            "new_matches_today": new_matches_today,
            "new_count": new_count,
            "upcoming_deadlines_7d": upcoming_deadlines,
            "applied_count": applied_count,
            "interviewing_count": interviewing_count,
            "offer_count": offer_count,
            "saved_count": saved_count,
            "total_tracked": len(apps),
        },
    }


@router.get("/deadlines")
def get_deadlines(session: Session = Depends(get_session)):
    profile = get_or_create_profile(session)
    jobs = session.exec(select(JobListing)).all()
    apps = session.exec(select(Application).where(Application.profile_id == profile.id)).all()
    app_by_job = {a.job_id: a for a in apps}

    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=14)
    items = []
    for job in jobs:
        a = app_by_job.get(job.id)
        if not a or a.status in {"rejected", "archived"}:
            continue
        if not job.deadline_at:
            continue
        if job.deadline_at < now - timedelta(days=1):
            continue
        if job.deadline_at > horizon and a.status == "new" and (a.match_score or 0) < 75:
            # keep high-match or soon deadlines
            continue
        items.append(_job_to_card(job, a))

    items.sort(key=lambda x: x["deadline_at"] or "9999")
    # also include rolling high-match saved jobs? No, spec says "closing soon"
    return {"ok": True, "deadlines": items[:20]}
