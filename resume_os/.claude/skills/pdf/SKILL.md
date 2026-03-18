---
name: pdf
description: Use this skill when the user asks to read, parse, or extract text from a PDF file — including the base resume in base_resume/, reference resumes in reference_resumes/, or job description PDFs. Also applies when writing backend code to extract text from PDFs for use by any agent in the Resume OS pipeline.
version: 1.0.0
---

# PDF Text Extraction

This skill provides guidance for extracting text from PDF files in the Resume OS project. Two locations require PDF parsing: `base_resume/` (the user's own resume) and `reference_resumes/` (senior/reference resumes to borrow from).

## Library

Use `pymupdf` (add to `backend/requirements.txt` as `pymupdf`). It is faster and more accurate than `pdfplumber` or `PyPDF2` for resume layouts.

```python
import fitz  # pymupdf
```

## Standard Extraction Pattern

```python
import fitz
from pathlib import Path

def extract_pdf_text(pdf_path: str) -> str:
    doc = fitz.open(pdf_path)
    pages = []
    for page in doc:
        pages.append(page.get_text("text"))
    doc.close()
    return "\n\n".join(pages).strip()
```

## Resume OS Usage by Agent

### Base resume parsing (Resume Builder Agent)
```python
base_text = extract_pdf_text("base_resume/resume_2021.pdf")
# Pass as context to resume_writer_agent
```

### Reference resume parsing (Reference Extractor Agent)
```python
import os

def load_reference_pair(folder: str = "reference_resumes") -> list[dict]:
    """Find all PDF + companion context .txt pairs."""
    pairs = []
    for pdf_file in Path(folder).glob("*.pdf"):
        ctx_file = pdf_file.with_suffix("").with_name(pdf_file.stem + "_context.txt")
        context = ctx_file.read_text() if ctx_file.exists() else ""
        pairs.append({
            "source_file": pdf_file.name,
            "resume_text": extract_pdf_text(str(pdf_file)),
            "context_note": context,
        })
    return pairs
```

## Handling Multi-Column Layouts

Resumes often use two-column layouts. Use `"dict"` mode for block-level extraction if plain text is garbled:

```python
def extract_pdf_blocks(pdf_path: str) -> str:
    doc = fitz.open(pdf_path)
    text_blocks = []
    for page in doc:
        blocks = page.get_text("dict")["blocks"]
        for b in blocks:
            if b["type"] == 0:  # text block
                for line in b["lines"]:
                    line_text = " ".join(s["text"] for s in line["spans"])
                    text_blocks.append(line_text)
    doc.close()
    return "\n".join(text_blocks)
```

## Rules

- Never modify the source PDF — read only
- After extracting, pass text as `{{reference_resume_text}}` or `{{base_resume_text}}` to the appropriate agent prompt
- If extraction produces garbled text (common in two-column resumes), fall back to block-level extraction above
