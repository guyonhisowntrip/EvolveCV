---
name: docx
description: Use this skill when the user asks to generate, write, or export a resume as a Word document (.docx), mentions "Word format", "docx output", "generate resume file", or needs to produce a formatted resume document from resume_memory JSON data and a template. Also applies when writing backend code for the Resume Builder Agent that outputs to generated_resumes/.
---

# DOCX Resume Generation

This skill provides guidance for generating `.docx` resume files from structured JSON data using `python-docx`. It applies to the Resume OS backend, specifically the Resume Builder Agent that produces files into `generated_resumes/`.

## Library

Use `python-docx` (add to `backend/requirements.txt` as `python-docx`).

```python
from docx import Document
from docx.shared import Pt, Inches, RGBColor
from docx.enum.text import WD_ALIGN_PARAGRAPH
```

## Standard Generation Pattern

```python
import json
from docx import Document
from docx.shared import Pt, Inches
from pathlib import Path

def generate_resume_docx(template_path: str, output_path: str):
    # Load memory
    achievements = json.loads(Path("resume_memory/achievements.json").read_text())
    projects     = json.loads(Path("resume_memory/projects.json").read_text())
    skills       = json.loads(Path("resume_memory/skills.json").read_text())

    # Load template or create fresh document
    doc = Document(template_path) if Path(template_path).exists() else Document()

    # Write sections, then save
    doc.save(output_path)  # e.g. generated_resumes/resume_v3.docx
```

## Key python-docx Operations

### Adding a section heading
```python
doc.add_heading("Experience", level=1)
```

### Adding a bullet
```python
p = doc.add_paragraph(style="List Bullet")
p.add_run("Built LangGraph evaluation pipeline reducing manual review by 80%.")
```

### Styling a run
```python
run = p.add_run("Key term")
run.bold = True
run.font.size = Pt(11)
```

### Setting page margins
```python
from docx.shared import Inches
section = doc.sections[0]
section.top_margin = Inches(0.75)
section.left_margin = Inches(0.75)
```

## Resume OS Integration Rules

- Always read source data from `resume_memory/*.json` — never hardcode content
- Save output to `generated_resumes/resume_v{n}.docx` before returning
- Use the matching template from `templates/` if one exists for the target role
- Log the output filename to `scorecards/` metadata so persona evaluation can reference it

## Template-Driven Multi-Output Pattern

Scan `templates/` for all `.docx` files and produce **one output per template**. Output naming: `resume_{template_stem}_v{N}.docx`.

```python
templates_dir = ROOT / "templates"
template_files = sorted(templates_dir.glob("*.docx")) if templates_dir.exists() else []
if not template_files:
    template_files = [None]   # fallback: blank Document()

output_paths = []
for template_path in template_files:
    doc = Document(str(template_path)) if template_path else Document()
    if template_path:
        _clear_body(doc)    # wipe content, keep styles + sectPr
    _build_content(doc)     # fill using template's named styles
    stem = template_path.stem if template_path else "default"
    version = _next_version_number(stem)
    out = ROOT / "generated_resumes" / f"resume_{stem}_v{version}.docx"
    doc.save(str(out))
    output_paths.append(str(out))
```

### Body-clear helper

```python
from docx.oxml.ns import qn

def _clear_body(doc):
    """Remove all paragraphs/tables from a template, preserving styles and page settings."""
    body = doc.element.body
    for child in list(body):
        if child.tag != qn("w:sectPr"):   # preserve margin/page settings
            body.remove(child)
```

### Style mapping (template styles → resume fields)

| Resume element | Preferred style | Fallback |
|----------------|----------------|---------|
| Candidate name | `Title` | `add_heading(level=1)` |
| Section headings | `Heading 1` | Bold paragraph |
| Company name | `Heading 2` | Bold paragraph |
| Job title | `Heading 3` | Italic paragraph |
| Bullet points | `List Paragraph` | `List Bullet` |

### Version numbering per template

```python
def _next_version_number(stem: str) -> int:
    existing = list((ROOT / "generated_resumes").glob(f"resume_{stem}_v*.docx"))
    nums = [int(m.group(1)) for f in existing if (m := re.search(r"v(\d+)\.docx$", f.name))]
    return max(nums) + 1 if nums else 1
```

Adding a new template to `templates/` automatically produces a new output file on the next pipeline run — no code changes needed.
