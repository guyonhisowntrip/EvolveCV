---
name: skill-creator
description: Use this skill when the user asks to create a new skill for this project, add a custom slash command capability, scaffold a new .claude/skills/ entry, or says "make a skill for X", "add a skill that does Y", or "create a custom skill". Provides the exact file structure, frontmatter format, and writing guidelines for Resume OS skills.
version: 1.0.0
---

# Skill Creator — Resume OS

This skill guides the creation of new skills inside `resume_os/.claude/skills/`. Follow this process exactly to produce a working, well-scoped skill.

## File Structure

Every skill is a directory with a single required file:

```
.claude/skills/
└── your-skill-name/
    └── SKILL.md          ← required
```

Optional supporting files:

```
└── your-skill-name/
    ├── SKILL.md
    └── references/       ← optional reference docs loaded by the skill
        └── patterns.md
```

## SKILL.md Frontmatter

```yaml
---
name: your-skill-name           # matches directory name, lowercase-hyphens
description: Use this skill when the user asks to "exact phrase", mentions "keyword",
             or needs to accomplish "task". Triggers automatically based on context.
version: 1.0.0
---
```

**The `description` field is the trigger.** Write it to match the exact phrases and contexts where this skill should auto-activate. Include 2–4 quoted trigger phrases.

## Skill Body Guidelines

Structure the body as:

1. **One-line purpose statement** — what this skill enables
2. **Library / tool** — what Python package or tool is involved (if any)
3. **Standard pattern** — the canonical code block or workflow to follow
4. **Resume OS integration rules** — how outputs connect to the file system (JSON files, designated folders)
5. **Edge cases** — what to do when inputs are missing or malformed

## Resume OS Skill Checklist

Before saving a new skill, verify:

- [ ] Skill name matches directory name exactly
- [ ] Description includes at least 2 quoted trigger phrases
- [ ] Body references the correct source/output paths from CLAUDE.md architecture
- [ ] Any file writes follow Rule 2: write to disk before returning
- [ ] Any prompt usage follows Rule 1: read from `/prompts/`, never hardcode

## Example — Minimal Skill

```markdown
---
name: json-initializer
description: Use this skill when the user asks to "initialize memory files", "reset JSON files",
             or "create empty resume_memory structure". Scaffolds empty JSON arrays in resume_memory/.
version: 1.0.0
---

# JSON Memory Initializer

Writes empty `[]` arrays to all resume_memory JSON files so agents have valid targets on first run.

## Pattern

\`\`\`python
import json
from pathlib import Path

FILES = [
    "resume_memory/achievements.json",
    "resume_memory/projects.json",
    "resume_memory/skills.json",
    "resume_memory/reference_patterns.json",
]

for f in FILES:
    path = Path(f)
    if not path.exists() or path.stat().st_size == 0:
        path.write_text("[]")
\`\`\`
```
