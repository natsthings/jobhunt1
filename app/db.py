from __future__ import annotations

from sqlmodel import SQLModel, create_engine, Session
from .config import settings
from pathlib import Path

# ensure data dir exists for sqlite
db_url = settings.database_url
# Render/Heroku-style postgres URLs use postgres:// but SQLAlchemy expects postgresql://
if db_url.startswith("postgres://"):
    db_url = db_url.replace("postgres://", "postgresql://", 1)

if db_url.startswith("sqlite"):
    # extract path
    path = db_url.replace("sqlite:///", "")
    if path.startswith("./"):
        # relative to project base
        from .config import BASE_DIR
        p = (BASE_DIR / path[2:]).resolve()
        p.parent.mkdir(parents=True, exist_ok=True)
        db_url = f"sqlite:///{p.as_posix()}"
    else:
        Path(path).parent.mkdir(parents=True, exist_ok=True)

engine = create_engine(db_url, echo=False, connect_args={"check_same_thread": False} if db_url.startswith("sqlite") else {})


def init_db() -> None:
    from . import models  # noqa: F401
    SQLModel.metadata.create_all(engine)


def get_session():
    with Session(engine) as session:
        yield session
