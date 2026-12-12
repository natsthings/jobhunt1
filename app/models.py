from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional
from sqlmodel import SQLModel, Field, Column, Text


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UserProfile(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    full_name: str = Field(default="")
    email: str = Field(default="")
    resume_filename: str = Field(default="")
    resume_text: str = Field(default="", sa_column=Column(Text))
    resume_json: str = Field(default="{}", sa_column=Column(Text))  # parsed structured profile
    preferences_json: str = Field(default="{}", sa_column=Column(Text))
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class JobListing(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    fingerprint: str = Field(index=True, unique=True)  # dedupe key
    source: str = Field(default="", index=True)  # greenhouse|lever|ashby|jsearch|adzuna|serpapi|manual
    source_id: str = Field(default="")
    company: str = Field(default="", index=True)
    company_slug: str = Field(default="")
    title: str = Field(default="")
    location: str = Field(default="")
    work_mode: str = Field(default="")  # remote|hybrid|onsite|unknown
    employment_type: str = Field(default="")  # intern|full-time|etc
    description: str = Field(default="", sa_column=Column(Text))
    apply_url: str = Field(default="")
    canonical_url: str = Field(default="")
    salary_text: str = Field(default="")
    posted_at: Optional[datetime] = Field(default=None, index=True)
    deadline_at: Optional[datetime] = Field(default=None, index=True)
    deadline_text: str = Field(default="")
    is_rolling: bool = Field(default=False)
    raw_json: str = Field(default="{}", sa_column=Column(Text))
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)


class Application(SQLModel, table=True):
    """Tracks a user's pipeline status and AI match result for a job."""
    id: Optional[int] = Field(default=None, primary_key=True)
    job_id: int = Field(foreign_key="joblisting.id", index=True)
    profile_id: int = Field(foreign_key="userprofile.id", index=True)
    status: str = Field(default="new", index=True)  # new|saved|applied|interviewing|offer|rejected|archived
    notes: str = Field(default="", sa_column=Column(Text))
    match_score: Optional[int] = Field(default=None, index=True)
    why_fit_json: str = Field(default="[]", sa_column=Column(Text))
    missing_keywords_json: str = Field(default="[]", sa_column=Column(Text))
    tailored_bullets_json: str = Field(default="[]", sa_column=Column(Text))
    scored_at: Optional[datetime] = Field(default=None)
    applied_at: Optional[datetime] = Field(default=None)
    created_at: datetime = Field(default_factory=utcnow)
    updated_at: datetime = Field(default_factory=utcnow)

    # prevent duplicate tracking rows
    __table_args__ = ({"sqlite_autoincrement": True},)


class ScanLog(SQLModel, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: Optional[datetime] = Field(default=None)
    status: str = Field(default="running")  # running|success|error
    trigger: str = Field(default="manual")  # manual|cron
    sources_scanned: int = Field(default=0)
    total_fetched: int = Field(default=0)
    new_jobs: int = Field(default=0)
    updated_jobs: int = Field(default=0)
    new_matches: int = Field(default=0)
    errors_json: str = Field(default="[]", sa_column=Column(Text))
    log_text: str = Field(default="", sa_column=Column(Text))
