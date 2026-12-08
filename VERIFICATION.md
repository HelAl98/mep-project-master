# Verification - 2026-12-08

## Executed

- Master tests: 61 passed. Document Registry tests: 66 passed. Synthetic data only.
- The route starts from a Python without the document libraries (handover to the Codex runtime), Windows only.
- Air-conditioning trial (synthetic): 17 lines classified as expected; the 5 planted conflicts between BOQ,
  schedule and electrical list were found.
- A copy of one real tender (372 files: 104 .doc, 14 .xls, 2 .xlsx, 196 DWG and others). Originals compared by SHA-256
  before and after: unchanged. First run 1 min 42 s, unchanged second run 9 s with nothing re-read; about 5 KB of output.
  Supplier schedules for plumbing, fire and medical gas were read against the BOQs; one Word specification and
  one Excel schedule were rendered in Office and looked at.
- The 100-page specification test: 15.7 s first run, 0.5 s second run, 7 MB database.

## Not verified

- HVAC equipment in that tender exists only in DWG, so HVAC quantities and conflicts were not exercised on real data.
- No independent engineer checked every line. One tender does not represent every office's layouts.
- macOS/Linux, Office versions other than the one installed, encrypted files, OCR and DWG.
- The older stage-by-stage workflows and native specialist dispatch were not rerun.
