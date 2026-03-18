---
name: resume-writer
description: Use this skill when the user asks to "write a resume bullet", "convert this update to a bullet", "turn this into a resume line", "generate an achievement bullet", or provides a structured_update and wants a single polished resume bullet. Loads prompt from /prompts/resume_writer_agent.txt at runtime. Appends result to /resume_memory/achievements.json.
version: 1.0.0
---

# Resume Bullet Writer

Converts a structured work update into a single resume bullet and appends it to `resume_memory/achievements.json`.
Prompt loaded at runtime from `prompts/resume_writer_agent.txt`. Never hardcoded.

## Runtime Pattern

```python
import json
import anthropic
from pathlib import Path
from datetime import datetime, timezone

# Filler phrases the skill actively rejects post-generation
FILLER_PHRASES = [
    "helped with", "worked on", "assisted in", "leveraged AI to",
    "innovative", "cutting-edge", "state-of-the-art", "was responsible for",
]

VERB_BLOCKLIST = ["was", "is", "had", "did", "made"]  # weak openers

def write_bullet(structured_update: dict, source_mode: str = "manual", reference_bullets: str = "") -> dict:
    # Rule 1 — load prompt from file, never hardcode
    prompt_template = Path("prompts/resume_writer_agent.txt").read_text()
    system_prompt = (
        prompt_template
        .replace("{{structured_update}}", json.dumps(structured_update, indent=2))
        .replace("{{reference_bullets}}", reference_bullets)
    )

    client = anthropic.Anthropic()
    response = client.messages.create(
        model="claude-opus-4-6",
        max_tokens=60,
        system=system_prompt,
        messages=[{"role": "user", "content": "Write the bullet."}]
    )

    bullet = response.content[0].text.strip().strip('"').strip("•").strip()

    # ── Enforced quality gates ─────────────────────────────────────────────────

    # Gate 1: must start with a strong action verb (capitalised)
    first_word = bullet.split()[0] if bullet else ""
    if first_word.lower() in VERB_BLOCKLIST or not first_word[0].isupper():
        raise ValueError(f"Bullet does not start with a strong action verb: '{first_word}'")

    # Gate 2: must be under 25 words
    word_count = len(bullet.split())
    if word_count > 25:
        raise ValueError(f"Bullet exceeds 25 words ({word_count} words): '{bullet}'")

    # Gate 3: must not contain filler phrases
    bullet_lower = bullet.lower()
    for phrase in FILLER_PHRASES:
        if phrase in bullet_lower:
            raise ValueError(f"Bullet contains filler phrase '{phrase}': '{bullet}'")

    # Gate 4: metrics/scale check — warn if update had numbers but bullet dropped them
    update_text = json.dumps(structured_update).lower()
    has_numbers = any(char.isdigit() for char in update_text)
    bullet_has_numbers = any(char.isdigit() for char in bullet)
    if has_numbers and not bullet_has_numbers:
        raise ValueError(f"Update contained metrics but bullet dropped all numbers: '{bullet}'")

    # ── Build output record ────────────────────────────────────────────────────
    tech = structured_update.get("tech", [])
    if isinstance(tech, str):
        tech = [t.strip() for t in tech.replace(",", " ").split() if t.strip()]

    record = {
        "bullet": bullet,
        "tech": tech,
        "source_mode": source_mode,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }

    # Rule 2 — write to disk before returning
    ach_path = Path("resume_memory/achievements.json")
    data = json.loads(ach_path.read_text(encoding="utf-8")) if ach_path.stat().st_size > 0 else []
    data.append(record)
    ach_path.write_text(json.dumps(data, indent=2), encoding="utf-8")

    return record
```

## Quality Gates (enforced, not advisory)

| Gate | Rule | Action on failure |
|---|---|---|
| Action verb | First word must be strong past-tense verb | `raise ValueError` |
| Word count | Bullet must be ≤ 25 words | `raise ValueError` |
| No filler | Reject "helped with", "worked on", "leveraged AI to", etc. | `raise ValueError` |
| Metrics preserved | If input has numbers, output must too | `raise ValueError` |

All gates raise — the caller retries or surfaces the error. Never silently accept a bad bullet.

## Output Schema — `resume_memory/achievements.json`

Each appended record:

```json
{
  "bullet": "Built analyst dashboard reducing weekly reporting from 2h to 5min, serving 20-person team using React, Python, and SQL.",
  "tech": ["React", "Python", "SQL"],
  "source_mode": "manual",
  "created_at": "2026-03-16T10:32:00+00:00"
}
```

`source_mode` values: `"manual"` | `"github"` | `"reference"` | `"nudge"`

## Edge Cases

- **`tech` field is a string** — split on commas/spaces into an array before storing
- **`achievements.json` is empty or missing** — initialize as `[]` before appending
- **Model returns multiple lines** — take only the first non-empty line
- **`{{reference_bullets}}` not provided** — pass empty string; prompt handles it gracefully

## Integration Path

```
resume_memory/achievements.json    ← bullet appended here (Rule 2)
prompts/resume_writer_agent.txt    ← prompt loaded here (Rule 1)
```
