# Resume OS — Project Intelligence

## Folder Architecture

```
resume_os/
  CLAUDE.md                          # This file — project rules and architecture reference
  .claude/skills/                    # Custom Claude Code skills for this project
  base_resume/                       # User's source resume PDF (dropped in manually)
  templates/                         # LaTeX or Markdown resume templates for output formatting
  job_descriptions/                  # Raw job description text files, one per target role
  personas/
    recruiter_persona.md             # Simulated recruiter voice for evaluation feedback
    hiring_manager_persona.md        # Simulated hiring manager voice for evaluation feedback
    ats_system.md                    # ATS behavior rules used by the optimizer agent
  prompts/
    update_question_agent.txt        # Prompt for agent that interviews user about new experience
    resume_writer_agent.txt          # Prompt for agent that drafts tailored resume content
    resume_classifier_agent.txt      # Prompt for agent that categorizes experience by role type
    persona_evaluator_agent.txt      # Prompt for agent that scores resume through a persona lens
    ats_optimizer_agent.txt          # Prompt for agent that rewrites bullets for ATS compatibility
    github_extractor_agent.txt       # Prompt for agent that pulls project data from GitHub profile
    nudge_agent.txt                  # Prompt for agent that reminds user to log new updates
    reference_extractor_agent.txt    # Prompt for agent that extracts borrowable bullets from a reference resume
  reference_resumes/                 # Drop reference PDFs here + a companion _context.txt explaining what to borrow
  updates/
    raw_updates.json                 # Unprocessed user-provided experience and activity logs
    structured_updates.json          # Cleaned, classified updates ready for resume injection
  resume_memory/
    achievements.json                # Persistent store of quantified accomplishments
    projects.json                    # Persistent store of project descriptions and outcomes
    skills.json                      # Persistent store of technical and soft skills with context
    reference_patterns.json          # Bullets extracted from reference resumes, with adaptation notes
  generated_resumes/                 # Final tailored resume outputs, one file per job application
  scorecards/                        # Persona and ATS evaluation scores per generated resume
  backend/
    agents/                          # One module per agent, each loading its prompt at runtime
    main.py                          # FastAPI app entry point and route definitions
    requirements.txt                 # Python dependencies
```

---

## Tech Stack

| Layer | Technology |
|---|---|
| API framework | FastAPI |
| Language | Python 3.11+ |
| AI SDK | Google Gemini (`google-genai`) |
| Model | `gemini-2.5-flash` |
| Agent orchestration | LangGraph |

---

## Rules

### Rule 1 — Prompts are files, never strings

Every agent must load its system prompt by reading the corresponding `.txt` file from `/prompts/` at runtime. Prompt text must never be hardcoded as a Python string or f-string inside agent code. This keeps prompts editable without touching Python files.

```python
# CORRECT
with open("prompts/resume_writer_agent.txt", "r") as f:
    system_prompt = f.read()

# WRONG — never do this
system_prompt = "You are a resume writer..."
```

### Rule 2 — All agent outputs are written to disk before being returned

Every agent must write its output to the designated JSON file in the appropriate directory (`updates/`, `resume_memory/`, `scorecards/`, `generated_resumes/`) before returning a response to the caller. No output is considered complete until it is persisted.

```python
# CORRECT
import json

result = agent.run(input)
with open("updates/structured_updates.json", "w") as f:
    json.dump(result, f, indent=2)
return result

# WRONG — returning without writing first
return agent.run(input)
```

---

## Gemini SDK — Known Issues and Fixes

Lessons learned from debugging `pipeline.py`. Apply these patterns to all new agent code.

---

### 1. Use `google-genai`, NOT `google-generativeai`

`google-generativeai` is fully deprecated and will not receive fixes. Always use the new package.

```python
# CORRECT
from google import genai
from google.genai import types as genai_types

client = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])

# WRONG — deprecated, will show deprecation warnings and break
import google.generativeai as genai
genai.configure(api_key=...)
```

---

### 2. Never set `max_output_tokens` unless absolutely required

Gemini's tokenizer differs from other models. Setting a tight `max_output_tokens` truncates responses mid-sentence or mid-JSON without raising an error — `response.text` silently returns `None` or partial text. Let the model generate freely and enforce length via quality gates in Python instead.

```python
# CORRECT — no token limit; quality gate enforces length downstream
cfg = genai_types.GenerateContentConfig(system_instruction=system_prompt)

# WRONG — truncates JSON and bullets silently
cfg = genai_types.GenerateContentConfig(system_instruction=system_prompt, max_output_tokens=60)
```

Exception: classifiers that must return a single token can use `max_output_tokens`, but set it generously (≥200) to allow for model preamble.

---

### 3. `response.text` can be `None` — always extract defensively

When the response is blocked by safety filters or hit a token limit, `response.text` returns `None`. Access candidates directly as fallback.

```python
# CORRECT — defensive extraction
def _call_gemini(system_prompt, user_message, max_tokens=None):
    cfg = genai_types.GenerateContentConfig(system_instruction=system_prompt)
    if max_tokens is not None:
        cfg = genai_types.GenerateContentConfig(
            system_instruction=system_prompt, max_output_tokens=max_tokens
        )
    response = client.models.generate_content(
        model="gemini-2.5-flash", config=cfg, contents=user_message
    )
    text = response.text
    if text is None:
        try:
            text = response.candidates[0].content.parts[0].text
        except (IndexError, AttributeError, TypeError):
            text = None
    if text is None:
        finish = response.candidates[0].finish_reason if response.candidates else "no candidates"
        raise ValueError(f"Gemini returned no text (finish_reason={finish})")
    return text
```

---

### 4. Classifiers: match by `in` or `startswith`, never exact equality

Gemini adds preamble text before the decision token even when instructed not to ("Based on my evaluation, ADD_TO_RESUME"). Exact string comparison will always fail.

```python
# CORRECT — scan for token anywhere in response
raw = _call_gemini(system_prompt, "Classify this.").strip().upper()
if "ADD_TO_RESUME" in raw or raw.startswith("ADD"):
    decision = "ADD_TO_RESUME"
elif "STORE_AS_CONTEXT" in raw or raw.startswith("STORE"):
    decision = "STORE_AS_CONTEXT"

# WRONG — model never returns exactly this
if raw not in {"ADD_TO_RESUME", "STORE_AS_CONTEXT"}:
    raise ValueError(...)
```

---

### 5. Always use `_safe_json_loads` for LLM JSON responses

LLMs frequently return JSON with trailing commas, which `json.loads` rejects. Strip trailing commas before parsing.

```python
def _safe_json_loads(text: str) -> dict:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        cleaned = re.sub(r",(\s*[}\]])", r"\1", text)
        return json.loads(cleaned)
```

---

### 6. Model availability — use `gemini-2.5-flash`

`gemini-2.0-flash` and `gemini-1.5-flash` are restricted or unavailable to new API keys. Always default to `gemini-2.5-flash`. To verify available models for a given key:

```python
from google import genai, os
c = genai.Client(api_key=os.environ["GOOGLE_API_KEY"])
[print(m.name) for m in c.models.list() if "generateContent" in (m.supported_actions or [])]
```

---

### 7. Running pipeline from `backend/` — use a `.py` file, not `-c`

PowerShell treats `python -c "..."` multi-line strings as continuation prompts and never executes them. Always use a script file.

```powershell
# CORRECT
python test_run.py

# WRONG — hangs waiting for closing quote in PowerShell
python -c "
from agents.pipeline import run_pipeline
..."
```

---

### 8. `base_resume_parsed.json` schema — no `contact` key

The parsed resume stores name at the top level, not inside a `contact` object. Always fall back:

```python
contact = base.get("contact", {})
display_name = contact.get("name") or base.get("name", "")
```
