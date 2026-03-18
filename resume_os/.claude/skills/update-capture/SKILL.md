---
name: update-capture
description: Use this skill when the user says "I did something at work", "log an update", "capture my work", "add a new achievement", "I shipped X", "I built Y", uploads a document with work context, or provides any combination of text and file describing recent work. Detects input mode automatically and routes to the correct capture path before running the pipeline.
---

# Update Capture — Resume OS

Captures work updates via 3 input modes and produces a normalized `structured_update` object that feeds the classifier and writer pipeline. **Mode detection happens first — before any questions are asked.**

---

## Mode Detection (always first)

```python
def detect_mode(text: str | None, file_path: str | None) -> str:
    has_text = bool(text and text.strip())
    has_file = bool(file_path and file_path.strip())
    if has_text and not has_file:
        return "A"   # text only
    if has_file and not has_text:
        return "B"   # file only
    if has_text and has_file:
        return "C"   # text + file
    raise ValueError("No input provided — must supply text, file, or both.")
```

---

## Mode A — Text Only

**Input:** plain text description of work done.
**Action:** ask exactly 5 structured questions before assembling the update.

```python
MODE_A_QUESTIONS = [
    "1. What exactly did you build or deliver? (be specific about the artifact)",
    "2. What problem did it solve, and for whom?",
    "3. What was the scale or impact — users, time saved, error rate, revenue, % improvement?",
    "4. What was your tech stack? (list every tool, language, framework, or service involved)",
    "5. What was your ownership level? (built it alone / led a team of N / contributed to a larger effort)",
    "6. Which company or organisation was this at?",
    "7. What was your job title / role at the time?",
    "8. What time period was this? (e.g. Jan 2024 – Jun 2024)",
]

def handle_mode_a(text: str) -> list[str]:
    """Return the 5 questions. Answers come back in the next turn."""
    return MODE_A_QUESTIONS
```

**Pipeline:**
```
text input
    ↓
ask 5 questions → collect answers
    ↓
assemble_structured_update(mode="A", text=text, answers=answers)
```

---

## Mode B — File + Extraction Instruction

**Input:** a document (PDF, DOCX, or text file) + a natural-language instruction describing what to extract.
**Action:** extract content from the document first, then ask only gap questions.

```python
import fitz  # pymupdf — for PDF
from docx import Document  # python-docx — for DOCX

def extract_from_doc(filepath: str, instruction: str, client) -> str:
    """Extract relevant content from document using the instruction as a filter."""
    ext = filepath.lower().rsplit(".", 1)[-1]

    if ext == "pdf":
        doc = fitz.open(filepath)
        raw_text = "\n\n".join(page.get_text("text") for page in doc)
        doc.close()
    elif ext in ("docx", "doc"):
        doc = Document(filepath)
        raw_text = "\n".join(p.text for p in doc.paragraphs if p.text.strip())
    elif ext == "txt":
        raw_text = open(filepath, encoding="utf-8").read()
    else:
        raise ValueError(f"Unsupported file type: .{ext}")

    # Use Claude to extract only what the instruction asks for
    response = client.messages.create(
        model="claude-opus-4-6",
        max_tokens=800,
        system=(
            "You are a document content extractor. "
            "Extract only the content that matches the instruction below. "
            "Return only the relevant passages — no commentary, no formatting."
        ),
        messages=[{
            "role": "user",
            "content": f"Instruction: {instruction}\n\nDocument:\n{raw_text}"
        }]
    )
    return response.content[0].text.strip()

MODE_B_GAP_QUESTIONS = [
    "What was YOUR specific contribution vs what the document describes?",
    "What was your ownership level? (built alone / led team of N / contributed to)",
]

def handle_mode_b(filepath: str, instruction: str, client) -> dict:
    extracted = extract_from_doc(filepath, instruction, client)
    return {
        "extracted_content": extracted,
        "gap_questions": MODE_B_GAP_QUESTIONS,
    }
```

**Pipeline:**
```
file + instruction
    ↓
extract_from_doc(filepath, instruction)  →  extracted_content
    ↓
ask gap questions (contribution + ownership minimum)
    ↓
assemble_structured_update(mode="B", extracted=extracted_content, answers=gap_answers, source_doc_path=filepath)
```

---

## Mode C — Text + File (Merge)

**Input:** a document (technical depth) + user-supplied text (ownership framing, context).
**Action:** merge both sources, then ask only what is still missing after the merge.

```python
def handle_mode_c(text: str, filepath: str, instruction: str | None, client) -> dict:
    # Extract doc content (use generic instruction if none given)
    doc_instruction = instruction or "Extract all technical work, projects, and achievements."
    extracted = extract_from_doc(filepath, doc_instruction, client)

    # Identify gaps: what the merged content still does not answer
    merge_check_prompt = (
        "You are reviewing a merged work update for completeness. "
        "A user provided:\n"
        f"TEXT CONTEXT: {text}\n\n"
        f"DOCUMENT CONTENT: {extracted}\n\n"
        "Identify ONLY the fields still missing or unclear from this list: "
        "what_was_built, problem_solved, my_ownership, scale_and_impact, technologies. "
        "Return a JSON object: {\"missing_fields\": [\"field1\", ...], \"gap_questions\": [\"question1\", ...]}"
    )
    response = client.messages.create(
        model="claude-opus-4-6",
        max_tokens=300,
        system=merge_check_prompt,
        messages=[{"role": "user", "content": "What is missing?"}]
    )

    import json
    gaps = json.loads(response.content[0].text.strip())
    return {
        "text_context": text,
        "extracted_content": extracted,
        "gap_questions": gaps.get("gap_questions", []),
        "missing_fields": gaps.get("missing_fields", []),
    }
```

**Pipeline:**
```
text + file
    ↓
extract_from_doc(filepath, instruction)
    ↓
merge text_context + extracted_content
    ↓
identify gaps → ask only missing questions
    ↓
assemble_structured_update(mode="C", text=text, extracted=extracted, answers=gap_answers, source_doc_path=filepath)
```

---

## Shared Output Schema — `structured_update`

All 3 modes produce this exact schema before writing to disk:

```python
from datetime import date

def assemble_structured_update(
    mode: str,
    what_was_built: str,
    problem_solved: str,
    my_ownership: str,
    scale_and_impact: str,
    technologies: list[str],
    company: str = "",
    role_at_time: str = "",
    time_frame: str = "",
    source_doc_path: str | None = None,
) -> dict:
    return {
        "what_was_built":   what_was_built,
        "problem_solved":   problem_solved,
        "my_ownership":     my_ownership,
        "scale_and_impact": scale_and_impact,
        "technologies":     technologies,
        "company":          company,            # org where this work was done
        "role_at_time":     role_at_time,       # job title at the time
        "time_frame":       time_frame,         # e.g. "Jan 2024 – Jun 2024"
        "source_mode":      mode,               # "A", "B", or "C"
        "source_doc_path":  source_doc_path,    # None for Mode A
    }
```

### Schema field definitions

| Field | Type | Required | Source |
|---|---|---|---|
| `what_was_built` | string | yes | Q1 (A) / extracted (B) / merged (C) |
| `problem_solved` | string | yes | Q2 (A) / gap answer (B/C) |
| `my_ownership` | string | yes | Q5 (A) / gap question (B/C) always asked |
| `scale_and_impact` | string | yes | Q3 (A) / extracted or gap (B/C) |
| `technologies` | array | yes | Q4 (A) / extracted or gap (B/C) |
| `company` | string | no | Q6 (A) / extracted (B/C) — `""` if unknown |
| `role_at_time` | string | no | Q7 (A) / extracted (B/C) — `""` if unknown |
| `time_frame` | string | no | Q8 (A) / extracted (B/C) — `""` if unknown |
| `source_mode` | `"A"/"B"/"C"` | yes | set by detect_mode() |
| `source_doc_path` | string\|null | no | filepath for B/C, null for A |

---

## Prompt Loading (Rule 1)

All downstream agents called by this skill must load their prompts from `/prompts/` at runtime — never hardcoded:

```python
def load_prompt(name: str) -> str:
    # Rule 1 — read from prompts/ at runtime, never hardcode
    return Path(f"prompts/{name}").read_text(encoding="utf-8")

# Used by classify() and write_and_store():
# load_prompt("resume_classifier_agent.txt")
# load_prompt("resume_writer_agent.txt")
# load_prompt("update_question_agent.txt")
```

---

## Write to Disk (Rule 2)

```python
def save_structured_update(record: dict) -> dict:
    path = Path("updates/structured_updates.json")
    data = json.loads(path.read_text(encoding="utf-8")) if path.stat().st_size > 0 else []
    data.append(record)
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")  # Rule 2: write before return
    return record
```

---

## Full Pipeline (all modes converge here)

```
detect_mode(text, file_path)
        ↓
Mode A → ask 5 questions
Mode B → extract_from_doc → ask gap questions
Mode C → extract + merge → ask gap questions
        ↓
assemble_structured_update(...)
        ↓
save_structured_update(record)          → updates/structured_updates.json
        ↓
resume_classifier_agent                 → ADD_TO_RESUME | STORE_AS_CONTEXT
        ↓  (if ADD_TO_RESUME)
resume_writer_agent                     → single bullet
        ↓
resume_memory/achievements.json
```

---

## FastAPI Route Shape

```python
from pydantic import BaseModel

class CapturePayload(BaseModel):
    text: str | None = None
    file_path: str | None = None
    instruction: str | None = None
    answers: dict | None = None   # populated on second turn after questions returned

@app.post("/capture-update")
async def capture_update(payload: CapturePayload):
    mode = detect_mode(payload.text, payload.file_path)

    if mode == "A":
        return {"mode": "A", "questions": handle_mode_a(payload.text)}

    if mode == "B":
        result = handle_mode_b(payload.file_path, payload.instruction or "", client)
        return {"mode": "B", **result}

    if mode == "C":
        result = handle_mode_c(payload.text, payload.file_path, payload.instruction, client)
        return {"mode": "C", **result}

@app.post("/finalize-update")
async def finalize_update(payload: CapturePayload):
    answers = payload.answers or {}
    record = assemble_structured_update(
        mode           = answers.get("source_mode", "A"),
        what_was_built = answers.get("what_was_built", ""),
        problem_solved = answers.get("problem_solved", ""),
        my_ownership   = answers.get("my_ownership", ""),
        scale_and_impact = answers.get("scale_and_impact", ""),
        technologies   = answers.get("technologies", []),
        source_doc_path = answers.get("source_doc_path"),
    )
    saved = save_structured_update(record)
    decision = classify(saved, client)
    if decision == "ADD_TO_RESUME":
        bullet = write_and_store(saved, "", client)
        return {"decision": decision, "bullet": bullet}
    return {"decision": decision}
```

---

## Edge Cases

- **Mode B/C: unsupported file type** — raise `ValueError` with the extension before any extraction
- **Mode B: doc answers everything** — gap_questions list will be empty; still always ask contribution + ownership
- **Mode C: text contradicts doc** — text context (user's framing) wins on ownership and contribution; doc wins on technical detail
- **`technologies` is a string** — split on commas before storing: `[t.strip() for t in tech_str.split(",")]`
- **All JSON files empty on first run** — initialize as `[]` before appending
