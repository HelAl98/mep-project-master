# MEP Project Master

Reads a mechanical project folder (BOQ, equipment schedules, specifications, electrical
and BMS lists), stores the evidence once in SQLite, finds conflicts between the files and
prepares a supplier package per equipment type: an Excel schedule and a Word specification.
Works in Claude Code and Codex, in Arabic and English.

One master skill, 15 supporting skills and six optional Codex role definitions.

## Start

Ask in the chat, for example:

> Review the project in D:\Projects\X and prepare the air conditioning packages.
>
> راجع المشروع اللي في الفولدر ده وجهز التكييفات بالمواصفات بتاعتها.

The answer lists what was prepared, the conflicts, the missing data and every file that was
not read. Files are written beside the project in `<project>-mep/outputs`:

- `Packages/<type>/` - the supplier copy.
- `Internal Review.xlsx` - conflicts, missing data, checks and sources; not for suppliers.
- `For Issue/` - only after the user explicitly confirms a type.

## Install

Back up any existing versions, then copy the 16 folders under `.agents/skills/` to
`~/.agents/skills/` (Codex) and link or copy them to `~/.claude/skills/` (Claude Code).

Python 3.11+ with `requirements.txt`. If the Python that starts the script lacks these
libraries, it looks for one that has them: the `MEP_PYTHON` variable, `~/.mep-runtime/venv`,
then the Codex runtime. Nothing is downloaded automatically.

Do not copy this repository's `.codex/config.toml` over a personal global config.

## Tests

```sh
python -X utf8 -B -m unittest discover -s .agents/skills/mep-project-master/scripts/tests
cd .agents/skills/mep-document-registry && python -X utf8 -B -m unittest discover -s tests
```

Synthetic data only. See [VERIFICATION](VERIFICATION.md).

## Limits

- DWG is not read. Export to PDF, or to ASCII DXF for a length check. Scanned pages are not read.
  Old .doc/.xls files need Word/Excel on the same Windows computer. Anything not read is reported.
- Drawings give equipment tags, not quantities.
- Rows without a tag are not merged across files.
- No conflict found means none was found in what was read; it is not design certification.
- No supplier messaging, offers or pricing yet.

Read [NOTICE](NOTICE.md) before redistribution. No project data belongs in this repository.
