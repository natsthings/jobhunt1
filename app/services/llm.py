from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from typing import Any

from ..config import settings
from .resume import heuristic_parse_resume


def _safe_json(text: str) -> dict[str, Any]:
    """Extract JSON object from an LLM response."""
    text = text.strip()
    # strip code fences
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.I)
    text = re.sub(r"\s*```$", "", text)
    # try direct parse
    try:
        return json.loads(text)
    except Exception:
        pass
    # find first {...}
    m = re.search(r"\{.*\}", text, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            pass
    return {}


def _chat(system: str, user: str) -> str:
    provider = settings.llm_provider
    if provider == "openai":
        return _chat_openai(system, user)
    if provider == "anthropic":
        return _chat_anthropic(system, user)
    if provider == "gemini":
        return _chat_gemini(system, user)
    raise RuntimeError(f"Unsupported LLM_PROVIDER: {provider}")


def _chat_openai(system: str, user: str) -> str:
    from openai import OpenAI

    if not settings.openai_api_key:
        raise RuntimeError("OPENAI_API_KEY is not set")
    client = OpenAI(api_key=settings.openai_api_key)
    resp = client.chat.completions.create(
        model=settings.openai_model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        temperature=0.2,
        response_format={"type": "json_object"},
    )
    return resp.choices[0].message.content or ""


def _chat_anthropic(system: str, user: str) -> str:
    import anthropic

    if not settings.anthropic_api_key:
        raise RuntimeError("ANTHROPIC_API_KEY is not set")
    client = anthropic.Anthropic(api_key=settings.anthropic_api_key)
    resp = client.messages.create(
        model=settings.anthropic_model,
        max_tokens=2000,
        system=system,
        messages=[{"role": "user", "content": user}],
        temperature=0.2,
    )
    # collect text blocks
    parts = []
    for block in resp.content:
        if getattr(block, "type", None) == "text":
            parts.append(block.text)
    return "\n".join(parts)


def _chat_gemini(system: str, user: str) -> str:
    import google.generativeai as genai

    if not settings.gemini_api_key:
        raise RuntimeError("GEMINI_API_KEY is not set")
    genai.configure(api_key=settings.gemini_api_key)
    model = genai.GenerativeModel(
        model_name=settings.gemini_model,
        system_instruction=system,
    )
    resp = model.generate_content(
        user,
        generation_config={"temperature": 0.2, "response_mime_type": "application/json"},
    )
    return resp.text or ""


RESUME_PARSE_PROMPT = """You are a resume parsing assistant. Extract structured information from the resume text.
Return ONLY a JSON object with this exact shape:
{
  "name": "string",
  "email": "string",
  "phone": "string",
  "location": "string",
  "links": ["string"],
  "summary": "string",
  "degree": "string",
  "major": "string",
  "graduation_date": "string",
  "education": [{"school": "", "degree": "", "major": "", "graduation_date": "", "gpa": ""}],
  "skills": ["string"],
  "experience": [{"company": "", "title": "", "location": "", "start_date": "", "end_date": "", "bullets": ["string"]}],
  "projects": [{"name": "", "description": "", "technologies": ["string"], "bullets": ["string"]}],
  "certifications": ["string"],
  "domains": ["string"],
  "years_experience_estimate": 0
}
Use empty strings/arrays when unknown. Do not invent facts."""


def parse_resume_with_llm(text: str) -> dict[str, Any]:
    provider = settings.llm_provider
    if provider == "mock" or not _provider_configured(provider):
        parsed = heuristic_parse_resume(text)
        parsed["parsed_by"] = "heuristic"
        return parsed

    system = RESUME_PARSE_PROMPT
    user = f"Resume text:\n\n{text[:18000]}"
    try:
        raw = _chat(system, user)
        data = _safe_json(raw)
        if not data:
            raise ValueError("LLM returned no parseable JSON")
        # ensure required keys exist
        base = heuristic_parse_resume(text)
        base.update({k: v for k, v in data.items() if v not in (None, "")})
        # but keep lists/dicts from data when present
        for k in ["links", "education", "skills", "experience", "projects", "certifications", "domains"]:
            if k in data and isinstance(data[k], list):
                base[k] = data[k]
        base["parsed_by"] = provider
        return base
    except Exception:
        # fall back so the app still works
        parsed = heuristic_parse_resume(text)
        parsed["parsed_by"] = "heuristic_fallback"
        parsed["parse_warning"] = "LLM parsing failed; used heuristic fallback."
        return parsed


def _provider_configured(provider: str) -> bool:
    if provider == "openai":
        return bool(settings.openai_api_key)
    if provider == "anthropic":
        return bool(settings.anthropic_api_key)
    if provider == "gemini":
        return bool(settings.gemini_api_key)
    return False


SCORE_PROMPT = """You are a job-fit scoring assistant. Compare a candidate profile + preferences against a job listing.
Return ONLY JSON with this exact shape:
{
  "match_score": 0,
  "why_fit": ["bullet 1", "bullet 2", "bullet 3"],
  "missing_keywords": ["keyword1", "keyword2"],
  "tailored_bullets": ["Resume bullet suggestion tailored to this role", "Another suggestion"],
  "deadline_iso": "YYYY-MM-DD or null",
  "deadline_text": "human readable deadline or 'Rolling — Apply ASAP'",
  "is_rolling": true,
  "recommendation": "apply|maybe|skip",
  "reasoning_summary": "one short sentence"
}

Scoring rules:
- 90-100: excellent fit, meets most requirements and preferences.
- 70-89: good fit, some gaps.
- 40-69: partial fit.
- 0-39: poor fit / wrong role.
Be honest and specific. Reference actual resume skills/projects in why_fit when possible.
If the job description mentions a deadline/closing date, extract it as deadline_iso (YYYY-MM-DD). If not, set is_rolling true and deadline_text to "Rolling — Apply ASAP" and deadline_iso to null.
"""


def score_job_with_llm(profile: dict[str, Any], preferences: dict[str, Any], job: dict[str, Any]) -> dict[str, Any]:
    provider = settings.llm_provider
    if provider == "mock" or not _provider_configured(provider):
        return heuristic_score_job(profile, preferences, job)

    user = json.dumps({
        "candidate_profile": profile,
        "candidate_preferences": preferences,
        "job": {
            "title": job.get("title"),
            "company": job.get("company"),
            "location": job.get("location"),
            "work_mode": job.get("work_mode"),
            "description": (job.get("description") or "")[:12000],
            "posted_at": str(job.get("posted_at") or ""),
            "apply_url": job.get("apply_url"),
        },
    }, ensure_ascii=False)

    try:
        raw = _chat(SCORE_PROMPT, user)
        data = _safe_json(raw)
        if not data or "match_score" not in data:
            raise ValueError("LLM returned no parseable score JSON")
        return _normalize_score_result(data)
    except Exception:
        result = heuristic_score_job(profile, preferences, job)
        result["reasoning_summary"] = (result.get("reasoning_summary") or "") + " (heuristic fallback)"
        return result


def _normalize_score_result(data: dict[str, Any]) -> dict[str, Any]:
    score = data.get("match_score", 0)
    try:
        score = int(round(float(score)))
    except Exception:
        score = 0
    score = max(0, min(100, score))
    why = data.get("why_fit") or []
    if isinstance(why, str):
        why = [why]
    missing = data.get("missing_keywords") or []
    if isinstance(missing, str):
        missing = [missing]
    bullets = data.get("tailored_bullets") or []
    if isinstance(bullets, str):
        bullets = [bullets]
    deadline_iso = data.get("deadline_iso")
    if isinstance(deadline_iso, str):
        deadline_iso = deadline_iso.strip() or None
    else:
        deadline_iso = None
    is_rolling = bool(data.get("is_rolling")) if deadline_iso is None else bool(data.get("is_rolling", False))
    deadline_text = data.get("deadline_text") or ("Rolling — Apply ASAP" if is_rolling or not deadline_iso else f"Closes {deadline_iso}")
    return {
        "match_score": score,
        "why_fit": [str(x) for x in why[:5]],
        "missing_keywords": [str(x) for x in missing[:15]],
        "tailored_bullets": [str(x) for x in bullets[:5]],
        "deadline_iso": deadline_iso,
        "deadline_text": str(deadline_text),
        "is_rolling": is_rolling,
        "recommendation": data.get("recommendation", "maybe"),
        "reasoning_summary": str(data.get("reasoning_summary", "")),
    }


def heuristic_score_job(profile: dict[str, Any], preferences: dict[str, Any], job: dict[str, Any]) -> dict[str, Any]:
    """Deterministic scoring fallback (no API key needed)."""
    title = (job.get("title") or "").lower()
    desc = (job.get("description") or "").lower()
    location = (job.get("location") or "").lower()
    work_mode = (job.get("work_mode") or "").lower()
    text = f"{title} {desc}"

    score = 30
    why: list[str] = []
    missing: list[str] = []

    # Role/title match
    target_titles = [t.lower() for t in preferences.get("target_titles", []) if t]
    title_hit = any(t in title for t in target_titles)
    if title_hit:
        score += 25
        why.append(f"Title matches your target roles ({job.get('title')}).")
    elif target_titles:
        # partial token overlap
        tokens = {tok for t in target_titles for tok in re.findall(r"[a-z]+", t) if len(tok) > 3}
        overlap = [tok for tok in tokens if tok in title]
        if overlap:
            score += 10
            why.append(f"Title partially matches your targets ({', '.join(overlap[:3])}).")
        else:
            score -= 10
            missing.append("Target role/title match")

    # Skills overlap
    skills = [s.lower() for s in profile.get("skills", []) if isinstance(s, str)]
    matched_skills = [s for s in skills if s and s in text]
    if matched_skills:
        bump = min(25, len(matched_skills) * 3)
        score += bump
        why.append(f"Your skills match: {', '.join(matched_skills[:6])}.")
    else:
        missing.append("Skills mentioned in your profile")

    # Preferred skills / keywords from preferences
    pref_keywords = [k.lower() for k in preferences.get("preferred_keywords", []) if k]
    matched_pref = [k for k in pref_keywords if k in text]
    if matched_pref:
        score += min(10, len(matched_pref) * 2)
        why.append(f"Matches preferred keywords: {', '.join(matched_pref[:5])}.")

    # Location / work mode
    pref_mode = (preferences.get("work_mode") or "").lower()
    pref_locations = [l.lower() for l in preferences.get("preferred_locations", []) if l]
    remote_ok = "remote" in pref_mode or not pref_mode
    if "remote" in work_mode or "remote" in location:
        if remote_ok:
            score += 5
            why.append("Remote-friendly role.")
    if pref_locations:
        if any(loc in location for loc in pref_locations):
            score += 5
            why.append(f"Location matches preference ({job.get('location')}).")
        elif "remote" not in location and "remote" not in work_mode:
            score -= 10
            missing.append("Preferred location")

    # Visa/sponsorship (basic heuristic)
    visa_needed = bool(preferences.get("visa_sponsorship_required"))
    if visa_needed:
        if "sponsorship" in text and ("no sponsorship" in text or "not provide sponsorship" in text or "cannot sponsor" in text):
            score -= 25
            missing.append("Visa sponsorship (job may not sponsor)")
        elif "sponsorship" in text:
            why.append("Job mentions sponsorship — verify details.")

    # Seniority filter signal
    senior_terms = ["senior", "staff", "principal", "lead", "manager", "director", "head of", "vp"]
    if any(t in title for t in senior_terms):
        score -= 25
        missing.append("Intern/junior level (title appears senior)")

    # Internship signal
    if "intern" in title or "internship" in title:
        score += 10
        why.append("Role is an internship.")

    score = max(0, min(100, score))

    # Deadline extraction
    deadline_iso, deadline_text, is_rolling = extract_deadline(job.get("description") or "")

    if not why:
        why.append("Partial match based on available profile and listing information.")

    tailored = []
    top_skills = matched_skills[:3] or skills[:3]
    if top_skills:
        tailored.append(f"Highlight hands-on experience with {', '.join(top_skills)} in your resume summary and bullets.")
    tailored.append(f"Tailor your top project bullet to mirror the responsibilities in the {job.get('title', 'target')} role at {job.get('company', 'the company')}.")
    if missing:
        tailored.append(f"Address gaps by adding coursework or projects related to: {', '.join(missing[:3])}.")

    recommendation = "apply" if score >= 75 else ("maybe" if score >= 50 else "skip")

    return {
        "match_score": score,
        "why_fit": why[:5],
        "missing_keywords": missing[:15],
        "tailored_bullets": tailored[:5],
        "deadline_iso": deadline_iso,
        "deadline_text": deadline_text,
        "is_rolling": is_rolling,
        "recommendation": recommendation,
        "reasoning_summary": f"Heuristic match score {score}/100 based on title, skills, and preference overlap.",
    }


def extract_deadline(description: str) -> tuple[str | None, str, bool]:
    """Best-effort deadline extraction from job description text."""
    if not description:
        return None, "Rolling — Apply ASAP", True
    text = description
    # common patterns
    patterns = [
        r"(?:deadline|apply by|applications? close[sd]?|closing date|closes? on|close on|due by|submission deadline)[:\s]+([A-Za-z]{3,9}\s+\d{1,2},?\s+\d{4})",
        r"(?:deadline|apply by|applications? close[sd]?|closing date|closes? on|close on|due by)[:\s]+(\d{4}-\d{2}-\d{2})",
        r"(?:deadline|apply by|applications? close[sd]?|closing date|closes? on|close on|due by)[:\s]+(\d{1,2}/\d{1,2}/\d{4})",
    ]
    for pat in patterns:
        m = re.search(pat, text, re.I)
        if m:
            raw = m.group(1).strip()
            iso = _parse_date_to_iso(raw)
            if iso:
                return iso, f"Closes {iso}", False
            return None, f"Deadline mentioned: {raw}", False

    # "rolling" mentions
    if re.search(r"rolling basis|rolling applications|applications reviewed on a rolling", text, re.I):
        return None, "Rolling — Apply ASAP", True

    return None, "Rolling — Apply ASAP", True


def _parse_date_to_iso(raw: str) -> str | None:
    raw = raw.replace(",", "").strip()
    fmts = ["%B %d %Y", "%b %d %Y", "%Y-%m-%d", "%m/%d/%Y", "%d/%m/%Y"]
    for fmt in fmts:
        try:
            dt = datetime.strptime(raw, fmt)
            return dt.date().isoformat()
        except Exception:
            continue
    return None
