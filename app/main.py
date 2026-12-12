from __future__ import annotations

import json
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from dotenv import load_dotenv

from .config import settings, BASE_DIR
from .db import init_db

load_dotenv(BASE_DIR / ".env")


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    # optional background scheduler
    scheduler = None
    if settings.enable_background_scan:
        try:
            from apscheduler.schedulers.asyncio import AsyncIOScheduler
            from apscheduler.triggers.cron import CronTrigger
            from .db import engine
            from sqlmodel import Session
            from .services.discovery import run_discovery_scan

            def _scheduled_scan():
                with Session(engine) as session:
                    run_discovery_scan(session, trigger="cron")

            scheduler = AsyncIOScheduler()
            scheduler.add_job(
                _scheduled_scan,
                CronTrigger(hour=settings.scan_cron_hour, minute=settings.scan_cron_minute),
                id="daily_scan",
                replace_existing=True,
            )
            scheduler.start()
        except Exception as e:
            print(f"[scheduler] failed to start: {e}")
    yield
    if scheduler:
        try:
            scheduler.shutdown(wait=False)
        except Exception:
            pass


app = FastAPI(title="Job Hunter", lifespan=lifespan)

static_dir = Path(__file__).parent / "static"
templates_dir = Path(__file__).parent / "templates"
app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")
templates = Jinja2Templates(directory=str(templates_dir))


def _json_load(s: str, default):
    try:
        return json.loads(s) if s else default
    except Exception:
        return default


templates.env.filters["json_load"] = _json_load


@app.get("/")
def dashboard(request: Request):
    return templates.TemplateResponse("dashboard.html", {"request": request, "active_page": "dashboard"})


@app.get("/profile")
def profile_page(request: Request):
    return templates.TemplateResponse("profile.html", {"request": request, "active_page": "profile"})


# routers
from .routers import api  # noqa: E402

app.include_router(api.router)
