from agents.pipeline import run_pipeline

# ── Step 0 (optional, run once) ───────────────────────────────────────────────
# Scans reference_resumes/ for ALL PDFs and processes each one.
# Context pairing rules (checked in order per PDF):
#   1. {pdf_stem}_context.txt  — paired context for that specific PDF
#   2. reference_context.txt   — shared fallback for all PDFs in the folder
#   3. (empty)                 — no context; agent picks the 5 strongest bullets
#
# Results are merged into resume_memory/reference_patterns.json.
# Re-running updates existing entries instead of duplicating.
#
# Uncomment to run:
from agents.pipeline import extract_all_reference_resumes
results = extract_all_reference_resumes()
print(f"Extracted from {len(results)} reference resume(s).")

# ── Step 1 — run the full pipeline with a new work update ─────────────────────
result = run_pipeline(
    "I built an automated youtube search for comments. User type in the topic and the application gives the top videos based on spike score and then look at comments to define what the user wants"
)
print("resume_paths:", result.get("resume_paths"))
print("checklist_path:", result.get("checklist_path"))
print("scorecard_path:", result.get("scorecard_path"))
print("decision:", result.get("decision"))
print("error:", result.get("error"))
