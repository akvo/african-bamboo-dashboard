import datetime
import json
import os
import zipfile

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

# The one file the script reads, and the four Excel tables in it (spec:
# Akvo Data Interface Spec). Tables are found by name, never by position.
FILE_NAME = "AB_Akvo_Master_Data.xlsx"
TABLES = {
    "tblCohorts": "Cohorts",
    "tblPlantings": "Plantings",
    "tblSurvival": "Survival_Visits",
    "tblCarbon": "Carbon",
}
# Required columns per table; a missing one is a file-level stop.
REQUIRED = {
    "tblCohorts": ["cohort_id", "planting_year", "area_for_kpi_ha"],
    "tblPlantings": ["plot_id", "cohort_id"],  # + seedlings_<suffix>
    "tblSurvival": [
        "visit_id",
        "farmer_id",
        "plot_id",
        "date_monitoring",
        "include_in_kpi",
        "planted_all",
        "survived_all",
    ],
    "tblCarbon": [
        "metric_id",
        "value",
        "period_start",
        "period_end",
    ],
}
CARBON_METRIC = "VCU_EST_TOTAL"
MAX_ROW_FAIL = 0.10  # file-level stop above this share of dropped rows
MAX_KPI_CHANGE = 0.25  # file-level stop above this KPI swing vs baseline


def number(value):
    """A numeric cell as float; blank and non-numeric count as 0."""
    if isinstance(value, (int, float)):
        return float(value)
    return 0.0


def day(value):
    """A date cell as a datetime.date, or None if it is not a date."""
    if isinstance(value, datetime.datetime):
        return value.date()
    if isinstance(value, datetime.date):
        return value
    return None


def iso(value):
    d = day(value)
    return d.isoformat() if d else None


class Drop(Exception):
    """A row-level failure: drop the row and report column + reason."""

    def __init__(self, column, reason):
        self.column = column
        self.reason = reason


class Command(BaseCommand):
    help = (
        "Rebuild the Planting & carbon figures as JSON from the single "
        f"master workbook (default {FILE_NAME}). It is read from "
        "STORAGE_PATH (the persistent storage volume) where the AB data "
        "owner's emailed file is dropped; --storage-file names another "
        "file there, or an absolute path, for testing. Reads the four "
        "named tables tblCohorts, tblPlantings, tblSurvival and tblCarbon. "
        "Dropped and flagged rows are reported on stderr; redirect stdout "
        "to frontend/src/data/planting.json. A KPI swing over 25% vs the "
        "committed file stops the run unless --allow-large-change is given."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--storage-file",
            default=FILE_NAME,
            help=f"Workbook to read, under STORAGE_PATH unless an absolute "
            f"path (default: {FILE_NAME}).",
        )
        parser.add_argument(
            "--allow-large-change",
            action="store_true",
            help="Publish even if a KPI moves more than 25%.",
        )
        parser.add_argument(
            "--baseline",
            default=None,
            help="planting.json to compare against (default: the "
            "committed frontend copy).",
        )

    # -- reading -----------------------------------------------------

    def open(self, storage_file):
        path = (
            storage_file
            if os.path.isabs(storage_file)
            else os.path.join(settings.STORAGE_PATH, storage_file)
        )
        try:
            # Not read_only: table objects are needed to find data by
            # table name. The file is small.
            return load_workbook(path, data_only=True)
        except (OSError, zipfile.BadZipFile, InvalidFileException) as e:
            raise CommandError(f"Cannot open {path}: {e}")

    def read_table(self, wb, name):
        sheet = TABLES[name]
        if sheet not in wb.sheetnames:
            raise CommandError(f"Missing tab '{sheet}' for {name}")
        ws = wb[sheet]
        table = ws.tables.get(name)
        if table is None:
            raise CommandError(f"Missing Excel table {name} on '{sheet}'")
        cells = ws[table.ref]
        header = [c.value for c in cells[0]]
        for col in REQUIRED[name]:
            if col not in header:
                raise CommandError(f"{name}: missing column '{col}'")
        return header, [
            dict(zip(header, [c.value for c in row])) for row in cells[1:]
        ]

    def read_species(self, wb):
        """(column_suffix, display_name) per species, from the Lists tab,
        in sheet order. Names come from the file, not from code."""
        ws = wb["Lists"]
        rows = ws.iter_rows(values_only=True)
        header = list(next(rows))
        code = header.index("species_code")
        name = header.index("display_name")
        suffix = header.index("column_suffix")
        species = [
            (r[suffix], r[name]) for r in rows if r[code] not in (None, "")
        ]
        if not species:
            raise CommandError("Lists: no species rows")
        return species

    # -- validation helpers ------------------------------------------

    def check_future(self, row, columns):
        today = datetime.date.today()
        for col in columns:
            d = day(row.get(col))
            if d and d > today:
                raise Drop(col, "date in the future")

    def check_survived(self, row, suffixes):
        for s in suffixes:
            planted = row.get(f"planted_{s}")
            survived = row.get(f"survived_{s}")
            if number(survived) > number(planted):
                raise Drop(f"survived_{s}", "survived > planted")

    # -- build -------------------------------------------------------

    def handle(self, *args, **options):
        wb = self.open(options["storage_file"])
        species = self.read_species(wb)
        suffixes = [s for s, _ in species]
        cohorts = self.read_table(wb, "tblCohorts")[1]
        plantings = self.read_table(wb, "tblPlantings")[1]
        survival = self.read_table(wb, "tblSurvival")[1]
        carbon = self.read_table(wb, "tblCarbon")[1]

        for col in (f"seedlings_{s}" for s in suffixes):
            if col not in (plantings[0] if plantings else {}):
                raise CommandError(f"tblPlantings: missing column '{col}'")

        self.dropped = []  # (table, key, column, reason)
        self.warnings = []  # (table, key, note)
        self.counts = {}  # table -> row count seen

        cohort_rows = self.valid_cohorts(cohorts)
        cohort_ids = {c["cohort_id"] for c in cohort_rows}
        planting_rows = self.valid_plantings(plantings, cohort_ids, suffixes)
        survival_rows = self.valid_survival(survival, suffixes)
        carbon_row = self.pick_carbon(carbon)

        self.stop_if_too_many_dropped()

        data = self.compute(
            cohort_rows, planting_rows, survival_rows, carbon_row, species
        )
        self.guard_large_change(data, options)
        self.report(data)
        self.stdout.write(json.dumps(data, indent=2))

    # -- per-table validation ----------------------------------------

    def valid_cohorts(self, rows):
        kept, seen = [], set()
        rows = [r for r in rows if r.get("cohort_id")]
        self.counts["tblCohorts"] = len(rows)
        for r in rows:
            key = r["cohort_id"]
            try:
                if key in seen:
                    raise Drop("cohort_id", "duplicate cohort_id")
                seen.add(key)
                if number(r.get("area_for_kpi_ha")) < 0:
                    raise Drop("area_for_kpi_ha", "negative area")
            except Drop as d:
                self.dropped.append(("tblCohorts", key, d.column, d.reason))
                continue
            kept.append(r)
        return kept

    def valid_plantings(self, rows, cohort_ids, suffixes):
        kept, seen = [], set()
        rows = [r for r in rows if r.get("plot_id")]
        self.counts["tblPlantings"] = len(rows)
        for r in rows:
            key = r["plot_id"]
            try:
                if key in seen:
                    raise Drop("plot_id", "duplicate plot_id")
                seen.add(key)
                if r.get("cohort_id") not in cohort_ids:
                    raise Drop("cohort_id", "cohort_id not in tblCohorts")
                for s in suffixes:
                    if number(r.get(f"seedlings_{s}")) < 0:
                        raise Drop(f"seedlings_{s}", "negative seedlings")
                size = r.get("plot_size_ha")
                if size is not None and not (0 < number(size) <= 5):
                    raise Drop("plot_size_ha", "plot_size_ha outside (0, 5]")
                self.check_future(
                    r, ["planting_start_date", "planting_end_date"]
                )
            except Drop as d:
                self.dropped.append(("tblPlantings", key, d.column, d.reason))
                continue
            self.warn_planting(r, key)
            kept.append(r)
        return kept

    def warn_planting(self, r, key):
        if str(r.get("id_status") or "").strip() == "Provisional":
            self.warnings.append(("tblPlantings", key, "provisional id"))
        if not str(r.get("gender") or "").strip() in ("M", "F"):
            self.warnings.append(("tblPlantings", key, "gender not M/F"))

    def valid_survival(self, rows, suffixes):
        kept, seen = [], set()
        rows = [r for r in rows if r.get("visit_id")]
        self.counts["tblSurvival"] = len(rows)
        for r in rows:
            key = r["visit_id"]
            try:
                if key in seen:
                    raise Drop("visit_id", "duplicate visit_id")
                seen.add(key)
                flag = str(r.get("include_in_kpi") or "").strip()
                if flag not in ("Yes", "No"):
                    raise Drop("include_in_kpi", "not Yes/No")
                self.check_survived(r, suffixes + ["all"])
                self.check_future(r, ["date_monitoring"])
            except Drop as d:
                self.dropped.append(("tblSurvival", key, d.column, d.reason))
                continue
            kept.append(r)
        return self.latest_per_plot(kept)

    def latest_per_plot(self, rows):
        """Included visits only, keeping the latest date_monitoring per
        plot_id (per farmer_id while plot_id is blank)."""
        latest = {}
        for r in rows:
            if str(r.get("include_in_kpi")).strip() == "No":
                continue
            key = r.get("plot_id") or r.get("farmer_id")
            held = latest.get(key)
            if held is None or day(r["date_monitoring"]) > day(
                held["date_monitoring"]
            ):
                latest[key] = r
        return list(latest.values())

    def pick_carbon(self, rows):
        for r in rows:
            if r.get("metric_id") == CARBON_METRIC:
                if number(r.get("value")) < 0:
                    raise CommandError(f"{CARBON_METRIC}: negative value")
                return r
        raise CommandError(f"tblCarbon: no {CARBON_METRIC} row")

    def stop_if_too_many_dropped(self):
        for table, total in self.counts.items():
            bad = sum(1 for d in self.dropped if d[0] == table)
            if total and bad / total > MAX_ROW_FAIL:
                raise CommandError(
                    f"{table}: {bad} of {total} rows failed "
                    f"(> {int(MAX_ROW_FAIL * 100)}%); file not published"
                )

    # -- KPIs --------------------------------------------------------

    def compute(self, cohorts, plantings, survival, carbon, species):
        years = [
            int(c["planting_year"]) for c in cohorts if c.get("planting_year")
        ]

        def total(rows, col):
            return sum(number(r.get(col)) for r in rows)

        def rate(suffix):
            planted = total(survival, f"planted_{suffix}")
            survived = total(survival, f"survived_{suffix}")
            return round(100 * survived / planted, 1) if planted else 0.0

        up_to = max(
            (day(r["date_monitoring"]) for r in survival), default=None
        )
        return {
            "planting_years": [min(years), max(years)],
            "hectares": round(total(cohorts, "area_for_kpi_ha"), 1),
            "plots": len(plantings),
            "monitoring_up_to": up_to.isoformat() if up_to else None,
            "survival_rate": rate("all"),
            "monitored_plots": len(survival),
            "species": [
                {
                    "name": name,
                    "seedlings": int(total(plantings, f"seedlings_{s}")),
                    "survival_rate": rate(s),
                }
                for s, name in species
                if total(plantings, f"seedlings_{s}") > 0
            ],
            "carbon": {
                "tco2e": round(number(carbon["value"])),
                "period_start": iso(carbon["period_start"]),
                "period_end": iso(carbon["period_end"]),
            },
        }

    def guard_large_change(self, data, options):
        if options["allow_large_change"]:
            return
        path = options["baseline"] or os.path.join(
            settings.BASE_DIR,
            os.pardir,
            "frontend",
            "src",
            "data",
            "planting.json",
        )
        if not os.path.exists(path):
            return
        with open(path) as f:
            old = json.load(f)
        checks = {
            "hectares": data["hectares"],
            "plots": data["plots"],
            "survival_rate": data["survival_rate"],
            "monitored_plots": data["monitored_plots"],
            "tco2e": data["carbon"]["tco2e"],
            "seedlings": sum(s["seedlings"] for s in data["species"]),
        }
        old_vals = {
            "hectares": old.get("hectares"),
            "plots": old.get("plots"),
            "survival_rate": old.get("survival_rate"),
            "monitored_plots": old.get("monitored_plots"),
            "tco2e": old.get("carbon", {}).get("tco2e"),
            "seedlings": sum(s["seedlings"] for s in old.get("species", [])),
        }
        for name, new in checks.items():
            prev = old_vals.get(name)
            if prev and abs(new - prev) / prev > MAX_KPI_CHANGE:
                raise CommandError(
                    f"{name} moved {prev} -> {new} (> "
                    f"{int(MAX_KPI_CHANGE * 100)}%); rerun with "
                    "--allow-large-change to publish"
                )

    # -- report ------------------------------------------------------

    def report(self, data):
        w = self.stderr.write
        w(f"Run {datetime.date.today().isoformat()}")
        w(
            f"  hectares={data['hectares']} plots={data['plots']} "
            f"seedlings={sum(s['seedlings'] for s in data['species'])} "
            f"survival={data['survival_rate']}% "
            f"monitored={data['monitored_plots']} "
            f"carbon={data['carbon']['tco2e']}"
        )
        if self.dropped:
            w(f"Dropped {len(self.dropped)} row(s):")
            for table, key, col, reason in self.dropped:
                w(f"  {table} {key}: {col} — {reason}")
        if self.warnings:
            w(f"Flagged {len(self.warnings)} row(s) (kept):")
            for table, key, note in self.warnings:
                w(f"  {table} {key}: {note}")
