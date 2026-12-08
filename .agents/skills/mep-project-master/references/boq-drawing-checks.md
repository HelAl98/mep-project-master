# Checking a BOQ length against a drawing

Optional. The check is prepared from actual evidence and passed as `quantity_checks`
with `procurement configure --request FILE.json`, then `procurement run`. Results appear
in Internal Review and never change the BOQ value.

## Supported geometry route

Direct native DWG conversion/measurement is **not verified or implemented here**.
The executable export route reads actual **UTF-8 ASCII DXF**, preserving original
entity group pairs and handles in the existing core `records` table through ETL.
It measures only model-space horizontal or vertical **LINE centerlines**. Binary
DXF, curves/polylines, nested blocks/Xrefs, sloped 3D lines and valve/fitting symbol
counts are unsupported. Unsupported selected entities make coverage partial or
unable to verify; merely extracting an entity is not measurement success.

Every configured check starts from one current BOQ quantity row. Its `scope` must
match the row's explicit `Scope` column or mapping `quantity_basis`. Identity must
include exact recorded service and size, with an evidence rationale. The selected
drawing hash, revision/title handle, scope, identity and layer must match. A
separate calibration LINE is checked against an exact cited length label; it never
contributes to measured quantity. Header `$INSUNITS`, declared units and calibration
must agree at **1:1 model scale**. The code never rescales geometry to fit the BOQ.

Example shape (replace all identifiers and bases with actual reviewed evidence):

```json
{
  "quantity_tolerances": {"pipe": {"relative": 0.10, "absolute": 0}},
  "quantity_checks": [{
    "id": "boq-line-2", "item_type": "pipe",
    "boq": {"file": "BOQ.xlsx", "sheet": "BOQ", "row": 2},
    "scope": "Level 1", "identity": {"service": "CHW", "size": "DN25"},
    "identity_basis": "Exact BOQ attributes and checked source-layer assignment",
    "coverage": {"complete": true, "missing": [], "basis": "Checked scope and all applicable drops/views"},
    "drawings": [{
      "file": "mechanical_R1.dxf", "sha256": "ACTUAL_64_CHARACTER_SHA256",
      "revision": "R1", "revision_handle": "A2", "revision_basis": "Checked applicable title revision",
      "scope": "Level 1", "identity": {"service": "CHW", "size": "DN25"},
      "identity_basis": "Checked geometry on the identified item layer",
      "layer": "CHW_DN25", "handles": ["B1"], "units": "mm", "scale": 1,
      "calibration": {"handle": "A0", "length": 1000, "unit": "mm",
                      "label_handle": "A1", "label": "CALIBRATION 1000 mm"},
      "risers_verified": false
    }]
  }]
}
```

The selected revision title must contain `REVISION: <revision>`. The calibration
label must preserve the exact recorded length and unit. These are documented checks
of the supplied export, not authentication of the designer or contractual approval.
Do not invent missing labels, calibration, scope or complete coverage.

Positive collinear overlap/reversed duplicates are excluded and downgrade coverage;
potential duplicate views are never summed into a full-scope conclusion. Separate
horizontal and explicitly verified vertical lengths are retained. Incomplete drops,
unreadable drawings, unknown units, stale hashes, mismatched identities/scopes and
unsupported selections remain explicit limitations.

The result stores original BOQ quantity, measured portion, unit, horizontal/riser
components, full-scope difference (null if partial), source handles/hashes/revision,
calibration, coverage and status separately. The BOQ is never overwritten. Statuses:
`close_within_review_tolerance`, `material_discrepancy`, `partial_check`,
`unable_to_verify`. Allowance is `max(absolute, abs(BOQ) * relative)`; absolute is in
the BOQ unit. Default relative tolerance is 10%, configurable by item type or the
project's `default` entry. This is a screening threshold, not engineering acceptance.

Results are appended to the existing `master_operator_events`; geometry remains in
core evidence, not a second database. Exact plan/source/code/tolerance fingerprints
reuse measurements. A changed quantity-check basis invalidates its field choice.
