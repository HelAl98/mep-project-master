# Mechanical procurement reference

Read this only when the short instructions in SKILL.md are not enough.

## What is stored and what it costs

One SQLite database per project (`<project>-mep/state/engineering.sqlite`), shared with the older workflows. It holds item rows, specification clauses, drawing tags and page text, each with file, page/sheet and row, plus append-only decisions. Words, boxes and duplicate text are not stored. Items and conflicts are computed from this evidence on every call, so nothing needs re-reading. An unchanged file is never parsed twice; changing a file, its mapping or the reading code re-reads only what is affected.

`--show full` returns the complete view and can be very large. Do not use it in conversation.

## How files are understood

- **Role** (boq, schedule, specification, electrical, bms, drawing, datasheet): from the file name, then registered metadata, then its folder. Override with `roles`.
- **Old Word/Excel** (.doc, .xls, .xlsb, .rtf): Word/Excel opens a temporary copy, hidden, with macros off, and saves a readable copy in `state/converted`. Delete a `.error` file there to retry one.
- **Discipline**: a folder or file called HVAC / Plumbing / Fire / Medical gas / Electrical keeps its specifications to that discipline; BOQs inside an electrical folder are only compared. A section number printed in a BOQ heading, such as `(15310)`, selects that section.
- **Tables**: merged and multi-row headings, unit rows, several tables per sheet, sideways schedules, BOQ headings and parent descriptions, tag ranges. A column named Unit/Type/Equipment/No. is settled by its contents. Price columns are never stored as facts. Formulas use Excel's saved result; an uncalculated formula is reported.
- **Category**: from the description, then the tag prefix, then the headings above the row. All names, tag prefixes, columns, units and specification numbers are data in `assets/config/equipment-catalog.json`; add an office's own wording there.
- **Same machine**: the same tag after normalizing (`AHU-01` = `AHU 1`). `AHU-01-SF` in an electrical list is a part of `AHU-01`. Rows without a tag stay separate lines. If the same tag exists in two buildings and every row names its building, they are separate items.
- **Electrical/BMS** rows are only compared; they never become purchase items.
- **Specifications**: the whole section(s) whose number or title is about the category, matching articles in mixed sections, and the general sections (common requirements, submittals, warranty, motors...). Sections nothing uses are listed in Internal Review.

## Finding kinds

| Kind | Meaning | Blocks issue |
|---|---|---|
| conflict | Files give different values (3% tolerance on capacities/flows, units converted) | yes |
| missing / unit | Quantity or a key value, or its unit, is not written; or pipe/duct is counted in pieces | yes for key values |
| specification_only | A discipline has specifications but no readable BOQ or schedule | no |
| stale | The sources of an earlier decision changed | yes |
| difference | Worded differently | no |
| double_count | BOQ lines without tags and tagged schedule units may be the same machines | yes |
| duplicate_files | Two files list mostly the same items (old revision?) | yes |
| no_specification | No section found for an equipment type | yes, until `--field specifications --not-required` |

No finding does not mean the design is free of conflicts; it means none was found in what was read.

## Options: `procurement configure --request FILE.json`

```json
{
  "roles": {"Docs/list.xlsx": "electrical"},
  "exclude_files": ["Old/BOQ rev0.xlsx"],
  "accepted_checks": ["check id from --show checks"],
  "identity_fields": ["building", "service"],
  "mappings": {"Docs/odd.xlsx": {"Sheet1": {"header_row": 4, "columns": {"Alpha": "description", "Gamma": "quantity"}, "units": {"airflow": "L/s"}, "constants": {"service": "CHW"}}}},
  "specification_rules": [{"items": {"categories": ["pump"]}, "requirements": {"sections": ["^23 21"]}}]
}
```

Each option replaces its previous value. Paths are relative to the project folder exactly as shown by `--show files`. Inspect the actual sheet before writing a mapping. `accepted_checks` needs the user's agreement.

A value written in a clause can be attached with `procurement interpret --request FILE.json` (`item_id`, `record_id`, `excerpt`, `basis`, `fields`). The value must literally occur in the excerpt; it stays a candidate until the user chooses it.

## Decisions

A decision applies to one field and remembers the values it was based on. Editing unrelated rows does not cancel it; changing one of those values does. A category-wide answer fills only what is open and never overwrites values the files agree on. Never invent the user's words, name or approval. These are recorded choices, not engineering certification.

## Output files

A file is rewritten only when its content changes. The previous version, including anything the user edited, moves to `outputs/Archive/<date>`. If a file is open in Excel, the new version is saved beside it. The supplier copy never contains conflicts, other file names, project prices or decisions.

Before telling the user a package is ready to send, open the actual Excel and Word and look at them.

## Tests

`python -X utf8 -B -m unittest discover -s scripts/tests` - synthetic data only; needs the libraries in requirements.txt and reportlab.
