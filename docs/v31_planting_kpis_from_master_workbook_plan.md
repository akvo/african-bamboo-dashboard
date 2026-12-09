# v31: Planting & carbon KPIs from the AB master workbook

> **Purpose**: Replace the three-file heuristic reader behind the Planting &
> carbon KPIs with a single-workbook reader that follows AB's data-interface
> contract — read `AB_Akvo_Master_Data.xlsx` by named table, validate per the
> spec, and rebuild `frontend/src/data/planting.json`. Routine data updates
> need no code change.

---

## Feature: Dynamic Planting & carbon metrics from one master workbook

**Task ID**: [#66](https://github.com/akvo/african-bamboo-dashboard/issues/66) (follows [#61](https://github.com/akvo/african-bamboo-dashboard/issues/61) Planting & carbon tab)
**Author**: Iwan Firmawan
**Date**: 2026-12-08
**Status**: Implemented — in review, review feedback addressed ([PR #67](https://github.com/akvo/african-bamboo-dashboard/pull/67))

---

## 1. Context

The Planting & carbon KPIs are built by
[`build_planting_kpis.py`](../backend/api/v1/v1_planting/management/commands/build_planting_kpis.py)
(shipped in [#64](https://github.com/akvo/african-bamboo-dashboard/pull/64)), which
stitches together AB's **raw source files** with fragile heuristics: misspelled
`seedling distrbution` sheets, farmer IDs typed with spaces / `O`-for-`0`, plot area
parsed from the `_NNha` part of file names, and `# to confirm with the client` TODOs.

AB has since produced the thing that makes that reader obsolete — a single cleaned
source of truth, **`AB_Akvo_Master_Data.xlsx`** (v1.0, 27 Nov 2026) — and a PDF,
**Akvo Data Interface Spec** (17 Nov 2026), that is the written agreement between the two
sides: AB keeps the file in a fixed shape; Akvo's script reads that shape without changes.

Inputs:

- `AB_Akvo_Master_Data.xlsx` — tabs `README`, `KPI_Check`, `Cohorts`, `Plantings`,
  `Survival_Visits`, `Carbon`, `Lists`, `Data_Dictionary`, `Data_Issues`. The script reads
  four Excel **named tables** (`tblCohorts`, `tblPlantings`, `tblSurvival`, `tblCarbon`) by
  table/column name; the other tabs are for AB and are ignored.
- The spec PDF — fixed file name, the four tables' columns and rules, the KPI calculations,
  and the file/row/warn validation tiers.

Constraints (from the spec and product):

- The script reads **only** this one file; it connects to no other system.
- Every refresh **replaces** `planting.json` whole; it is not additive.
- No KPI is read from a total typed by AB; all are recomputed.
- The workbook holds PII (farmer names, phones, GPS); the output is aggregate only.
- Cadence: run locally when AB emails a new file → review the `planting.json` diff →
  staging → prod, every 3–6 months.

## 2. Decisions

| Topic | Decision |
|---|---|
| Reader | `build_planting_kpis` command, reading the single master workbook, moved to its own app `api.v1.v1_planting` — out of `v1_odk` (these figures are not ODK data) (D2) |
| Validation strictness | Hard-drop a row only on a **KPI-relevant** column; PII / non-KPI blanks warn (D1) |
| Source file | Dropped under **`STORAGE_PATH`** (the persistent, already-gitignored storage volume); commit only `planting.json` (D3) |
| Output schema | **Unchanged**; values move: `monitored_plots` 264 → 266 and two species labels lose their parenthetical common name (D4, 1a) |
| Report | Dropped + flagged rows printed to stderr; stands in for the spec's "email back to AB" |
| Species names | The `Lists` tab's `display_name` **as written** — bare binomials (decision 1a); not hardcoded, no parenthetical common name |

**Why a management command in its own app (D2).** A management command (not a standalone
script) keeps the familiar invocation (`manage.py build_planting_kpis … > planting.json`) and
reuses the Django env the local dev already runs under `docker-compose`. It lives in a new
app `api.v1.v1_planting` rather than `v1_odk`, because the Planting & carbon figures are not
ODK/KoboToolbox data; the app carries only the command (no models, URLs or migrations), so a
future planting model or endpoint has a home. The command name is unchanged, so invocation is
unaffected by the move.

**Why KPI-relevant validation only (D1).** The spec's literal drop-list includes a
blank/out-of-list `gender`, but `gender` is PII the dashboard never shows, and 51 rows
(50 of the 100 provisional 2024 plots) have it blank. Enforcing it literally would silently
discard those plots (plots 799 → 748) and reject 51 rows on the first run. The spec's intent
("routine updates need no new work") is served by dropping only rows whose bad value would
corrupt a published KPI, and warning on the rest.

**Why the schema stays frozen (D4).** The master reproduces every current figure (see §7),
so freezing the shape keeps `planting-section.js` and its test untouched and makes the
commit a one-line data diff. The richer master data (per-cohort, woreda, GPS) is likely the
*next* step — the reader is structured so a per-cohort block is cheap to add — but no new
dashboard field ships here.

## 3. Data flow

```mermaid
flowchart LR
    AB[AB data owner\nupdates master workbook] -->|emails full file| F[AB_Akvo_Master_Data.xlsx\nunder STORAGE_PATH]
    F --> CMD[manage.py build_planting_kpis\nread · validate · compute]
    CMD -->|aggregate, no PII| J[planting.json\ncommitted]
    CMD -->|dropped + flagged rows| R[validation report\nstderr]
    J --> REV[review json diff → staging → prod]
    R --> REV
    R -.rejected rows.-> AB
```

## 4. Backend

A rewrite of the command, now at
[`backend/api/v1/v1_planting/management/commands/build_planting_kpis.py`](../backend/api/v1/v1_planting/management/commands/build_planting_kpis.py)
(new app `api.v1.v1_planting`, registered in `settings.INSTALLED_APPS`). Same command name,
same "print JSON to stdout" contract.

### 4.1 Invocation

```
# Reads AB_Akvo_Master_Data.xlsx from STORAGE_PATH. Write to a temp file
# and move it into place only on success, so a stopped run keeps the last
# good planting.json (never redirect straight onto it — the shell truncates
# it before the command runs). --baseline guards >25% KPI swings.
cp ../frontend/src/data/planting.json storage/planting.prev.json
python manage.py build_planting_kpis --baseline storage/planting.prev.json \
    > /tmp/planting.json && mv /tmp/planting.json ../frontend/src/data/planting.json

# Deliberately large change (e.g. a new cohort) — skip the swing guard:
python manage.py build_planting_kpis --allow-large-change > /tmp/planting.json

# QA with another file in STORAGE_PATH, or an absolute path:
python manage.py build_planting_kpis --storage-file AB_test.xlsx \
    --allow-large-change > /tmp/planting.json
```

By default the command loads `AB_Akvo_Master_Data.xlsx` from `STORAGE_PATH` (where the AB
data owner's emailed workbook is dropped). `--storage-file` names another file there, or an
absolute path, for local QA. The swing guard needs **either** `--baseline PATH` (the
committed `planting.json`, copied into `storage/` so the container can read it) **or**
`--allow-large-change`; without one it stops rather than publish an unchecked file. It opens
the file once with `openpyxl` (`data_only=True`, already a dependency), writes the JSON to
stdout, and writes the validation report to stderr so a redirected stdout stays pure JSON.

### 4.2 Reading the tables

- Locate each of the four tables by **Excel table name** (`tblCohorts`, `tblPlantings`,
  `tblSurvival`, `tblCarbon`) via `worksheet.tables`; fall back to the tab name if the
  workbook ever loses the table object. Never by sheet position or cell address.
- Resolve columns by **header name**; extra trailing columns are tolerated, a missing
  *required KPI column* is a file-level stop (§4.4).
- Species come from `Lists` (`species_code`, `display_name`, `column_suffix`) so a fifth
  species is data, not code.

### 4.3 KPI computation (per the spec)

| KPI | Calculation | `planting.json` field |
|---|---|---|
| Hectares | Σ `area_for_kpi_ha` in `tblCohorts` | `hectares` |
| Plots | Count of surviving `tblPlantings` rows | `plots` |
| Seedlings (per species) | Σ the four `seedlings_*` columns | `species[].seedlings` |
| Species list | Species with a positive seedling total | `species[]` |
| Survival rate (overall + per species) | Among `tblSurvival` where `include_in_kpi ≠ No`, keep the latest `date_monitoring` per `plot_id` (per `farmer_id` while `plot_id` blank); Σ`survived_all` ÷ Σ`planted_all` (per species from matching columns) | `survival_rate`, `species[].survival_rate` |
| Monitored plots | Count of kept visits | `monitored_plots` |
| Planting years | min / max `planting_year` in `tblCohorts` | `planting_years` |
| Monitored up to | max kept `date_monitoring` | `monitoring_up_to` |
| Carbon | `tblCarbon` row `VCU_EST_TOTAL`: `value`, `period_start`, `period_end` | `carbon.*` |

Rates round to one decimal, matching the current file. `dashboard_label` from `tblCarbon`
is read but not written (schema frozen); it is a candidate when the carbon card title is
made dynamic.

### 4.4 Validation (three tiers)

**File-level — stop, keep the last committed `planting.json`:**

- File missing or unreadable at the resolved path.
- A required table missing, or a required KPI column header missing or renamed.
- More than 10% of rows in any table fail row checks (a broken paste).
- A KPI changes more than 25% versus the `--baseline` `planting.json` (flag for a human).
  The run also stops if neither `--baseline` nor `--allow-large-change` is given, so the
  guard is never silently skipped.

**Row-level — drop the row, name it in the report** (KPI-relevant columns only, per D1):

- Duplicate key: `plot_id`, `visit_id`, `cohort_id`, `metric_id`.
- `cohort_id` in `tblPlantings` not in `tblCohorts`.
- Negative seedlings; `survived > planted`; `plot_size_ha` outside (0, 5]; carbon
  `value < 0`; a date in the future.
- A non-numeric value in a numeric KPI column (e.g. text `"1,000"`), so a bad paste is
  reported, never silently read as 0.
- Missing or invalid `date_monitoring` on an included (`include_in_kpi = Yes`) survival
  visit — it cannot take part in the "latest per plot" rule.
- `include_in_kpi` not `Yes`/`No`.

**Warn but keep the row:**

- `farmer_id`/`plot_id` in `tblSurvival` not matching `tblPlantings` (the 6 known IDs).
- `id_status = Provisional` (the 100 2024 plots).
- `plot_size_ha` blank where the cohort has a contracted area (the 350 known blanks).
- Blank/invalid PII or non-KPI column: `gender`, `age`, `phone`, `kebele`, `woreda`.
  *If a woreda breakdown later becomes a KPI, promote `woreda` to the drop tier.*

### 4.5 Report

To stderr, per run: run date, the published KPIs, and a line per dropped/flagged row with
table, key, column and reason. This is the reviewer's artifact (and what AB would be emailed
under the spec). Exit non-zero on a file-level stop so a scripted run fails loudly;
exit zero with warnings otherwise.

## 5. Frontend

**No component change.**
[`planting-section.js`](../frontend/src/components/planting-section.js) and
[`planting-section.test.js`](../frontend/__tests__/planting-section.test.js) already read the
frozen schema; the test mocks its own fixed figures and is unaffected. The only committed
change on the frontend side is the regenerated
[`planting.json`](../frontend/src/data/planting.json): `monitored_plots` becomes 266, and
the two parenthetical species labels become the bare binomials from `Lists`
("Yushania alpina (highland bamboo)" → "Yushania alpina", "Morus alba (mulberry)" →
"Morus alba") — the full diff is three lines.

Forward-looking (not in this change, per D4): the master carries per-cohort totals, woreda,
and GPS. When the client signs off on showing detail, add a `cohorts` block (and/or woreda
breakdown) to `planting.json` and a card to the component — the reader already has the rows.

## 6. Configuration

- The workbook lives under `STORAGE_PATH` (default `./storage`, a mounted persistent
  volume). `backend/storage/.gitignore` already ignores everything there (`*` + `!.gitignore`),
  so the PII-bearing source never enters git history and persists across runs/deploys — no
  new `.gitignore` rule needed.
- Nothing else; no new env var, no new dependency.

## 7. Data-quality findings

Verified by recomputing from the workbook on 2026-12-08:

- **The master reproduces the dashboard exactly** — seedlings 167,056 (Yushania 39,520 /
  Millettia 26,624 / Hagenia 26,624 / Morus 74,288), hectares 169.8, plots 799, survival
  90.9%. Row checks clean: no duplicate keys, no `survived > planted`, no future dates, no
  out-of-range sizes.
- **Only KPI that moves:** `monitored_plots` **264 → 266**. The 266 included survival
  visits all have distinct keys (latest `date_monitoring` per `plot_id`, per `farmer_id`
  while `plot_id` is blank). The old PR-#64 reader ran a `farmer_key()` that truncated each
  `farmer_id` to five digits; that collapsed two of the four six-digit IDs
  (`AB001196→AB00119`, `AB002551→AB00255`, `AB006088→AB00608`) onto other visits, under-
  counting to 264. The workbook's `farmer_id` column is already standardised (the spec's
  interface contract puts standardisation in the file, not the reader), so grouping on it
  as-is — 266 — is faithful to the spec, and the further truncation was a lossy guess. The
  four six-digit IDs are *not* silently merged; they fall out as **warnings** (below) for AB
  to reconcile. Overall rate still rounds to 90.9%. **266 is the figure to publish.**
- **New finding, absent from the workbook's Data_Issues tab:** 51 `tblPlantings` rows have a
  blank `gender` (50 in the 2024 cohort, 1 in 100 ha). Warn-only per D1; flag to AB.
- **Known gaps (workbook Data_Issues, all open):** 2024 cohort has only provisional
  `TMP24-…` IDs; no plot sizes for 2024 + 2025-50 ha (70 of 169.8 ha are *contracted*, not
  measured); the survival form lacks `plot_id`; planting dates all blank; kebele spellings
  inconsistent; woreda code↔name (`SID-02`/`SID-03` → Hula/Bursa) still **TBC**; 6 survival
  visits (`AB00001, AB00017, AB000550, AB001196, AB002551, AB006088`) count toward survival
  but match no plot.

## 8. Testing

Rewrite
[`backend/api/v1/v1_planting/tests/tests_build_planting_kpis_command.py`](../backend/api/v1/v1_planting/tests/tests_build_planting_kpis_command.py)
to drive the single-workbook reader:

A `base()` helper builds a tiny master workbook **in code** (invented PII, the four named
Excel tables), chosen so its KPIs are exact small integers (20.6 ha, 4 plots, seedlings
100/78/78/232, 2 monitored plots, 85% survival); each test mutates it to hit one branch. No
binary fixture is committed.

- **Oracle** (`test_reproduces_the_oracle`): the workbook reproduces its known KPI set,
  including the bare-binomial species names and the carbon block — mirrors the `KPI_Check`
  tab's role.
- **File-level stops**: missing table object, missing required column, a
  `> 25%` KPI swing vs a baseline (with `--allow-large-change` overriding it), and `> 10%`
  of rows failing — each raises `CommandError`.
- **Row-level drops**: duplicate `plot_id` and `survived > planted` — the row is dropped and
  named in the report; the rest still build.
- **Warn-but-keep**: provisional `id_status` and blank `gender` on a kept row — `plots`
  unchanged, both warnings emitted.
- **Survival rule**: a superseded same-farmer visit and an `include_in_kpi = No` visit are
  excluded; the latest per farmer wins (covered by the oracle's `monitored_plots = 2` and
  `monitoring_up_to`).

Frontend: no new test; the existing `planting-section.test.js` mocks its own data (already
bare binomials and 266) and is unaffected.

## 9. Out of scope

- Any dashboard field beyond today's schema (per-cohort, woreda, GPS) — forward-looking, D4.
- Emailing the report to AB; the stderr report is the local stand-in.
- Reading access-to-finance data (its own source, v30).
- Validating coded values against the `Lists` drop-downs beyond the KPI-relevant checks.
- A standalone (non-Django) runner.
