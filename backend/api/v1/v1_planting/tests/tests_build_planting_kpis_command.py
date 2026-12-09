import datetime
import json
import os
import shutil
import tempfile
from io import StringIO

from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import SimpleTestCase
from openpyxl import Workbook
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table

FILE = "AB_Akvo_Master_Data.xlsx"
SUFFIXES = ["yushania", "millettia", "hagenia", "morus"]

LISTS = [
    ["species_code", "display_name", "common_name", "column_suffix"],
    ["YA", "Yushania alpina", "Highland bamboo", "yushania"],
    ["MF", "Millettia ferruginea", "Birbira", "millettia"],
    ["HA", "Hagenia abyssinica", "Kosso", "hagenia"],
    ["MAM", "Morus alba", "Mulberry", "morus"],
]
COHORTS_H = ["cohort_id", "planting_year", "area_for_kpi_ha"]
PLANT_H = (
    [
        "plot_id",
        "farmer_id",
        "id_status",
        "cohort_id",
        "gender",
        "plot_size_ha",
    ]
    + [f"seedlings_{s}" for s in SUFFIXES]
    + ["planting_start_date", "planting_end_date"]
)
SURV_H = (
    ["visit_id", "farmer_id", "plot_id", "date_monitoring", "include_in_kpi"]
    + [f"{k}_{s}" for s in SUFFIXES for k in ("planted", "survived")]
    + ["planted_all", "survived_all"]
)
CARBON_H = [
    "metric_id",
    "value",
    "period_start",
    "period_end",
    "dashboard_label",
]


def plant(plot, farmer, cohort, gender, size, seeds, status="Confirmed"):
    return (
        [plot, farmer, status, cohort, gender, size]
        + list(seeds)
        + [None, None]
    )


def visit(vid, farmer, mday, planted, survived, include="Yes"):
    """One survival visit; species split the totals evenly."""
    row = [vid, farmer, None, datetime.datetime(2026, 6, mday), include]
    for _ in SUFFIXES:
        row += [planted / 4, survived / 4]
    return row + [planted, survived]


def base():
    """A tiny master workbook whose KPIs are exact: 20.6 ha, 4 plots,
    seedlings 100/78/78/232, 2 monitored plots, 85% survival."""
    return {
        "Lists": (LISTS[0], LISTS[1:], None),
        "Cohorts": (
            COHORTS_H,
            [["C-2024", 2024, 20], ["C-2025", 2025, 0.6]],
            "tblCohorts",
        ),
        "Plantings": (
            PLANT_H,
            [
                plant("PLT001", "AB001", "C-2024", "M", None, (10, 1, 1, 10)),
                plant("PLT002", "AB002", "C-2024", "F", None, (10, 1, 1, 10)),
                plant(
                    "PLT003", "AB003", "C-2025", "M", 0.2, (40, 38, 38, 106)
                ),
                plant(
                    "PLT004",
                    "AB004",
                    "C-2025",
                    None,
                    0.4,
                    (40, 38, 38, 106),
                    "Provisional",
                ),
            ],
            "tblPlantings",
        ),
        "Survival_Visits": (
            SURV_H,
            [
                visit("V1", "AB001", 1, 100, 10),  # superseded
                visit("V2", "AB001", 20, 100, 90),  # latest for AB001
                visit("V3", "AB002", 5, 100, 80),
                visit("V4", "AB999", 9, 100, 0, "No"),  # excluded
            ],
            "tblSurvival",
        ),
        "Carbon": (
            CARBON_H,
            [
                [
                    "VCU_EST_TOTAL",
                    14404611.44,
                    datetime.datetime(2024, 8, 1),
                    datetime.datetime(2064, 7, 31),
                    "Estimated",
                ]
            ],
            "tblCarbon",
        ),
    }


class BuildPlantingKpisCommandTest(SimpleTestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.dir)

    def _save(self, sheets, name=FILE):
        wb = Workbook()
        wb.remove(wb.active)
        for title, (header, rows, table) in sheets.items():
            ws = wb.create_sheet(title)
            ws.append(header)
            for row in rows:
                ws.append(row)
            if table:
                last = get_column_letter(len(header))
                ws.add_table(
                    Table(displayName=table, ref=f"A1:{last}{len(rows) + 1}")
                )
        path = os.path.join(self.dir, name)
        wb.save(path)
        return path

    def _run(self, sheets, name=FILE, allow=True, baseline=None):
        path = self._save(sheets, name)
        out, err = StringIO(), StringIO()
        call_command(
            "build_planting_kpis",
            storage_file=path,
            allow_large_change=allow,
            baseline=baseline,
            stdout=out,
            stderr=err,
        )
        return json.loads(out.getvalue()), err.getvalue()

    def test_reproduces_the_oracle(self):
        data, _ = self._run(base())
        self.assertEqual(data["planting_years"], [2024, 2025])
        self.assertEqual(data["plots"], 4)
        self.assertEqual(data["hectares"], 20.6)
        self.assertEqual(
            [(s["name"], s["seedlings"]) for s in data["species"]],
            [
                ("Yushania alpina", 100),
                ("Millettia ferruginea", 78),
                ("Hagenia abyssinica", 78),
                ("Morus alba", 232),
            ],
        )
        self.assertEqual(data["monitored_plots"], 2)
        self.assertEqual(data["survival_rate"], 85.0)
        self.assertEqual(data["species"][0]["survival_rate"], 85.0)
        self.assertEqual(data["monitoring_up_to"], "2026-06-20")
        self.assertEqual(
            data["carbon"],
            {
                "tco2e": 14404611,
                "period_start": "2024-08-01",
                "period_end": "2064-07-31",
            },
        )

    def test_missing_table_stops(self):
        sheets = base()
        header, rows, _ = sheets["Carbon"]
        sheets["Carbon"] = (header, rows, None)  # drop the table object
        with self.assertRaisesMessage(CommandError, "Missing Excel table"):
            self._run(sheets)

    def test_missing_required_column_stops(self):
        sheets = base()
        header, rows, table = sheets["Cohorts"]
        keep = [i for i, h in enumerate(header) if h != "area_for_kpi_ha"]
        sheets["Cohorts"] = (
            [header[i] for i in keep],
            [[r[i] for i in keep] for r in rows],
            table,
        )
        with self.assertRaisesMessage(CommandError, "area_for_kpi_ha"):
            self._run(sheets)

    def test_large_kpi_change_stops_without_flag(self):
        baseline = os.path.join(self.dir, "old.json")
        with open(baseline, "w") as f:
            json.dump({"hectares": 100, "plots": 4, "species": []}, f)
        with self.assertRaisesMessage(CommandError, "hectares moved"):
            self._run(base(), allow=False, baseline=baseline)

    def test_allow_large_change_overrides(self):
        baseline = os.path.join(self.dir, "old.json")
        with open(baseline, "w") as f:
            json.dump({"hectares": 100, "plots": 4, "species": []}, f)
        data, _ = self._run(base(), allow=True, baseline=baseline)
        self.assertEqual(data["hectares"], 20.6)

    def test_too_many_bad_rows_stops(self):
        sheets = base()
        header, rows, table = sheets["Plantings"]
        rows = rows + [rows[2]]  # a 5th row duplicating PLT003 = 20% > 10%
        sheets["Plantings"] = (header, rows, table)
        with self.assertRaisesMessage(CommandError, "rows failed"):
            self._run(sheets)

    def test_drops_bad_row_and_keeps_rest(self):
        sheets = base()
        header, rows, table = sheets["Plantings"]
        pad = [
            plant(f"PLTX{i}", "ABX", "C-2025", "M", 0.2, (0, 0, 0, 0))
            for i in range(10)
        ]
        rows = rows + pad + [rows[2]]  # dup PLT003; 1 of 15 = under 10%
        sheets["Plantings"] = (header, rows, table)
        data, err = self._run(sheets)
        self.assertEqual(data["plots"], 14)
        self.assertIn("duplicate plot_id", err)

    def test_drops_survived_over_planted(self):
        sheets = base()
        header, rows, table = sheets["Survival_Visits"]
        rows = list(rows)
        pad = [visit(f"P{i}", f"ABP{i}", 2, 100, 50) for i in range(10)]
        bad = visit("VBAD", "ABZ", 7, 10, 99)  # survived > planted
        sheets["Survival_Visits"] = (header, rows + pad + [bad], table)
        data, err = self._run(sheets)
        self.assertIn("survived > planted", err)
        # AB001 + AB002 + 10 padded farmers; the bad visit is dropped.
        self.assertEqual(data["monitored_plots"], 12)

    def test_flags_provisional_and_blank_gender_but_keeps(self):
        data, err = self._run(base())
        self.assertEqual(data["plots"], 4)  # PLT004 kept despite both flags
        self.assertIn("provisional id", err)
        self.assertIn("gender not M/F", err)

    def test_missing_baseline_stops(self):
        # No --baseline and no --allow-large-change: the guard must stop
        # the run rather than silently skip (the baseline is not reachable
        # inside the backend container).
        with self.assertRaisesMessage(CommandError, "no baseline given"):
            self._run(base(), allow=False, baseline=None)

    def test_blank_date_monitoring_drops_included_visit(self):
        sheets = base()
        header, rows, table = sheets["Survival_Visits"]
        pad = [visit(f"P{i}", f"ABP{i}", 2, 100, 50) for i in range(10)]
        bad = visit("VND", "AB003", 3, 100, 90)
        bad[3] = None  # date_monitoring blank on an included visit
        sheets["Survival_Visits"] = (header, list(rows) + pad + [bad], table)
        data, err = self._run(sheets)
        self.assertIn("date_monitoring", err)
        self.assertIn("missing or not a date", err)
        # AB001 + AB002 + 10 padded; VND dropped, not counted.
        self.assertEqual(data["monitored_plots"], 12)

    def test_non_numeric_cell_drops_row(self):
        sheets = base()
        header, rows, table = sheets["Plantings"]
        pad = [
            plant(f"PLTP{i}", f"ABP{i}", "C-2025", "M", 0.2, (0, 0, 0, 0))
            for i in range(10)
        ]
        bad = plant("PLTT", "ABT", "C-2025", "M", 0.2, ("lots", 0, 0, 0))
        sheets["Plantings"] = (header, list(rows) + pad + [bad], table)
        data, err = self._run(sheets)
        self.assertIn("not a number", err)
        # 4 base + 10 padded; PLTT dropped, text never read as 0.
        self.assertEqual(data["plots"], 14)

    def test_warns_survival_visit_with_no_matching_plot(self):
        base_data, base_err = self._run(base())
        self.assertNotIn("no matching plot or farmer", base_err)
        sheets = base()
        header, rows, table = sheets["Survival_Visits"]
        orphan = visit("VORF", "AB_UNKNOWN", 4, 100, 90)
        sheets["Survival_Visits"] = (header, list(rows) + [orphan], table)
        _, err = self._run(sheets)
        self.assertIn("no matching plot or farmer", err)
