---
name: ats-optimizer
description: Use this skill when the user asks to "optimize for ATS", "check my resume against a job description", "add missing keywords", "tailor resume for this role", "how does my resume match this JD", or pastes a job description and wants to know what keywords are missing. Reads bullets from achievements.json (falls back to base_resume_parsed.json). Loads prompt from /prompts/ats_optimizer_agent.txt at runtime.
version: 1.0.0
---

# ATS Optimizer

Compares resume bullets against a job description to produce three outputs: matched keywords, missing keywords, and suggested rewrites. No keywords are fabricated — rewrites only surface what the resume already supports.

---

## Step 1 — Load Job Description

The JD is read from `job_descriptions/`. If the user pastes inline text, save it as a file first so it's versioned.

```python
from pathlib import Path
from datetime import datetime, timezone

def load_jd(jd_path: str | None = None, inline_text: str | None = None) -> tuple[str, str]:
    """Returns (jd_text, source_path)."""
    if inline_text and not jd_path:
        # persist inline JD before processing — every JD is a file
        ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
        jd_path = f"job_descriptions/jd_{ts}.txt"
        Path(jd_path).write_text(inline_text, encoding="utf-8")

    if jd_path:
        return Path(jd_path).read_text(encoding="utf-8"), jd_path

    # no JD at all — use latest file in job_descriptions/
    files = sorted(Path("job_descriptions").glob("*.txt"),
                   key=lambda f: f.stat().st_mtime, reverse=True)
    if not files:
        raise ValueError("No job description found. Drop a .txt file into job_descriptions/ or paste inline.")
    return files[0].read_text(encoding="utf-8"), str(files[0])
```

---

## Step 2 — Load Resume Bullets

Pull from `resume_memory/achievements.json` first. Fall back to flattening all bullets from `resume_memory/base_resume_parsed.json` if achievements is empty.

```python
import json

def load_resume_bullets() -> list[str]:
    ach_path = Path("resume_memory/achievements.json")
    if ach_path.stat().st_size > 2:                         # not empty / not just "[]"
        data = json.loads(ach_path.read_text(encoding="utf-8"))
        bullets = [entry["bullet"] for entry in data if "bullet" in entry]
        if bullets:
            return bullets

    # fallback: flatten all bullets from base_resume_parsed.json
    parsed = json.loads(
        Path("resume_memory/base_resume_parsed.json").read_text(encoding="utf-8")
    )
    bullets = []
    for job in parsed.get("work_experience", []):
        for team in job.get("teams", []):
            bullets.extend(team.get("bullets", []))
    for proj in parsed.get("projects", []):
        if proj.get("description"):
            bullets.append(proj["description"])
    return bullets
```

---

## Step 3 — Extract JD Keywords (pre-filter before API call)

Extract a clean keyword list from the JD before calling the agent. This avoids sending the full JD to the keyword-match logic and lets us do a fast local check first.

```python
import re

# High-signal tech/role terms to always scan for
COMMON_TECH_TERMS = {
    "python", "sql", "java", "scala", "spark", "kafka", "airflow", "dbt",
    "docker", "kubernetes", "ci/cd", "github actions", "terraform",
    "aws", "gcp", "azure", "bigquery", "redshift", "snowflake",
    "pandas", "numpy", "scikit-learn", "pytorch", "tensorflow", "mlflow",
    "mlops", "data pipeline", "etl", "api", "rest", "graphql",
    "machine learning", "deep learning", "llm", "rag", "fine-tuning",
    "a/b testing", "experimentation", "feature engineering",
    "data warehouse", "lakehouse", "real-time", "streaming",
}

def extract_jd_keywords(jd_text: str) -> set[str]:
    """Fast local extraction of tech/skill terms from JD text."""
    lower = jd_text.lower()
    found = set()
    for term in COMMON_TECH_TERMS:
        if term in lower:
            found.add(term)
    # also grab quoted or Title Case terms that look like tool names
    title_terms = re.findall(r'\b[A-Z][a-zA-Z0-9+#\.]{2,}\b', jd_text)
    found.update(t.lower() for t in title_terms if len(t) > 2)
    return found

def extract_resume_keywords(bullets: list[str]) -> set[str]:
    """Build a flat keyword set from all resume bullets."""
    combined = " ".join(bullets).lower()
    found = set()
    for term in COMMON_TECH_TERMS:
        if term in combined:
            found.add(term)
    return found
```

---

## Step 4 — Run ATS Optimizer Agent (Rule 1)

```python
import anthropic

def run_ats_optimizer(bullets: list[str], jd_text: str, client) -> dict:
    # Rule 1 — load prompt from file, never hardcode
    prompt_template = Path("prompts/ats_optimizer_agent.txt").read_text(encoding="utf-8")
    system_prompt = (
        prompt_template
        .replace("{{resume_bullets}}", "\n".join(f"- {b}" for b in bullets))
        .replace("{{job_description}}", jd_text)
    )

    response = client.messages.create(
        model="claude-opus-4-6",
        max_tokens=2000,
        system=system_prompt,
        messages=[{"role": "user", "content": "Optimize these bullets for this job description."}]
    )

    raw = response.content[0].text.strip()
    if raw.startswith("```"):                               # strip markdown fences
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]

    return json.loads(raw.strip())
```

---

## Step 5 — Build Output and Save (Rule 2)

Map the agent's output to the required 3-section schema, then write to `job_descriptions/` as a paired result file.

```python
def build_output(agent_result: dict, jd_path: str, bullets: list[str]) -> dict:
    # local fast-pass keyword sets for validation
    jd_kw     = extract_jd_keywords(Path(jd_path).read_text(encoding="utf-8"))
    resume_kw = extract_resume_keywords(bullets)

    # map agent output to required schema
    output = {
        "jd_source":    jd_path,
        "analyzed_at":  datetime.now(timezone.utc).isoformat(),
        "matched_keywords":   agent_result.get("keywords_matched", list(jd_kw & resume_kw)),
        "missing_keywords":   agent_result.get("keywords_missing", list(jd_kw - resume_kw)),
        "suggested_rewrites": [
            {
                "original":       item["original"],
                "rewrite":        item["optimized"],
                "keywords_added": item.get("keywords_added", []),
            }
            for item in agent_result.get("optimized_bullets", [])
            # only include bullets where a keyword was actually added
            if item.get("keywords_added")
        ],
    }
    return output

def save_output(output: dict, jd_path: str) -> str:
    stem = Path(jd_path).stem
    out_path = Path(f"job_descriptions/{stem}_ats_result.json")
    # Rule 2 — write to disk before returning
    out_path.write_text(json.dumps(output, indent=2), encoding="utf-8")
    return str(out_path)
```

---

## Full Orchestration

```python
def optimize_for_jd(
    client,
    jd_path:     str | None = None,
    inline_text: str | None = None,
) -> dict:
    jd_text, jd_path   = load_jd(jd_path, inline_text)
    bullets            = load_resume_bullets()
    agent_result       = run_ats_optimizer(bullets, jd_text, client)
    output             = build_output(agent_result, jd_path, bullets)
    saved_to           = save_output(output, jd_path)   # Rule 2
    return {"result": output, "saved_to": saved_to}
```

---

## Output Schema — `job_descriptions/[jd_name]_ats_result.json`

```json
{
  "jd_source": "job_descriptions/jd_20260316T100000.txt",
  "analyzed_at": "2026-03-16T10:00:00+00:00",
  "matched_keywords": ["Python", "SQL", "Machine Learning", "Tableau", "AWS"],
  "missing_keywords": ["Spark", "MLOps", "Kubernetes", "dbt", "Airflow", "CI/CD"],
  "suggested_rewrites": [
    {
      "original": "Consolidated 50+ data sources to provide 360-degree view of product performance.",
      "rewrite":  "Built data pipeline consolidating 50+ sources into a unified warehouse view using SQL and dbt.",
      "keywords_added": ["dbt", "data pipeline"]
    }
  ]
}
```

### Schema field rules

| Field | Type | Rule |
|---|---|---|
| `matched_keywords` | array of strings | Keywords present in **both** JD and resume |
| `missing_keywords` | array of strings | Keywords in JD but **absent** from resume — never added by fabrication |
| `suggested_rewrites` | array of objects | Only bullets where ≥1 keyword was naturally addable; omit unchanged bullets |
| `suggested_rewrites[].rewrite` | string | Must pass same quality gates as resume-writer: action verb, ≤25 words, no filler |

---

## FastAPI Route Shape

```python
from pydantic import BaseModel

class ATSOptimizePayload(BaseModel):
    jd_path:     str | None = None
    inline_text: str | None = None

@app.post("/optimize-ats")
async def optimize_ats(payload: ATSOptimizePayload):
    return optimize_for_jd(client, payload.jd_path, payload.inline_text)
```

---

## Edge Cases

- **`achievements.json` is empty** — fall back to `base_resume_parsed.json` bullets automatically
- **JD pasted inline** — persist to `job_descriptions/jd_[timestamp].txt` before processing; result file is paired to it
- **No JD files exist** — raise `ValueError` with clear message before API call
- **Agent returns identical original/optimized** — filter these out: do not include in `suggested_rewrites` if `keywords_added` is empty
- **`keywords_missing` is empty** — resume already covers the JD well; `suggested_rewrites` will also be empty; this is a valid result
- **Rewrite exceeds 25 words** — log a warning; include the rewrite but flag `"over_word_limit": true` in the record

---

## Integration Path

```
prompts/ats_optimizer_agent.txt              ← loaded at runtime (Rule 1)
resume_memory/achievements.json              ← bullet source (primary)
resume_memory/base_resume_parsed.json        ← bullet source (fallback)
job_descriptions/[jd_name].txt               ← JD input
job_descriptions/[jd_name]_ats_result.json   ← result written here (Rule 2)
```
