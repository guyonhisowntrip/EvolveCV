"""
Resume OS — LangGraph Pipeline
==============================
State machine that takes a raw work update and produces:
  1. A classified structured_update
  2. (If ADD_TO_RESUME) a new resume bullet → achievements.json
  3. A freshly built resume DOCX → generated_resumes/resume_v[N].docx
  4. A persona scorecard → scorecards/score_[timestamp].json

Rule 1: every agent reads its prompt from /prompts/ at runtime.
Rule 2: every node writes its output to disk before returning updated state.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import os

from google import genai
from google.genai import types as genai_types
from langgraph.graph import END, START, StateGraph
from typing_extensions import TypedDict

# ── Path resolution ────────────────────────────────────────────────────────────
# pipeline.py lives at: resume_os/backend/agents/pipeline.py
# ROOT resolves to:     resume_os/
ROOT = Path(__file__).resolve().parent.parent.parent

# ── Google Gemini client ──────────────────────────────────────────────────────
_gemini_client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])


# ── Graph state ───────────────────────────────────────────────────────────────

class PipelineState(TypedDict, total=False):
    """Progressive enrichment dict — each node adds its fields."""
    # Input
    raw_text:          Optional[str]
    file_path:         Optional[str]
    instruction:       Optional[str]
    answers:           Optional[dict]    # pre-supplied answers bypass LLM questioning

    # Produced by update_capture
    structured_update: dict

    # Produced by resume_worthiness
    decision:          str               # "ADD_TO_RESUME" | "STORE_AS_CONTEXT"

    # Produced by resume_writer
    bullet_record:     dict

    # Produced by resume_builder
    resume_path:       str       # first template output (backward compat)
    resume_paths:      list      # all template outputs this run

    # Produced by completeness_check
    checklist_path:    str

    # Produced by persona_evaluator
    scorecard_path:    str

    # Error passthrough
    error:             Optional[str]


# ── Helpers ───────────────────────────────────────────────────────────────────

def _load_prompt(name: str) -> str:
    """Rule 1 — always read prompt from /prompts/ at runtime."""
    return (ROOT / "prompts" / name).read_text(encoding="utf-8")


def _call_gemini(system_prompt: str, user_message: str, max_tokens: int | None = None) -> str:
    """Rule 1-compatible wrapper: system prompt loaded by caller, injected here."""
    cfg = genai_types.GenerateContentConfig(system_instruction=system_prompt)
    if max_tokens is not None:
        cfg = genai_types.GenerateContentConfig(
            system_instruction=system_prompt,
            max_output_tokens=max_tokens,
        )
    response = _gemini_client.models.generate_content(
        model="gemini-2.5-flash",
        config=cfg,
        contents=user_message,
    )
    text = response.text
    if text is None:
        # Try extracting from candidates directly
        try:
            candidates = response.candidates or []
            if candidates:
                text = candidates[0].content.parts[0].text
        except (IndexError, AttributeError, TypeError):
            text = None
    if text is None:
        # Gather diagnostics before raising
        try:
            finish = response.candidates[0].finish_reason
        except (IndexError, AttributeError, TypeError):
            finish = "no candidates"
        try:
            feedback = response.prompt_feedback
        except AttributeError:
            feedback = "unavailable"
        raise ValueError(
            f"Gemini returned no text.\n"
            f"  finish_reason : {finish}\n"
            f"  prompt_feedback: {feedback}\n"
            "Check if the prompt is triggering safety filters."
        )
    return text


def _word_overlap(a: str, b: str) -> float:
    """Jaccard similarity on word sets — used for duplicate detection."""
    wa = set(a.lower().split())
    wb = set(b.lower().split())
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / len(wa | wb)


def _safe_json_loads(text: str) -> dict:
    """json.loads with auto-repair for common LLM JSON mistakes."""
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Remove trailing commas before } or ]
        cleaned = re.sub(r",(\s*[}\]])", r"\1", text)
        return json.loads(cleaned)


def _strip_fences(text: str) -> str:
    """Strip ``` or ```json code fences if the model wraps output."""
    text = text.strip()
    if text.startswith("```"):
        parts = text.split("```")
        text = parts[1] if len(parts) > 1 else text
        if text.startswith("json"):
            text = text[4:]
    return text.strip()


def _append_json(path: Path, record) -> None:
    """Rule 2 — append record to a JSON array file, creating it if empty."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists() and path.stat().st_size > 2:
        data = json.loads(path.read_text(encoding="utf-8"))
    else:
        data = []
    if isinstance(record, list):
        data.extend(record)
    else:
        data.append(record)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")


# ── Node 1: update_capture ────────────────────────────────────────────────────

FILLER_QUESTIONS = [
    "1. What exactly did you build or deliver? (be specific about the artifact)",
    "2. What problem did it solve, and for whom?",
    "3. What was the scale or impact — users, time saved, error rate, revenue, % improvement?",
    "4. What was your tech stack? (list every tool, language, framework, or service involved)",
    "5. What was your ownership level? (built it alone / led a team of N / contributed to a larger effort)",
    "6. Which company or organisation was this at?",
    "7. What was your job title / role at the time?",
    "8. What time period was this? (e.g. Jan 2024 – Jun 2024)",
]


def node_update_capture(state: PipelineState) -> PipelineState:
    """
    Converts raw input into a structured_update dict.

    Fast path: if `answers` is pre-supplied (all 5 fields present), assemble
    directly without an LLM call.
    Slow path: use the question agent to extract a structured_update from
    raw_text + (optionally) answers to the 5 standard questions.
    """
    answers = state.get("answers") or {}
    raw_text = state.get("raw_text") or ""

    # Fast path — structured answers provided by caller
    required = {"what_was_built", "problem_solved", "my_ownership",
                "scale_and_impact", "technologies"}
    if required.issubset(answers.keys()):
        technologies = answers["technologies"]
        if isinstance(technologies, str):
            technologies = [t.strip() for t in technologies.split(",") if t.strip()]
        structured = {
            "what_was_built":   answers["what_was_built"],
            "problem_solved":   answers["problem_solved"],
            "my_ownership":     answers["my_ownership"],
            "scale_and_impact": answers["scale_and_impact"],
            "technologies":     technologies,
            "company":          answers.get("company", ""),
            "role_at_time":     answers.get("role_at_time", ""),
            "time_frame":       answers.get("time_frame", ""),
            "source_mode":      answers.get("source_mode", "A"),
            "source_doc_path":  answers.get("source_doc_path"),
        }
        # Rule 2
        _append_json(ROOT / "updates" / "raw_updates.json", structured)
        return {**state, "structured_update": structured}

    # Slow path — synthesise from raw_text using the question agent
    if not raw_text:
        return {**state, "error": "No raw_text and no pre-supplied answers — cannot capture update."}

    # Build a combined context from raw_text + any partial answers
    context_parts = [f"Raw update: {raw_text}"]
    if answers:
        context_parts.append("Additional context provided by user:")
        for k, v in answers.items():
            context_parts.append(f"  {k}: {v}")
    context = "\n".join(context_parts)

    prompt_template = _load_prompt("update_question_agent.txt")
    system_prompt = prompt_template.replace("{{raw_update}}", context)

    # First call: get clarifying questions (for logging/display — we don't wait for user)
    # For pipeline use we ask the model to answer its own questions given the context,
    # then immediately extract a structured_update.
    extraction_system = (
        "You are a resume update extractor. "
        "Given the work context below, extract a structured JSON object with these exact fields: "
        "what_was_built (string), problem_solved (string), my_ownership (string), "
        "scale_and_impact (string), technologies (array of strings), "
        "company (string — company or org where this work was done, empty string if unknown), "
        "role_at_time (string — job title at the time, empty string if unknown), "
        "time_frame (string — date range e.g. 'Jan 2024 – Jun 2024', empty string if unknown), "
        "source_mode (string, always 'A' for text-only), source_doc_path (null). "
        "Return valid JSON only — no markdown, no explanation."
    )
    raw = _strip_fences(_call_gemini(extraction_system, context))
    structured = _safe_json_loads(raw)

    # Normalise technologies if model returns a string
    tech = structured.get("technologies", [])
    if isinstance(tech, str):
        structured["technologies"] = [t.strip() for t in tech.split(",") if t.strip()]

    # Rule 2 — write raw update to disk
    _append_json(ROOT / "updates" / "raw_updates.json", structured)

    return {**state, "structured_update": structured}


# ── Node 2: resume_worthiness ─────────────────────────────────────────────────

VALID_DECISIONS = {"ADD_TO_RESUME", "STORE_AS_CONTEXT"}


def node_resume_worthiness(state: PipelineState) -> PipelineState:
    """
    Classifies the structured_update as ADD_TO_RESUME or STORE_AS_CONTEXT.
    Writes the decision + structured_update to structured_updates.json.
    """
    if "error" in state and state["error"]:
        return state

    structured = state["structured_update"]

    # ── Duplicate check — skip LLM if this update is too similar to an existing one
    su_path = ROOT / "updates" / "structured_updates.json"
    if su_path.exists() and su_path.stat().st_size > 2:
        existing_updates = json.loads(su_path.read_text(encoding="utf-8"))
        new_text = f"{structured.get('what_was_built', '')} {' '.join(structured.get('technologies', []))}"
        for rec in existing_updates:
            old_text = f"{rec.get('what_was_built', '')} {' '.join(rec.get('technologies', []) if isinstance(rec.get('technologies'), list) else [])}"
            if _word_overlap(new_text, old_text) > 0.6:
                return {**state,
                        "decision": "STORE_AS_CONTEXT",
                        "error": f"Duplicate — similar update already logged at {rec.get('classified_at', 'unknown')}"}

    prompt_template = _load_prompt("resume_classifier_agent.txt")
    system_prompt = prompt_template.replace(
        "{{structured_update}}", json.dumps(structured, indent=2)
    )

    raw = _call_gemini(system_prompt, "Classify this update.").strip().upper()
    if "ADD_TO_RESUME" in raw or raw.startswith("ADD"):
        decision = "ADD_TO_RESUME"
    elif "STORE_AS_CONTEXT" in raw or raw.startswith("STORE"):
        decision = "STORE_AS_CONTEXT"
    else:
        raise ValueError(
            f"Classifier returned unexpected token: '{raw}'. "
            f"Expected one of {VALID_DECISIONS}."
        )

    # Rule 2 — persist classified update
    record = {**structured, "decision": decision,
              "classified_at": datetime.now(timezone.utc).isoformat()}
    _append_json(ROOT / "updates" / "structured_updates.json", record)

    return {**state, "decision": decision}


# ── Conditional edge ──────────────────────────────────────────────────────────

def route_after_worthiness(state: PipelineState) -> str:
    """Return the next node name based on the classifier's decision."""
    if state.get("error"):
        return "store_and_exit"
    return "resume_writer" if state.get("decision") == "ADD_TO_RESUME" else "store_and_exit"


# ── Node 3a: store_and_exit ───────────────────────────────────────────────────

def node_store_and_exit(state: PipelineState) -> PipelineState:
    """
    Terminal path for STORE_AS_CONTEXT decisions.
    The record is already written by node_resume_worthiness; nothing extra to do.
    """
    return state


# ── Node 3b: resume_writer ────────────────────────────────────────────────────

FILLER_PHRASES = [
    "helped with", "worked on", "assisted in", "leveraged ai to",
    "innovative", "cutting-edge", "state-of-the-art", "was responsible for",
]
VERB_BLOCKLIST = {"was", "is", "had", "did", "made"}


def node_resume_writer(state: PipelineState) -> PipelineState:
    """
    Converts structured_update into a single resume bullet.
    Enforces 4 quality gates — all raise ValueError on failure.
    Appends bullet record to resume_memory/achievements.json.
    """
    structured = state["structured_update"]

    # Load optional reference bullets
    ref_path = ROOT / "resume_memory" / "reference_patterns.json"
    reference_bullets = ""
    if ref_path.exists() and ref_path.stat().st_size > 2:
        ref_data = json.loads(ref_path.read_text(encoding="utf-8"))
        # Support both list-of-dicts (new) and single dict (legacy)
        entries = ref_data if isinstance(ref_data, list) else [ref_data]
        all_items = []
        for entry in entries:
            all_items.extend(entry.get("extracted_items", []))
        reference_bullets = "\n".join(
            f"- {item['original']}" for item in all_items if "original" in item
        )

    prompt_template = _load_prompt("resume_writer_agent.txt")
    system_prompt = (
        prompt_template
        .replace("{{structured_update}}", json.dumps(structured, indent=2))
        .replace("{{reference_bullets}}", reference_bullets)
    )

    bullet = _call_gemini(system_prompt, "Write the bullet.").strip().strip('"').strip("•").strip()

    # ── Bullet-level duplicate check — return existing record if too similar
    ach_path = ROOT / "resume_memory" / "achievements.json"
    if ach_path.exists() and ach_path.stat().st_size > 2:
        existing_bullets = json.loads(ach_path.read_text(encoding="utf-8"))
        for existing in existing_bullets:
            if _word_overlap(bullet, existing.get("bullet", "")) > 0.6:
                return {**state, "bullet_record": existing}

    # Gate 1: strong action verb
    first_word = bullet.split()[0] if bullet else ""
    if first_word.lower() in VERB_BLOCKLIST or not first_word[0].isupper():
        raise ValueError(f"Bullet does not start with a strong action verb: '{first_word}'")

    # Gate 2: word count ≤ 25
    word_count = len(bullet.split())
    if word_count > 25:
        raise ValueError(f"Bullet exceeds 25 words ({word_count}): '{bullet}'")

    # Gate 3: no filler phrases
    bullet_lower = bullet.lower()
    for phrase in FILLER_PHRASES:
        if phrase in bullet_lower:
            raise ValueError(f"Bullet contains filler phrase '{phrase}': '{bullet}'")

    # Gate 4: metrics preserved
    update_text = json.dumps(structured).lower()
    if any(c.isdigit() for c in update_text) and not any(c.isdigit() for c in bullet):
        raise ValueError(f"Update contained metrics but bullet dropped all numbers: '{bullet}'")

    # Build record
    tech = structured.get("technologies", [])
    if isinstance(tech, str):
        tech = [t.strip() for t in tech.split(",") if t.strip()]

    record = {
        "bullet":       bullet,
        "tech":         tech,
        "source_mode":  structured.get("source_mode", "manual"),
        "created_at":   datetime.now(timezone.utc).isoformat(),
        "company":      structured.get("company", ""),
        "role_at_time": structured.get("role_at_time", ""),
        "time_frame":   structured.get("time_frame", ""),
    }

    # Rule 2 — append to achievements.json
    _append_json(ROOT / "resume_memory" / "achievements.json", record)

    return {**state, "bullet_record": record}


# ── Node 4: resume_builder ────────────────────────────────────────────────────

def _next_version_number(stem: str) -> int:
    """Scan generated_resumes/ for resume_{stem}_v*.docx and return next version number."""
    gen_dir = ROOT / "generated_resumes"
    gen_dir.mkdir(parents=True, exist_ok=True)
    existing = list(gen_dir.glob(f"resume_{stem}_v*.docx"))
    nums = [int(m.group(1)) for f in existing
            if (m := re.search(r"v(\d+)\.docx$", f.name))]
    return max(nums) + 1 if nums else 1


def _clear_body(doc) -> None:
    """Remove all paragraphs/tables from a loaded template, preserving styles and sectPr."""
    from docx.oxml.ns import qn
    body = doc.element.body
    for child in list(body):
        if child.tag != qn("w:sectPr"):
            body.remove(child)


def node_resume_builder(state: PipelineState) -> PipelineState:
    """
    Regenerates the full resume DOCX from:
      - resume_memory/base_resume_parsed.json  (canonical resume data)
      - resume_memory/achievements.json         (accumulated bullets)
      - resume_memory/reference_patterns.json  (reference-adapted highlights, grouped by section)
      - templates/*.docx                        (one output per template; fallback to blank if none)

    Output: generated_resumes/resume_{template_stem}_v[N].docx  (one file per template)
    """
    try:
        from docx import Document
        from docx.shared import RGBColor
        from docx.enum.text import WD_ALIGN_PARAGRAPH
    except ImportError:
        return {**state, "error": "python-docx not installed. Run: pip install python-docx"}

    # ── Load source data ──────────────────────────────────────────────────
    base_path = ROOT / "resume_memory" / "base_resume_parsed.json"
    ach_path  = ROOT / "resume_memory" / "achievements.json"
    ref_path  = ROOT / "resume_memory" / "reference_patterns.json"

    base = json.loads(base_path.read_text(encoding="utf-8"))
    achievements = []
    if ach_path.exists() and ach_path.stat().st_size > 2:
        achievements = json.loads(ach_path.read_text(encoding="utf-8"))

    # Flatten reference items grouped by section
    ref_items_by_section: dict[str, list[dict]] = {}
    if ref_path.exists() and ref_path.stat().st_size > 2:
        ref_data = json.loads(ref_path.read_text(encoding="utf-8"))
        entries = ref_data if isinstance(ref_data, list) else [ref_data]
        for entry in entries:
            for item in entry.get("extracted_items", []):
                section = item.get("section", "Other")
                ref_items_by_section.setdefault(section, []).append(item)

    # ── Bullet placement: match achievements to work experience entries ────
    matched_ids: set[int] = set()
    exp_bullets: dict[str, list[dict]] = {}
    for entry in base.get("work_experience", []):
        co = entry["company"].lower()
        matched = [
            a for a in achievements
            if co in a.get("company", "").lower()
            or a.get("company", "").lower() in co
        ]
        exp_bullets[entry["company"]] = matched
        matched_ids.update(id(a) for a in matched)
    unmatched = [a for a in achievements if id(a) not in matched_ids]

    # ── Content builder — uses direct formatting only (no style-name lookups)
    # Template's page margins and document settings are inherited from the
    # loaded file; content is formatted via run properties, not named styles.
    from docx.shared import Pt
    NAVY = RGBColor(0x1F, 0x38, 0x64)
    GREY = RGBColor(0x80, 0x80, 0x80)
    REF_SECTION_ORDER = ["Professional Summary", "Experience", "Projects", "Skills", "Other"]

    def _build_content(doc):

        def _name_para(text):
            p = doc.add_paragraph()
            run = p.add_run(text)
            run.bold = True
            run.font.size = Pt(20)
            run.font.color.rgb = NAVY
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER

        def _section_heading(text):
            p = doc.add_paragraph()
            run = p.add_run(text.upper())
            run.bold = True
            run.font.size = Pt(11)
            run.font.color.rgb = NAVY
            p.paragraph_format.space_before = Pt(10)
            p.paragraph_format.space_after = Pt(2)

        def _job_header(company, role, dates):
            p = doc.add_paragraph()
            cr = p.add_run(company)
            cr.bold = True
            cr.font.size = Pt(11)
            if dates:
                dr = p.add_run(f"  |  {dates}")
                dr.font.color.rgb = GREY
                dr.font.size = Pt(10)
            if role:
                p2 = doc.add_paragraph()
                r2 = p2.add_run(role)
                r2.italic = True
                r2.font.size = Pt(10)

        def _bullet(text):
            p = doc.add_paragraph()
            run = p.add_run(f"\u2022  {text}")
            run.font.size = Pt(10)
            p.paragraph_format.left_indent = Pt(12)
            p.paragraph_format.space_after = Pt(2)

        # Name + Contact
        contact = base.get("contact", {})
        _name_para(contact.get("name") or base.get("name", ""))
        contact_line = " | ".join(filter(None, [
            contact.get("email")    or base.get("email"),
            contact.get("phone")    or base.get("phone"),
            contact.get("location") or base.get("location"),
            contact.get("linkedin") or base.get("linkedin"),
        ]))
        if contact_line:
            p = doc.add_paragraph(contact_line)
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER

        # Summary
        if base.get("summary"):
            _section_heading("Professional Summary")
            doc.add_paragraph(base["summary"])

        # Skills
        if base.get("skills"):
            _section_heading("Skills")
            doc.add_paragraph(", ".join(base["skills"]))

        # Additional Achievements (bullets with no matching company)
        if unmatched:
            _section_heading("Additional Achievements")
            for a in unmatched:
                if a.get("bullet"):
                    _bullet(a["bullet"])

        # Work Experience — base bullets + matched new bullets per company
        work = base.get("work_experience", [])
        if work:
            _section_heading("Work Experience")
            for job in work:
                _job_header(job["company"], job.get("role", ""), job.get("dates", ""))
                for team in job.get("teams", []):
                    if team.get("team_name"):
                        p = doc.add_paragraph()
                        p.add_run(team["team_name"]).bold = True
                    for b in team.get("bullets", []):
                        _bullet(b)
                for b in job.get("bullets", []):
                    _bullet(b)
                # New bullets matched to this company
                for a in exp_bullets.get(job["company"], []):
                    if a.get("bullet"):
                        _bullet(a["bullet"])

        # Projects
        if base.get("projects"):
            _section_heading("Projects")
            for proj in base["projects"]:
                p = doc.add_paragraph()
                p.add_run(proj.get("name", "")).bold = True
                if proj.get("tech"):
                    p.add_run(f"  |  {', '.join(proj['tech'])}").font.color.rgb = GREY
                if proj.get("description"):
                    doc.add_paragraph(proj["description"])

        # Education
        if base.get("education"):
            _section_heading("Education")
            for edu in base["education"]:
                p = doc.add_paragraph()
                p.add_run(edu.get("degree", "")).bold = True
                if edu.get("institution"):
                    p.add_run(f"  —  {edu['institution']}")
                year = edu.get("year") or edu.get("dates", "")
                if year:
                    p.add_run(f"  |  {year}").font.color.rgb = GREY

        # Reference appendix — page break, clearly marked DRAFT
        if any(ref_items_by_section.get(s) for s in REF_SECTION_ORDER):
            doc.add_page_break()
            hd = doc.add_paragraph("REFERENCE-ADAPTED SUGGESTIONS (DRAFT — NOT FOR UPLOAD)")
            if hd.runs:
                hd.runs[0].bold = True
                hd.runs[0].font.color.rgb = GREY
            for section in REF_SECTION_ORDER:
                for item in ref_items_by_section.get(section, []):
                    original = item.get("original", "")
                    note = item.get("adaptation_note", "")
                    if original:
                        p = doc.add_paragraph(original)
                        if p.runs:
                            p.runs[0].italic = True
                            p.runs[0].font.color.rgb = GREY
                    if note:
                        np = doc.add_paragraph(f"[Adapt: {note}]")
                        if np.runs:
                            np.runs[0].italic = True
                            np.runs[0].font.color.rgb = GREY

    # ── Scan templates/ and generate one DOCX per template ────────────────
    templates_dir = ROOT / "templates"
    template_files = sorted(templates_dir.glob("*.docx")) if templates_dir.exists() else []
    if not template_files:
        template_files = [None]   # fallback: blank Document()

    output_paths = []
    for template_path in template_files:
        doc = Document(str(template_path)) if template_path else Document()
        if template_path:
            _clear_body(doc)
        _build_content(doc)
        stem = template_path.stem if template_path else "default"
        version = _next_version_number(stem)
        out = ROOT / "generated_resumes" / f"resume_{stem}_v{version}.docx"
        doc.save(str(out))          # Rule 2 — write before return
        output_paths.append(str(out))

    # Keep resume_path (first output) for backward compat with persona_evaluator
    return {**state, "resume_path": output_paths[0], "resume_paths": output_paths}


# ── Node 5: persona_evaluator ─────────────────────────────────────────────────

PERSONA_FILES = {
    "recruiter":      "personas/recruiter_persona.md",
    "hiring_manager": "personas/hiring_manager_persona.md",
    "ats":            "personas/ats_system.md",
}


def _evaluate_persona(persona_key: str, resume_content: str) -> dict:
    prompt_template = _load_prompt("persona_evaluator_agent.txt")
    persona_def     = (ROOT / PERSONA_FILES[persona_key]).read_text(encoding="utf-8")

    system_prompt = (
        prompt_template
        .replace("{{persona_definition}}", persona_def)
        .replace("{{resume_content}}", resume_content)
    )

    raw = _strip_fences(_call_gemini(system_prompt, "Evaluate this resume."))
    return _safe_json_loads(raw)


def _extract_reasons(result: dict) -> list[str]:
    reasons = []
    if "assessment" in result:
        reasons.append(result["assessment"])
    if "top_improvement" in result:
        reasons.append(f"Top improvement: {result['top_improvement']}")
    return reasons


def _derive_recommendation(r_score, hm_score, ats_score, r_tip, hm_tip) -> str:
    avg = (r_score + hm_score + ats_score) / 3
    if avg >= 8.0:
        tier = "Strong — ready to send."
    elif avg >= 6.5:
        tier = "Good — minor improvements recommended before sending."
    elif avg >= 5.0:
        tier = "Needs work — address key gaps before applying."
    else:
        tier = "Significant revision needed."
    top_tip = r_tip if r_score <= hm_score else hm_tip
    return f"{tier} Priority: {top_tip}" if top_tip else tier


def node_persona_evaluator(state: PipelineState) -> PipelineState:
    """
    Runs 3 independent persona evaluation passes (recruiter, hiring manager, ATS).
    Reads the latest generated resume or falls back to base_resume_parsed.json.
    Saves scorecard to scorecards/score_[timestamp].json.
    """
    # Resolve resume content
    resume_source = state.get("resume_path")
    if resume_source and Path(resume_source).exists():
        # For docx we can't easily read as plain text — fall back to JSON for eval
        resume_content = state.get("resume_path", "")
        # Use base_resume_parsed.json as the eval payload (it's richer for text eval)
    base_path = ROOT / "resume_memory" / "base_resume_parsed.json"
    resume_content = base_path.read_text(encoding="utf-8")
    resume_source  = str(base_path)

    # 3 independent passes
    recruiter_result      = _evaluate_persona("recruiter",      resume_content)
    hiring_manager_result = _evaluate_persona("hiring_manager", resume_content)
    ats_result            = _evaluate_persona("ats",            resume_content)

    # Extract ATS keyword lists (may be list or comma-separated string)
    ats_matches = ats_result.get("keyword_matches", [])
    ats_gaps    = ats_result.get("keyword_gaps", [])
    if isinstance(ats_matches, str):
        ats_matches = [m.strip() for m in ats_matches.split(",") if m.strip()]
    if isinstance(ats_gaps, str):
        ats_gaps = [g.strip() for g in ats_gaps.split(",") if g.strip()]

    r_score  = float(recruiter_result.get("overall_score", 0))
    hm_score = float(hiring_manager_result.get("overall_score", 0))
    a_score  = float(ats_result.get("overall_score", 0))

    scorecard = {
        "resume_source":  resume_source,
        "evaluated_at":   datetime.now(timezone.utc).isoformat(),
        "recruiter": {
            "score":   r_score,
            "reasons": _extract_reasons(recruiter_result),
        },
        "hiring_manager": {
            "score":   hm_score,
            "reasons": _extract_reasons(hiring_manager_result),
        },
        "ats": {
            "score":           a_score,
            "keyword_matches": ats_matches,
            "keyword_gaps":    ats_gaps,
        },
        "overall_recommendation": _derive_recommendation(
            r_score, hm_score, a_score,
            recruiter_result.get("top_improvement", ""),
            hiring_manager_result.get("top_improvement", ""),
        ),
    }

    # Rule 2 — write scorecard before returning
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    sc_path = ROOT / "scorecards" / f"score_{ts}.json"
    sc_path.parent.mkdir(parents=True, exist_ok=True)
    sc_path.write_text(json.dumps(scorecard, indent=2), encoding="utf-8")

    return {**state, "scorecard_path": str(sc_path)}


# ── Reference resume extractor (standalone — call once to seed reference_patterns.json) ──

def extract_reference_resume(pdf_path: str, context_note: str) -> dict:
    """
    Extract borrowable bullets from one reference resume PDF and merge into
    resume_memory/reference_patterns.json (upsert by source_file — re-running
    the same PDF updates its entry rather than duplicating it).

    Rule 1: loads prompt from prompts/reference_extractor_agent.txt at runtime.
    Rule 2: writes merged list to resume_memory/reference_patterns.json before returning.
    """
    import fitz  # pymupdf

    doc = fitz.open(pdf_path)
    raw_text = "\n\n".join(page.get_text("text") for page in doc)
    doc.close()

    prompt_template = _load_prompt("reference_extractor_agent.txt")
    system_prompt = (
        prompt_template
        .replace("{{reference_resume_text}}", raw_text)
        .replace("{{context_note}}", context_note)
    )

    raw = _strip_fences(_call_gemini(system_prompt, "Extract the reference bullets."))
    result = _safe_json_loads(raw)
    result["source_file"] = Path(pdf_path).name  # normalise to filename only

    # Upsert into the list in reference_patterns.json (keyed by source_file)
    out_path = ROOT / "resume_memory" / "reference_patterns.json"
    if out_path.exists() and out_path.stat().st_size > 2:
        existing = json.loads(out_path.read_text(encoding="utf-8"))
        if not isinstance(existing, list):
            existing = [existing]   # migrate legacy single-dict format
        existing = [e for e in existing if e.get("source_file") != result["source_file"]]
    else:
        existing = []
    existing.append(result)

    # Rule 2 — write merged list before returning
    out_path.write_text(json.dumps(existing, indent=2), encoding="utf-8")
    return result


def extract_all_reference_resumes() -> list[dict]:
    """
    Scan reference_resumes/ and process every PDF found.
    Context file pairing rules (checked in order):
      1. {stem}_context.txt  — paired context for this specific PDF
      2. reference_context.txt — shared fallback context for all PDFs
      3. Empty string          — no context; agent extracts 5 strongest bullets
    Returns list of extraction results, one per PDF.
    """
    ref_dir = ROOT / "reference_resumes"
    pdfs = sorted(ref_dir.glob("*.pdf"))
    if not pdfs:
        print("No PDFs found in reference_resumes/")
        return []

    results = []
    for pdf in pdfs:
        # Pair resolution
        paired = ref_dir / f"{pdf.stem}_context.txt"
        fallback = ref_dir / "reference_context.txt"
        if paired.exists():
            context_note = paired.read_text(encoding="utf-8")
        elif fallback.exists():
            context_note = fallback.read_text(encoding="utf-8")
        else:
            context_note = ""

        print(f"Processing: {pdf.name} ...")
        result = extract_reference_resume(str(pdf), context_note)
        n = len(result.get("extracted_items", []))
        print(f"  → {n} items extracted")
        results.append(result)

    return results


# ── Node 5b: completeness_check ───────────────────────────────────────────────

def node_completeness_check(state: PipelineState) -> PipelineState:
    """
    Validates the generated resume for upload-readiness.
    Checks: summary, contact info, experience dates, bullet metrics, skills, education.
    Writes: scorecards/resume_checklist_[timestamp].json
    """
    base = json.loads(
        (ROOT / "resume_memory" / "base_resume_parsed.json").read_text(encoding="utf-8")
    )
    ach_path = ROOT / "resume_memory" / "achievements.json"
    achievements = (
        json.loads(ach_path.read_text(encoding="utf-8"))
        if ach_path.exists() and ach_path.stat().st_size > 2 else []
    )

    # Collect all bullet text (base + new achievements)
    all_bullets = [
        b for exp in base.get("work_experience", [])
        for team in exp.get("teams", [])
        for b in team.get("bullets", [])
    ]
    all_bullets += [b for exp in base.get("work_experience", []) for b in exp.get("bullets", [])]
    all_bullets += [a.get("bullet", "") for a in achievements if a.get("bullet")]

    checks = []
    failures = 0
    warnings = 0

    def chk(item, passed, detail=""):
        nonlocal failures
        checks.append({"item": item, "status": "pass" if passed else "fail",
                        **({"detail": detail} if not passed else {})})
        if not passed:
            failures += 1

    def warn(item, condition, detail=""):
        nonlocal warnings
        checks.append({"item": item, "status": "pass" if condition else "warn",
                        **({"detail": detail} if not condition else {})})
        if not condition:
            warnings += 1

    contact = base.get("contact", base)
    chk("Professional summary",   bool(base.get("summary", "").strip()),    "Add a summary to base_resume_parsed.json")
    warn("Email present",         bool(contact.get("email", "")),            "Add email to contact section")
    warn("LinkedIn URL",          bool(contact.get("linkedin", "")),         "Add LinkedIn URL before uploading")
    chk("Work experience present", len(base.get("work_experience", [])) >= 1, "No work experience entries found")
    dated = all(e.get("dates", "") for e in base.get("work_experience", []))
    warn("All experiences have dates", dated,                                 "Some entries are missing dates")
    total = len(all_bullets)
    with_metrics = sum(1 for b in all_bullets if any(c.isdigit() for c in b))
    warn("Bullets with metrics ≥50%",
         total == 0 or with_metrics / total >= 0.5,
         f"{with_metrics}/{total} bullets contain numbers")
    chk("Skills populated",   len(base.get("skills", [])) >= 3,  "Add skills to base_resume_parsed.json")
    chk("Education present",  len(base.get("education", [])) >= 1, "No education entries found")

    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    checklist = {
        "generated_at":   datetime.now(timezone.utc).isoformat(),
        "resume_version": Path(state.get("resume_path", "")).name,
        "ready_to_upload": failures == 0,
        "checks":   checks,
        "warnings": warnings,
        "failures": failures,
    }
    out = ROOT / "scorecards" / f"resume_checklist_{ts}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(checklist, indent=2), encoding="utf-8")   # Rule 2

    return {**state, "checklist_path": str(out)}


# ── Build graph ───────────────────────────────────────────────────────────────

def build_pipeline() -> StateGraph:
    g = StateGraph(PipelineState)

    g.add_node("update_capture",      node_update_capture)
    g.add_node("resume_worthiness",   node_resume_worthiness)
    g.add_node("store_and_exit",      node_store_and_exit)
    g.add_node("resume_writer",       node_resume_writer)
    g.add_node("resume_builder",      node_resume_builder)
    g.add_node("completeness_check",  node_completeness_check)
    g.add_node("persona_evaluator",   node_persona_evaluator)

    g.add_edge(START,                 "update_capture")
    g.add_edge("update_capture",      "resume_worthiness")

    g.add_conditional_edges(
        "resume_worthiness",
        route_after_worthiness,
        {
            "resume_writer":  "resume_writer",
            "store_and_exit": "store_and_exit",
        },
    )

    g.add_edge("store_and_exit",      END)
    g.add_edge("resume_writer",       "resume_builder")
    g.add_edge("resume_builder",      "completeness_check")
    g.add_edge("completeness_check",  "persona_evaluator")
    g.add_edge("persona_evaluator",   END)

    return g


# Compiled graph — import this in main.py
pipeline = build_pipeline().compile()


# ── Convenience runner (for testing) ─────────────────────────────────────────

def run_pipeline(
    raw_text:    str | None = None,
    file_path:   str | None = None,
    instruction: str | None = None,
    answers:     dict | None = None,
) -> dict:
    """Invoke the compiled pipeline and return the final state."""
    initial_state: PipelineState = {
        "raw_text":    raw_text,
        "file_path":   file_path,
        "instruction": instruction,
        "answers":     answers,
    }
    return pipeline.invoke(initial_state)
