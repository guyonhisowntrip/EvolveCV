---
name: persona-evaluator
description: Use this skill when the user asks to "score my resume", "evaluate my resume", "run persona eval", "get recruiter feedback", "check ATS score", "how does my resume look to a hiring manager", or wants to know how a resume in generated_resumes/ performs. Loads all 3 persona files at runtime, runs one evaluation pass per persona, saves a scorecard to /scorecards/.
version: 1.0.0
---

# Persona Evaluator

Evaluates a resume from 3 independent perspectives — recruiter, hiring manager, ATS system — and saves a consolidated scorecard to `scorecards/score_[timestamp].json`.

All persona definitions and the evaluator prompt are loaded from disk at runtime. Never hardcoded.

---

## Step 1 — Find Resume to Evaluate

Always evaluate the **latest file** in `generated_resumes/`. Fall back to `resume_memory/base_resume_parsed.json` if no generated resumes exist yet.

```python
import json
from pathlib import Path
from datetime import datetime, timezone

def load_resume_content() -> tuple[str, str]:
    """Returns (resume_text, source_path)."""
    gen_dir = Path("generated_resumes")
    files = sorted(gen_dir.glob("*"), key=lambda f: f.stat().st_mtime, reverse=True)
    resume_files = [f for f in files if f.suffix in (".docx", ".txt", ".md", ".json")]

    if resume_files:
        latest = resume_files[0]
        if latest.suffix == ".json":
            data = json.loads(latest.read_text(encoding="utf-8"))
            # flatten JSON resume to readable text for evaluation
            return json.dumps(data, indent=2), str(latest)
        return latest.read_text(encoding="utf-8"), str(latest)

    # fallback: use parsed base resume
    fallback = Path("resume_memory/base_resume_parsed.json")
    return fallback.read_text(encoding="utf-8"), str(fallback)
```

---

## Step 2 — Load Personas and Prompt (Rule 1)

```python
PERSONA_FILES = {
    "recruiter":       "personas/recruiter_persona.md",
    "hiring_manager":  "personas/hiring_manager_persona.md",
    "ats":             "personas/ats_system.md",
}

def load_prompt(name: str) -> str:
    # Rule 1 — always read from prompts/ at runtime
    return Path(f"prompts/{name}").read_text(encoding="utf-8")

def load_persona(key: str) -> str:
    return Path(PERSONA_FILES[key]).read_text(encoding="utf-8")
```

---

## Step 3 — Run One Evaluation Pass Per Persona

```python
import anthropic

def evaluate_persona(persona_key: str, resume_content: str, client) -> dict:
    """Run one evaluation pass and return the raw parsed JSON result."""
    prompt_template = load_prompt("persona_evaluator_agent.txt")
    persona_def     = load_persona(persona_key)

    system_prompt = (
        prompt_template
        .replace("{{persona_definition}}", persona_def)
        .replace("{{resume_content}}", resume_content)
    )

    response = client.messages.create(
        model="claude-opus-4-6",
        max_tokens=600,
        system=system_prompt,
        messages=[{"role": "user", "content": "Evaluate this resume."}]
    )

    raw = response.content[0].text.strip()

    # strip markdown code fences if model wraps output
    if raw.startswith("```"):
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]

    return json.loads(raw.strip())
```

---

## Step 4 — Assemble Scorecard

Each persona returns different fields. This step normalises them into the unified scorecard schema.

```python
def build_scorecard(
    recruiter_result:      dict,
    hiring_manager_result: dict,
    ats_result:            dict,
    resume_source:         str,
) -> dict:

    def extract_reasons(result: dict) -> list[str]:
        """Pull reasons from assessment + scores into a flat array."""
        reasons = []
        if "assessment" in result:
            reasons.append(result["assessment"])
        if "top_improvement" in result:
            reasons.append(f"Top improvement: {result['top_improvement']}")
        return reasons

    def extract_ats_keywords(result: dict) -> tuple[list, list]:
        """ATS result may include keyword_matches and keyword_gaps directly,
        or embed them in assessment text — handle both."""
        matches = result.get("keyword_matches", [])
        gaps    = result.get("keyword_gaps",    [])
        # if model returned them as comma-separated strings, split
        if isinstance(matches, str):
            matches = [m.strip() for m in matches.split(",") if m.strip()]
        if isinstance(gaps, str):
            gaps = [g.strip() for g in gaps.split(",") if g.strip()]
        return matches, gaps

    ats_matches, ats_gaps = extract_ats_keywords(ats_result)

    return {
        "resume_source": resume_source,
        "evaluated_at":  datetime.now(timezone.utc).isoformat(),
        "recruiter": {
            "score":   recruiter_result.get("overall_score", 0),
            "reasons": extract_reasons(recruiter_result),
        },
        "hiring_manager": {
            "score":   hiring_manager_result.get("overall_score", 0),
            "reasons": extract_reasons(hiring_manager_result),
        },
        "ats": {
            "score":            ats_result.get("overall_score", 0),
            "keyword_matches":  ats_matches,
            "keyword_gaps":     ats_gaps,
        },
        "overall_recommendation": _derive_recommendation(
            recruiter_result.get("overall_score", 0),
            hiring_manager_result.get("overall_score", 0),
            ats_result.get("overall_score", 0),
            recruiter_result.get("top_improvement", ""),
            hiring_manager_result.get("top_improvement", ""),
        ),
    }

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
```

---

## Step 5 — Save Scorecard (Rule 2)

```python
def save_scorecard(scorecard: dict) -> str:
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    path = Path(f"scorecards/score_{ts}.json")
    # Rule 2 — write to disk before returning
    path.write_text(json.dumps(scorecard, indent=2), encoding="utf-8")
    return str(path)
```

---

## Full Orchestration

```python
def run_persona_eval(client) -> dict:
    resume_content, resume_source = load_resume_content()

    # 3 independent evaluation passes
    recruiter_result      = evaluate_persona("recruiter",      resume_content, client)
    hiring_manager_result = evaluate_persona("hiring_manager", resume_content, client)
    ats_result            = evaluate_persona("ats",            resume_content, client)

    scorecard = build_scorecard(
        recruiter_result,
        hiring_manager_result,
        ats_result,
        resume_source,
    )

    path = save_scorecard(scorecard)  # Rule 2
    return {"scorecard": scorecard, "saved_to": path}
```

---

## Output Schema — `scorecards/score_[timestamp].json`

```json
{
  "resume_source": "resume_memory/base_resume_parsed.json",
  "evaluated_at": "2026-03-16T10:00:00+00:00",
  "recruiter": {
    "score": 7.5,
    "reasons": [
      "Strong quantified impact bullets. Clarity suffers in the Growth Team section.",
      "Top improvement: Add a Skills section surfaced at the top, not buried in core competencies."
    ]
  },
  "hiring_manager": {
    "score": 8.0,
    "reasons": [
      "Ownership signals are clear. Tech depth visible in Mu Sigma work.",
      "Top improvement: Remove 'responsible for' phrasing — replace with outcome-driven verbs."
    ]
  },
  "ats": {
    "score": 6.0,
    "keyword_matches": ["Python", "SQL", "XGBoost", "Random Forest", "Tableau", "NLP"],
    "keyword_gaps":    ["Machine Learning Engineer", "Data Engineer", "MLOps", "CI/CD", "Spark"]
  },
  "overall_recommendation": "Good — minor improvements recommended before sending. Priority: Add a Skills section surfaced at the top."
}
```

---

## FastAPI Route Shape

```python
@app.post("/evaluate-resume")
async def evaluate_resume():
    result = run_persona_eval(client)
    return result
```

---

## Edge Cases

- **`generated_resumes/` is empty** — fall back to `resume_memory/base_resume_parsed.json`; log the fallback in scorecard as `resume_source`
- **Model returns Markdown-wrapped JSON** — strip ` ```json ` fences before `json.loads()`
- **ATS result missing `keyword_matches`/`keyword_gaps`** — default to `[]`; the ATS persona prompt requests them but model may embed in assessment text
- **Score is a string** — cast to `float()` before storing; model occasionally returns `"8.5"` instead of `8.5`
- **`scorecards/` directory missing** — create it before writing: `Path("scorecards").mkdir(exist_ok=True)`

---

## Integration Path

```
personas/recruiter_persona.md          ← loaded at runtime (Rule 1)
personas/hiring_manager_persona.md     ← loaded at runtime (Rule 1)
personas/ats_system.md                 ← loaded at runtime (Rule 1)
prompts/persona_evaluator_agent.txt    ← loaded at runtime (Rule 1)
scorecards/score_[timestamp].json      ← written before return (Rule 2)
```
