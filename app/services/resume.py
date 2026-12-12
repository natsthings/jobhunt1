from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from pypdf import PdfReader
from docx import Document


def extract_text_from_file(path: str, filename: str) -> str:
    name = (filename or path).lower()
    if name.endswith(".pdf"):
        return _extract_pdf(path)
    if name.endswith(".docx"):
        return _extract_docx(path)
    if name.endswith(".txt") or name.endswith(".md"):
        return Path(path).read_text(encoding="utf-8", errors="ignore")
    # try pdf then docx
    try:
        return _extract_pdf(path)
    except Exception:
        return _extract_docx(path)


def _extract_pdf(path: str) -> str:
    reader = PdfReader(path)
    parts = []
    for page in reader.pages:
        parts.append(page.extract_text() or "")
    return "\n".join(parts).strip()


def _extract_docx(path: str) -> str:
    doc = Document(path)
    return "\n".join(p.text for p in doc.paragraphs).strip()


def heuristic_parse_resume(text: str) -> dict[str, Any]:
    """Fallback parser when no LLM is configured. Best-effort extraction."""
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    email = _find_email(text)
    phone = _find_phone(text)
    links = _find_links(text)
    skills = _extract_skills(text)
    education = _extract_education(lines)
    name = _guess_name(lines, email)

    return {
        "name": name,
        "email": email or "",
        "phone": phone or "",
        "location": "",
        "links": links,
        "summary": "",
        "degree": education[0].get("degree", "") if education else "",
        "major": education[0].get("major", "") if education else "",
        "graduation_date": education[0].get("graduation_date", "") if education else "",
        "education": education,
        "skills": skills,
        "experience": [],
        "projects": [],
        "certifications": [],
        "domains": _infer_domains(skills, text),
        "years_experience_estimate": 0,
        "raw_text_length": len(text),
        "parsed_by": "heuristic",
    }


def _find_email(text: str) -> str | None:
    m = re.search(r"[A-Z0-9._%+-]+@[A-Z0-9.-]+\.[A-Z]{2,}", text, re.I)
    return m.group(0) if m else None


def _find_phone(text: str) -> str | None:
    m = re.search(r"(\+?1?[\s\-.]?\(?\d{3}\)?[\s\-.]?\d{3}[\s\-.]?\d{4})", text)
    return m.group(1).strip() if m else None


def _find_links(text: str) -> list[str]:
    urls = re.findall(r"https?://[^\s)]+", text)
    extras = re.findall(r"(?:github\.com|linkedin\.com)/[A-Za-z0-9_\-/]+", text, re.I)
    for e in extras:
        full = "https://" + e
        if full not in urls:
            urls.append(full)
    seen: set[str] = set()
    out: list[str] = []
    for u in urls:
        u = u.rstrip(".,;")
        if u.lower() not in seen:
            seen.add(u.lower())
            out.append(u)
    return out[:10]


_COMMON_SKILLS = [
    "python", "java", "javascript", "typescript", "c++", "c#", "go", "rust", "ruby", "php", "swift", "kotlin",
    "react", "next.js", "node.js", "express", "fastapi", "django", "flask", "spring", "sql", "postgresql",
    "mysql", "mongodb", "redis", "aws", "gcp", "azure", "docker", "kubernetes", "git", "linux",
    "pandas", "numpy", "scikit-learn", "pytorch", "tensorflow", "machine learning", "data analysis",
    "html", "css", "tailwind", "rest", "graphql", "ci/cd", "agile", "jira", "figma",
    "excel", "tableau", "power bi", "spark", "hadoop", "r", "matlab",
]


def _extract_skills(text: str) -> list[str]:
    lower = text.lower()
    found = []
    for s in _COMMON_SKILLS:
        pattern = r"(?<![a-z0-9])" + re.escape(s.lower()) + r"(?![a-z0-9+])"
        if re.search(pattern, lower):
            found.append(s)
    return found[:40]


def _extract_education(lines: list[str]) -> list[dict[str, str]]:
    edu_keywords = ["university", "college", "institute", "bachelor", "master", "b.s", "b.a", "m.s", "m.a", "phd", "b.sc", "degree"]
    degree_keywords = ["bachelor", "master", "b.s", "b.a", "m.s", "m.a", "phd", "b.sc", "mba", "associate"]
    edu = []
    for i, line in enumerate(lines):
        ll = line.lower()
        if any(k in ll for k in edu_keywords):
            entry = {"school": line[:120], "degree": "", "major": "", "graduation_date": ""}
            window = " ".join(lines[max(0, i - 1): i + 3])
            for dk in degree_keywords:
                if dk in window.lower():
                    entry["degree"] = window.strip()[:100]
                    break
            m = re.search(r"((?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+\d{4}|\b20\d{2}\b(?:\s*[-–]\s*(?:20\d{2}|present))?)", window, re.I)
            if m:
                entry["graduation_date"] = m.group(0)
            mm = re.search(r"(?:in|of)\s+([A-Za-z &/]+(?:Engineering|Science|Computer|Business|Mathematics|Statistics|Data|Information|Economics|Finance|Physics|Chemistry|Biology|Design|Psychology)[A-Za-z &/]*)", window, re.I)
            if mm:
                entry["major"] = mm.group(1).strip()[:80]
            edu.append(entry)
    seen = set()
    out = []
    for e in edu:
        k = e["school"].lower()
        if k not in seen:
            seen.add(k)
            out.append(e)
    return out[:5]


def _guess_name(lines: list[str], email: str | None) -> str:
    for line in lines[:5]:
        if email and email.lower() in line.lower():
            continue
        if re.search(r"\d", line):
            continue
        if len(line.split()) <= 5 and len(line) >= 3:
            if line.lower() in {"education", "experience", "skills", "projects", "summary", "objective"}:
                continue
            return line[:80]
    return ""


def _infer_domains(skills: list[str], text: str) -> list[str]:
    lower = text.lower()
    domains = []
    mapping = {
        "Software Engineering": ["python", "java", "javascript", "typescript", "react", "node.js", "api", "backend", "frontend"],
        "Data Science / ML": ["machine learning", "pytorch", "tensorflow", "pandas", "numpy", "data analysis", "model"],
        "Web Development": ["react", "next.js", "html", "css", "javascript", "frontend"],
        "Cloud / DevOps": ["aws", "gcp", "azure", "docker", "kubernetes", "ci/cd"],
        "Product / Design": ["figma", "product", "ux", "design"],
    }
    for domain, keys in mapping.items():
        score = sum(1 for k in keys if k in lower or k in [s.lower() for s in skills])
        if score >= 2:
            domains.append(domain)
    return domains[:5]
