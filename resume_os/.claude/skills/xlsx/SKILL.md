---
name: xlsx
description: Use this skill when the user asks to export resume data, achievements, or scorecards to Excel (.xlsx), mentions "spreadsheet export", "Excel output", or needs to generate a structured tabular view of resume_memory JSON data or evaluation scorecards for review or sharing.
version: 1.0.0
---

# XLSX Resume Data Export

This skill provides guidance for exporting Resume OS data to Excel format using `openpyxl`. Useful for reviewing accumulated achievements, comparing persona scores across resume versions, or sharing structured career data.

## Library

Use `openpyxl` (add to `backend/requirements.txt` as `openpyxl`).

```python
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill, Alignment
```

## Common Export Scenarios

### Export achievements to Excel

```python
import json
from pathlib import Path
from openpyxl import Workbook
from openpyxl.styles import Font

def export_achievements(output_path: str = "generated_resumes/achievements_export.xlsx"):
    data = json.loads(Path("resume_memory/achievements.json").read_text())

    wb = Workbook()
    ws = wb.active
    ws.title = "Achievements"

    # Header row
    headers = ["Title", "Impact", "Tech", "Scale", "Date"]
    for col, header in enumerate(headers, 1):
        cell = ws.cell(row=1, column=col, value=header)
        cell.font = Font(bold=True)

    # Data rows
    for row_idx, item in enumerate(data, 2):
        ws.cell(row=row_idx, column=1, value=item.get("title", ""))
        ws.cell(row=row_idx, column=2, value=item.get("impact", ""))
        ws.cell(row=row_idx, column=3, value=", ".join(item.get("tech", [])))
        ws.cell(row=row_idx, column=4, value=item.get("scale", ""))
        ws.cell(row=row_idx, column=5, value=item.get("date", ""))

    wb.save(output_path)
    return output_path
```

### Export scorecard comparison

```python
def export_scorecards(scorecard_dir: str = "scorecards", output_path: str = "generated_resumes/scorecard_comparison.xlsx"):
    wb = Workbook()
    ws = wb.active
    ws.title = "Scores"

    headers = ["Resume Version", "Persona", "Overall Score", "Top Improvement"]
    for col, h in enumerate(headers, 1):
        ws.cell(row=1, column=col, value=h).font = Font(bold=True)

    row = 2
    for sc_file in Path(scorecard_dir).glob("*.json"):
        sc = json.loads(sc_file.read_text())
        ws.cell(row=row, column=1, value=sc_file.stem)
        ws.cell(row=row, column=2, value=sc.get("persona", ""))
        ws.cell(row=row, column=3, value=sc.get("overall_score", ""))
        ws.cell(row=row, column=4, value=sc.get("top_improvement", ""))
        row += 1

    wb.save(output_path)
    return output_path
```

## Auto-width Columns

```python
for col in ws.columns:
    max_len = max(len(str(cell.value or "")) for cell in col)
    ws.column_dimensions[col[0].column_letter].width = min(max_len + 4, 60)
```

## Rules

- Save Excel exports to `generated_resumes/` — never overwrite source JSON files
- Always write JSON to disk first (Rule 2 of CLAUDE.md), then produce the Excel as a secondary export
