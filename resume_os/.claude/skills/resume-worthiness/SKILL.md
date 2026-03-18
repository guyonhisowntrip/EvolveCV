---
name: resume-worthiness
description: Use this skill when the user asks to "classify an update", "check if this is worth adding to resume", "run resume worthiness", "is this resume-worthy", or provides a structured_update and wants to know if it should be ADD_TO_RESUME or STORE_AS_CONTEXT. Loads prompt from /prompts/resume_classifier_agent.txt at runtime. Returns exactly one of two tokens.
version: 1.0.0
---

# Resume Worthiness Classifier

Classifies a structured work update as either `ADD_TO_RESUME` or `STORE_AS_CONTEXT` — nothing else.
Prompt is loaded at runtime from `prompts/resume_classifier_agent.txt`. Never hardcoded.

## Runtime Pattern

```python
import json
import anthropic
from pathlib import Path

def classify_update(structured_update: dict) -> str:
    # Rule 1 — load prompt from file, never hardcode
    prompt_template = Path("prompts/resume_classifier_agent.txt").read_text()
    system_prompt = prompt_template.replace(
        "{{structured_update}}", json.dumps(structured_update, indent=2)
    )

    client = anthropic.Anthropic()
    response = client.messages.create(
        model="claude-opus-4-6",
        max_tokens=10,          # output is 1–2 words only
        system=system_prompt,
        messages=[{"role": "user", "content": "Classify this update."}]
    )

    result = response.content[0].text.strip()

    # Strict output validation — reject anything that isn't one of the two tokens
    if result not in ("ADD_TO_RESUME", "STORE_AS_CONTEXT"):
        raise ValueError(f"Unexpected classifier output: '{result}'")

    # Rule 2 — write to disk before returning
    log_path = Path("updates/structured_updates.json")
    log = json.loads(log_path.read_text()) if log_path.stat().st_size > 0 else []
    log.append({"update": structured_update, "classification": result})
    log_path.write_text(json.dumps(log, indent=2))

    return result
```

## Output Contract

| Return value | Meaning |
|---|---|
| `ADD_TO_RESUME` | Update passes 3+ of 5 criteria — route to resume_writer_agent |
| `STORE_AS_CONTEXT` | Update is routine or unquantifiable — store only, skip bullet writing |

The function **must never return any other string**. If the model response is unexpected, raise — do not silently pass through.

## Routing After Classification

```python
result = classify_update(structured_update)

if result == "ADD_TO_RESUME":
    # hand off to resume_writer_agent
    pass
elif result == "STORE_AS_CONTEXT":
    # store in resume_memory/skills.json or resume_memory/projects.json as context only
    pass
```

## Edge Cases

- **Empty or missing structured_update** — raise `ValueError` before calling the API
- **Model returns explanation instead of token** — strict validation catches this; raise, do not strip partial text
- **`updates/structured_updates.json` is empty** — initialize as `[]` before appending

## Integration Path

```
updates/structured_updates.json   ← classification result written here (Rule 2)
prompts/resume_classifier_agent.txt  ← prompt loaded here (Rule 1)
```
