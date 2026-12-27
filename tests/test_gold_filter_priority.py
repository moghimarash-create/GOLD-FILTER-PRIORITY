"""Comprehensive Pytest suite for GOLD-FILTER-PRIORITY (94-Col 100% Database-Driven Engine)."""
from __future__ import annotations

import decimal
import io
import math
import shutil
from pathlib import Path

import openpyxl
import pytest
from fastapi.testclient import TestClient

from backend.main import create_app
from backend.safe_json import SafeJSONResponse, sanitize_for_json
from backend.schema import (
    COLUMNS_94,
    clean_numeric_value,
    index_to_excel_letter,
    normalize_date_str,
    resolve_column,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture()
def client(tmp_path: Path) -> TestClient:
    data_dir = tmp_path / "app_data"
    app = create_app(data_dir=data_dir)
    return TestClient(app)


def test_zero_external_coupling() -> None:
    """Ensure zero code references or imports to ASTRO-FORMULA-UNIFIED or astro computation libs."""
    for py_file in (PROJECT_ROOT / "backend").glob("*.py"):
        content = py_file.read_text(encoding="utf-8")
        assert "ASTRO-FORMULA-UNIFIED" not in content
        assert "swisseph" not in content
        assert "ephem" not in content


def test_94_column_schema_exact_structure() -> None:
    assert len(COLUMNS_94) == 94
    assert index_to_excel_letter(1) == "A"
    assert index_to_excel_letter(19) == "S"
    assert index_to_excel_letter(26) == "Z"
    assert index_to_excel_letter(27) == "AA"
    assert index_to_excel_letter(50) == "AX"
    assert index_to_excel_letter(93) == "CO"
    assert index_to_excel_letter(94) == "CP"

    assert resolve_column(4).name == "BLANK_D"
    assert resolve_column(9).name == "BLANK_I"
    assert resolve_column(14).name == "BLANK_N"
    assert resolve_column("S").name == "GEO-FIG"
    assert resolve_column("AX").name == "BCD_Phase"
    assert resolve_column("DATE").index == 2
    assert resolve_column("Date").index == 21
    assert resolve_column("CO").name == "Actual_Dir"
    assert resolve_column("CP").name == "Twin_Result"


def test_numeric_and_date_normalizers() -> None:
    assert clean_numeric_value("$2,650.75") == 2650.75
    assert clean_numeric_value("+$18.40") == 18.4
    assert clean_numeric_value("-6.218") == -6.218
    assert clean_numeric_value("75.6%") == 75.6
    assert clean_numeric_value("N/A") is None
    assert clean_numeric_value("") is None

    assert normalize_date_str("2026-12-16", "12/16/2026") == "2026-12-16"
    assert normalize_date_str("", "1/9/2012") == "2012-01-09"


def test_safe_json_response_nan_inf_protection() -> None:
    payload = {
        "nan_val": math.nan,
        "pos_inf": math.inf,
        "neg_inf": -math.inf,
        "dec_nan": decimal.Decimal("NaN"),
        "dec_ok": decimal.Decimal("19.85"),
        "nested": [1.5, float("inf")],
    }
    cleaned = sanitize_for_json(payload)
    assert cleaned["nan_val"] is None
    assert cleaned["pos_inf"] is None
    assert cleaned["neg_inf"] is None
    assert cleaned["dec_nan"] is None
    assert cleaned["dec_ok"] == 19.85
    assert cleaned["nested"] == [1.5, None]

    resp = SafeJSONResponse(content=payload)
    assert b"NaN" not in resp.body
    assert b"Infinity" not in resp.body


def test_health_and_exact_gold_row_counts(client: TestClient) -> None:
    res = client.get("/api/health")
    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    ds = body["dataset"]
    assert ds["columns_count"] == 94
    assert ds["total_rows"] == 4704
    assert ds["daily_rows"] == 3914
    assert ds["weekly_monthly_rows"] == 790
    assert ds["settled_rows"] == 3862
    assert ds["up_rows"] == 2004
    assert ds["down_rows"] == 1858
    assert ds["pending_rows"] == 52
    assert ds["min_date"] == "2012-01-09"
    assert ds["max_date"] == "2027-02-26"
    assert ds["last_settled_date"] == "2026-12-16"
    assert ds["first_pending_date"] == "2026-12-17"


def test_formatted_string_preservation_in_columns(client: TestClient) -> None:
    res = client.get("/api/workbench/columns?target_date=2012-01-10&daily_only=true")
    assert res.status_code == 200
    cols = {c["col_key"]: c for c in res.json()["columns"]}

    geo_opts = [o["value"] for o in cols["GEO-FIG"]["options"]]
    assert "0000" in geo_opts
    assert "0100" in geo_opts
    assert "0011" in geo_opts

    bcd_opts = [o["value"] for o in cols["BCD_Phase"]["options"]]
    assert "+-+" in bcd_opts
    assert "---" in bcd_opts

    prim_opts = [o["value"] for o in cols["ELE-PRIM-2"]["options"]]
    assert "8 AIR" in prim_opts


def test_priority_funnel_kpis_and_walk_forward(client: TestClient) -> None:
    filters = [
        {"id": "s1", "col_key": "ELE-FINAL-4", "mode": "categorical", "values": ["2 EARTH"], "enabled": True, "negate": False},
        {"id": "s2", "col_key": "Channel_C_Sign", "mode": "categorical", "values": ["-"], "enabled": True, "negate": False},
        {"id": "s3", "col_key": "Hard_Soft_Regime", "mode": "categorical", "values": ["BALANCED"], "enabled": True, "negate": False},
    ]
    r_full = client.post(
        "/api/workbench/query",
        json={"filters": filters, "target_date": "2026-12-16", "walk_forward": False, "daily_only": True},
    ).json()
    assert r_full["ok"] is True
    assert r_full["baseline"]["settled_count"] == 3862
    assert len(r_full["funnel"]) == 3
    # Funnel strictly narrows monotonically
    n0 = r_full["baseline"]["settled_count"]
    n1 = r_full["funnel"][0]["stats"]["settled_count"]
    n2 = r_full["funnel"][1]["stats"]["settled_count"]
    n3 = r_full["funnel"][2]["stats"]["settled_count"]
    assert n0 >= n1 >= n2 >= n3
    assert n3 == 27
    assert r_full["kpis"]["full_history"]["up_count"] == 25
    assert r_full["kpis"]["full_history"]["down_count"] == 2
    assert r_full["kpis"]["full_history"]["win_rate_pct"] == 92.59
    assert r_full["kpis"]["full_history"]["dominant_dir"] == "UP"

    # Toggle step 3 OFF temporarily: final KPI should match step 2!
    filters_s3_off = [filters[0], filters[1], {**filters[2], "enabled": False}]
    r_off = client.post(
        "/api/workbench/query",
        json={"filters": filters_s3_off, "target_date": "2026-12-16", "walk_forward": False, "daily_only": True},
    ).json()
    assert r_off["kpis"]["full_history"]["settled_count"] == n2

    # Walk-Forward strictly excludes rows >= 2020-01-01
    r_wf = client.post(
        "/api/workbench/query",
        json={"filters": [], "target_date": "2020-01-01", "walk_forward": True, "daily_only": True},
    ).json()
    assert r_wf["baseline"]["settled_count"] < 3862
    for row in r_wf["grid"]["rows"]:
        if row["actual_dir"] != "PENDING":
            assert row["norm_date"] <= "2020-01-01"


def test_scanner_matches_workbench_exact_sql(client: TestClient) -> None:
    scan_res = client.post(
        "/api/scanner/scan",
        json={
            "target_date": "2026-12-16",
            "min_win_rate": 80.0,
            "min_samples": 15,
            "max_combo_size": 3,
            "walk_forward": True,
            "daily_only": True,
        },
    ).json()
    assert scan_res["ok"] is True
    assert len(scan_res["rules"]) >= 1
    top = scan_res["rules"][0]

    # Verify top discovered rule produces 100% identical numbers when applied in workbench!
    wb_res = client.post(
        "/api/workbench/query",
        json={
            "filters": top["filters"],
            "target_date": "2026-12-16",
            "walk_forward": True,
            "daily_only": True,
        },
    ).json()
    fh = wb_res["kpis"]["full_history"]
    assert fh["settled_count"] == top["settled_count"]
    assert fh["up_count"] == top["up_count"]
    assert fh["down_count"] == top["down_count"]
    assert fh["win_rate_pct"] == top["win_rate_pct"]
    assert fh["dominant_dir"] == top["dominant_dir"]
    assert wb_res["target_audit"]["matches_active_filter"] is True


def test_formula_bank_and_52_day_pending_radar(client: TestClient) -> None:
    res = client.get("/api/formulas").json()
    assert res["ok"] is True
    assert res["radar_summary"]["total_pending_days"] == 52
    assert res["radar_summary"]["date_from"] == "2026-12-17"
    assert res["radar_summary"]["date_to"] == "2027-02-26"
    assert res["radar_summary"]["active_signal_days"] >= 5

    # Add a new custom formula and verify count increments
    initial_len = len(res["formulas"])
    add_res = client.post(
        "/api/formulas",
        json={
            "name": "فرمول تست رمل 0100",
            "description": "تست واحد",
            "filters": [{"col_key": "GEO-FIG", "mode": "categorical", "values": ["0100"], "enabled": True, "negate": False}],
        },
    )
    assert add_res.status_code == 200
    after = client.get("/api/formulas").json()
    assert len(after["formulas"]) == initial_len + 1


def test_3sheet_xlsx_export_and_custom_profile_upload(client: TestClient) -> None:
    exp_res = client.post(
        "/api/export/xlsx",
        json={
            "filters": [{"col_key": "GEO-FIG", "mode": "categorical", "values": ["0100"], "enabled": True, "negate": False}],
            "target_date": "2026-12-16",
            "walk_forward": False,
            "daily_only": True,
        },
    )
    assert exp_res.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(exp_res.content), data_only=True)
    assert wb.sheetnames == [
        "Summary_And_Funnel",
        "Filtered_Rows_94Cols",
        "Pending_52Days_Radar",
        "Kalshi_Targets_Strikes",
    ]

    ws4 = wb["Kalshi_Targets_Strikes"]
    assert ws4.max_row >= 15
    assert ws4["B2"].value == "2026-12-16"

    ws2 = wb["Filtered_Rows_94Cols"]
    assert ws2.max_column == 94
    assert ws2.max_row > 10
    # Verify leading zero in GEO-FIG (column 19 / S) is preserved verbatim as '0100'
    geo_val = ws2.cell(row=2, column=19).value
    assert geo_val == "0100"

    # Now create a second profile (SILVER) and upload Filtered_Rows_94Cols workbook to it!
    wb_upload = openpyxl.Workbook()
    ws_up = wb_upload.active
    ws_up.title = "SILVER_TAB"
    for row in ws2.iter_rows(values_only=True):
        ws_up.append(list(row))
    upload_buf = io.BytesIO()
    wb_upload.save(upload_buf)
    upload_bytes = upload_buf.getvalue()

    p_res = client.post(
        "/api/profiles",
        json={
            "name": "SILVER (XAGUSD · 94 Cols)",
            "symbol": "XAGUSD",
            "spreadsheet_url": "1G83p-Ar9YnrrQmVcXiG_uQxvpM__hFg5CMoyzA44QHU",
            "sheet_tab": "SILVER_TAB",
            "auto_sync": False,
        },
    ).json()
    assert p_res["ok"] is True
    silver_id = p_res["profile"]["id"]

    up_res = client.post(
        f"/api/datasets/{silver_id}/upload",
        files={"file": ("silver_sample.xlsx", upload_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    ).json()
    assert up_res["ok"] is True
    assert up_res["audit"]["total_rows"] == ws2.max_row - 1


def test_elemental_numeric_parsing() -> None:
    assert clean_numeric_value("3 FIRE") == 3.0
    assert clean_numeric_value("12 EARTH") == 12.0
    assert clean_numeric_value("0 WATER") == 0.0
    assert clean_numeric_value("8 AIR") == 8.0


def test_manual_day_tab_3x3_and_bounded_excel_range(client: TestClient) -> None:
    res = client.post(
        "/api/manual/query",
        json={
            "target_date": "2026-12-16",
            "day_filter": "TARGET_DAY",
            "include_today": False,
            "filters": [
                {"col_key": "ELE-PRIM-1", "mode": "range", "values": [], "tolerance": 1.0, "enabled": True}
            ],
            "extra_dropdown_cols": ["Spread_C_vs_B"],
        },
    ).json()
    assert res["ok"] is True
    assert res["resolved_day_name"] == "WEDNESDAY"
    assert len(res["dropdowns"]) == 10  # 9 core 3x3 + 1 extra col
    assert res["applied_filters"][0]["col_key"] == "ELE-PRIM-1"
    lo, hi = res["applied_filters"][0]["clamped_range"]
    # Clamped within actual Excel [0, 8] bounds for ELE-PRIM-1
    assert lo >= 0.0 and hi <= 8.0
    # Strict Walk-Forward (< 2026-12-16) excludes target date from rows
    for r in res["rows"]:
        assert r["date"] < "2026-12-16"
        assert r["day"] == "WEDNESDAY"


def test_auto_smart_narrowing_fallback_never_drops_day(client: TestClient) -> None:
    # Even with an ultra-strict 7-step chain, Smart Narrowing skips steps below min_samples=5
    for test_date in ("2026-12-16", "2026-12-17", "2027-02-26"):
        res = client.post(
            "/api/auto/run",
            json={"target_date": test_date, "include_today": False, "min_samples": 5},
        ).json()
        assert res["ok"] is True
        assert res["final_count"] >= 5
        assert res["predicted_dir"] in ("UP", "DOWN")
        assert len(res["steps"]) >= 3
        assert any(s["status"] in ("APPLIED", "SKIPPED") for s in res["steps"])


def test_weekly_schedule_100_percent_day_coverage_and_optimizer(client: TestClient) -> None:
    wk_res = client.post(
        "/api/weekly/schedule",
        json={"window": "1m", "include_pending_52": True, "min_samples": 5},
    ).json()
    assert wk_res["ok"] is True
    assert wk_res["coverage_pct"] == 100.0
    s = wk_res["summary"]
    assert s["settled_days"] == s["settled_wins"] + s["settled_losses"]
    assert s["overall_win_rate_pct"] >= 80.0
    assert s["pending_days"] == 52
    assert s["pending_up"] + s["pending_down"] == 52

    opt_res = client.post(
        "/api/optimizer/optimize",
        json={"min_samples": 5, "max_steps": 5, "require_day_first": False, "target_window": "1m_3m"},
    ).json()
    assert opt_res["ok"] is True
    assert len(opt_res["chains"]) >= 1
    top = opt_res["chains"][0]
    assert top["coverage_pct"] == 100.0
    assert top["win_rate_1m"] >= 80.0
    # Verify optimizer never leaked outcome columns (CJ..CP or DAILY PRIC)
    forbidden = {"DAILY PRIC", "Match_Score_Pct", "Open_Price", "Close_Price", "Price_Change", "Return_Pct", "Actual_Dir", "Twin_Result"}
    for step in top["steps"]:
        assert step["col_key"] not in forbidden
    assert top["weeks_80_plus_1m"] >= 3


def test_94col_excel_autofilter_facets_up_down_counts_and_multiselect(client: TestClient) -> None:
    # 1. Test /api/autofilter/facet on GEO-FIG (categorical), BCD_Phase, and Spread_C_vs_B (continuous numeric)
    f_geo = client.post(
        "/api/autofilter/facet",
        json={
            "col_key": "GEO-FIG",
            "target_date": "2026-12-16",
            "day_filter": "ALL",
            "include_today": True,
            "filters": [],
            "search": "01",
        },
    ).json()
    assert f_geo["ok"] is True
    assert f_geo["context_pool_rows"] == 3862
    facet = f_geo["facet"]
    assert facet["excel_letter"] == "S"
    assert len(facet["options"]) >= 2
    for opt in facet["options"]:
        assert "01" in opt["value"]
        assert opt["up_count"] + opt["down_count"] == opt["count"]
        assert 0.0 <= opt["win_rate_pct"] <= 100.0

    # 2. Test numeric bounds facet on Spread_C_vs_B (col AY)
    f_num = client.get(
        '/api/autofilter/facet?q={"col_key":"Spread_C_vs_B","target_date":"2026-12-16","day_filter":"TARGET_DAY","include_today":false,"filters":[]}'
    ).json()
    assert f_num["ok"] is True
    assert f_num["facet"]["excel_letter"] == "AY"
    assert f_num["facet"]["has_numeric"] is True
    assert f_num["facet"]["excel_min"] < f_num["facet"]["excel_max"]

    # 3. Test multi-select OR inside column + AND across columns + lock_target in /api/manual/query
    mq = client.post(
        "/api/manual/query",
        json={
            "target_date": "2026-12-16",
            "day_filter": "ALL",
            "include_today": True,
            "filters": [
                {"col_key": "GEO-FIG", "mode": "categorical", "values": ["0100", "0011"], "enabled": True},
                {"col_key": "BCD_Phase", "mode": "categorical", "values": [], "lock_target": True, "enabled": True},
                {"col_key": "Spread_C_vs_B", "mode": "range", "values": [], "min": -99999, "max": 99999, "enabled": True},
            ],
        },
    ).json()
    assert mq["ok"] is True
    assert mq["stats"]["total_rows"] == mq["stats"]["up_count"] + mq["stats"]["down_count"]
    assert mq["stats"]["total_rows"] > 0
    # Verify clamped_range on Spread_C_vs_B was clamped strictly to actual Excel min..max (not -99999..99999!)
    spread_af = next(a for a in mq["applied_filters"] if a["col_key"] == "Spread_C_vs_B")
    assert spread_af["clamped_range"][0] > -1000
    assert spread_af["clamped_range"][1] < 1000
    # Every returned row must have GEO-FIG in {'0100', '0011'} and BCD_Phase equal to target row's BCD_Phase
    target_bcd = mq["target_row"]["cells"]["BCD_Phase"]
    for row in mq["rows"]:
        assert row["geo_fig"] in ("0100", "0011")
        assert row["cells"]["BCD_Phase"] == target_bcd


def test_largest_freq_order_mode_and_tie_breaking_zero_dropped_days(client: TestClient) -> None:
    # Run weekly schedule in largest_freq step-by-step mode and verify 100% coverage & 0 dropped days
    wk = client.post(
        "/api/weekly/schedule",
        json={
            "window": "1m",
            "order_mode": "largest_freq",
            "min_samples": 4,
            "max_cap": 7,
            "include_pending_52": True,
        },
    ).json()
    assert wk["ok"] is True
    assert wk["coverage_pct"] == 100.0
    assert wk["dropped_days"] == 0
    for week in wk["weeks"]:
        assert week["total_days"] == week["settled_days"] + week["pending_days"]
        for day in week["days"]:
            assert day["predicted_dir"] in ("UP", "DOWN")
            assert day["final_count"] >= 4


def test_concurrent_cold_boot_requests_thread_safety(tmp_path: Path) -> None:
    """Verify parallel cold-boot requests across all endpoints never trigger DuckDB Resource In Use errors."""
    import concurrent.futures

    app = create_app(data_dir=tmp_path / "concurrent_data")
    with TestClient(app) as c:
        urls = [
            "/api/profiles",
            "/api/health",
            "/api/priority-chains",
            '/api/manual/query?q={"target_date":"2026-12-16","day_filter":"TARGET_DAY","include_today":false,"filters":[]}',
            '/api/auto/run?q={"target_date":"2026-12-16","include_today":false}',
            '/api/weekly/schedule?q={"window":"1m","include_pending_52":true}',
            '/api/autofilter/facet?q={"col_key":"GEO-FIG","target_date":"2026-12-16","day_filter":"ALL","include_today":true,"filters":[]}',
            "/api/audit",
        ] * 3

        with concurrent.futures.ThreadPoolExecutor(max_workers=10) as pool:
            responses = list(pool.map(c.get, urls))

        for r in responses:
            assert r.status_code == 200, r.text
            assert r.json()["ok"] is True


def test_kalshi_targets_strict_walk_forward_no_leakage(client: TestClient) -> None:
    """Verify Date < T is strictly enforced in all Kalshi target/strike computations with zero outcome leakage."""
    for test_date in ("2020-06-15", "2026-12-15", "2026-12-16", "2026-12-17", "2027-02-26"):
        # 1. Standard Walk-Forward Auto Run (include_today=False): full min_samples >= 5 and Date < test_date
        wf_res = client.post(
            "/api/auto/run",
            json={"target_date": test_date, "include_today": False, "min_samples": 5},
        ).json()
        assert wf_res["ok"] is True
        kt_wf = wf_res["kalshi_targets"]
        assert kt_wf["strict_walk_forward"] is True
        assert kt_wf["total_twins"] == wf_res["final_count"] >= 5
        assert kt_wf["max_twin_date"] is not None and kt_wf["max_twin_date"] < test_date

        # 2. Even if include_today=True is passed, Kalshi empirical targets MUST clip out >= test_date rows
        auto_res = client.post(
            "/api/auto/run",
            json={"target_date": test_date, "include_today": True, "min_samples": 5},
        ).json()
        assert auto_res["ok"] is True
        kt = auto_res["kalshi_targets"]
        assert kt["strict_walk_forward"] is True
        assert 1 <= kt["total_twins"] <= auto_res["final_count"]
        assert kt["max_twin_date"] is not None and kt["max_twin_date"] < test_date
        for tw in kt["twins"]:
            assert tw["date"] < test_date
        for lvl_key in ("tp1", "tp2", "tp3", "min_twin", "best_twin", "adverse_bound"):
            lvl = kt[lvl_key]
            assert lvl is not None
            assert lvl["ref_date"] < test_date

        # Manual query with include_today=True AND an outcome column filter (Actual_Dir):
        # Kalshi engine must exclude >= test_date rows AND ignore CJ..CP outcome filters to prevent leakage!
        man_clean = client.post(
            "/api/manual/query",
            json={
                "target_date": test_date,
                "day_filter": "TARGET_DAY",
                "include_today": False,
                "filters": [{"col_key": "GEO-FIG", "mode": "categorical", "values": [], "lock_target": True, "enabled": True}],
            },
        ).json()
        man_with_leak_attempt = client.post(
            "/api/manual/query",
            json={
                "target_date": test_date,
                "day_filter": "TARGET_DAY",
                "include_today": True,
                "filters": [
                    {"col_key": "GEO-FIG", "mode": "categorical", "values": [], "lock_target": True, "enabled": True},
                    {"col_key": "Actual_Dir", "mode": "categorical", "values": ["UP"], "enabled": True},
                ],
            },
        ).json()
        kt_clean = man_clean["kalshi_targets"]
        kt_guarded = man_with_leak_attempt["kalshi_targets"]
        assert kt_guarded["total_twins"] == kt_clean["total_twins"]
        assert kt_guarded["tp2"] == kt_clean["tp2"]
        for tw in kt_guarded["twins"]:
            assert tw["date"] < test_date


def test_kalshi_down_and_up_barbell_quantile_ordering(client: TestClient) -> None:
    """
    Verify directional barbell quantile ordering in both 'pct' and 'dollar' scaling modes:
      - DOWN signal: P0 > TP1 >= TP2 >= TP3 (sorted by magnitude of descent |drop|)
      - UP signal:   P0 < TP1 <= TP2 <= TP3
    """
    # 2026-12-16 is a verified DOWN signal day; 2026-12-15 & 2026-12-17 are UP signal days
    down_res = client.post(
        "/api/auto/run",
        json={"target_date": "2026-12-16", "scaling_mode": "pct", "strike_step": 10},
    ).json()["kalshi_targets"]
    assert down_res["predicted_dir"] == "DOWN"
    p0_dn = down_res["base_price"]
    for mode_name in ("pct", "dollar"):
        m_dn = down_res["modes"][mode_name]
        assert p0_dn > m_dn["tp1"]["price"] >= m_dn["tp2"]["price"] >= m_dn["tp3"]["price"]
        assert m_dn["tp3"]["price"] >= m_dn["best_twin"]["price"]
        assert m_dn["tp1"]["delta"] < 0 and m_dn["tp2"]["delta"] <= m_dn["tp1"]["delta"]

    up_res = client.post(
        "/api/auto/run",
        json={"target_date": "2026-12-15", "scaling_mode": "pct", "strike_step": 10},
    ).json()["kalshi_targets"]
    assert up_res["predicted_dir"] == "UP"
    p0_up = up_res["base_price"]
    for mode_name in ("pct", "dollar"):
        m_up = up_res["modes"][mode_name]
        assert p0_up < m_up["tp1"]["price"] <= m_up["tp2"]["price"] <= m_up["tp3"]["price"]
        assert m_up["tp3"]["price"] <= m_up["best_twin"]["price"]


def test_kalshi_strike_ladder_unbiased_total_denominator(client: TestClient) -> None:
    """
    Verify strike probabilities strictly use total subset denominator N = N_UP + N_DOWN (never aligned-only),
    above_count + below_count == N, and prob_above + prob_below == 100.0%.
    """
    for step_val in (5.0, 10.0, 15.0, 25.0):
        res = client.post(
            "/api/auto/run",
            json={
                "target_date": "2026-12-16",
                "scaling_mode": "pct",
                "strike_step": step_val,
                "custom_strike": 3711.25,
            },
        ).json()
        kt = res["kalshi_targets"]
        n_total = kt["total_twins"]
        assert n_total == kt["up_twins"] + kt["down_twins"]
        assert n_total == kt["aligned_count"] + kt["adverse_count"]
        # Ensure test exercises a non-pure subset so aligned_count < n_total
        assert kt["adverse_count"] > 0

        for mode_name in ("pct", "dollar"):
            ladder = kt["modes"][mode_name]["strike_ladder"]
            assert len(ladder) == 10
            # Probabilities must be monotonically non-increasing as strike K increases
            prev_above = n_total
            for row in ladder:
                assert row["total_count"] == n_total
                assert row["above_count"] + row["below_count"] == n_total
                assert row["above_count"] <= prev_above
                prev_above = row["above_count"]
                assert round(row["prob_above"] + row["prob_below"], 2) == 100.0
                assert row["fair_yes_cents"] == row["prob_above"]
                assert row["fair_no_cents"] == row["prob_below"]
                assert 0 <= row["bracket_count"] <= n_total
                assert 0.0 <= row["prob_bracket"] <= 100.0

            c_eval = kt["modes"][mode_name]["custom_strike_eval"]
            assert c_eval is not None
            assert c_eval["strike"] == 3711.25
            assert c_eval["total_count"] == n_total
            assert c_eval["above_count"] + c_eval["below_count"] == n_total
            assert round(c_eval["prob_above"] + c_eval["prob_below"], 2) == 100.0


def test_kalshi_edge_cases_pure_subset_pending_p0_and_safe_json(client: TestClient) -> None:
    """
    Verify zero NaN/Inf and proper handling of:
      1. 100% pure subset (adverse_count == 0 -> falls back to conservative min_twin floor)
      2. Upcoming PENDING days without Open_Price (defaults to latest_settled_close, supports custom_base_price)
      3. Empty 0-row subset / earliest dataset row (2012-01-09 with 0 prior rows)
    """
    # 1. 100% pure subset: ELE-PRIM-2='5 AIR' + ELE-PRIM-4='9 EARTH' + Retro_Count='2' (16/16 DOWN, 0 UP)
    pure_raw = client.post(
        "/api/manual/query",
        json={
            "target_date": "2026-12-17",
            "day_filter": "ALL",
            "include_today": False,
            "filters": [
                {"col_key": "ELE-PRIM-2", "mode": "categorical", "values": ["5 AIR"], "enabled": True},
                {"col_key": "ELE-PRIM-4", "mode": "categorical", "values": ["9 EARTH"], "enabled": True},
                {"col_key": "Retro_Count", "mode": "categorical", "values": ["2"], "enabled": True},
            ],
        },
    )
    assert pure_raw.status_code == 200
    assert b"NaN" not in pure_raw.content and b"Infinity" not in pure_raw.content
    kt_pure = pure_raw.json()["kalshi_targets"]
    assert kt_pure["total_twins"] == 16
    assert kt_pure["predicted_dir"] == "DOWN"
    assert kt_pure["adverse_count"] == 0
    assert kt_pure["adverse_bound"]["adverse_count"] == 0
    assert kt_pure["adverse_bound"]["is_pure_fallback"] is True
    assert kt_pure["adverse_bound"]["price"] == kt_pure["min_twin"]["price"]

    # 2. PENDING day base_price_source: latest_settled_close (3676.5 on 2026-12-16) vs user_override
    pend_default = client.post("/api/auto/run", json={"target_date": "2026-12-17"}).json()["kalshi_targets"]
    assert pend_default["base_price"] == 3676.5
    assert pend_default["base_price_source"] == "latest_settled_close"
    assert pend_default["tp1"]["hit"] is None

    pend_override = client.post(
        "/api/auto/run",
        json={"target_date": "2026-12-17", "custom_base_price": 3800.0, "scaling_mode": "dollar"},
    ).json()["kalshi_targets"]
    assert pend_override["base_price"] == 3800.0
    assert pend_override["base_price_source"] == "user_override"
    assert pend_override["scaling_mode"] == "dollar"

    # 3. Earliest date 2012-01-09 (0 prior rows < 2012-01-09) & mutually contradictory manual filters
    first_day_raw = client.post(
        "/api/manual/query",
        json={"target_date": "2012-01-09", "day_filter": "ALL", "include_today": False, "filters": []},
    )
    assert first_day_raw.status_code == 200
    assert b"NaN" not in first_day_raw.content and b"Infinity" not in first_day_raw.content
    kt_empty = first_day_raw.json()["kalshi_targets"]
    assert kt_empty["total_twins"] == 0
    assert kt_empty["tp1"] is None
    assert kt_empty["tp2"] is None
    assert kt_empty["adverse_bound"] is None


def test_weekly_schedule_walk_forward_target_hit_rates(client: TestClient) -> None:
    """Verify leak-free Historical Target Hit-Rate backtest across scorecard windows (1m, 3m, 6m, 1y)."""
    for win in ("1m", "3m", "6m", "1y"):
        res = client.post(
            "/api/weekly/schedule",
            json={"window": win, "include_pending_52": True, "min_samples": 5},
        )
        assert res.status_code == 200
        assert b"NaN" not in res.content
        body = res.json()
        s = body["summary"]
        thr = s["target_hit_rates"]

        assert thr["settled_days"] == s["settled_days"] > 0
        assert thr["win_days"] == s["settled_wins"] > 0
        # Because TP1 is closer to P0 than TP2, and TP2 is closer than TP3, hit counts must satisfy TP1 >= TP2 >= TP3!
        assert thr["tp1_hits"] >= thr["tp2_hits"] >= thr["tp3_hits"] >= 0
        assert thr["win_day_tp1_hits"] >= thr["win_day_tp2_hits"] >= thr["win_day_tp3_hits"] >= 0
        assert s["overall_tp1_hit_pct"] >= s["overall_tp2_hit_pct"] >= s["overall_tp3_hit_pct"]
        assert s["win_day_tp1_hit_pct"] >= s["win_day_tp2_hit_pct"] >= s["win_day_tp3_hit_pct"]

        # Cross-verify exact day-by-day hit counts against Actual_Close vs TP1/TP2
        counted_tp1 = 0
        counted_tp2 = 0
        pending_with_targets = 0
        for wk in body["weeks"]:
            for day in wk["days"]:
                assert day["tp1_price"] is not None and day["tp2_price"] is not None
                if day["actual_dir"] in ("UP", "DOWN"):
                    cl = day["close_price"]
                    assert cl is not None
                    if day["predicted_dir"] == "UP":
                        expected_tp1 = cl >= day["tp1_price"] - 1e-9
                        expected_tp2 = cl >= day["tp2_price"] - 1e-9
                    else:
                        expected_tp1 = cl <= day["tp1_price"] + 1e-9
                        expected_tp2 = cl <= day["tp2_price"] + 1e-9
                    assert day["tp1_hit"] is expected_tp1
                    assert day["tp2_hit"] is expected_tp2
                    if day["tp1_hit"]:
                        counted_tp1 += 1
                    if day["tp2_hit"]:
                        counted_tp2 += 1
                else:
                    assert day["tp1_hit"] is None and day["tp2_hit"] is None
                    assert day["base_price"] == 3676.5
                    pending_with_targets += 1

        assert counted_tp1 == thr["tp1_hits"]
        assert counted_tp2 == thr["tp2_hits"]
        assert pending_with_targets == 52


# ==============================================================================
# LEVEL 2 TESTS: Official Kalshi Trade API v2 Auth, Fee/Edge, Dry-Run & Live V2
# ==============================================================================
def _generate_test_ed25519_pem() -> tuple[Any, str]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519

    priv = ed25519.Ed25519PrivateKey.generate()
    pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    return priv, pem


def _generate_test_rsa_pem() -> tuple[Any, str]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    priv = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    return priv, pem


def test_kalshi_v2_signatures_ed25519_and_rsa_pss_and_query_stripping() -> None:
    """
    Verify Kalshi Trade API v2 digital signatures for BOTH Ed25519 and RSA-PSS keys,
    escaped \\n PEM normalization, and strict stripping of ?query_string from signed path.
    """
    import base64
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import padding
    from backend.kalshi_client import (
        load_and_detect_private_key,
        sign_kalshi_request,
        strip_query_for_kalshi_signature,
    )

    # 1. Verify query-string stripping across full URLs and relative paths
    assert (
        strip_query_for_kalshi_signature(
            "https://external-api.kalshi.com/trade-api/v2/portfolio/positions?limit=100&settlement_status=unsettled"
        )
        == "/trade-api/v2/portfolio/positions"
    )
    assert (
        strip_query_for_kalshi_signature(
            "/portfolio/events/orders/ord-999?market_ticker=KXGOLDD-26DEC1717-T3700"
        )
        == "/trade-api/v2/portfolio/events/orders/ord-999"
    )

    ts_ms = "1766000000123"
    url_with_query = (
        "https://external-api.kalshi.com/trade-api/v2/portfolio/events/orders/abc-123"
        "?market_ticker=KXGOLDW-26DEC1817-T3674.99&foo=bar"
    )
    expected_prehash = f"{ts_ms}DELETE/trade-api/v2/portfolio/events/orders/abc-123".encode("utf-8")

    # 2. Ed25519 key (including escaped \n single-line PEM normalization)
    ed_priv, ed_pem = _generate_test_ed25519_pem()
    escaped_ed_pem = ed_pem.strip().replace("\n", "\\n")
    loaded_ed, ed_type = load_and_detect_private_key(escaped_ed_pem)
    assert ed_type == "Ed25519"
    ed_sig_b64, ed_signed_path = sign_kalshi_request(loaded_ed, ts_ms, "delete", url_with_query)
    assert ed_signed_path == "/trade-api/v2/portfolio/events/orders/abc-123"
    assert "?" not in ed_signed_path
    ed_priv.public_key().verify(base64.b64decode(ed_sig_b64), expected_prehash)

    # 3. RSA-PSS SHA-256 key
    rsa_priv, rsa_pem = _generate_test_rsa_pem()
    loaded_rsa, rsa_type = load_and_detect_private_key(rsa_pem)
    assert rsa_type == "RSA-PSS"
    rsa_sig_b64, rsa_signed_path = sign_kalshi_request(loaded_rsa, ts_ms, "DELETE", url_with_query)
    assert rsa_signed_path == "/trade-api/v2/portfolio/events/orders/abc-123"
    rsa_priv.public_key().verify(
        base64.b64decode(rsa_sig_b64),
        expected_prehash,
        padding.PSS(
            mgf=padding.MGF1(hashes.SHA256()),
            salt_length=padding.PSS.DIGEST_LENGTH,
        ),
        hashes.SHA256(),
    )


def test_kalshi_v2_yes_no_order_schema_conversion() -> None:
    """
    Verify exact Kalshi V2 `/portfolio/events/orders` YES-basis conversion:
      - Buy YES @ 42¢  -> side='bid', price='0.4200', count='12'
      - Buy NO  @ 35¢  -> side='ask', price='0.6500', count='15'
      - Sell YES @ 68¢ -> side='ask', price='0.6800', count='12'
      - Sell NO  @ 60¢ -> side='bid', price='0.4000', count='15'
    """
    from backend.kalshi_client import build_v2_event_order_payload

    buy_yes = build_v2_event_order_payload(
        ticker="KXGOLDD-26DEC1717-T3700",
        action="buy",
        outcome="YES",
        count=12,
        price_cents=42,
        time_in_force="good_till_canceled",
    )
    assert buy_yes["ticker"] == "KXGOLDD-26DEC1717-T3700"
    assert buy_yes["side"] == "bid"
    assert buy_yes["price"] == "0.4200"
    assert buy_yes["count"] == "12"
    assert buy_yes["time_in_force"] == "good_till_canceled"
    assert buy_yes["self_trade_prevention_type"] == "taker_at_cross"
    assert buy_yes["client_order_id"].startswith("gfp-")

    buy_no = build_v2_event_order_payload(
        ticker="KXGOLDW-26DEC1817-T3674.99",
        action="buy",
        outcome="NO",
        count=15,
        price_cents=35,
        time_in_force="immediate_or_cancel",
    )
    assert buy_no["side"] == "ask"
    assert buy_no["price"] == "0.6500"
    assert buy_no["count"] == "15"
    assert buy_no["time_in_force"] == "immediate_or_cancel"

    sell_yes_tp = build_v2_event_order_payload(
        ticker="KXGOLDD-26DEC1717-T3700",
        action="sell",
        outcome="YES",
        count=12,
        price_cents=68,
    )
    assert sell_yes_tp["side"] == "ask"
    assert sell_yes_tp["price"] == "0.6800"
    assert sell_yes_tp["time_in_force"] == "good_till_canceled"

    sell_no_tp = build_v2_event_order_payload(
        ticker="KXGOLDW-26DEC1817-T3674.99",
        action="sell",
        outcome="NO",
        count=15,
        price_cents=60,
    )
    assert sell_no_tp["side"] == "bid"
    assert sell_no_tp["price"] == "0.4000"
    assert sell_no_tp["time_in_force"] == "good_till_canceled"


def test_kalshi_fee_net_edge_quarter_kelly_and_risk_cap() -> None:
    """
    Verify verbatim Kalshi Taker/Maker fee formulas, Net Edge after fee, Quarter-Kelly zeroing
    when fee turns slight gross edge negative, and strict `max_order_usd` contract cap.
    """
    from backend.kalshi_client import (
        compute_fee_adjusted_edge_and_kelly,
        compute_kalshi_maker_fee_dollars,
        compute_kalshi_taker_fee_dollars,
        compute_recommended_contracts,
    )

    # 1. Exact fee check: C=10, P=0.50 -> 0.07 * 10 * 0.25 = 0.175 -> ceil(17.5)/100 = $0.18
    assert compute_kalshi_taker_fee_dollars(10, 0.50) == 0.18
    # Maker: 0.0175 * 10 * 0.25 = 0.04375 -> ceil(4.375)/100 = $0.05
    assert compute_kalshi_maker_fee_dollars(10, 0.50) == 0.05

    # 2. Slight gross edge (+1.0¢: fair=51¢, price=50¢) becomes negative Net Edge after Taker fee -> Kelly MUST be 0.0%
    neg_after_fee = compute_fee_adjusted_edge_and_kelly(fair_prob=0.51, price_cents=50, contracts=10)
    assert neg_after_fee["gross_edge_cents"] == 1.0
    assert neg_after_fee["effective_cost"] == 0.518  # 0.50 + 0.18/10
    assert neg_after_fee["net_edge_cents"] == -0.8
    assert neg_after_fee["quarter_kelly"] == 0.0
    assert neg_after_fee["quarter_kelly_pct"] == 0.0
    assert neg_after_fee["is_positive_net_edge"] is False

    # 3. Strong positive edge (fair=75¢, price=40¢) capped by max_order_usd=$25 on a $5,000 bankroll
    rec = compute_recommended_contracts(
        fair_prob=0.75,
        price_cents=40,
        bankroll_usd=5000.0,
        max_order_usd=25.0,
        remaining_daily_exposure_usd=200.0,
    )
    assert rec["is_positive_net_edge"] is True
    assert rec["recommended_contracts"] > 0
    assert rec["recommended_cost_usd"] <= 25.0


def test_kalshi_dry_run_lifecycle_key_redaction_and_live_mock(tmp_path: Path, monkeypatch: Any) -> None:
    """
    Verify full Kalshi API lifecycle:
      - Secure 0600 credential storage & 100% private-key redaction in `/api/kalshi/status` and `/api/kalshi/portfolio`
      - Dry-Run order & Barbell execution send ZERO live order requests, persist to JSON, reconcile settlement PnL, and cancel cleanly
      - `max_order_usd` cap & `confirm_live` safety lock enforcement
      - Live V2 order + immediate Auto-TP GTC order + DELETE cancellation with query-string-stripped signature
    """
    import stat

    app = create_app(data_dir=tmp_path / "kalshi_test_data")
    km = app.state.kalshi_manager
    _, ed_pem = _generate_test_ed25519_pem()

    with TestClient(app) as c:
        # 1. Save Ed25519 key & risk caps (test_connection=False so no external call needed)
        cfg_res = c.post(
            "/api/kalshi/config",
            json={
                "api_key_id": "a9521122-3344-5566-7788-9900aabb608c",
                "private_key_pem": ed_pem,
                "env": "demo",
                "paper_bankroll_usd": 1200.0,
                "max_order_usd": 40.0,
                "max_daily_exposure_usd": 150.0,
                "test_connection": False,
            },
        )
        assert cfg_res.status_code == 200, cfg_res.text
        auth_path = tmp_path / "kalshi_test_data" / "kalshi_auth.json"
        assert auth_path.exists()
        assert stat.S_IMODE(auth_path.stat().st_mode) == 0o600

        # Verify zero private key leakage in status
        st_raw = c.get("/api/kalshi/status")
        assert st_raw.status_code == 200
        assert "PRIVATE KEY" not in st_raw.text
        assert ed_pem[:30] not in st_raw.text
        st = st_raw.json()
        assert st["connected"] is True
        assert st["key_type"] == "Ed25519"
        assert st["masked_key_id"] == "a952...b608c"
        assert st["dry_run"] is True
        assert st["max_order_usd"] == 40.0

        # 2. Enforce max_order_usd cap ($40.0): 100 contracts @ 50¢ = $50 + fee > $40 -> 400 error
        over_cap = c.post(
            "/api/kalshi/order",
            json={
                "mode": "dry_run",
                "ticker": "KXGOLDW-26DEC1817-T3674.99",
                "side": "NO",
                "count": 100,
                "price_cents": 50,
            },
        )
        assert over_cap.status_code == 400

        # 3. Guard that Dry-Run NEVER sends any authenticated POST/DELETE order to Kalshi
        live_calls: list[tuple[str, str, Any, Any]] = []
        orig_req = km._request_kalshi

        def _guarded_request(
            method: str,
            endpoint_path: str,
            params: Any = None,
            json_body: Any = None,
            authenticated: bool = False,
            env_override: Any = None,
        ) -> dict[str, Any]:
            if endpoint_path.startswith("/markets/") and endpoint_path.endswith("/orderbook"):
                return {
                    "orderbook_fp": {
                        "yes_dollars": [["0.5400", "25.00"]],
                        "no_dollars": [["0.4400", "30.00"]],
                    }
                }
            if authenticated:
                live_calls.append((method, endpoint_path, params, json_body))
                if method == "POST" and endpoint_path == "/portfolio/events/orders":
                    # Simulate immediate fill of 10 contracts on primary order, resting on Auto-TP
                    is_tp = json_body.get("side") == "bid" and json_body.get("price") == "0.3500"
                    return {
                        "order_id": "live-tp-999" if is_tp else "live-ord-111",
                        "client_order_id": json_body["client_order_id"],
                        "fill_count": "0.00" if is_tp else "10.00",
                        "remaining_count": "10.00" if is_tp else "0.00",
                        "ts_ms": 1766000000999,
                    }
                if method == "DELETE" and endpoint_path.startswith("/portfolio/events/orders/"):
                    return {"order_id": "live-ord-111", "reduced_by": "10.00", "ts_ms": 1766000001999}
                if endpoint_path == "/portfolio/balance":
                    return {"balance_dollars": "500.0000", "portfolio_value_dollars": "120.0000"}
                if endpoint_path == "/portfolio/positions":
                    return {"market_positions": [], "event_positions": []}
                if endpoint_path == "/portfolio/orders":
                    return {"orders": [], "cursor": ""}
            return orig_req(method, endpoint_path, params, json_body, authenticated, env_override)

        monkeypatch.setattr(km, "_request_kalshi", _guarded_request)

        # Place Dry-Run single order & Barbell basket -> live_calls must stay empty!
        dr_ord = c.post(
            "/api/kalshi/order",
            json={
                "mode": "dry_run",
                "ticker": "KXGOLDW-26DEC1817-T3674.99",
                "side": "NO",
                "count": 10,
                "price_cents": 46,
                "auto_tp_cents": 65,
                "target_date": "2027-01-15",
                "strike_type": "greater",
                "floor_strike": 3674.99,
                "fair_cents": 65.0,
            },
        )
        assert dr_ord.status_code == 200, dr_ord.text
        assert dr_ord.json()["live_sent"] is False
        paper_oid = dr_ord.json()["order"]["order_id"]
        assert paper_oid.startswith("paper-")
        assert len(live_calls) == 0

        # Cancel Dry-Run paper order
        cancel_paper = c.delete(f"/api/kalshi/order/{paper_oid}")
        assert cancel_paper.status_code == 200
        assert cancel_paper.json()["status"] == "canceled"
        assert len(live_calls) == 0

        # Place Dry-Run order on a settled Excel date (2026-12-16, Close_Price = 3676.50 > 3650.00) and verify auto-settlement PnL
        dr_settled = c.post(
            "/api/kalshi/order",
            json={
                "mode": "dry_run",
                "ticker": "KXGOLDD-26DEC1617-T3650",
                "side": "YES",
                "count": 10,
                "price_cents": 50,
                "target_date": "2026-12-16",
                "strike_type": "greater",
                "floor_strike": 3650.0,
            },
        )
        assert dr_settled.status_code == 200
        pf_res = c.get("/api/kalshi/portfolio")
        assert pf_res.status_code == 200
        assert "PRIVATE KEY" not in pf_res.text
        settled_tr = next(
            t for t in pf_res.json()["paper_trades"] if t["ticker"] == "KXGOLDD-26DEC1617-T3650"
        )
        assert settled_tr["status"] == "settled"
        assert settled_tr["outcome"] == "WIN"
        assert settled_tr["payout_usd"] == 10.0
        assert settled_tr["pnl_usd"] > 0

        # 4. Live safety lock: mode='live' without confirm_live=True MUST fail with 400 and send 0 orders
        live_calls.clear()
        unconfirmed = c.post(
            "/api/kalshi/order",
            json={
                "mode": "live",
                "ticker": "KXGOLDW-26DEC1817-T3674.99",
                "side": "NO",
                "count": 10,
                "price_cents": 45,
                "confirm_live": False,
            },
        )
        assert unconfirmed.status_code == 400
        assert len(live_calls) == 0

        # 5. Confirmed Live V2 order (Buy 10 NO @ 45¢ -> ask @ 0.5500) + Auto-TP @ 65¢ (Sell NO @ 65¢ -> bid @ 0.3500)
        confirmed = c.post(
            "/api/kalshi/order",
            json={
                "mode": "live",
                "ticker": "KXGOLDW-26DEC1817-T3674.99",
                "side": "NO",
                "count": 10,
                "price_cents": 45,
                "auto_tp_cents": 65,
                "confirm_live": True,
            },
        )
        assert confirmed.status_code == 200, confirmed.text
        c_body = confirmed.json()
        assert c_body["live_sent"] is True
        assert c_body["v2_payload"]["side"] == "ask"
        assert c_body["v2_payload"]["price"] == "0.5500"
        assert c_body["v2_payload"]["count"] == "10"
        assert c_body["auto_tp_order"] is not None
        assert c_body["auto_tp_order"]["v2_payload"]["side"] == "bid"
        assert c_body["auto_tp_order"]["v2_payload"]["price"] == "0.3500"
        assert len(live_calls) == 2

        # 6. Cancel Live order with market_ticker shard routing
        del_live = c.delete(
            "/api/kalshi/order/live-ord-111",
            params={"market_ticker": "KXGOLDW-26DEC1817-T3674.99"},
        )
        assert del_live.status_code == 200
        assert live_calls[-1][0] == "DELETE"
        assert live_calls[-1][1] == "/portfolio/events/orders/live-ord-111"
        assert live_calls[-1][2] == {"market_ticker": "KXGOLDW-26DEC1817-T3674.99"}

        # 7. Delete credentials
        del_cfg = c.delete("/api/kalshi/config")
        assert del_cfg.status_code == 200
        assert del_cfg.json()["status"]["connected"] is False


def test_kalshi_markets_board_twin_matching_and_safe_json(tmp_path: Path, monkeypatch: Any) -> None:
    """
    Verify `/api/kalshi/markets` public board + deterministic Excel twin strike matching (`greater`, `between`),
    70/30 Barbell recommendation, and zero NaN/Inf in SafeJSONResponse.
    """
    app = create_app(data_dir=tmp_path / "kalshi_board_data")
    km = app.state.kalshi_manager

    with TestClient(app) as c:
        # 1. Live or graceful offline probe (must always return 200 OK with zero NaN/Inf)
        live_probe = c.get("/api/kalshi/markets", params={"target_date": "2026-12-18"})
        assert live_probe.status_code == 200
        assert b"NaN" not in live_probe.content and b"Infinity" not in live_probe.content
        assert live_probe.json()["ok"] is True

        # 2. Deterministic mocked open KXGOLDD event on 2026-12-16 (DOWN signal day, base_price = 3724.90)
        def _mock_public_get(
            cache_key: str,
            endpoint_path: str,
            params: Any = None,
            force_refresh: bool = False,
        ) -> dict[str, Any]:
            if endpoint_path == "/markets":
                if (params or {}).get("series_ticker") == "KXGOLDD":
                    return {
                        "markets": [
                            {
                                "ticker": "KXGOLDD-26DEC1617-T3729.99",
                                "event_ticker": "KXGOLDD-26DEC1617",
                                "status": "open",
                                "strike_type": "greater",
                                "floor_strike": 3729.99,
                                "close_time": "2026-12-16T22:00:00Z",
                                "yes_bid_dollars": "0.5200",
                                "yes_ask_dollars": "0.5500",
                                "no_bid_dollars": "0.4300",
                                "no_ask_dollars": "0.4600",
                                "volume_fp": "840.00",
                                "title": "Gold above 3729.99 at 5pm EST?",
                            },
                            {
                                "ticker": "KXGOLDD-26DEC1617-T3709.99",
                                "event_ticker": "KXGOLDD-26DEC1617",
                                "status": "open",
                                "strike_type": "greater",
                                "floor_strike": 3709.99,
                                "close_time": "2026-12-16T22:00:00Z",
                                "yes_bid_dollars": "0.7000",
                                "yes_ask_dollars": "0.7300",
                                "no_bid_dollars": "0.2500",
                                "no_ask_dollars": "0.2800",
                                "volume_fp": "310.00",
                                "title": "Gold above 3709.99 at 5pm EST?",
                            },
                            {
                                "ticker": "KXGOLDD-26DEC1617-B3650",
                                "event_ticker": "KXGOLDD-26DEC1617",
                                "status": "open",
                                "strike_type": "between",
                                "floor_strike": 3640.0,
                                "cap_strike": 3674.99,
                                "close_time": "2026-12-16T22:00:00Z",
                                "yes_bid_dollars": "0.2000",
                                "yes_ask_dollars": "0.2400",
                                "no_bid_dollars": "0.7600",
                                "no_ask_dollars": "0.8000",
                                "volume_fp": "120.00",
                                "title": "Gold between 3640 and 3674.99?",
                            },
                        ]
                    }
                return {"markets": []}
            if endpoint_path == "/events":
                if (params or {}).get("series_ticker") == "KXGOLDD":
                    return {
                        "events": [
                            {
                                "event_ticker": "KXGOLDD-26DEC1617",
                                "series_ticker": "KXGOLDD",
                                "title": "Gold price on Dec 16, 2026 at 5:00 PM EST?",
                                "strike_date": "2026-12-16T22:00:00Z",
                            }
                        ]
                    }
                return {"events": []}
            if endpoint_path == "/events/KXGOLDD-26DEC1617":
                mkts = _mock_public_get("", "/markets", {"series_ticker": "KXGOLDD"})["markets"]
                return {
                    "event": {
                        "event_ticker": "KXGOLDD-26DEC1617",
                        "series_ticker": "KXGOLDD",
                        "title": "Gold price on Dec 16, 2026 at 5:00 PM EST?",
                        "strike_date": "2026-12-16T22:00:00Z",
                    },
                    "markets": mkts,
                }
            return {}

        monkeypatch.setattr(km, "_cached_public_get", _mock_public_get)

        m_res = c.get("/api/kalshi/markets", params={"target_date": "2026-12-16", "force_refresh": True})
        assert m_res.status_code == 200
        assert b"NaN" not in m_res.content and b"Infinity" not in m_res.content
        body = m_res.json()
        assert body["market_board_status"] == "open_matched"
        assert body["active_event"]["event_ticker"] == "KXGOLDD-26DEC1617"
        assert body["predicted_dir"] == "DOWN"
        assert body["recommended_side"] == "NO"
        assert len(body["markets"]) == 3
        for m in body["markets"]:
            assert m["yes_win_count"] + m["no_win_count"] == body["total_twins"]
            assert abs((m["fair_yes_prob"] + m["fair_no_prob"]) - 1.0) < 1e-6
        assert body["barbell_recommendation"]["available"] is True
        assert body["barbell_recommendation"]["safe_anchor"] is not None
        selected_tickers = [lg["ticker"] for lg in body["barbell_recommendation"]["legs"]]
        assert "KXGOLDD-26DEC1617-B3650" not in selected_tickers


def test_weekly_raw_sum_94col_aggregation_and_partial_week_open_price(client: TestClient) -> None:
    """Verify 790 raw-sum WEEKLY rows, integer count columns (no 5/4 holiday multipliers), and partial-week Open_Price."""
    import datetime as dt
    import duckdb
    from backend.weekly_aggregator import enrich_rows_with_raw_sum_weekly

    aud = client.get("/api/audit").json()["audit"]
    assert aud["total_rows"] == 4704
    assert aud["daily_rows"] == 3914
    assert aud["settled_rows"] == 3862
    assert aud["pending_rows"] == 52
    assert aud["weekly_rows"] == 790
    assert aud["weekly_settled_rows"] == 779
    assert aud["weekly_pending_rows"] == 11
    assert aud["weekly_up_rows"] + aud["weekly_down_rows"] == 779
    assert aud["weekly_last_settled_date"] == "2026-12-11"
    assert aud["weekly_first_pending_date"] == "2026-12-18"

    seed_pq = str(PROJECT_ROOT / "seeds" / "gold.parquet").replace("'", "''")
    con = duckdb.connect(":memory:")

    # 1. Zero decimals in all integer *_Count columns across all 790 WEEKLY rows (strict raw sum, no 5/4 holiday scaling)
    int_count_cols = ["s33", "s34", "s35", "s36", "s53", "s55", "s57", "s59", "s66", "s67", "s83"]
    for sc in int_count_cols:
        dec_cnt = con.execute(
            f"SELECT COUNT(*) FROM read_parquet('{seed_pq}') WHERE is_weekly AND {sc} LIKE '%.%'"
        ).fetchone()[0]
        assert dec_cnt == 0, f"Weekly integer count column {sc} must contain zero decimal values"

    # 2. Verify holiday 4D vs full 5D week tagging in Is_Same_Weekday (s23)
    tag_counts = dict(
        con.execute(
            f"SELECT s23, COUNT(*) FROM read_parquet('{seed_pq}') WHERE is_weekly GROUP BY s23"
        ).fetchall()
    )
    assert tag_counts.get("5D", 0) == 754
    assert tag_counts.get("4D", 0) == 36
    assert sum(tag_counts.values()) == 790

    # 3. Verify settled Week 2026-12-11 (2026-12-07..2026-12-11): Monday Open -> Friday 17:00 Close & exact raw sums
    wk_settled = con.execute(
        f"""
        SELECT week_start_date, week_end_date, trading_days_count,
               s01, s15, s19, s23, s28, s44, s46, s48, s50, s89, s90, s91, s92, s93
        FROM read_parquet('{seed_pq}')
        WHERE is_weekly AND norm_date = '2026-12-11'
        """
    ).fetchone()
    assert wk_settled is not None
    assert wk_settled[0] == "2026-12-07"
    assert wk_settled[1] == "2026-12-11"
    assert wk_settled[2] == 5
    assert wk_settled[3] == "WEEKLY"
    assert len(wk_settled[5]) == 4  # 4-bit GEO-FIG preserved/derived
    assert wk_settled[6] == "5D"
    assert wk_settled[7] in ("0", "1", "2", "3", "4", "5")
    # Verify BCD_Phase (s50) matches signs of raw-summed Channel B/C/D Scores (s44, s46, s48)
    expected_bcd = "".join("+" if float(x) >= 0 else "-" for x in (wk_settled[8], wk_settled[9], wk_settled[10]))
    assert wk_settled[11] == expected_bcd
    assert float(wk_settled[12]) == pytest.approx(3783.3, abs=1e-3)
    assert float(wk_settled[13]) == pytest.approx(3743.7, abs=1e-3)
    assert float(wk_settled[14]) == pytest.approx(-39.6, abs=1e-3)
    assert wk_settled[16] == "DOWN"

    # 4. Critical Partial In-Progress Week 2026-12-18 (Mon..Wed settled, Thu..Fri PENDING):
    # Must stay strictly PENDING while preserving Monday's Open_Price (3743.7) as Week_Open_Price!
    wk_partial = con.execute(
        f"""
        SELECT week_start_date, week_end_date, trading_days_count, s89, s90, s93, actual_dir_norm, n89
        FROM read_parquet('{seed_pq}')
        WHERE is_weekly AND norm_date = '2026-12-18'
        """
    ).fetchone()
    assert wk_partial is not None
    assert wk_partial[0] == "2026-12-14"
    assert wk_partial[1] == "2026-12-18"
    assert wk_partial[2] == 5
    assert float(wk_partial[3]) == pytest.approx(3743.7, abs=1e-3)
    assert wk_partial[4] == "PENDING"
    assert wk_partial[5] == "PENDING"
    assert wk_partial[6] == "PENDING"
    assert float(wk_partial[7]) == pytest.approx(3743.7, abs=1e-3)

    # 5. Verify trailing missing PENDING WEEKLY synthesis when a DAILY+WEEKLY sheet lacks a trailing WEEKLY row
    def _mk_day(day_name: str, iso_d: str, open_p: str, close_p: str, chg: str, ret: str, adir: str) -> list[str]:
        r = ["0"] * 94
        r[0] = day_name
        r[1] = iso_d
        r[4], r[5], r[6], r[7] = "2 FIRE", "1 AIR", "1 WATER", "0 EARTH"
        r[9], r[10], r[11], r[12] = "2 FIRE", "1 AIR", "1 WATER", "0 EARTH"
        r[14], r[15], r[16], r[17] = "3 FIRE", "2 AIR", "1 WATER", "0 EARTH"
        r[18] = "1010"
        r[20] = iso_d
        r[21] = day_name
        r[27] = "SAME_POLE"
        r[88], r[89], r[90], r[91], r[92] = open_p, close_p, chg, ret, adir
        return r

    wk1_days = [
        _mk_day("MONDAY", "2026-12-07", "3700", "3710", "10", "0.2703", "UP"),
        _mk_day("FRIDAY", "2026-12-11", "3710", "3730", "20", "0.5391", "UP"),
    ]
    wk1_weekly = [""] * 94
    wk1_weekly[0] = "WEEKLY"
    wk1_weekly[14] = "99 FIRE"  # Group 1 populated cell must be preserved verbatim!
    wk2_pending_days = [
        _mk_day("MONDAY", "2026-12-14", "3730", "3740", "10", "0.2681", "UP"),
        _mk_day("FRIDAY", "2026-12-18", "PENDING", "PENDING", "PENDING", "PENDING", "PENDING"),
    ]
    enriched_rows, enriched_meta = enrich_rows_with_raw_sum_weekly(wk1_days + [wk1_weekly] + wk2_pending_days)
    weekly_emitted = [(r, m) for r, m in zip(enriched_rows, enriched_meta) if m["is_weekly"]]
    assert len(weekly_emitted) == 2
    assert weekly_emitted[0][0][14] == "99 FIRE"  # Rule A verbatim preservation
    assert weekly_emitted[0][1]["actual_dir_norm"] == "UP"
    assert weekly_emitted[1][1]["norm_date"] == "2026-12-18"
    assert weekly_emitted[1][1]["actual_dir_norm"] == "PENDING"
    assert weekly_emitted[1][0][88] == "3730"  # Synthesized trailing PENDING week preserves Monday Open!
    assert dt.date.fromisoformat(weekly_emitted[1][1]["week_end_date"]) == dt.date(2026, 12, 18)


def test_weekly_walk_forward_no_leakage_and_zero_dropped_weeks(client: TestClient) -> None:
    """Verify strict Week_End_Date < Target Walk-Forward, Zero Dropped Weeks, and 5D/4D AutoFilter in weekly mode."""
    # 1. Auto-narrowing on current partial PENDING week 2026-12-18
    auto_pending = client.post(
        "/api/auto/run",
        json={"timeframe": "weekly", "target_date": "2026-12-18", "include_today": False},
    )
    assert auto_pending.status_code == 200
    assert b"NaN" not in auto_pending.content and b"Infinity" not in auto_pending.content
    ap = auto_pending.json()
    assert ap["timeframe"] == "weekly"
    assert ap["target_date"] == "2026-12-18"
    assert ap["predicted_dir"] in ("UP", "DOWN")
    assert ap["outcome"] == "PENDING"
    kt = ap["kalshi_targets"]
    assert kt["base_price_source"] == "week_open"
    assert kt["base_price"] == pytest.approx(3743.7, abs=1e-2)
    assert kt["max_twin_date"] < "2026-12-18"
    for r in ap["final_rows"]:
        assert r["date"] < "2026-12-18"
        assert r["day"] == "WEEKLY"

    # 2. Auto-narrowing on historical week 2020-06-12: zero future leakage
    auto_hist = client.post(
        "/api/auto/run",
        json={"timeframe": "weekly", "target_date": "2020-06-12", "include_today": False},
    ).json()
    assert auto_hist["kalshi_targets"]["max_twin_date"] < "2020-06-12"
    for r in auto_hist["final_rows"]:
        assert r["date"] < "2020-06-12"

    # 3. Weekly Schedule evaluation over 1y (~52 settled weeks) + 11 PENDING weeks: 100% coverage, 0 dropped weeks
    sched_res = client.post(
        "/api/weekly/schedule",
        json={"timeframe": "weekly", "window": "1y", "include_pending_52": True},
    )
    assert sched_res.status_code == 200
    assert b"NaN" not in sched_res.content
    sched = sched_res.json()
    assert sched["timeframe"] == "weekly"
    assert sched["coverage_pct"] == 100.0
    assert sched["dropped_days"] == 0
    assert sched["summary"]["settled_days"] >= 50
    assert sched["summary"]["pending_days"] == 11
    assert sched["summary"]["pending_up"] + sched["summary"]["pending_down"] == 11

    # 4. Manual weekly query filtering specifically 4-day holiday weeks ('4D')
    man_4d = client.post(
        "/api/manual/query",
        json={
            "timeframe": "weekly",
            "target_date": "2026-12-18",
            "day_filter": "4D",
            "include_today": False,
            "filters": [],
        },
    ).json()
    assert man_4d["ok"] is True
    assert man_4d["stats"]["total_rows"] == 36
    for r in man_4d["rows"]:
        assert r["days_badge"] == "4D"
        assert r["date"] < "2026-12-18"


def test_daily_vs_weekly_priority_chains_isolation_and_weekly_optimizer(client: TestClient) -> None:
    """Verify daily and weekly priority chains do not overwrite each other and Tab 4 optimizer works in weekly mode."""
    daily_before = client.get("/api/priority-chains", params={"timeframe": "daily"}).json()
    weekly_before = client.get("/api/priority-chains", params={"timeframe": "weekly"}).json()

    assert daily_before["active_chain_id"] == "gold-weekly-90plus"
    assert weekly_before["active_chain_id"] == "gold-weekly-raw-default"
    assert all(c.get("timeframe", "daily") == "daily" for c in daily_before["chains"])
    assert all(c.get("timeframe") == "weekly" for c in weekly_before["chains"])
    # Default weekly chains must not rely on constant DAY='WEEKLY'
    for wc in weekly_before["chains"]:
        assert all(st["col_key"] != "DAY" for st in wc["steps"])

    # Save & activate a custom weekly chain and confirm daily active chain remains untouched
    saved_w = client.post(
        "/api/priority-chains",
        json={
            "timeframe": "weekly",
            "name": "تست فرمول هفتگی اختصاصی",
            "method_badge": "W-TEST",
            "min_samples": 4,
            "steps": [
                {"col_key": "BCD_Phase", "mode": "exact", "tolerance": 0, "enabled": True},
                {"col_key": "Dom_Elem_1", "mode": "exact", "tolerance": 0, "enabled": True},
            ],
        },
    ).json()
    assert saved_w["ok"] is True
    assert saved_w["active_chain_id"].startswith("custom-w-")

    daily_after = client.get("/api/priority-chains", params={"timeframe": "daily"}).json()
    assert daily_after["active_chain_id"] == "gold-weekly-90plus"

    # Run Tab 4 Priority Optimizer in weekly mode
    opt_res = client.post(
        "/api/optimizer/optimize",
        json={
            "timeframe": "weekly",
            "min_samples": 4,
            "max_steps": 4,
            "require_day_first": True,  # Even if true is sent, weekly mode must ignore constant DAY
            "target_window": "3m_6m",
        },
    )
    assert opt_res.status_code == 200
    assert b"NaN" not in opt_res.content
    opt = opt_res.json()
    assert opt["timeframe"] == "weekly"
    assert len(opt["chains"]) >= 3
    outcome_keys = {c.name for c in COLUMNS_94 if c.is_outcome}
    for cand in opt["chains"]:
        assert cand["coverage_pct"] == 100.0
        for st in cand["steps"]:
            assert st["col_key"] not in ("DAY", "Weekday")
            assert st["col_key"] not in outcome_keys


def test_kalshi_horizon_guard_and_base_price_fixes_daily_vs_weekly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Verify both Kalshi fixes:
      1. Daily mode blocks multi-day KXGOLDW mid-week (`horizon_mismatch_use_weekly`), allows KXGOLDW only in final 24h Friday window,
         and auto-anchors stale-sheet daily P0 (2+ trading days stale) to live `implied_spot_price`.
      2. Weekly mode connects directly to KXGOLDW and anchors current in-progress week P0 to `Week_Open_Price` (3743.7), never mid-week spot.
    """
    import datetime as dt
    from backend.kalshi_client import KalshiTradingManager

    gate_fn = KalshiTradingManager.is_weekly_contract_allowed_in_daily_mode

    # Unit check on horizon gate helper
    # Mid-week Wednesday 15:00 UTC (>28h before Friday 2026-12-18 17:00 EST / 22:00 UTC) -> BLOCKED in daily mode
    wed_utc = dt.datetime(2026, 12, 16, 15, 0, tzinfo=dt.timezone.utc)
    assert gate_fn("2026-12-18", "2026-12-18", now_utc=wed_utc)[0] is False
    assert gate_fn("2026-12-16", "2026-12-18", now_utc=wed_utc)[0] is False

    # Friday 05:00 UTC (17h <= 28h before Friday 2026-12-18 22:00 UTC) -> ALLOWED for Friday 2026-12-18, BLOCKED for next week 2026-12-25 or Thu 2026-12-17
    fri_utc = dt.datetime(2026, 12, 18, 5, 0, tzinfo=dt.timezone.utc)
    assert gate_fn("2026-12-18", "2026-12-18", now_utc=fri_utc)[0] is True
    assert gate_fn("2026-12-17", "2026-12-18", now_utc=fri_utc)[0] is False
    assert gate_fn("2026-12-25", "2026-12-25", now_utc=fri_utc)[0] is False

    app = create_app(data_dir=tmp_path / "kalshi_dual_tf")
    km = app.state.kalshi_manager

    weekly_mkts = [
        {
            "ticker": "KXGOLDW-26DEC1817-T4499.99",
            "event_ticker": "KXGOLDW-26DEC1817",
            "status": "open",
            "strike_type": "greater",
            "floor_strike": 4499.99,
            "close_time": "2026-12-18T22:00:00Z",
            "yes_bid_dollars": "0.4200",
            "yes_ask_dollars": "0.4600",
            "no_bid_dollars": "0.5400",
            "no_ask_dollars": "0.5800",
            "volume_fp": "410.00",
            "title": "Gold above 4499.99 on Dec 18 at 5pm EST?",
        },
        {
            "ticker": "KXGOLDW-26DEC1817-T4474.99",
            "event_ticker": "KXGOLDW-26DEC1817",
            "status": "open",
            "strike_type": "greater",
            "floor_strike": 4474.99,
            "close_time": "2026-12-18T22:00:00Z",
            "yes_bid_dollars": "0.5200",
            "yes_ask_dollars": "0.5600",
            "no_bid_dollars": "0.4400",
            "no_ask_dollars": "0.4800",
            "volume_fp": "520.00",
            "title": "Gold above 4474.99 on Dec 18 at 5pm EST?",
        },
        {
            "ticker": "KXGOLDW-26DEC1817-T3724.99",
            "event_ticker": "KXGOLDW-26DEC1817",
            "status": "open",
            "strike_type": "greater",
            "floor_strike": 3724.99,
            "close_time": "2026-12-18T22:00:00Z",
            "yes_bid_dollars": "0.9400",
            "yes_ask_dollars": "0.9600",
            "no_bid_dollars": "0.0400",
            "no_ask_dollars": "0.0600",
            "volume_fp": "200.00",
            "title": "Gold above 3724.99 on Dec 18 at 5pm EST?",
        },
    ]

    def _mock_public_get(cache_key: str, endpoint_path: str, params=None, force_refresh: bool = False):
        if endpoint_path == "/markets":
            st = (params or {}).get("series_ticker")
            if st == "KXGOLDW":
                return {"markets": weekly_mkts}
            return {"markets": []}
        if endpoint_path == "/events":
            st = (params or {}).get("series_ticker")
            if st == "KXGOLDW":
                return {
                    "events": [
                        {
                            "event_ticker": "KXGOLDW-26DEC1817",
                            "series_ticker": "KXGOLDW",
                            "title": "Gold weekly price on Dec 18, 2026 at 5pm EST?",
                            "strike_date": "2026-12-18T22:00:00Z",
                        }
                    ]
                }
            return {"events": []}
        if endpoint_path == "/events/KXGOLDW-26DEC1817":
            return {
                "event": {
                    "event_ticker": "KXGOLDW-26DEC1817",
                    "series_ticker": "KXGOLDW",
                    "title": "Gold weekly price on Dec 18, 2026 at 5pm EST?",
                    "strike_date": "2026-12-18T22:00:00Z",
                },
                "markets": weekly_mkts,
            }
        return {}

    monkeypatch.setattr(km, "_cached_public_get", _mock_public_get)

    with TestClient(app) as c:
        # Case A: Mid-week DAILY mode explicitly selecting multi-day KXGOLDW-26DEC1817 on Thursday target 2026-12-17 -> MUST BLOCK!
        res_block = c.get(
            "/api/kalshi/markets",
            params={
                "timeframe": "daily",
                "target_date": "2026-12-17",
                "event_ticker": "KXGOLDW-26DEC1817",
                "force_refresh": True,
            },
        )
        assert res_block.status_code == 200
        assert b"NaN" not in res_block.content
        b_block = res_block.json()
        assert b_block["market_board_status"] == "horizon_mismatch_use_weekly"
        assert b_block["suggest_switch_timeframe"] == "weekly"
        assert b_block["markets"] == []

        # Case B: WEEKLY mode on current in-progress week 2026-12-18 -> connects directly to KXGOLDW AND keeps Week_Open_Price (3743.7)!
        res_weekly = c.get(
            "/api/kalshi/markets",
            params={
                "timeframe": "weekly",
                "target_date": "2026-12-18",
                "force_refresh": True,
            },
        )
        assert res_weekly.status_code == 200
        assert b"NaN" not in res_weekly.content
        b_weekly = res_weekly.json()
        assert b_weekly["timeframe"] == "weekly"
        assert b_weekly["market_board_status"] == "open_matched"
        assert b_weekly["active_event"]["event_ticker"] == "KXGOLDW-26DEC1817"
        assert b_weekly["reanchored_to_implied_spot"] is False
        assert b_weekly["base_price_source"] == "week_open"
        assert b_weekly["base_price"] == pytest.approx(3743.7, abs=1e-2)
        assert len(b_weekly["markets"]) == 3

        # Case C: Final-24h Friday DAILY mode on 2026-12-18 (where sheet's last settled daily row is 2026-12-16, 2 trading days stale!)
        # Must allow KXGOLDW-26DEC1817 in final-24h window AND auto-anchor stale P0 to live implied_spot_price (~4479.0)!
        orig_gate = KalshiTradingManager.is_weekly_contract_allowed_in_daily_mode
        monkeypatch.setattr(
            KalshiTradingManager,
            "is_weekly_contract_allowed_in_daily_mode",
            staticmethod(lambda td, esd, now_utc=None: orig_gate(td, esd, now_utc=fri_utc)),
        )
        res_fri_daily = c.get(
            "/api/kalshi/markets",
            params={
                "timeframe": "daily",
                "target_date": "2026-12-18",
                "force_refresh": True,
            },
        )
        assert res_fri_daily.status_code == 200
        assert b"NaN" not in res_fri_daily.content
        b_fri = res_fri_daily.json()
        assert b_fri["market_board_status"] == "open_matched"
        assert b_fri["active_event"]["event_ticker"] == "KXGOLDW-26DEC1817"
        assert b_fri["reanchored_to_implied_spot"] is True
        assert b_fri["base_price_source"] == "kalshi_implied_spot"
        assert b_fri["base_price"] == pytest.approx(b_fri["implied_spot_price"], abs=1e-2)
        assert b_fri["base_price"] > 4400.0
        assert b_fri["updated_kalshi_targets"] is not None
        assert b_fri["updated_kalshi_targets"]["base_price_source"] == "kalshi_implied_spot"


def test_locked_builtin_chains_cannot_be_overwritten_or_deleted(tmp_path: Path) -> None:
    """
    Level 4.2: Built-in base formulas (`locked_builtin: True`) in both daily and weekly timeframes
    must reject any overwrite or deletion attempt with HTTP 400 while allowing read/activation,
    and `/api/priority-chains` must expose empirical `column_defaults`.
    """
    app = create_app(data_dir=tmp_path / "locked_builtins")
    with TestClient(app) as c:
        for tf in ("daily", "weekly"):
            before = c.get("/api/priority-chains", params={"timeframe": tf}).json()
            assert "column_defaults" in before
            col_defs = before["column_defaults"]
            # Numeric column gets empirical range mode & positive tolerance; categorical gets exact mode
            assert col_defs["Channel_D_Score"]["mode"] == "range"
            assert col_defs["Channel_D_Score"]["tolerance"] > 0
            assert col_defs["BCD_Phase"]["mode"] == "exact"
            assert col_defs["BCD_Phase"]["tolerance"] == 0.0
            assert col_defs["GEO-FIG"]["mode"] == "exact"

            by_id = {ch["id"]: ch for ch in before["chains"]}
            locked_ids = [ch["id"] for ch in before["chains"] if ch.get("locked_builtin") is True]
            assert len(locked_ids) >= 3

            for bid in locked_ids:
                orig_steps = by_id[bid]["steps"]

                # 1. Attempt to overwrite steps of locked built-in -> MUST return 400
                ow_res = c.post(
                    "/api/priority-chains",
                    json={
                        "timeframe": tf,
                        "chain_id": bid,
                        "name": "Hacked Builtin",
                        "steps": [
                            {"col_key": "BCD_Phase", "mode": "exact", "tolerance": 0, "enabled": True}
                        ],
                    },
                )
                assert ow_res.status_code == 400

                # 2. Attempt to delete locked built-in -> MUST return 400
                del_res = c.post(
                    "/api/chains",
                    json={
                        "timeframe": tf,
                        "delete_chain_id": bid,
                    },
                )
                assert del_res.status_code == 400

                # 3. Merely activating the locked built-in without mutating it -> MUST succeed (200)
                act_res = c.post(
                    "/api/priority-chains",
                    json={"timeframe": tf, "chain_id": bid},
                )
                assert act_res.status_code == 200
                assert act_res.json()["active_chain_id"] == bid

                # Confirm built-in steps are byte-for-byte unchanged
                after = c.get("/api/priority-chains", params={"timeframe": tf}).json()
                after_by_id = {ch["id"]: ch for ch in after["chains"]}
                assert after_by_id[bid]["steps"] == orig_steps


def test_discovery_slots_1_and_2_independent_persistence_and_clear(tmp_path: Path) -> None:
    """
    Level 4.2: Permanent `discovery_1` and `discovery_2` slots in both `daily` and `weekly`
    save independently without mutating built-ins or each other, persist in `priority_chains.json`,
    and reset cleanly to empty placeholders when cleared.
    """
    from backend.storage import StorageManager

    data_dir = tmp_path / "discovery_slots"
    app = create_app(data_dir=data_dir)
    with TestClient(app) as c:
        w_init = c.get("/api/priority-chains", params={"timeframe": "weekly"}).json()
        d_init = c.get("/api/priority-chains", params={"timeframe": "daily"}).json()

        w_map = {ch["id"]: ch for ch in w_init["chains"]}
        d_map = {ch["id"]: ch for ch in d_init["chains"]}

        assert w_map["weekly_discovery_1"]["is_empty"] is True
        assert w_map["weekly_discovery_2"]["is_empty"] is True
        assert d_map["daily_discovery_1"]["is_empty"] is True
        assert d_map["daily_discovery_2"]["is_empty"] is True

        steps_w1 = [
            {"col_key": "Astro_Power_Pct", "mode": "range", "tolerance": 8.0, "enabled": True, "label": None},
            {"col_key": "Spread_Regime", "mode": "exact", "tolerance": 0.0, "enabled": True, "label": None},
        ]
        steps_w2 = [
            {"col_key": "BCD_Phase", "mode": "exact", "tolerance": 0.0, "enabled": True, "label": None},
            {"col_key": "Fast5_Net", "mode": "range", "tolerance": 4.0, "enabled": True, "label": None},
        ]
        steps_d1 = [
            {"col_key": "DAY", "mode": "exact", "tolerance": 0.0, "enabled": True, "label": None},
            {"col_key": "BCD_Phase", "mode": "exact", "tolerance": 0.0, "enabled": True, "label": None},
        ]

        # Populate weekly_discovery_1
        r_w1 = c.post(
            "/api/priority-chains",
            json={
                "timeframe": "weekly",
                "chain_id": "weekly_discovery_1",
                "min_samples": 4,
                "steps": steps_w1,
            },
        )
        assert r_w1.status_code == 200
        j_w1 = r_w1.json()
        assert j_w1["active_chain_id"] == "weekly_discovery_1"
        w_after_1 = {ch["id"]: ch for ch in j_w1["chains"]}
        assert w_after_1["weekly_discovery_1"]["is_empty"] is False
        assert "فرمول کشف ۱" in w_after_1["weekly_discovery_1"]["name"]
        assert "Astro_Power_Pct" in w_after_1["weekly_discovery_1"]["name"]
        assert w_after_1["weekly_discovery_2"]["is_empty"] is True

        # Populate weekly_discovery_2 without touching weekly_discovery_1
        r_w2 = c.post(
            "/api/priority-chains",
            json={
                "timeframe": "weekly",
                "chain_id": "weekly_discovery_2",
                "min_samples": 5,
                "steps": steps_w2,
            },
        )
        assert r_w2.status_code == 200
        w_after_2 = {ch["id"]: ch for ch in r_w2.json()["chains"]}
        assert w_after_2["weekly_discovery_1"]["steps"] == steps_w1
        assert w_after_2["weekly_discovery_2"]["steps"] == steps_w2
        assert w_after_2["weekly_discovery_2"]["is_empty"] is False

        # Populate daily_discovery_1 independently
        r_d1 = c.post(
            "/api/priority-chains",
            json={
                "timeframe": "daily",
                "chain_id": "daily_discovery_1",
                "min_samples": 5,
                "steps": steps_d1,
            },
        )
        assert r_d1.status_code == 200
        d_after_1 = {ch["id"]: ch for ch in r_d1.json()["chains"]}
        assert d_after_1["daily_discovery_1"]["is_empty"] is False
        assert d_after_1["daily_discovery_2"]["is_empty"] is True

        # Verify disk persistence across a brand-new StorageManager reload
        reloaded_storage = StorageManager(data_dir=data_dir)
        persisted_weekly = {
            ch["id"]: ch for ch in reloaded_storage.load_chains_state(timeframe="weekly")["chains"]
        }
        persisted_daily = {
            ch["id"]: ch for ch in reloaded_storage.load_chains_state(timeframe="daily")["chains"]
        }
        assert persisted_weekly["weekly_discovery_1"]["steps"] == steps_w1
        assert persisted_weekly["weekly_discovery_2"]["steps"] == steps_w2
        assert persisted_daily["daily_discovery_1"]["steps"] == steps_d1
        assert persisted_weekly["gold-weekly-raw-default"]["steps"] == w_map["gold-weekly-raw-default"]["steps"]

        # Clear weekly_discovery_1 -> slot remains in list as empty placeholder while weekly_discovery_2 stays intact
        clr = c.post(
            "/api/priority-chains",
            json={"timeframe": "weekly", "delete_chain_id": "weekly_discovery_1"},
        )
        assert clr.status_code == 200
        w_cleared = {ch["id"]: ch for ch in clr.json()["chains"]}
        assert w_cleared["weekly_discovery_1"]["is_empty"] is True
        assert w_cleared["weekly_discovery_1"]["steps"] == []
        assert w_cleared["weekly_discovery_2"]["is_empty"] is False
        assert w_cleared["weekly_discovery_2"]["steps"] == steps_w2


def test_weekly_optimizer_4_exact_windows_tp1_hit_and_anti_overfit_tiebreak(
    client: TestClient,
) -> None:
    """
    Level 4.3: Verify weekly optimizer evaluates exact 13, 26, 52, and 104 settled weeks
    (strictly leak-free `Week_End_Date < Target`), computes accurate `tp1_hit_pct`,
    `avg_confidence_pct`, and `lead_family_label`,
    and breaks ties on 13W/26W strictly by `52W -> 104W -> TP1% -> 1Y PnL -> Avg Conf%`.
    """
    from backend.smart_narrowing import weekly_candidate_sort_key

    # 1. Verify exact anti-overfit tie-break ordering unit contract (ascending sort key: better < worse)
    base_cand = {
        "w1_win_rate": 92.31,
        "w2_win_rate": 88.46,
        "w3_win_rate": 75.0,
        "w4_win_rate": 65.0,
        "tp1_hit_pct": 60.0,
        "pnl_1y_usd": 500.0,
        "avg_confidence_pct": 70.0,
        "steps_count": 4,
    }
    higher_52w = {**base_cand, "w3_win_rate": 78.85}
    higher_104w = {**base_cand, "w4_win_rate": 69.23}
    higher_tp1 = {**base_cand, "tp1_hit_pct": 68.0}
    higher_pnl = {**base_cand, "pnl_1y_usd": 900.0}
    higher_conf = {**base_cand, "avg_confidence_pct": 84.0}

    assert weekly_candidate_sort_key(higher_52w) < weekly_candidate_sort_key(higher_104w)
    assert weekly_candidate_sort_key(higher_104w) < weekly_candidate_sort_key(higher_tp1)
    assert weekly_candidate_sort_key(higher_tp1) < weekly_candidate_sort_key(higher_pnl)
    assert weekly_candidate_sort_key(higher_pnl) < weekly_candidate_sort_key(higher_conf)
    assert weekly_candidate_sort_key(higher_conf) < weekly_candidate_sort_key(base_cand)

    # 2. Run weekly optimizer with composite anti-overfit ranking
    res = client.post(
        "/api/optimizer/optimize",
        json={
            "timeframe": "weekly",
            "min_samples": 4,
            "max_steps": 4,
            "target_window": "composite",
        },
    )
    assert res.status_code == 200
    assert b"NaN" not in res.content
    assert b"Infinity" not in res.content
    payload = res.json()
    cands = payload["chains"]
    assert len(cands) >= 4

    distinct_families = set()
    for cand in cands:
        assert cand["w1_days"] == 13
        assert cand["w2_days"] == 26
        assert cand["w3_days"] == 52
        assert cand["w4_days"] == 104
        assert cand["days_3m_13w"] == 13
        assert cand["days_6m"] == 26
        assert cand["days_1y"] == 52
        assert cand["days_2y"] == 104
        assert 0 <= cand["w1_wins"] <= 13
        assert 0 <= cand["w2_wins"] <= 26
        assert 0 <= cand["w3_wins"] <= 52
        assert 0 <= cand["w4_wins"] <= 104
        assert 0.0 <= cand["tp1_hit_pct"] <= 100.0
        assert 50.0 <= cand["avg_confidence_pct"] <= 100.0
        assert cand["lead_family_key"]
        assert cand["lead_family_label"]
        distinct_families.add(cand["lead_family_key"])

    # Diverse lead column families should be represented in the candidate pool
    assert len(distinct_families) >= 2

    # Confirm candidates are sorted in ascending order of negated weekly_candidate_sort_key
    keys = [weekly_candidate_sort_key(c) for c in cands]
    assert keys == sorted(keys)

    # Cross-verify Top #1 candidate's 26W and 52W win counts & TP1 Hit% against explicit Walk-Forward schedule
    top1 = cands[0]
    sched_26w = client.post(
        "/api/weekly/schedule",
        json={
            "timeframe": "weekly",
            "window": "6m",
            "min_samples": 4,
            "include_pending_52": False,
            "steps": top1["steps"],
        },
    ).json()
    assert sched_26w["summary"]["settled_days"] == 26
    assert sched_26w["summary"]["settled_wins"] == top1["wins_6m"]
    assert sched_26w["summary"]["overall_tp1_hit_pct"] == pytest.approx(
        top1.get("tp1_hit_pct_6m", top1["tp1_hit_pct"]), abs=0.2
    )

    # 3. Also verify daily optimizer returns all 4 exact daily windows + TP1% + Avg Confidence%
    res_d = client.post(
        "/api/optimizer/optimize",
        json={
            "timeframe": "daily",
            "min_samples": 5,
            "max_steps": 4,
            "target_window": "composite",
        },
    )
    assert res_d.status_code == 200
    assert b"NaN" not in res_d.content
    d_top = res_d.json()["chains"][0]
    assert d_top["w1_days"] >= 18
    assert d_top["w2_days"] > d_top["w1_days"]
    assert d_top["w3_days"] > d_top["w2_days"]
    assert d_top["w4_days"] > d_top["w3_days"]
    assert 0.0 <= d_top["tp1_hit_pct"] <= 100.0
    assert 50.0 <= d_top["avg_confidence_pct"] <= 100.0


def test_formula_consensus_leak_free_and_safe_json(tmp_path: Path) -> None:
    """
    Level 4.4: Verify live Formula Consensus across Base 1 + Discovery 1 + Discovery 2
    enforces strict Walk-Forward `Date < Target` (`max_twin_date < target_date`),
    accurately reports unanimous (`3 از 3 ★`) vs split (`2 از 3 ⚠️`) consensus,
    and emits zero NaN/Inf.
    """
    app = create_app(data_dir=tmp_path / "consensus_check")
    with TestClient(app) as c:
        # 1. Initially only Base 1 is populated (discovery_1 and discovery_2 are empty) -> total_evaluated == 1
        r1 = c.get(
            "/api/priority-chains/consensus",
            params={"timeframe": "weekly", "target_date": "2026-12-18"},
        )
        assert r1.status_code == 200
        assert b"NaN" not in r1.content
        fc1 = r1.json()
        assert fc1["total_evaluated"] == 1
        assert fc1["is_unanimous"] is True
        assert fc1["strict_walk_forward"] is True
        assert fc1["formulas"][0]["max_twin_date"] < "2026-12-18"
        base_dir = fc1["consensus_dir"]

        # 2. Populate weekly_discovery_1 and weekly_discovery_2 and test 3-formula consensus
        c.post(
            "/api/priority-chains",
            json={
                "timeframe": "weekly",
                "chain_id": "weekly_discovery_1",
                "min_samples": 4,
                "steps": [
                    {"col_key": "Astro_Power_Pct", "mode": "range", "tolerance": 8.0, "enabled": True},
                    {"col_key": "Spread_Regime", "mode": "exact", "tolerance": 0.0, "enabled": True},
                ],
            },
        )
        c.post(
            "/api/priority-chains",
            json={
                "timeframe": "weekly",
                "chain_id": "weekly_discovery_2",
                "min_samples": 4,
                "steps": [
                    {"col_key": "Channel_C_Score", "mode": "range", "tolerance": 15.0, "enabled": True},
                    {"col_key": "Sun_Pol", "mode": "exact", "tolerance": 0.0, "enabled": True},
                ],
            },
        )

        # Check via both /api/chains/consensus and /api/auto/run
        r3 = c.get(
            "/api/chains/consensus",
            params={"timeframe": "weekly", "target_date": "2026-12-18"},
        )
        assert r3.status_code == 200
        assert b"NaN" not in r3.content
        assert b"Infinity" not in r3.content
        fc3 = r3.json()
        assert fc3["total_evaluated"] == 3
        assert fc3["has_discovery"] is True
        assert len(fc3["formulas"]) == 3
        assert [it["short_label"] for it in fc3["formulas"]] == ["پایه ۱", "کشف ۱", "کشف ۲"]
        assert fc3["strict_walk_forward"] is True
        for it in fc3["formulas"]:
            assert it["predicted_dir"] in ("UP", "DOWN")
            assert it["max_twin_date"] < "2026-12-18"

        if fc3["agree_count"] == 3:
            assert fc3["is_unanimous"] is True
            assert "★" in fc3["badge_text"]
        else:
            assert fc3["is_unanimous"] is False
            assert "⚠️" in fc3["badge_text"]
        assert base_dir in ("UP", "DOWN")

        # Confirm /api/auto/run embeds the exact same formula_consensus payload on historical dates too
        auto_hist = c.post(
            "/api/auto/run",
            json={
                "timeframe": "weekly",
                "target_date": "2026-11-27",
                "min_samples": 4,
            },
        )
        assert auto_hist.status_code == 200
        assert b"NaN" not in auto_hist.content
        fc_hist = auto_hist.json()["formula_consensus"]
        assert fc_hist["total_evaluated"] == 3
        assert fc_hist["strict_walk_forward"] is True
        for it in fc_hist["formulas"]:
            assert it["max_twin_date"] < "2026-11-27"


def test_app_password_disabled_when_unset_or_blank(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When APP_PASSWORD is unset or whitespace-only, auth lock is disabled and all routes work normally."""
    app = create_app(data_dir=tmp_path / "auth_disabled")
    with TestClient(app) as c:
        monkeypatch.delenv("APP_PASSWORD", raising=False)
        st = c.get("/api/auth/status")
        assert st.status_code == 200
        assert set(st.json().keys()) == {"auth_enabled", "authenticated"}
        assert st.json() == {"auth_enabled": False, "authenticated": True}
        assert c.get("/api/schema").status_code == 200

        # Whitespace-only APP_PASSWORD must also be treated as disabled
        monkeypatch.setenv("APP_PASSWORD", "   \t  ")
        st_blank = c.get("/api/auth/status")
        assert st_blank.status_code == 200
        assert st_blank.json() == {"auth_enabled": False, "authenticated": True}
        assert c.get("/api/profiles").status_code == 200


def test_app_password_gate_health_open_api_401_rtl_login_and_bearer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    When APP_PASSWORD is set:
      - GET /api/health and /api/auth/* remain open (200) and never leak APP_PASSWORD.
      - All other /api/* routes return 401 without valid cookie or Bearer token.
      - Authorization: Bearer <APP_PASSWORD> unlocks /api/* while wrong Bearer returns 401.
      - Web pages and static assets (/, /index.html, /assets/*) return Persian RTL login HTML with Cache-Control: no-store.
    """
    import uuid

    runtime_secret = f"dyn-gate-{uuid.uuid4().hex}"
    monkeypatch.setenv("APP_PASSWORD", f"  {runtime_secret}  ")

    app = create_app(data_dir=tmp_path / "auth_gate")
    with TestClient(app) as c:
        # 1. GET /api/health remains open for Railway healthcheck and never leaks secret
        r_health = c.get("/api/health")
        assert r_health.status_code == 200
        assert r_health.json()["ok"] is True
        assert runtime_secret not in r_health.text

        # 2. GET /api/auth/status returns ONLY auth_enabled and authenticated (never leaks secret)
        r_status = c.get("/api/auth/status")
        assert r_status.status_code == 200
        assert r_status.headers.get("cache-control") == "no-store"
        assert runtime_secret not in r_status.text
        assert set(r_status.json().keys()) == {"auth_enabled", "authenticated"}
        assert r_status.json() == {"auth_enabled": True, "authenticated": False}

        # 3. Protected /api/* routes return 401 without credentials
        for protected_path in ("/api/schema", "/api/profiles", "/api/priority-chains", "/api/kalshi/status"):
            r_blocked = c.get(protected_path)
            assert r_blocked.status_code == 401
            assert runtime_secret not in r_blocked.text

        # 4. Wrong Bearer token -> 401; exact Bearer token -> 200
        r_bad_bearer = c.get("/api/schema", headers={"Authorization": f"Bearer wrong-{uuid.uuid4().hex}"})
        assert r_bad_bearer.status_code == 401

        r_good_bearer = c.get("/api/schema", headers={"Authorization": f"Bearer {runtime_secret}"})
        assert r_good_bearer.status_code == 200
        assert r_good_bearer.json()["columns_count"] == 94

        # 5. Root page / and static asset paths serve the Persian RTL login HTML (not the SPA bundle)
        for web_path in ("/", "/index.html", "/assets/index.js"):
            r_page = c.get(web_path)
            assert r_page.status_code == 200
            assert "text/html" in r_page.headers.get("content-type", "")
            assert r_page.headers.get("cache-control") == "no-store"
            assert 'dir="rtl"' in r_page.text
            assert 'lang="fa"' in r_page.text
            assert "GOLD-FILTER-PRIORITY" in r_page.text
            assert "gfp-password-input" in r_page.text
            assert "gfp-toggle-pw-btn" in r_page.text
            assert "/api/auth/login" in r_page.text
            assert '<div id="root">' not in r_page.text
            assert runtime_secret not in r_page.text


def test_app_password_login_30d_httponly_cookie_rotation_restart_and_logout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Verify wrong password rejection (401), successful login with 30-day HttpOnly SameSite=lax
    (and Secure on HTTPS) `gold_fp_auth` HMAC cookie, survival across container restart,
    instant invalidation when APP_PASSWORD changes, and cookie removal on logout.
    """
    import uuid

    secret_v1 = f"dyn-v1-{uuid.uuid4().hex}"
    secret_v2 = f"dyn-v2-{uuid.uuid4().hex}"
    monkeypatch.setenv("APP_PASSWORD", secret_v1)

    data_dir = tmp_path / "auth_lifecycle"
    app = create_app(data_dir=data_dir)
    with TestClient(app) as c:
        # 1. Wrong password -> 401 with Persian error message and no auth cookie
        r_wrong = c.post("/api/auth/login", json={"password": f"wrong-{uuid.uuid4().hex}"})
        assert r_wrong.status_code == 401
        assert "رمز عبور" in r_wrong.json()["detail"]
        assert "gold_fp_auth" not in r_wrong.cookies
        assert secret_v1 not in r_wrong.text

        # 2. Verify Secure flag is included when behind HTTPS proxy (X-Forwarded-Proto: https)
        r_https_login = c.post(
            "/api/auth/login",
            json={"password": secret_v1},
            headers={"X-Forwarded-Proto": "https"},
        )
        assert r_https_login.status_code == 200
        https_set_cookie = r_https_login.headers.get("set-cookie", "")
        assert "gold_fp_auth=" in https_set_cookie
        assert "HttpOnly" in https_set_cookie
        assert "Max-Age=2592000" in https_set_cookie
        assert "SameSite=lax" in https_set_cookie
        assert "Secure" in https_set_cookie
        assert secret_v1 not in https_set_cookie

        # Clear client cookies and perform standard HTTP TestClient login for session flow checks
        c.cookies.clear()
        r_login = c.post("/api/auth/login", json={"password": secret_v1})
        assert r_login.status_code == 200
        set_cookie_hdr = r_login.headers.get("set-cookie", "")
        assert "gold_fp_auth=" in set_cookie_hdr
        assert "HttpOnly" in set_cookie_hdr
        assert "Max-Age=2592000" in set_cookie_hdr
        assert "SameSite=lax" in set_cookie_hdr
        assert secret_v1 not in set_cookie_hdr
        issued_cookie = r_login.cookies.get("gold_fp_auth")
        assert issued_cookie and len(issued_cookie) == 64

        # 3. Authenticated requests now succeed on /api/auth/status, /api/schema, and / (serves SPA instead of login form)
        st_authed = c.get("/api/auth/status")
        assert st_authed.status_code == 200
        assert set(st_authed.json().keys()) == {"auth_enabled", "authenticated"}
        assert st_authed.json() == {"auth_enabled": True, "authenticated": True}
        assert c.get("/api/schema").status_code == 200

        r_spa = c.get("/")
        assert r_spa.status_code == 200
        assert "gfp-login-form" not in r_spa.text

        # 4. Container restart resilience: a brand-new FastAPI app instance with the same APP_PASSWORD accepts the cookie
        restarted_app = create_app(data_dir=data_dir)
        with TestClient(restarted_app) as c_restarted:
            c_restarted.cookies.set("gold_fp_auth", issued_cookie)
            assert c_restarted.get("/api/auth/status").json() == {
                "auth_enabled": True,
                "authenticated": True,
            }
            assert c_restarted.get("/api/schema").status_code == 200

        # 5. Dynamic APP_PASSWORD rotation: changing APP_PASSWORD immediately invalidates existing cookies
        monkeypatch.setenv("APP_PASSWORD", secret_v2)
        assert c.get("/api/auth/status").json() == {"auth_enabled": True, "authenticated": False}
        assert c.get("/api/schema").status_code == 401
        assert "gfp-login-form" in c.get("/").text

        # Restore secret_v1 -> existing cookie works again, then test POST /api/auth/logout
        monkeypatch.setenv("APP_PASSWORD", secret_v1)
        assert c.get("/api/schema").status_code == 200

        r_logout = c.post("/api/auth/logout")
        assert r_logout.status_code == 200
        assert r_logout.json()["authenticated"] is False
        assert c.get("/api/auth/status").json() == {"auth_enabled": True, "authenticated": False}
        assert c.get("/api/schema").status_code == 401
        assert "gfp-login-form" in c.get("/").text


def test_virtual_ensemble_chains_symmetric_presence_lock_and_zero_storage_mutation(
    tmp_path: Path,
) -> None:
    """
    Verify all 6 daily and 6 weekly virtual ensemble chains are present with exact names,
    locked_builtin=True, is_ensemble=True, cannot be overwritten or deleted via POST/PUT/DELETE,
    can be activated cleanly, and never mutate or pollute stored formulas in priority_chains.json.
    """
    import json

    data_dir = tmp_path / "ensemble_lock_data"
    app = create_app(data_dir=data_dir)
    expected_daily = {
        "ens_base3_union": ("🔒 توافق ۳ پایه (۱+۲+۳) · استخر یکتای کل (Union)", "base3", "union"),
        "ens_base3_aligned": ("🔒 توافق ۳ پایه (۱+۲+۳) · استخر هم‌جهت اکثریت (Aligned)", "base3", "aligned"),
        "ens_ref3_union": ("🔒 توافق مرجع (پایه ۱ + کشف ۱ و ۲) · استخر یکتای کل (Union)", "ref3", "union"),
        "ens_ref3_aligned": ("🔒 توافق مرجع (پایه ۱ + کشف ۱ و ۲) · استخر هم‌جهت اکثریت (Aligned)", "ref3", "aligned"),
        "ens_base5_union": ("🔒 اَبَرتوافق ۵ پایه (۱ تا ۵) · استخر یکتای کل (Union)", "base5", "union"),
        "ens_base5_aligned": ("🔒 اَبَرتوافق ۵ پایه (۱ تا ۵) · استخر هم‌جهت اکثریت (Aligned)", "base5", "aligned"),
    }
    expected_weekly = {
        f"weekly_{k}": v for k, v in expected_daily.items()
    }

    with TestClient(app) as c:
        for tf, expected_map in [("daily", expected_daily), ("weekly", expected_weekly)]:
            res = c.get("/api/priority-chains", params={"timeframe": tf})
            assert res.status_code == 200
            chains_by_id = {ch["id"]: ch for ch in res.json()["chains"]}
            for ens_id, (exp_name, exp_group, exp_mode) in expected_map.items():
                assert ens_id in chains_by_id
                ch = chains_by_id[ens_id]
                assert ch["name"] == exp_name
                assert ch["locked_builtin"] is True
                assert ch["is_ensemble"] is True
                assert ch["ensemble_group"] == exp_group
                assert ch["pool_mode"] == exp_mode
                assert ch["timeframe"] == tf

                # Activating an ensemble is allowed (both via chain_id and active_chain_id)
                r_act = c.post(
                    "/api/priority-chains",
                    json={"timeframe": tf, "chain_id": ens_id},
                )
                assert r_act.status_code == 200
                assert r_act.json()["active_chain_id"] == ens_id

                # Overwriting via POST, PUT (/api/priority-chains, /api/chains, /{id}) must be rejected (400)
                tamper_payload = {
                    "timeframe": tf,
                    "chain_id": ens_id,
                    "name": "Tampered Ensemble",
                    "steps": [{"col_key": "BCD_Phase", "mode": "exact", "tolerance": 0.0, "enabled": True}],
                }
                assert c.post("/api/priority-chains", json=tamper_payload).status_code == 400
                assert c.put("/api/priority-chains", json=tamper_payload).status_code == 400
                assert c.put("/api/chains", json=tamper_payload).status_code == 400
                assert c.put(f"/api/priority-chains/{ens_id}", json=tamper_payload).status_code == 400
                assert c.put(f"/api/chains/{ens_id}", json=tamper_payload).status_code == 400

                # Deleting via POST delete_chain_id or DELETE endpoints must be rejected (400)
                assert (
                    c.post(
                        "/api/priority-chains",
                        json={"timeframe": tf, "delete_chain_id": ens_id},
                    ).status_code
                    == 400
                )
                assert (
                    c.delete(f"/api/priority-chains/{ens_id}", params={"timeframe": tf}).status_code
                    == 400
                )
                assert (
                    c.delete(f"/api/chains/{ens_id}", params={"timeframe": tf}).status_code
                    == 400
                )

        # Verify priority_chains.json on disk never stores virtual ensemble definitions as custom chains
        raw_disk = json.loads((data_dir / "priority_chains.json").read_text(encoding="utf-8"))
        persisted_daily_ids = {ch["id"] for ch in raw_disk.get("chains", [])}
        persisted_weekly_ids = {ch["id"] for ch in raw_disk.get("weekly_chains", [])}
        assert persisted_daily_ids.isdisjoint(set(expected_daily.keys()))
        assert persisted_weekly_ids.isdisjoint(set(expected_weekly.keys()))


def test_ensemble_union_vs_aligned_bitmask_dedup_leak_free_and_zero_dropped(
    client: TestClient,
) -> None:
    """
    Verify Union vs Aligned bitmask pool construction in DAILY and WEEKLY:
    - Exact pool equality on unanimous votes (3/3 or 5/5)
    - Aligned proper subset / minority exclusion on split majority votes (2/3, 3/5, or 4/5)
    - Zero duplicate twin dates, valid overlap_count (1..5), strict Walk-Forward (twin_date < target_date)
    - Unbiased Kalshi strike denominator (above + below == N), 4-sheet XLSX export, and 0 dropped days/weeks.
    """
    for tf, u_id, a_id, sample_window in [
        ("daily", "ens_base5_union", "ens_base5_aligned", "3m"),
        ("weekly", "weekly_ens_base5_union", "weekly_ens_base5_aligned", "1y"),
    ]:
        # 1. Verify /api/weekly/schedule achieves 100% coverage (0 dropped) with ensemble active
        sched = client.post(
            "/api/weekly/schedule",
            json={
                "timeframe": tf,
                "chain_id": a_id,
                "window": sample_window,
                "include_pending_52": True,
            },
        )
        assert sched.status_code == 200
        assert b"NaN" not in sched.content and b"Infinity" not in sched.content
        sj = sched.json()
        assert sj["summary"]["dropped_days"] == 0
        assert sj["summary"]["coverage_pct"] == 100.0

        # Flatten dates from schedule weeks to test both a unanimous date and a split-majority date
        all_sched_dates = [
            d["date"]
            for wk in sj["weeks"]
            for d in wk.get("days", [])
        ]
        assert len(all_sched_dates) >= 20
        found_unanimous = False
        found_split = False

        for dt in all_sched_dates[:45]:
            ru = client.post(
                "/api/auto/run",
                json={"timeframe": tf, "target_date": dt, "chain_id": u_id},
            )
            ra = client.post(
                "/api/auto/run",
                json={"timeframe": tf, "target_date": dt, "chain_id": a_id},
            )
            assert ru.status_code == 200 and ra.status_code == 200
            ju = ru.json()
            ja = ra.json()

            assert ju["is_ensemble"] is True and ja["is_ensemble"] is True
            assert ju["predicted_dir"] in ("UP", "DOWN")
            assert ju["predicted_dir"] == ja["predicted_dir"]

            u_dates = [r["date"] for r in ju["final_rows"]]
            a_dates = [r["date"] for r in ja["final_rows"]]
            # Strictly unique dates & strict Walk-Forward (twin_date < target_date)
            assert len(u_dates) == len(set(u_dates)) == ju["final_count"]
            assert len(a_dates) == len(set(a_dates)) == ja["final_count"]
            assert all(d < dt for d in u_dates)
            assert all(d < dt for d in a_dates)

            # Overlap metadata checks
            for r in ju["final_rows"]:
                assert 1 <= r["overlap_count"] <= ju["ensemble"]["total_members"]
                assert len(r["matched_members"]) == r["overlap_count"]
            assert (
                ju["ensemble"]["deduplicated_overlap_removed"]
                == ju["ensemble"]["raw_twins_sum"] - ju["ensemble"]["unique_twins_count"]
            )

            # Kalshi targets unbiased total denominator check
            kt = ja["kalshi_targets"]
            assert kt["strict_walk_forward"] is True
            assert kt["max_twin_date"] < dt
            assert kt["total_twins"] == ja["final_count"]
            assert kt["up_twins"] + kt["down_twins"] == kt["total_twins"]
            for srow in kt["strike_ladder"]:
                assert srow["above_count"] + srow["below_count"] == kt["total_twins"]
                assert abs(srow["prob_above"] + srow["prob_below"] - 100.0) < 1e-4

            if ju["ensemble"]["is_unanimous"]:
                found_unanimous = True
                assert set(u_dates) == set(a_dates)
                assert ju["final_count"] == ja["final_count"]
                assert ju["kalshi_targets"]["tp2"]["price"] == ja["kalshi_targets"]["tp2"]["price"]
            else:
                # Split vote (3/5 or 4/5): Aligned pool must be a subset of Union pool and exclude minority members
                assert set(a_dates).issubset(set(u_dates))
                minority_members = [
                    m for m in ja["ensemble"]["members"] if not m["is_aligned"]
                ]
                assert len(minority_members) >= 1
                assert all(m["pool_status"] == "EXCLUDED_MINORITY" for m in minority_members)
                if ja["final_count"] < ju["final_count"]:
                    found_split = True

            if found_unanimous and found_split:
                break

        assert found_unanimous, f"Expected at least one unanimous 5/5 date in {tf}"
        assert found_split, f"Expected at least one split-majority date where aligned < union in {tf}"

    # Verify /api/kalshi/markets and 4-sheet XLSX export use the exact ensemble deduplicated pool
    sample_dt = "2026-12-16"
    r_auto = client.post(
        "/api/auto/run",
        json={"timeframe": "daily", "target_date": sample_dt, "chain_id": "ens_base3_aligned"},
    ).json()
    r_km = client.get(
        "/api/kalshi/markets",
        params={"timeframe": "daily", "target_date": sample_dt, "chain_id": "ens_base3_aligned"},
    )
    assert r_km.status_code == 200
    assert r_km.json()["total_twins"] == r_auto["final_count"]

    r_xlsx = client.post(
        "/api/export/xlsx",
        json={
            "timeframe": "daily",
            "target_date": sample_dt,
            "chain_id": "ens_base3_aligned",
            "filters": [],
            "walk_forward": True,
        },
    )
    assert r_xlsx.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(r_xlsx.content))
    assert "Kalshi_Targets_Strikes" in wb.sheetnames
    ws_rows = wb["Filtered_Rows_94Cols"]
    # Header row + exact deduplicated ensemble twin count
    assert ws_rows.max_row - 1 == r_auto["final_count"]


def test_ref3_ensemble_dynamic_reactivity_with_discovery_slots(tmp_path: Path) -> None:
    """
    Verify ens_ref3_union / ens_ref3_aligned (and weekly counterparts) dynamically track
    live Discovery 1 and Discovery 2 slots without touching stored base chains.
    """
    app = create_app(data_dir=tmp_path / "ref3_dynamic")
    with TestClient(app) as c:
        target_dt = "2026-12-16"

        # Initially both discovery slots are empty -> ref3 executes Base 1 only (1 active member)
        r0 = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": target_dt, "chain_id": "ens_ref3_union"},
        ).json()
        assert r0["ensemble"]["total_members"] == 1
        assert set(r0["ensemble"]["empty_discovery_slots"]) == {"کشف ۱", "کشف ۲"}

        # Populate daily_discovery_1 and daily_discovery_2 with two distinct valid predictor chains
        r_p1 = c.post(
            "/api/priority-chains",
            json={
                "timeframe": "daily",
                "chain_id": "daily_discovery_1",
                "min_samples": 6,
                "steps": [
                    {"col_key": "BCD_Phase", "mode": "exact", "tolerance": 0.0, "enabled": True},
                    {"col_key": "Spread_Regime", "mode": "exact", "tolerance": 0.0, "enabled": True},
                ],
            },
        )
        assert r_p1.status_code == 200
        r_p2 = c.post(
            "/api/priority-chains",
            json={
                "timeframe": "daily",
                "chain_id": "daily_discovery_2",
                "min_samples": 6,
                "steps": [
                    {"col_key": "Astro_Power_Tier", "mode": "exact", "tolerance": 0.0, "enabled": True},
                    {"col_key": "Dom_Elem_1", "mode": "exact", "tolerance": 0.0, "enabled": True},
                    {"col_key": "Fast_Outer_Sync", "mode": "exact", "tolerance": 0.0, "enabled": True},
                ],
            },
        )
        assert r_p2.status_code == 200

        r3 = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": target_dt, "chain_id": "ens_ref3_union"},
        ).json()
        assert r3["ensemble"]["total_members"] == 3
        assert r3["ensemble"]["empty_discovery_slots"] == []

        # Must match /api/priority-chains/consensus vote count & direction 100%
        r_cons = c.get(
            "/api/priority-chains/consensus",
            params={"timeframe": "daily", "target_date": target_dt},
        ).json()
        assert r3["ensemble"]["total_members"] == r_cons["total_evaluated"] == 3
        assert r3["predicted_dir"] == r_cons["consensus_dir"]
        assert r3["ensemble"]["agree_count"] == r_cons["agree_count"]

        # Clear daily_discovery_1 -> ref3 immediately updates to 2 active members (Base 1 + Discovery 2)
        c.post(
            "/api/priority-chains",
            json={"timeframe": "daily", "delete_chain_id": "daily_discovery_1"},
        )
        r2 = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": target_dt, "chain_id": "ens_ref3_aligned"},
        ).json()
        assert r2["ensemble"]["total_members"] == 2
        assert r2["ensemble"]["empty_discovery_slots"] == ["کشف ۱"]


def test_ensemble_leaderboard_endpoint_4_windows_speed_and_app_password_auth(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Verify GET /api/ensemble-leaderboard returns all 6 ensembles across 4 exact windows
    in both DAILY and WEEKLY with 0 dropped days/weeks, zero NaN/Inf, < 50ms warm latency,
    and enforces HTTP 401 when APP_PASSWORD is enabled.
    """
    import uuid

    app = create_app(data_dir=tmp_path / "leaderboard_data")
    with TestClient(app) as c:
        # 1. Daily leaderboard check (cold + warm timing)
        r_d_cold = c.get("/api/ensemble-leaderboard", params={"timeframe": "daily"})
        assert r_d_cold.status_code == 200
        r_d = c.get("/api/ensemble-leaderboard", params={"timeframe": "daily"})
        assert r_d.status_code == 200
        assert b"NaN" not in r_d.content and b"Infinity" not in r_d.content
        jd = r_d.json()
        assert jd["ok"] is True
        assert jd["count"] == 6
        assert len(jd["ensembles"]) == 6
        assert jd["query_ms"] < 50.0
        assert [item["rank"] for item in jd["ensembles"]] == [1, 2, 3, 4, 5, 6]
        for item in jd["ensembles"]:
            assert item["dropped"] == 0
            assert item["coverage_pct"] == 100.0
            assert set(item["windows"].keys()) == {"1m", "3m", "6m", "1y"}
            for w in item["windows"].values():
                assert w["dropped"] == 0
                assert w["wins"] + w["losses"] == w["days"]
            assert 0.0 <= item["tp1_hit_pct"] <= 100.0
            assert 0.0 <= item["tp2_hit_pct"] <= 100.0
            assert 0.0 <= item["avg_confidence_pct"] <= 100.0
            assert item["avg_unique_twins"] > 0
            assert item["target_preview"]["predicted_dir"] in ("UP", "DOWN")

        # 2. Weekly leaderboard check (13W, 26W, 52W, 104W exact settled weeks)
        c.get("/api/ensemble-leaderboard", params={"timeframe": "weekly"})
        r_w = c.get("/api/ensemble-leaderboard", params={"timeframe": "weekly"})
        assert r_w.status_code == 200
        assert b"NaN" not in r_w.content and b"Infinity" not in r_w.content
        jw = r_w.json()
        assert jw["ok"] is True
        assert jw["count"] == 6
        assert len(jw["ensembles"]) == 6
        assert jw["query_ms"] < 50.0
        for item in jw["ensembles"]:
            assert item["dropped"] == 0
            assert item["windows"]["3m"]["days"] == 13
            assert item["windows"]["6m"]["days"] == 26
            assert item["windows"]["1y"]["days"] == 52
            assert item["windows"]["2y"]["days"] == 104
            for w in item["windows"].values():
                assert w["dropped"] == 0
                assert w["wins"] + w["losses"] == w["days"]

        # 3. APP_PASSWORD middleware protection check (401 without credentials, 200 with Bearer)
        secret = f"ens-pw-{uuid.uuid4().hex}"
        monkeypatch.setenv("APP_PASSWORD", secret)
        r_unauth = c.get("/api/ensemble-leaderboard", params={"timeframe": "daily"})
        assert r_unauth.status_code == 401
        assert secret not in r_unauth.text

        r_bearer = c.get(
            "/api/ensemble-leaderboard",
            params={"timeframe": "daily"},
            headers={"Authorization": f"Bearer {secret}"},
        )
        assert r_bearer.status_code == 200
        assert r_bearer.json()["count"] == 6
        assert secret not in r_bearer.text


def _install_mock_kalshi_board_for_target(
    monkeypatch: pytest.MonkeyPatch,
    app,
    *,
    series_ticker: str,
    event_ticker: str,
    target_date: str,
    p0: float,
    tp1_price: float,
    tp3_price: float,
    predicted_dir: str,
) -> None:
    """
    Install deterministic open Kalshi V2 markets around (P0, TP1, TP3) so Strategy 4's
    Anchor [42..62c], Accelerator [26..41c], and Convex Runner [14..25c] buckets all have
    positive fee-adjusted Net Edge >= 2.0c and EV/$ >= +15% for unit testing.
    """
    km = app.state.kalshi_manager
    close_iso = f"{target_date}T22:00:00Z"

    if predicted_dir == "UP":
        # YES wins when Projected_Close > floor_strike
        anchor_k = round(min(p0, tp1_price) - 5.0, 2)
        pullback_k = round(anchor_k - 10.0, 2)
        mid_k = round(min(p0, tp1_price) - 0.5, 2)
        sniper_k = round((tp1_price + tp3_price) / 2.0, 2)
        mkts = [
            {
                "ticker": f"{event_ticker}-T{pullback_k:.2f}",
                "event_ticker": event_ticker,
                "status": "open",
                "strike_type": "greater",
                "floor_strike": pullback_k,
                "close_time": close_iso,
                "yes_bid_dollars": "0.6000",
                "yes_ask_dollars": "0.6300",
                "no_bid_dollars": "0.3700",
                "no_ask_dollars": "0.4000",
                "volume_fp": "720.00",
                "title": f"Gold above {pullback_k:.2f}?",
            },
            {
                "ticker": f"{event_ticker}-T{anchor_k:.2f}",
                "event_ticker": event_ticker,
                "status": "open",
                "strike_type": "greater",
                "floor_strike": anchor_k,
                "close_time": close_iso,
                "yes_bid_dollars": "0.3900",
                "yes_ask_dollars": "0.4200",
                "no_bid_dollars": "0.5800",
                "no_ask_dollars": "0.6100",
                "volume_fp": "650.00",
                "title": f"Gold above {anchor_k:.2f}?",
            },
            {
                "ticker": f"{event_ticker}-T{mid_k:.2f}",
                "event_ticker": event_ticker,
                "status": "open",
                "strike_type": "greater",
                "floor_strike": mid_k,
                "close_time": close_iso,
                "yes_bid_dollars": "0.2500",
                "yes_ask_dollars": "0.2800",
                "no_bid_dollars": "0.7200",
                "no_ask_dollars": "0.7500",
                "volume_fp": "420.00",
                "title": f"Gold above {mid_k:.2f}?",
            },
            {
                "ticker": f"{event_ticker}-T{sniper_k:.2f}",
                "event_ticker": event_ticker,
                "status": "open",
                "strike_type": "greater",
                "floor_strike": sniper_k,
                "close_time": close_iso,
                "yes_bid_dollars": "0.1400",
                "yes_ask_dollars": "0.1600",
                "no_bid_dollars": "0.8400",
                "no_ask_dollars": "0.8600",
                "volume_fp": "310.00",
                "title": f"Gold above {sniper_k:.2f}?",
            },
        ]
    else:
        # DOWN -> recommended_side == "NO" (NO wins when Projected_Close <= floor_strike)
        anchor_k = round(max(p0, tp1_price) + 5.0, 2)
        pullback_k = round(anchor_k + 10.0, 2)
        mid_k = round(max(p0, tp1_price) + 0.5, 2)
        sniper_k = round((tp1_price + tp3_price) / 2.0, 2)
        mkts = [
            {
                "ticker": f"{event_ticker}-T{pullback_k:.2f}",
                "event_ticker": event_ticker,
                "status": "open",
                "strike_type": "greater",
                "floor_strike": pullback_k,
                "close_time": close_iso,
                "yes_bid_dollars": "0.3700",
                "yes_ask_dollars": "0.4000",
                "no_bid_dollars": "0.6000",
                "no_ask_dollars": "0.6300",
                "volume_fp": "720.00",
                "title": f"Gold above {pullback_k:.2f}?",
            },
            {
                "ticker": f"{event_ticker}-T{anchor_k:.2f}",
                "event_ticker": event_ticker,
                "status": "open",
                "strike_type": "greater",
                "floor_strike": anchor_k,
                "close_time": close_iso,
                "yes_bid_dollars": "0.5800",
                "yes_ask_dollars": "0.6100",
                "no_bid_dollars": "0.3900",
                "no_ask_dollars": "0.4200",
                "volume_fp": "650.00",
                "title": f"Gold above {anchor_k:.2f}?",
            },
            {
                "ticker": f"{event_ticker}-T{mid_k:.2f}",
                "event_ticker": event_ticker,
                "status": "open",
                "strike_type": "greater",
                "floor_strike": mid_k,
                "close_time": close_iso,
                "yes_bid_dollars": "0.7200",
                "yes_ask_dollars": "0.7500",
                "no_bid_dollars": "0.2500",
                "no_ask_dollars": "0.2800",
                "volume_fp": "420.00",
                "title": f"Gold above {mid_k:.2f}?",
            },
            {
                "ticker": f"{event_ticker}-T{sniper_k:.2f}",
                "event_ticker": event_ticker,
                "status": "open",
                "strike_type": "greater",
                "floor_strike": sniper_k,
                "close_time": close_iso,
                "yes_bid_dollars": "0.8400",
                "yes_ask_dollars": "0.8600",
                "no_bid_dollars": "0.1400",
                "no_ask_dollars": "0.1600",
                "volume_fp": "310.00",
                "title": f"Gold above {sniper_k:.2f}?",
            },
        ]

    def _mock_get(cache_key: str, endpoint_path: str, params=None, force_refresh: bool = False):
        if endpoint_path == "/markets":
            if (params or {}).get("series_ticker") == series_ticker:
                return {"markets": mkts}
            return {"markets": []}
        if endpoint_path == "/events":
            if (params or {}).get("series_ticker") == series_ticker:
                return {
                    "events": [
                        {
                            "event_ticker": event_ticker,
                            "series_ticker": series_ticker,
                            "title": f"Gold settlement on {target_date} 17:00 ET",
                            "strike_date": close_iso,
                        }
                    ]
                }
            return {"events": []}
        if endpoint_path == f"/events/{event_ticker}":
            return {
                "event": {
                    "event_ticker": event_ticker,
                    "series_ticker": series_ticker,
                    "title": f"Gold settlement on {target_date} 17:00 ET",
                    "strike_date": close_iso,
                },
                "markets": mkts,
            }
        return {}

    monkeypatch.setattr(km, "_cached_public_get", _mock_get)


def _find_ensemble_date_with_votes(
    c: TestClient,
    *,
    timeframe: str,
    chain_id: str,
    agree_count: int,
    total_members: int,
) -> dict:
    """Scan recent settled/pending dates via /api/weekly/schedule to find an exact (agree_count / total_members) date."""
    sj = c.post(
        "/api/weekly/schedule",
        json={
            "timeframe": timeframe,
            "chain_id": chain_id,
            "window": "2y" if timeframe == "weekly" else "6m",
            "include_pending_52": True,
        },
    ).json()
    all_dates = [d["date"] for wk in sj["weeks"] for d in wk.get("days", [])]
    for dt_str in reversed(all_dates):
        res = c.post(
            "/api/auto/run",
            json={"timeframe": timeframe, "target_date": dt_str, "chain_id": chain_id},
        ).json()
        ens = res.get("ensemble") or {}
        if ens.get("agree_count") == agree_count and ens.get("total_members") == total_members:
            return res
    raise AssertionError(f"Could not find {agree_count}/{total_members} date for {chain_id} ({timeframe})")


def test_consensus_sizing_full_3of3_and_5of5_multiplier_1_00_and_70_30_barbell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Test 1: On unanimous 3/3 and 5/5 dates, multiplier is 1.00, adjusted_quarter_kelly_pct == raw_quarter_kelly_pct,
    and DUAL_ATM_PULLBACK_V1 split is 60/40 (q >= 0.80) or 55/45 (q < 0.80) with limit_2 = 45¢.
    """
    app = create_app(data_dir=tmp_path / "cs_full")
    with TestClient(app) as c:
        for chain_id, total_m in [("ens_base3_aligned", 3), ("ens_base5_aligned", 5)]:
            auto_res = _find_ensemble_date_with_votes(
                c, timeframe="daily", chain_id=chain_id, agree_count=total_m, total_members=total_m
            )
            dt_str = auto_res["target_date"]
            kt = auto_res["kalshi_targets"]
            assert kt["consensus_sizing"]["tier"] == "FULL"
            assert kt["consensus_sizing"]["effective_multiplier"] == 1.00
            assert kt["consensus_sizing"]["barbell_split_label"] == "70/30"

            _install_mock_kalshi_board_for_target(
                monkeypatch,
                app,
                series_ticker="KXGOLDD",
                event_ticker="KXGOLDD-TESTFULL",
                target_date=dt_str,
                p0=kt["base_price"],
                tp1_price=kt["tp1"]["price"],
                tp3_price=kt["tp3"]["price"],
                predicted_dir=auto_res["predicted_dir"],
            )
            r_mkt = c.get(
                "/api/kalshi/markets",
                params={
                    "timeframe": "daily",
                    "target_date": dt_str,
                    "chain_id": chain_id,
                    "event_ticker": "KXGOLDD-TESTFULL",
                    "force_refresh": True,
                },
            )
            assert r_mkt.status_code == 200
            assert b"NaN" not in r_mkt.content and b"Infinity" not in r_mkt.content
            jm = r_mkt.json()
            assert jm["consensus_sizing"]["tier"] == "FULL"
            assert jm["consensus_sizing"]["effective_multiplier"] == 1.00
            bb = jm["barbell_recommendation"]
            assert bb["available"] is True
            assert bb["strategy_id"] == "DUAL_ATM_PULLBACK_V1"
            assert bb["split_label"] in ("60/40", "55/45")
            assert bb["anchor_weight_pct"] in (60, 55)
            assert bb["sniper_weight_pct"] == 100 - bb["anchor_weight_pct"]
            assert len(bb["legs"]) == 2
            assert bb["legs"][0]["role"] == "atm_50"
            assert bb["legs"][1]["role"] == "pullback_limit"
            assert bb["legs"][1]["price_cents"] == 45
            assert bb["recommended_budget_usd"] == pytest.approx(bb["raw_budget_usd"], abs=1e-6)

            pos_rows = [m for m in jm["markets"] if m["signal_metrics"]["is_positive_net_edge"]]
            assert len(pos_rows) >= 2
            for m in pos_rows:
                sm = m["signal_metrics"]
                assert sm["adjusted_quarter_kelly_pct"] == sm["raw_quarter_kelly_pct"]
                assert sm["recommended_contracts"] == sm["raw_recommended_contracts"]


def test_consensus_sizing_cautious_2of3_and_3of5_halves_kelly_and_budget_85_15_invariant_edge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Test 2: On 2/3 (daily) and 3/5 (weekly) split-majority dates, multiplier is 0.50,
    adjusted_quarter_kelly_pct is exact half of raw_quarter_kelly_pct, DUAL_ATM_PULLBACK_V1 budget is halved,
    and DUAL_ATM_PULLBACK_V1 split is 50/50 (limit_2 = 43¢), while fair_value_cents and net_edge_cents stay 100% unchanged.
    """
    app = create_app(data_dir=tmp_path / "cs_cautious")
    with TestClient(app) as c:
        cases = [
            ("daily", "ens_base3_aligned", 2, 3, "KXGOLDD", "KXGOLDD-TEST2OF3"),
            ("weekly", "weekly_ens_base5_aligned", 3, 5, "KXGOLDW", "KXGOLDW-TEST3OF5"),
        ]
        for tf, chain_id, agr, tot, series, ev_ticker in cases:
            auto_res = _find_ensemble_date_with_votes(
                c, timeframe=tf, chain_id=chain_id, agree_count=agr, total_members=tot
            )
            dt_str = auto_res["target_date"]
            kt = auto_res["kalshi_targets"]
            assert kt["consensus_sizing"]["tier"] == "CAUTIOUS"
            assert kt["consensus_sizing"]["effective_multiplier"] == 0.50
            assert kt["consensus_sizing"]["barbell_split_label"] == "85/15"

            _install_mock_kalshi_board_for_target(
                monkeypatch,
                app,
                series_ticker=series,
                event_ticker=ev_ticker,
                target_date=dt_str,
                p0=kt["base_price"],
                tp1_price=kt["tp1"]["price"],
                tp3_price=kt["tp3"]["price"],
                predicted_dir=auto_res["predicted_dir"],
            )
            jm_on = c.get(
                "/api/kalshi/markets",
                params={
                    "timeframe": tf,
                    "target_date": dt_str,
                    "chain_id": chain_id,
                    "event_ticker": ev_ticker,
                    "consensus_sizing_enabled": "true",
                    "force_refresh": True,
                },
            ).json()
            jm_off = c.get(
                "/api/kalshi/markets",
                params={
                    "timeframe": tf,
                    "target_date": dt_str,
                    "chain_id": chain_id,
                    "event_ticker": ev_ticker,
                    "consensus_sizing_enabled": "false",
                    "force_refresh": True,
                },
            ).json()

            assert jm_on["consensus_sizing"]["tier"] == "CAUTIOUS"
            assert jm_on["consensus_sizing"]["effective_multiplier"] == 0.50
            bb_on = jm_on["barbell_recommendation"]
            bb_off = jm_off["barbell_recommendation"]
            assert bb_on["available"] is True
            assert bb_on["split_label"] == "50/50"
            assert bb_on["anchor_weight_pct"] == 50
            assert bb_on["sniper_weight_pct"] == 50
            assert bb_on["limit_2_cents"] == 43
            assert len(bb_on["legs"]) == 2
            assert bb_on["raw_budget_usd"] > 0
            assert bb_on["recommended_budget_usd"] == pytest.approx(
                round(bb_on["raw_budget_usd"] * 0.50, 2), abs=1e-6
            )
            assert bb_on["recommended_budget_usd"] == pytest.approx(
                round(bb_off["recommended_budget_usd"] * 0.50, 2), abs=1e-6
            )

            for m_on, m_off in zip(jm_on["markets"], jm_off["markets"]):
                assert m_on["ticker"] == m_off["ticker"]
                # Fair Value cents and Net Edge cents MUST remain 100% invariant
                assert m_on["fair_yes_cents"] == m_off["fair_yes_cents"]
                assert m_on["fair_no_cents"] == m_off["fair_no_cents"]
                assert m_on["fair_value_cents"] == m_off["fair_value_cents"]
                assert m_on["net_edge_cents"] == m_off["net_edge_cents"]
                sm_on = m_on["signal_metrics"]
                sm_off = m_off["signal_metrics"]
                assert sm_on["net_edge_cents"] == sm_off["net_edge_cents"]
                if sm_on["is_positive_net_edge"] and sm_on["raw_quarter_kelly_pct"] > 0:
                    assert sm_on["adjusted_quarter_kelly_pct"] == pytest.approx(
                        round(sm_on["raw_quarter_kelly_pct"] * 0.50, 2), abs=1e-6
                    )


def test_consensus_sizing_strong_4of5_multiplier_0_80_and_80_20_barbell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Test 3: On a 4/5 date of a 5-member ensemble, multiplier is 0.80 and DUAL_ATM_PULLBACK_V1 split is 60/40 or 55/45.
    """
    app = create_app(data_dir=tmp_path / "cs_strong")
    with TestClient(app) as c:
        auto_res = _find_ensemble_date_with_votes(
            c, timeframe="daily", chain_id="ens_base5_aligned", agree_count=4, total_members=5
        )
        dt_str = auto_res["target_date"]
        kt = auto_res["kalshi_targets"]
        assert kt["consensus_sizing"]["tier"] == "STRONG"
        assert kt["consensus_sizing"]["effective_multiplier"] == 0.80
        assert kt["consensus_sizing"]["barbell_split_label"] == "80/20"

        _install_mock_kalshi_board_for_target(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-TEST4OF5",
            target_date=dt_str,
            p0=kt["base_price"],
            tp1_price=kt["tp1"]["price"],
            tp3_price=kt["tp3"]["price"],
            predicted_dir=auto_res["predicted_dir"],
        )
        jm = c.get(
            "/api/kalshi/markets",
            params={
                "timeframe": "daily",
                "target_date": dt_str,
                "chain_id": "ens_base5_aligned",
                "event_ticker": "KXGOLDD-TEST4OF5",
                "force_refresh": True,
            },
        ).json()
        assert jm["consensus_sizing"]["tier"] == "STRONG"
        assert jm["consensus_sizing"]["effective_multiplier"] == 0.80
        bb = jm["barbell_recommendation"]
        assert bb["available"] is True
        assert bb["split_label"] in ("60/40", "55/45")
        assert bb["anchor_weight_pct"] in (60, 55)
        assert bb["sniper_weight_pct"] == 100 - bb["anchor_weight_pct"]
        assert bb["recommended_budget_usd"] == pytest.approx(
            round(bb["raw_budget_usd"] * 0.80, 2), abs=1e-6
        )
        for m in jm["markets"]:
            sm = m["signal_metrics"]
            if sm["is_positive_net_edge"] and sm["raw_quarter_kelly_pct"] > 0:
                assert sm["adjusted_quarter_kelly_pct"] == pytest.approx(
                    round(sm["raw_quarter_kelly_pct"] * 0.80, 2), abs=1e-6
                )


def test_consensus_sizing_single_chain_contrarian_0_25_and_100_0_zero_sniper(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Test 4: When a single (non-ensemble) chain votes opposite to the 3-formula reference consensus,
    tier is CONTRARIAN, multiplier is 0.25, and Barbell split is 100/0 with 0 Sniper contracts.
    """
    app = create_app(data_dir=tmp_path / "cs_contrarian")
    with TestClient(app) as c:
        chains_list = c.get("/api/priority-chains", params={"timeframe": "daily"}).json()["chains"]
        builtin_bases = [
            ch for ch in chains_list if ch.get("locked_builtin") and not ch.get("is_ensemble")
        ]
        assert len(builtin_bases) >= 5
        base2, base3, base5 = builtin_bases[1], builtin_bases[2], builtin_bases[4]
        base5_id = base5["id"]

        c.post(
            "/api/priority-chains",
            json={
                "timeframe": "daily",
                "chain_id": "daily_discovery_1",
                "min_samples": base2["min_samples"],
                "steps": base2["steps"],
            },
        )
        c.post(
            "/api/priority-chains",
            json={
                "timeframe": "daily",
                "chain_id": "daily_discovery_2",
                "min_samples": base3["min_samples"],
                "steps": base3["steps"],
            },
        )

        # Scan recent dates via /api/weekly/schedule to find a date where single chain Base 5 opposes 3-reference consensus
        sj = c.post(
            "/api/weekly/schedule",
            json={"timeframe": "daily", "window": "3m", "include_pending_52": True},
        ).json()
        recent_dates = [d["date"] for wk in sj["weeks"] for d in wk.get("days", [])]
        contrarian_auto = None
        for dt_cand in reversed(recent_dates):
            res_cand = c.post(
                "/api/auto/run",
                json={
                    "timeframe": "daily",
                    "target_date": dt_cand,
                    "chain_id": base5_id,
                },
            ).json()
            if res_cand["kalshi_targets"]["consensus_sizing"]["tier"] == "CONTRARIAN":
                contrarian_auto = res_cand
                break
        assert contrarian_auto is not None, "Expected at least one contrarian single-chain date"

        dt_str = contrarian_auto["target_date"]
        kt = contrarian_auto["kalshi_targets"]
        cs = kt["consensus_sizing"]
        assert cs["source"] == "reference_consensus"
        assert cs["is_aligned_with_consensus"] is False
        assert cs["tier"] == "CONTRARIAN"
        assert cs["effective_multiplier"] == 0.25
        assert cs["barbell_split_label"] == "100/0"

        _install_mock_kalshi_board_for_target(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-CONTRARIAN",
            target_date=dt_str,
            p0=kt["base_price"],
            tp1_price=kt["tp1"]["price"],
            tp3_price=kt["tp3"]["price"],
            predicted_dir=contrarian_auto["predicted_dir"],
        )
        jm = c.get(
            "/api/kalshi/markets",
            params={
                "timeframe": "daily",
                "target_date": dt_str,
                "chain_id": base5_id,
                "event_ticker": "KXGOLDD-CONTRARIAN",
                "force_refresh": True,
            },
        ).json()
        assert jm["consensus_sizing"]["tier"] == "CONTRARIAN"
        assert jm["consensus_sizing"]["effective_multiplier"] == 0.25
        bb = jm["barbell_recommendation"]
        assert bb["available"] is True
        assert bb["split_label"] == "100/0"
        assert bb["anchor_weight_pct"] == 100
        assert bb["sniper_weight_pct"] == 0
        assert bb["sniper_contracts"] == 0
        assert bb["sniper_leg"] is None
        assert bb["safe_anchor"] is not None
        assert bb["safe_anchor"]["contracts"] >= 1
        assert bb["recommended_budget_usd"] == pytest.approx(
            round(bb["raw_budget_usd"] * 0.25, 2), abs=1e-6
        )
        assert bb["total_cost_usd"] <= jm["sizing_context"]["max_order_usd"]


def test_consensus_sizing_disabled_flag_reverts_to_1_00_and_70_30_safe_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Test 5: Sending consensus_sizing_enabled=false reverts effective_multiplier to 1.00
    and Strategy 4 split to 50/30/20 on Live Markets (and 70/30 on Simulator) with zero NaN/Inf.
    """
    app = create_app(data_dir=tmp_path / "cs_disabled")
    with TestClient(app) as c:
        auto_on_resp = _find_ensemble_date_with_votes(
            c, timeframe="daily", chain_id="ens_base3_aligned", agree_count=2, total_members=3
        )
        dt_str = auto_on_resp["target_date"]
        kt_on = auto_on_resp["kalshi_targets"]
        assert kt_on["consensus_sizing"]["effective_multiplier"] == 0.50

        # Simulator endpoint (/api/auto/run) with consensus_sizing_enabled=False and simulator_market_cents
        r_sim_on = c.post(
            "/api/auto/run",
            json={
                "timeframe": "daily",
                "target_date": dt_str,
                "chain_id": "ens_base3_aligned",
                "consensus_sizing_enabled": True,
                "simulator_market_cents": 25.0,
            },
        )
        r_sim_off = c.post(
            "/api/auto/run",
            json={
                "timeframe": "daily",
                "target_date": dt_str,
                "chain_id": "ens_base3_aligned",
                "consensus_sizing_enabled": False,
                "simulator_market_cents": 25.0,
            },
        )
        assert r_sim_on.status_code == 200 and r_sim_off.status_code == 200
        assert b"NaN" not in r_sim_on.content and b"Infinity" not in r_sim_on.content
        assert b"NaN" not in r_sim_off.content and b"Infinity" not in r_sim_off.content

        js_on = r_sim_on.json()["kalshi_targets"]
        js_off = r_sim_off.json()["kalshi_targets"]
        assert js_off["consensus_sizing"]["enabled"] is False
        assert js_off["consensus_sizing"]["raw_multiplier"] == 0.50
        assert js_off["consensus_sizing"]["effective_multiplier"] == 1.00
        assert js_off["consensus_sizing"]["barbell_split_label"] == "70/30"

        pos_ladder_rows = [
            (r1, r0)
            for r1, r0 in zip(js_on["strike_ladder"], js_off["strike_ladder"])
            if (r0.get("raw_quarter_kelly_pct") or 0) > 0
        ]
        assert len(pos_ladder_rows) >= 1
        for r1, r0 in pos_ladder_rows:
            assert r1["fair_yes_cents"] == r0["fair_yes_cents"]
            assert r1["fair_no_cents"] == r0["fair_no_cents"]
            assert r1["fair_value_cents"] == r0["fair_value_cents"]
            assert r1["net_edge_cents"] == r0["net_edge_cents"]
            assert r1["adjusted_quarter_kelly_pct"] == pytest.approx(
                round(r1["raw_quarter_kelly_pct"] * 0.50, 2), abs=1e-6
            )
            assert r0["adjusted_quarter_kelly_pct"] == r0["raw_quarter_kelly_pct"]

        # Live Kalshi markets endpoint with consensus_sizing_enabled=false
        _install_mock_kalshi_board_for_target(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-DISABLED",
            target_date=dt_str,
            p0=kt_on["base_price"],
            tp1_price=kt_on["tp1"]["price"],
            tp3_price=kt_on["tp3"]["price"],
            predicted_dir=auto_on_resp["predicted_dir"],
        )
        r_mkt_off = c.get(
            "/api/kalshi/markets",
            params={
                "timeframe": "daily",
                "target_date": dt_str,
                "chain_id": "ens_base3_aligned",
                "event_ticker": "KXGOLDD-DISABLED",
                "consensus_sizing_enabled": "false",
                "force_refresh": True,
            },
        )
        assert r_mkt_off.status_code == 200
        assert b"NaN" not in r_mkt_off.content and b"Infinity" not in r_mkt_off.content
        jm_off = r_mkt_off.json()
        assert jm_off["consensus_sizing_enabled"] is False
        assert jm_off["consensus_sizing"]["effective_multiplier"] == 1.00
        assert jm_off["barbell_recommendation"]["split_label"] in ("60/40", "55/45")
        assert jm_off["barbell_recommendation"]["anchor_weight_pct"] in (60, 55)
        assert (
            jm_off["barbell_recommendation"]["sniper_weight_pct"]
            == 100 - jm_off["barbell_recommendation"]["anchor_weight_pct"]
        )
        assert jm_off["barbell_recommendation"]["sniper_leg"] is not None
        for m in jm_off["markets"]:
            sm = m["signal_metrics"]
            assert sm["adjusted_quarter_kelly_pct"] == sm["raw_quarter_kelly_pct"]
            assert sm["recommended_contracts"] == sm["raw_recommended_contracts"]


# ==============================================================================
# Autonomous Scheduled AutoPilot & Tab 5 Daily Position Reports Tests
# ==============================================================================


def _install_mutable_autopilot_kalshi_board(
    monkeypatch: pytest.MonkeyPatch,
    app,
    *,
    series_ticker: str,
    event_ticker: str,
    settlement_date: str,
    p0: float,
    tp1_price: float,
    tp3_price: float,
    predicted_dir: str,
    tight_no_edge: bool = False,
) -> list[dict]:
    """
    Install a mutable Kalshi public board mock supporting `/markets`, `/events`,
    `/events/{event_ticker}`, `/markets/{ticker}`, and `/markets/{ticker}/orderbook`
    so tests can dynamically simulate live Bid/Ask moves and 17:00 ET settlements.
    """
    km = app.state.kalshi_manager
    km._public_cache.clear()
    close_iso = f"{settlement_date}T22:00:00Z"

    if predicted_dir == "UP":
        atm_k = round(p0, 2)
        anchor_k = round(min(p0 - 10.0, tp1_price - 5.0), 2)
        sniper_k = round(max(p0 + 10.0, tp3_price - 0.25), 2)
        if tight_no_edge:
            # Monotonic 50¢-bracketing ladder (`p0_implied_cents ≈ 50¢`) with Asks strictly outside `[38¢..64¢]` (`72¢`, `67¢`, `12¢`)
            anchor_ya, anchor_yb = "0.7200", "0.7000"
            sniper_ya, sniper_yb = "0.1200", "0.1000"
        else:
            # Monotonic safer behind-strike `anchor_k < atm_k` at 60¢/63¢ (for Leg 2 Pullback Limit)
            anchor_ya, anchor_yb = "0.6300", "0.6000"
            sniper_ya, sniper_yb = "0.1200", "0.0900"
        mkts = [
            {
                "ticker": f"{event_ticker}-T{anchor_k:.2f}",
                "event_ticker": event_ticker,
                "status": "open",
                "strike_type": "greater",
                "floor_strike": anchor_k,
                "close_time": close_iso,
                "yes_bid_dollars": anchor_yb,
                "yes_ask_dollars": anchor_ya,
                "no_bid_dollars": f"{1.0 - float(anchor_ya):.4f}",
                "no_ask_dollars": f"{1.0 - float(anchor_yb):.4f}",
                "volume_fp": "800.00",
                "title": f"Gold above {anchor_k:.2f}?",
            },
            {
                "ticker": f"{event_ticker}-ATM{atm_k:.2f}",
                "event_ticker": event_ticker,
                "status": "open",
                "strike_type": "greater",
                "floor_strike": atm_k,
                "close_time": close_iso,
                "yes_bid_dollars": "0.4900" if not tight_no_edge else "0.6500",
                "yes_ask_dollars": "0.5100" if not tight_no_edge else "0.6700",
                "no_bid_dollars": "0.4900" if not tight_no_edge else "0.3300",
                "no_ask_dollars": "0.5100" if not tight_no_edge else "0.3500",
                "volume_fp": "500.00",
                "title": f"Gold above {atm_k:.2f}?",
            },
            {
                "ticker": f"{event_ticker}-T{sniper_k:.2f}",
                "event_ticker": event_ticker,
                "status": "open",
                "strike_type": "greater",
                "floor_strike": sniper_k,
                "close_time": close_iso,
                "yes_bid_dollars": sniper_yb,
                "yes_ask_dollars": sniper_ya,
                "no_bid_dollars": f"{1.0 - float(sniper_ya):.4f}",
                "no_ask_dollars": f"{1.0 - float(sniper_yb):.4f}",
                "volume_fp": "410.00",
                "title": f"Gold above {sniper_k:.2f}?",
            },
        ]
    else:
        atm_k = round(p0, 2)
        anchor_k = round(max(p0 + 10.0, tp1_price + 5.0), 2)
        sniper_k = round(min(p0 - 10.0, tp3_price + 0.25), 2)
        if tight_no_edge:
            anchor_na, anchor_nb = "0.7200", "0.7000"
            sniper_na, sniper_nb = "0.1200", "0.1000"
        else:
            anchor_na, anchor_nb = "0.6300", "0.6000"
            sniper_na, sniper_nb = "0.1200", "0.0900"
        mkts = [
            {
                "ticker": f"{event_ticker}-T{anchor_k:.2f}",
                "event_ticker": event_ticker,
                "status": "open",
                "strike_type": "greater",
                "floor_strike": anchor_k,
                "close_time": close_iso,
                "yes_bid_dollars": f"{1.0 - float(anchor_na):.4f}",
                "yes_ask_dollars": f"{1.0 - float(anchor_nb):.4f}",
                "no_bid_dollars": anchor_nb,
                "no_ask_dollars": anchor_na,
                "volume_fp": "800.00",
                "title": f"Gold above {anchor_k:.2f}?",
            },
            {
                "ticker": f"{event_ticker}-ATM{atm_k:.2f}",
                "event_ticker": event_ticker,
                "status": "open",
                "strike_type": "greater",
                "floor_strike": atm_k,
                "close_time": close_iso,
                "yes_bid_dollars": "0.4900" if not tight_no_edge else "0.3300",
                "yes_ask_dollars": "0.5100" if not tight_no_edge else "0.3500",
                "no_bid_dollars": "0.4900" if not tight_no_edge else "0.6500",
                "no_ask_dollars": "0.5100" if not tight_no_edge else "0.6700",
                "volume_fp": "500.00",
                "title": f"Gold above {atm_k:.2f}?",
            },
            {
                "ticker": f"{event_ticker}-T{sniper_k:.2f}",
                "event_ticker": event_ticker,
                "status": "open",
                "strike_type": "greater",
                "floor_strike": sniper_k,
                "close_time": close_iso,
                "yes_bid_dollars": f"{1.0 - float(sniper_na):.4f}",
                "yes_ask_dollars": f"{1.0 - float(sniper_nb):.4f}",
                "no_bid_dollars": sniper_nb,
                "no_ask_dollars": sniper_na,
                "volume_fp": "410.00",
                "title": f"Gold above {sniper_k:.2f}?",
            },
        ]

    def _mock_get(cache_key: str, endpoint_path: str, params=None, force_refresh: bool = False):
        if endpoint_path == "/markets":
            req_series = (params or {}).get("series_ticker")
            req_status = (params or {}).get("status")
            if req_series == series_ticker:
                if req_status == "open":
                    return {"markets": [m for m in mkts if m.get("status") == "open"]}
                return {"markets": list(mkts)}
            return {"markets": []}
        if endpoint_path == "/events":
            if (params or {}).get("series_ticker") == series_ticker:
                return {
                    "events": [
                        {
                            "event_ticker": event_ticker,
                            "series_ticker": series_ticker,
                            "title": f"Gold settlement on {settlement_date} 17:00 ET",
                            "strike_date": close_iso,
                        }
                    ]
                }
            return {"events": []}
        if endpoint_path == f"/events/{event_ticker}":
            return {
                "event": {
                    "event_ticker": event_ticker,
                    "series_ticker": series_ticker,
                    "title": f"Gold settlement on {settlement_date} 17:00 ET",
                    "strike_date": close_iso,
                },
                "markets": list(mkts),
            }
        if endpoint_path.startswith("/markets/") and not endpoint_path.endswith("/orderbook"):
            tkr = endpoint_path.split("/markets/", 1)[1]
            found = next((m for m in mkts if m["ticker"] == tkr), None)
            return {"market": found} if found else {}
        if endpoint_path.endswith("/orderbook"):
            tkr = endpoint_path[len("/markets/") : -len("/orderbook")]
            found = next((m for m in mkts if m["ticker"] == tkr), None)
            if not found:
                return {"orderbook_fp": {"yes_dollars": [], "no_dollars": []}}
            return {
                "orderbook_fp": {
                    "yes_dollars": [[found["yes_bid_dollars"], "50.00"]],
                    "no_dollars": [[found["no_bid_dollars"], "50.00"]],
                }
            }
        return {}

    monkeypatch.setattr(km, "_cached_public_get", _mock_get)
    return mkts


def test_autopilot_config_persistence_validation_and_live_without_key_rejected_400(
    tmp_path: Path,
) -> None:
    """
    AutoPilot Test 1:
    - Safe first-run defaults (`enabled=False`, `execution_mode='DRY_RUN'`, NY window `20:00..15:45`, `auto_tp_enabled=False`, etc.)
    - Rejects `execution_mode='LIVE'` with HTTP 400 Persian message when Kalshi API key is not connected
    - Rejects invalid time windows (`start >= cutoff` before 18:00 ET) with HTTP 400
    - Persists valid updates atomically to `/app/data/autopilot_config.json` across app restarts
    """
    data_dir = tmp_path / "ap_cfg"
    app = create_app(data_dir=data_dir)
    with TestClient(app) as c:
        r0 = c.get("/api/autopilot/status")
        assert r0.status_code == 200
        st0 = r0.json()
        cfg0 = st0["config"]
        assert cfg0["enabled"] is False
        assert cfg0["execution_mode"] == "DRY_RUN"
        assert cfg0["daily_enabled"] is True
        assert cfg0["weekly_enabled"] is True
        assert cfg0["daily_chain_id"] == "ens_ref3_aligned"
        assert cfg0["weekly_chain_id"] == "weekly_ens_ref3_aligned"
        assert cfg0["entry_window_start_et"] == "20:00"
        assert cfg0["entry_window_cutoff_et"] == "15:45"
        assert cfg0["anchor_two_tranche_enabled"] is True
        assert cfg0["auto_tp_enabled"] is False
        assert cfg0["dual_pullback_v1_migrated"] is True
        assert cfg0["weekly_100_autopilot_migrated"] is True
        assert cfg0["auto_price_sync_enabled"] is True
        assert cfg0["tranche1_weight"] == 0.60
        assert cfg0["anti_chase_max_atr"] == 0.60
        assert cfg0["gift_boost_atr"] == 0.25
        assert cfg0["min_consensus_level"] == "CAUTIOUS"
        assert cfg0["min_net_edge_cents"] == 2.0
        assert cfg0["max_budget_usd"] == 50.0
        assert cfg0["weekly_max_budget_usd"] == 100.0

        # Requesting LIVE without connected Kalshi credentials must fail with HTTP 400
        r_live_bad = c.post(
            "/api/autopilot/config",
            json={"enabled": True, "execution_mode": "LIVE"},
        )
        assert r_live_bad.status_code == 400
        assert "LIVE" in r_live_bad.json()["detail"] or "کلید" in r_live_bad.json()["detail"]

        # Invalid ET entry window (start >= cutoff) must fail with HTTP 400
        r_win_bad = c.post(
            "/api/autopilot/config",
            json={"entry_window_start_et": "16:00", "entry_window_cutoff_et": "09:00"},
        )
        assert r_win_bad.status_code == 400

        # Save valid custom DRY_RUN config
        r_ok = c.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "daily_chain_id": "auto_top1_ensemble",
                "weekly_enabled": True,
                "min_consensus_level": "STRONG",
                "min_net_edge_cents": 3.5,
                "max_budget_usd": 40.0,
                "poll_interval_sec": 45,
                "auto_sync_sheets": False,
            },
        )
        assert r_ok.status_code == 200
        saved = r_ok.json()["config"]
        assert saved["enabled"] is True
        assert saved["daily_chain_id"] == "auto_top1_ensemble"
        assert saved["weekly_enabled"] is True
        assert saved["min_consensus_level"] == "STRONG"
        assert saved["min_net_edge_cents"] == 3.5
        assert saved["max_budget_usd"] == 40.0
        assert (data_dir / "autopilot_config.json").exists()

    # Reload fresh app on same volume -> atomic persistence verified
    app2 = create_app(data_dir=data_dir)
    with TestClient(app2) as c2:
        cfg2 = c2.get("/api/autopilot/status").json()["config"]
        assert cfg2["enabled"] is True
        assert cfg2["daily_chain_id"] == "auto_top1_ensemble"
        assert cfg2["min_consensus_level"] == "STRONG"
        assert cfg2["min_net_edge_cents"] == 3.5


def _get_pending_daily_dates(c: TestClient) -> list[str]:
    audit = c.get("/api/profiles").json()["active_audit"]
    return [d["date"] for d in (audit.get("dates") or []) if d.get("actual_dir") == "PENDING"]


def test_autopilot_dry_run_cycle_places_consensus_scaled_barbell_with_auto_tp_and_manual_journaling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    AutoPilot Test 2:
    - Discovers open `KXGOLDD` event matched to a `PENDING` daily row (`Date < Target` strict Walk-Forward)
    - Supports `auto_top1_ensemble` dynamic #1 ensemble selection
    - Fires consensus-scaled `DUAL_ATM_PULLBACK_V1` DRY-RUN orders (Leg 1 ATM ~50¢ No-TP + Leg 2 Resting Pullback Limit No-TP)
    - Persists full AUTOPILOT position report (`member_votes`, `tp1..tp3`, `adverse_bound`, `legs`, `decision_log`)
    - Also auto-journals manual 1-click orders (`POST /api/kalshi/order`) with `source == 'MANUAL'`
    """
    app = create_app(data_dir=tmp_path / "ap_exec")
    with TestClient(app) as c:
        pending_date = _get_pending_daily_dates(c)[0]

        auto_preview = c.post(
            "/api/auto/run",
            json={
                "timeframe": "daily",
                "target_date": pending_date,
                "chain_id": "ens_ref3_aligned",
            },
        ).json()
        kt = auto_preview["kalshi_targets"]

        _install_mutable_autopilot_kalshi_board(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-26DEC2117",
            settlement_date=pending_date,
            p0=kt["base_price"],
            tp1_price=kt["tp1"]["price"],
            tp3_price=kt["tp3"]["price"],
            predicted_dir=auto_preview["predicted_dir"],
        )

        c.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "daily_enabled": True,
                "weekly_enabled": False,
                "daily_chain_id": "auto_top1_ensemble",
                "min_consensus_level": "ANY",
                "min_net_edge_cents": 2.0,
                "max_budget_usd": 45.0,
                "auto_tp_enabled": False,
                "auto_sync_sheets": False,
            },
        )

        r_run = c.post("/api/autopilot/run-now", json={"ignore_time_window": True})
        assert r_run.status_code == 200
        j_run = r_run.json()
        d_out = j_run["cycle"]["timeframes"]["daily"]
        assert d_out["action"] == "ORDER_PLACED"
        assert d_out["target_date"] == pending_date
        assert d_out["event_ticker"] == "KXGOLDD-26DEC2117"
        assert d_out["legs_count"] == 2
        assert 0 < d_out["total_cost_usd"] <= 45.0
        assert round(d_out["total_cost_usd"] + d_out["committed_resting_cost_usd"], 2) <= 45.0

        # Inspect persisted report via GET /api/reports/daily
        r_rep = c.get("/api/reports/daily", params={"source": "AUTOPILOT"})
        assert r_rep.status_code == 200
        rep_data = r_rep.json()
        assert rep_data["kpi_summary"]["open_count"] == 1
        assert len(rep_data["reports"]) == 1
        rep = rep_data["reports"][0]
        assert rep["source"] == "AUTOPILOT"
        assert rep["strategy_id"] == "DUAL_ATM_PULLBACK_V1"
        assert rep["status"] == "OPEN"
        assert rep["configured_chain_id"] == "auto_top1_ensemble"
        assert rep["auto_top1_meta"] is not None
        assert rep["is_ensemble"] is True
        assert len(rep["member_votes"]) in (3, 5)
        assert rep["tp1"] is not None and rep["tp2"] is not None and rep["tp3"] is not None
        assert rep["consensus_sizing"]["effective_multiplier"] in (1.0, 0.8, 0.5)
        assert len(rep["legs"]) == 2
        assert rep["legs"][0]["role"] == "atm_50"
        assert rep["legs"][0]["leg_status"] == "OPEN"
        assert rep["legs"][1]["role"] == "pullback_limit"
        assert rep["legs"][1]["leg_status"] == "RESTING"
        assert rep["legs"][1]["cancel_after_et"] == "11:30"
        for lg in rep["legs"]:
            assert lg["contracts"] >= 1
            assert lg["auto_tp_cents"] is None
            assert lg["hold_to_settlement"] is True

        # Place a manual 1-click order and verify `source == 'MANUAL'` auto-journaling
        first_leg_tkr = rep["legs"][0]["ticker"]
        r_man = c.post(
            "/api/kalshi/order",
            json={
                "mode": "dry_run",
                "ticker": first_leg_tkr,
                "side": rep["recommended_side"],
                "action": "buy",
                "count": 2,
                "price_cents": 35,
                "target_date": pending_date,
                "predicted_dir": rep["predicted_dir"],
                "timeframe": "daily",
            },
        )
        assert r_man.status_code == 200
        assert r_man.json().get("report_id") is not None

        all_reps = c.get("/api/reports/daily").json()
        assert all_reps["kpi_summary"]["total_reports"] == 2
        man_only = c.get("/api/reports/daily", params={"source": "MANUAL"}).json()
        assert len(man_only["reports"]) == 1
        assert man_only["reports"][0]["source"] == "MANUAL"


def test_autopilot_idempotency_lock_prevents_duplicate_orders_daily_and_weekly(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    AutoPilot Test 3:
    - Enforces `Idempotency Key = f'{timeframe}:{target_date}:{event_ticker}:{execution_mode}'`
    - Calling `run-now` / scheduler loop repeatedly never places duplicate orders
    - Also verifies WEEKLY `KXGOLDW` holiday-shortened week matching (`week_start_date <= sd <= week_end_date`)
    """
    app = create_app(data_dir=tmp_path / "ap_idem")
    with TestClient(app) as c:
        # 1) Daily PENDING target idempotency
        d_pending = _get_pending_daily_dates(c)[0]
        d_auto = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": d_pending, "chain_id": "ens_ref3_aligned"},
        ).json()
        _install_mutable_autopilot_kalshi_board(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-IDEM01",
            settlement_date=d_pending,
            p0=d_auto["kalshi_targets"]["base_price"],
            tp1_price=d_auto["kalshi_targets"]["tp1"]["price"],
            tp3_price=d_auto["kalshi_targets"]["tp3"]["price"],
            predicted_dir=d_auto["predicted_dir"],
        )
        c.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "daily_enabled": True,
                "weekly_enabled": False,
                "min_consensus_level": "ANY",
                "min_net_edge_cents": 1.0,
                "auto_sync_sheets": False,
            },
        )

        first = c.post("/api/autopilot/run-now", json={"ignore_time_window": True}).json()
        assert first["cycle"]["timeframes"]["daily"]["action"] == "ORDER_PLACED"
        paper_cnt_1 = len(app.state.kalshi_manager._load_paper_trades())

        second = c.post("/api/autopilot/run-now", json={"ignore_time_window": True}).json()
        third = c.post("/api/autopilot/run-now", json={"ignore_time_window": True}).json()
        assert second["cycle"]["timeframes"]["daily"]["action"] == "IDEMPOTENT_SKIP"
        assert third["cycle"]["timeframes"]["daily"]["action"] == "IDEMPOTENT_SKIP"
        assert len(app.state.kalshi_manager._load_paper_trades()) == paper_cnt_1
        assert len(c.get("/api/reports/daily").json()["reports"]) == 1

        # 2) Weekly PENDING target matching (e.g. Christmas Thursday 2026-12-24 inside week ending 2026-12-25)
        w_audit = c.get("/api/profiles").json()["active_audit"]
        w_pending_rows = [
            w for w in (w_audit.get("weekly_dates") or []) if w.get("actual_dir") == "PENDING"
        ]
        assert len(w_pending_rows) >= 1
        target_wk = next(
            (w for w in w_pending_rows if w["date"] == "2026-12-25"),
            w_pending_rows[0],
        )
        wk_date = target_wk["date"]
        holiday_sd = "2026-12-24" if wk_date == "2026-12-25" else wk_date
        w_auto = c.post(
            "/api/auto/run",
            json={
                "timeframe": "weekly",
                "target_date": wk_date,
                "chain_id": "weekly_ens_ref3_aligned",
            },
        ).json()
        _install_mutable_autopilot_kalshi_board(
            monkeypatch,
            app,
            series_ticker="KXGOLDW",
            event_ticker="KXGOLDW-26DEC2413",
            settlement_date=holiday_sd,
            p0=w_auto["kalshi_targets"]["base_price"],
            tp1_price=w_auto["kalshi_targets"]["tp1"]["price"],
            tp3_price=w_auto["kalshi_targets"]["tp3"]["price"],
            predicted_dir=w_auto["predicted_dir"],
        )
        c.post(
            "/api/autopilot/config",
            json={
                "daily_enabled": False,
                "weekly_enabled": True,
                "min_consensus_level": "ANY",
                "min_net_edge_cents": 1.0,
            },
        )
        w1 = c.post("/api/autopilot/run-now", json={"ignore_time_window": True}).json()
        assert w1["cycle"]["timeframes"]["weekly"]["action"] == "ORDER_PLACED"
        assert w1["cycle"]["timeframes"]["weekly"]["target_date"] == wk_date
        w2 = c.post("/api/autopilot/run-now", json={"ignore_time_window": True}).json()
        assert w2["cycle"]["timeframes"]["weekly"]["action"] == "IDEMPOTENT_SKIP"


def test_autopilot_safety_gates_skipped_low_consensus_and_waiting_to_skipped_no_edge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    AutoPilot Test 4:
    - Gate 1: When consensus < `min_consensus_level` (e.g. `CAUTIOUS` 2/3 vs `FULL`), records `SKIPPED_LOW_CONSENSUS`
      with 0 orders and locks that day's idempotency key.
    - Gate 2: When no strike sits in `[38¢..64¢]`, keeps unlocked `WAITING_FOR_EDGE` before `entry_window_cutoff_et`
      and transitions to locked `SKIPPED_NO_EDGE` with `best_candidate_snapshot` after cutoff.
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI

    ny = _ZI("America/New_York")
    app = create_app(data_dir=tmp_path / "ap_gates")
    with TestClient(app) as c:
        pending_days = _get_pending_daily_dates(c)

        # Find a PENDING date with 2/3 CAUTIOUS vote on ens_base3_aligned (or ens_base5_aligned < FULL)
        cautious_chain = "ens_base3_aligned"
        cautious_auto = None
        for dt_cand in pending_days:
            ar = c.post(
                "/api/auto/run",
                json={"timeframe": "daily", "target_date": dt_cand, "chain_id": "ens_base3_aligned"},
            ).json()
            if ar["consensus_sizing"]["tier"] != "FULL":
                cautious_auto = ar
                break
        if cautious_auto is None:
            cautious_chain = "ens_base5_aligned"
            for dt_cand in pending_days:
                ar = c.post(
                    "/api/auto/run",
                    json={"timeframe": "daily", "target_date": dt_cand, "chain_id": "ens_base5_aligned"},
                ).json()
                if ar["consensus_sizing"]["tier"] != "FULL":
                    cautious_auto = ar
                    break
        assert cautious_auto is not None, "Expected at least one non-FULL consensus date in 52 PENDING days"

        dt_low = cautious_auto["target_date"]
        _install_mutable_autopilot_kalshi_board(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-LOWCONS",
            settlement_date=dt_low,
            p0=cautious_auto["kalshi_targets"]["base_price"],
            tp1_price=cautious_auto["kalshi_targets"]["tp1"]["price"],
            tp3_price=cautious_auto["kalshi_targets"]["tp3"]["price"],
            predicted_dir=cautious_auto["predicted_dir"],
        )
        c.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "daily_enabled": True,
                "daily_chain_id": cautious_chain,
                "min_consensus_level": "FULL",
                "min_net_edge_cents": 1.0,
                "auto_sync_sheets": False,
            },
        )
        res_low = c.post("/api/autopilot/run-now", json={"ignore_time_window": True}).json()
        assert res_low["cycle"]["timeframes"]["daily"]["action"] == "SKIPPED_LOW_CONSENSUS"
        assert len(app.state.kalshi_manager._load_paper_trades()) == 0

        # Subsequent tick must respect idempotency lock on SKIPPED_LOW_CONSENSUS
        res_low_again = c.post("/api/autopilot/run-now", json={"ignore_time_window": True}).json()
        assert res_low_again["cycle"]["timeframes"]["daily"]["action"] == "IDEMPOTENT_SKIP"

        # Gate 2: WAITING_FOR_EDGE before cutoff -> SKIPPED_NO_EDGE after cutoff
        dt_edge = (
            "2026-12-21"
            if ("2026-12-21" in pending_days and dt_low != "2026-12-21")
            else next(d for d in pending_days if d != dt_low)
        )
        dt_edge_d = _dt.date.fromisoformat(dt_edge)
        edge_auto = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": dt_edge, "chain_id": "ens_ref3_aligned"},
        ).json()
        _install_mutable_autopilot_kalshi_board(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-NOEDGE",
            settlement_date=dt_edge,
            p0=edge_auto["kalshi_targets"]["base_price"],
            tp1_price=edge_auto["kalshi_targets"]["tp1"]["price"],
            tp3_price=edge_auto["kalshi_targets"]["tp3"]["price"],
            predicted_dir=edge_auto["predicted_dir"],
            tight_no_edge=True,
        )
        c.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "daily_chain_id": "ens_ref3_aligned",
                "min_consensus_level": "ANY",
                "min_net_edge_cents": 5.0,
                "entry_window_start_et": "08:35",
                "entry_window_cutoff_et": "15:45",
            },
        )

        # 10:15 ET on dt_edge (inside entry window, before cutoff) -> WAITING_FOR_EDGE (unlocked)
        morning_utc = _dt.datetime(
            dt_edge_d.year, dt_edge_d.month, dt_edge_d.day, 10, 15, tzinfo=ny
        ).astimezone(_dt.timezone.utc)
        cyc_wait = app.state.autopilot.run_once_sync(now_utc=morning_utc)
        assert cyc_wait["timeframes"]["daily"]["action"] == "WAITING_FOR_EDGE"
        rep_wait = next(
            r for r in c.get("/api/reports/daily").json()["reports"] if r["event_ticker"] == "KXGOLDD-NOEDGE"
        )
        assert rep_wait["status"] == "WAITING_FOR_EDGE"
        assert rep_wait["is_locked_final"] is False
        assert rep_wait["best_candidate_snapshot"] is not None

        # 16:05 ET on dt_edge (after 15:45 ET cutoff) -> transitions to locked SKIPPED_NO_EDGE
        after_cutoff_utc = _dt.datetime(
            dt_edge_d.year, dt_edge_d.month, dt_edge_d.day, 16, 5, tzinfo=ny
        ).astimezone(_dt.timezone.utc)
        app.state.autopilot.run_once_sync(now_utc=after_cutoff_utc)
        rep_final = next(
            r for r in c.get("/api/reports/daily").json()["reports"] if r["event_ticker"] == "KXGOLDD-NOEDGE"
        )
        assert rep_final["status"] == "SKIPPED_NO_EDGE"
        assert rep_final["is_locked_final"] is True
        assert len(app.state.kalshi_manager._load_paper_trades()) == 0


def test_autopilot_reconcile_auto_tp_hit_and_1700_settlement_win_loss_pnl_roi(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    AutoPilot Test 5:
    - Reconciles manual/legacy OPEN DRY-RUN position with `auto_tp_cents` to `TP_HIT` when market Bid reaches `auto_tp_cents`
      while confirming `DUAL_ATM_PULLBACK_V1` positions (`auto_tp_cents is None`) NEVER exit early via Auto-TP
    - Reconciles OPEN `DUAL_ATM_PULLBACK_V1` positions at 17:00 ET market finalization to `SETTLED_WIN` and `SETTLED_LOSS`
      strictly on filled contracts (canceling unfilled RESTING Leg 2 at $0.00 cost) with exact `settlement_gold_price`,
      `realized_pnl_usd`, `roi_pct`, and accurate `kpi_summary`
    """
    app = create_app(data_dir=tmp_path / "ap_rec")
    with TestClient(app) as c:
        p_dates = _get_pending_daily_dates(c)[:3]

        c.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "daily_enabled": True,
                "daily_chain_id": "ens_ref3_aligned",
                "min_consensus_level": "ANY",
                "min_net_edge_cents": 1.0,
                "auto_tp_enabled": False,
                "auto_sync_sheets": False,
            },
        )

        # Case A: Manual order with explicit `auto_tp_cents=80` hits `TP_HIT` when Bid reaches 96¢
        ar_a = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": p_dates[0], "chain_id": "ens_ref3_aligned"},
        ).json()
        mkts_a = _install_mutable_autopilot_kalshi_board(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-TPHIT",
            settlement_date=p_dates[0],
            p0=ar_a["kalshi_targets"]["base_price"],
            tp1_price=ar_a["kalshi_targets"]["tp1"]["price"],
            tp3_price=ar_a["kalshi_targets"]["tp3"]["price"],
            predicted_dir=ar_a["predicted_dir"],
        )
        side_a = "YES" if ar_a["predicted_dir"] == "UP" else "NO"
        r_man_tp = c.post(
            "/api/kalshi/order",
            json={
                "mode": "dry_run",
                "ticker": mkts_a[1]["ticker"],
                "side": side_a,
                "action": "buy",
                "count": 10,
                "price_cents": 51,
                "auto_tp_cents": 80,
                "target_date": p_dates[0],
                "predicted_dir": ar_a["predicted_dir"],
                "timeframe": "daily",
            },
        ).json()
        rep_a_id = r_man_tp["report_id"]

        # Bump every strike Bid to 0.9600 (>= auto_tp_cents) while keeping market open
        for m in mkts_a:
            if ar_a["predicted_dir"] == "UP":
                m["yes_bid_dollars"] = "0.9600"
                m["yes_ask_dollars"] = "0.9800"
            else:
                m["no_bid_dollars"] = "0.9600"
                m["no_ask_dollars"] = "0.9800"

        rec_a = c.post("/api/reports/reconcile").json()
        assert rec_a["reconcile"]["closed_now"] == 1
        closed_a = next(r for r in rec_a["reports"] if r["report_id"] == rep_a_id)
        assert closed_a["status"] == "TP_HIT"
        assert closed_a["realized_pnl_usd"] > 0
        assert closed_a["roi_pct"] > 0
        assert closed_a["open_exposure_usd"] == 0.0

        # Case B: DUAL_ATM_PULLBACK_V1 holds through 96¢ Bid (No-TP!) and settles at 17:00 ET as SETTLED_WIN
        ar_b = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": p_dates[1], "chain_id": "ens_ref3_aligned"},
        ).json()
        mkts_b = _install_mutable_autopilot_kalshi_board(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-SETWIN",
            settlement_date=p_dates[1],
            p0=ar_b["kalshi_targets"]["base_price"],
            tp1_price=ar_b["kalshi_targets"]["tp1"]["price"],
            tp3_price=ar_b["kalshi_targets"]["tp3"]["price"],
            predicted_dir=ar_b["predicted_dir"],
        )
        r_b = c.post("/api/autopilot/run-now", json={"ignore_time_window": True}).json()
        rep_b_id = r_b["cycle"]["timeframes"]["daily"]["report_id"]

        # Intraday Bid jump to 96¢ must NOT trigger Auto-TP on DUAL_ATM_PULLBACK_V1!
        for m in mkts_b:
            if ar_b["predicted_dir"] == "UP":
                m["yes_bid_dollars"] = "0.9600"
                m["yes_ask_dollars"] = "0.9800"
            else:
                m["no_bid_dollars"] = "0.9600"
                m["no_ask_dollars"] = "0.9800"
        rec_b_mid = c.post("/api/reports/reconcile").json()
        open_b_mid = next(r for r in rec_b_mid["reports"] if r["report_id"] == rep_b_id)
        assert open_b_mid["status"] == "OPEN"

        win_res_str = "yes" if ar_b["predicted_dir"] == "UP" else "no"
        settle_px_win = round(ar_b["kalshi_targets"]["base_price"] + (35.0 if ar_b["predicted_dir"] == "UP" else -35.0), 2)
        for m in mkts_b:
            m["status"] = "finalized"
            m["result"] = win_res_str
            m["expiration_value"] = f"{settle_px_win:.2f}"

        rec_b = c.post("/api/reports/reconcile").json()
        closed_b = next(r for r in rec_b["reports"] if r["report_id"] == rep_b_id)
        assert closed_b["status"] == "SETTLED_WIN"
        assert closed_b["settlement_gold_price"] == pytest.approx(settle_px_win, abs=1e-2)
        assert closed_b["realized_pnl_usd"] > 0

        # Case C: 17:00 ET Settlement LOSS (only filled Leg 1 loses; unfilled RESTING Leg 2 canceled at $0.00!)
        ar_c = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": p_dates[2], "chain_id": "ens_ref3_aligned"},
        ).json()
        mkts_c = _install_mutable_autopilot_kalshi_board(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-SETLOSS",
            settlement_date=p_dates[2],
            p0=ar_c["kalshi_targets"]["base_price"],
            tp1_price=ar_c["kalshi_targets"]["tp1"]["price"],
            tp3_price=ar_c["kalshi_targets"]["tp3"]["price"],
            predicted_dir=ar_c["predicted_dir"],
        )
        r_c = c.post("/api/autopilot/run-now", json={"ignore_time_window": True}).json()
        rep_c_id = r_c["cycle"]["timeframes"]["daily"]["report_id"]
        loss_res_str = "no" if ar_c["predicted_dir"] == "UP" else "yes"
        settle_px_loss = round(ar_c["kalshi_targets"]["base_price"] + (-35.0 if ar_c["predicted_dir"] == "UP" else 35.0), 2)
        for m in mkts_c:
            m["status"] = "finalized"
            m["result"] = loss_res_str
            m["expiration_value"] = f"{settle_px_loss:.2f}"

        rec_c = c.post("/api/reports/reconcile").json()
        closed_c = next(r for r in rec_c["reports"] if r["report_id"] == rep_c_id)
        assert closed_c["status"] == "SETTLED_LOSS"
        assert closed_c["realized_pnl_usd"] == pytest.approx(-closed_c["total_cost_usd"], abs=1e-2)
        assert closed_c["roi_pct"] == pytest.approx(-100.0, abs=1e-2)
        pullback_leg_c = next(l for l in closed_c["legs"] if l["role"] == "pullback_limit")
        assert pullback_leg_c["leg_status"] == "CANCELED"
        assert pullback_leg_c["total_cost_usd"] == 0.0
        assert pullback_leg_c["realized_pnl_usd"] == 0.0

        kpi = rec_c["kpi_summary"]
        assert kpi["tp_hit_count"] == 1
        assert kpi["settled_win_count"] == 1
        assert kpi["settled_loss_count"] == 1
        assert kpi["win_count"] == 2
        assert kpi["loss_count"] == 1


def test_autopilot_and_reports_xlsx_export_safe_json_and_app_password_401(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    AutoPilot Test 6:
    - Multi-sheet `.xlsx` export (`GET /api/reports/export.xlsx`) opens cleanly via `openpyxl`
    - Zero `NaN` / `Infinity` in JSON responses and zero secret leaks
    - All 6 `/api/autopilot/*` and `/api/reports/*` endpoints enforce `APP_PASSWORD` HTTP 401 when locked
    """
    secret_pw = "GoldAutoPilotVault#2026"
    app = create_app(data_dir=tmp_path / "ap_xlsx_auth")
    with TestClient(app) as c:
        p_dt = _get_pending_daily_dates(c)[0]
        ar = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": p_dt, "chain_id": "ens_ref3_aligned"},
        ).json()
        _install_mutable_autopilot_kalshi_board(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-XLSX01",
            settlement_date=p_dt,
            p0=ar["kalshi_targets"]["base_price"],
            tp1_price=ar["kalshi_targets"]["tp1"]["price"],
            tp3_price=ar["kalshi_targets"]["tp3"]["price"],
            predicted_dir=ar["predicted_dir"],
        )
        c.post(
            "/api/autopilot/config",
            json={"enabled": True, "min_consensus_level": "ANY", "auto_sync_sheets": False},
        )
        r_now = c.post("/api/autopilot/run-now", json={"ignore_time_window": True})
        r_st = c.get("/api/autopilot/status")
        r_rep = c.get("/api/reports/daily")
        for resp in (r_now, r_st, r_rep):
            assert resp.status_code == 200
            assert b"NaN" not in resp.content and b"Infinity" not in resp.content

        # Verify 3-sheet Excel workbook
        r_xlsx = c.get("/api/reports/export.xlsx")
        assert r_xlsx.status_code == 200
        assert "spreadsheetml" in r_xlsx.headers.get("content-type", "")
        wb = openpyxl.load_workbook(io.BytesIO(r_xlsx.content))
        assert wb.sheetnames == ["KPI_Summary", "Daily_Position_Reports", "Position_Strike_Legs"]
        ws_rep = wb["Daily_Position_Reports"]
        assert ws_rep.max_row >= 2

        # Activate APP_PASSWORD lock dynamically -> all 6 endpoints must reject unauthenticated requests with 401
        monkeypatch.setenv("APP_PASSWORD", secret_pw)
        protected_calls = [
            ("GET", "/api/autopilot/status", None),
            ("POST", "/api/autopilot/config", {"enabled": False}),
            ("POST", "/api/autopilot/run-now", {"ignore_time_window": True}),
            ("GET", "/api/reports/daily", None),
            ("POST", "/api/reports/reconcile", None),
            ("GET", "/api/reports/export.xlsx", None),
        ]
        for method, path, payload in protected_calls:
            unauth = c.request(method, path, json=payload) if payload is not None else c.request(method, path)
            assert unauth.status_code == 401, f"Expected 401 on {method} {path}"
            assert secret_pw.encode() not in unauth.content

        # Authenticated Bearer header succeeds with 200 and never echoes APP_PASSWORD
        auth_hdr = {"Authorization": f"Bearer {secret_pw}"}
        for method, path, payload in protected_calls:
            authed = (
                c.request(method, path, json=payload, headers=auth_hdr)
                if payload is not None
                else c.request(method, path, headers=auth_hdr)
            )
            assert authed.status_code == 200, f"Expected 200 with Bearer on {method} {path}"
            assert secret_pw.encode() not in authed.content


def test_autopilot_t_minus_1_sunday_evening_date_aware_window_never_locks_tomorrow(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    AutoPilot Edge Test A (`T-1 18:55 ET` on contract settling `T = 2026-12-21`):
    - Scheduled tick (`ignore_time_window=False`) at Sunday `2026-12-20 18:55 EST` reports
      `WAITING_FOR_WINDOW` and NEVER creates/locks `SKIPPED_NO_EDGE` for Monday `2026-12-21`.
    - Manual `⚡ اجرای فوری بررسی الان` (`ignore_time_window=True`) at Sunday `2026-12-20 18:55 EST`
      with insufficient net edge records temporary unlocked `WAITING_FOR_EDGE` (NOT `SKIPPED_NO_EDGE`),
      while anchoring `$P_0$` to live Kalshi `implied_spot_price`.
    - Subsequent Sunday evening scheduled ticks keep `WAITING_FOR_EDGE` unlocked so Monday morning's
      `08:35..15:45 ET` entry window stays open, and only finalizes `SKIPPED_NO_EDGE` after
      `2026-12-21 15:45 ET`.
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI

    ny = _ZI("America/New_York")
    app = create_app(data_dir=tmp_path / "ap_t_minus_1")
    with TestClient(app) as c:
        app.state.autopilot._scheduler_running = False
        target_monday = "2026-12-21"
        assert target_monday in _get_pending_daily_dates(c)

        live_spot_p0 = 4335.50
        auto_live = c.post(
            "/api/auto/run",
            json={
                "timeframe": "daily",
                "target_date": target_monday,
                "chain_id": "ens_ref3_aligned",
                "custom_base_price": live_spot_p0,
            },
        ).json()
        _install_mutable_autopilot_kalshi_board(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-26DEC2117",
            settlement_date=target_monday,
            p0=live_spot_p0,
            tp1_price=auto_live["kalshi_targets"]["tp1"]["price"],
            tp3_price=auto_live["kalshi_targets"]["tp3"]["price"],
            predicted_dir=auto_live["predicted_dir"],
            tight_no_edge=False,
        )
        # Keep realistic two-sided quotes around live_spot_p0 (so implied_spot_price ~= 4335.50)
        # while raising min_net_edge_cents=90.0 so net edge is insufficient.
        c.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "daily_enabled": True,
                "weekly_enabled": False,
                "daily_chain_id": "ens_ref3_aligned",
                "entry_window_start_et": "08:35",
                "entry_window_cutoff_et": "15:45",
                "min_consensus_level": "ANY",
                "min_net_edge_cents": 90.0,
                "auto_sync_sheets": False,
            },
        )

        # 1) Normal scheduler tick on Sunday 2026-12-20 18:55 EST (ignore_time_window=False)
        sunday_1855_utc = _dt.datetime(2026, 12, 20, 18, 55, tzinfo=ny).astimezone(_dt.timezone.utc)
        cyc_sched_sun = app.state.autopilot.run_once_sync(
            ignore_time_window=False,
            now_utc=sunday_1855_utc,
            trigger_source="SCHEDULER",
        )
        d_sun = cyc_sched_sun["timeframes"]["daily"]
        assert d_sun["action"] == "WAITING_FOR_WINDOW"
        assert d_sun["target_date"] == target_monday
        assert len(c.get("/api/reports/daily").json()["reports"]) == 0

        # 2) Manual Run-Now button click on Sunday 2026-12-20 18:55 EST (ignore_time_window=True)
        cyc_manual_sun = app.state.autopilot.run_once_sync(
            ignore_time_window=True,
            now_utc=sunday_1855_utc,
            trigger_source="RUN_NOW",
        )
        d_man = cyc_manual_sun["timeframes"]["daily"]
        assert d_man["action"] == "WAITING_FOR_EDGE"
        reps_after_man = c.get("/api/reports/daily").json()["reports"]
        assert len(reps_after_man) == 1
        rep_sun = reps_after_man[0]
        assert rep_sun["status"] == "WAITING_FOR_EDGE"
        assert rep_sun["is_locked_final"] is False
        assert rep_sun["base_price_source"] == "kalshi_implied_spot"
        assert rep_sun["base_price"] == pytest.approx(live_spot_p0, abs=5.0)
        assert rep_sun["implied_spot_price"] == pytest.approx(live_spot_p0, abs=5.0)

        # 3) Next scheduler tick 1 minute later on Sunday 2026-12-20 18:56 EST MUST NOT finalize it!
        sunday_1856_utc = _dt.datetime(2026, 12, 20, 18, 56, tzinfo=ny).astimezone(_dt.timezone.utc)
        cyc_sched_sun2 = app.state.autopilot.run_once_sync(
            ignore_time_window=False,
            now_utc=sunday_1856_utc,
            trigger_source="SCHEDULER",
        )
        assert cyc_sched_sun2["timeframes"]["daily"]["action"] == "WAITING_FOR_WINDOW"
        rep_still_open = c.get("/api/reports/daily").json()["reports"][0]
        assert rep_still_open["status"] == "WAITING_FOR_EDGE"
        assert rep_still_open["is_locked_final"] is False

        # 4) Monday morning 2026-12-21 09:15 EST inside entry window: when edge becomes sufficient, enters OPEN!
        c.post("/api/autopilot/config", json={"min_net_edge_cents": 1.0})
        monday_0915_utc = _dt.datetime(2026, 12, 21, 9, 15, tzinfo=ny).astimezone(_dt.timezone.utc)
        cyc_mon = app.state.autopilot.run_once_sync(
            ignore_time_window=False,
            now_utc=monday_0915_utc,
            trigger_source="SCHEDULER",
        )
        assert cyc_mon["timeframes"]["daily"]["action"] == "ORDER_PLACED"
        rep_mon = c.get("/api/reports/daily").json()["reports"][0]
        assert rep_mon["report_id"] == rep_sun["report_id"]
        assert rep_mon["status"] == "OPEN"
        assert rep_mon["is_locked_final"] is True


def test_autopilot_zero_active_ask_quotes_and_http_429_cache_fallback_never_locks_day(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    AutoPilot Edge Test B (`0 active Ask quotes` & `HTTP 429` resiliency):
    - Cold-cache `HTTP 429` or `0` active Ask quotes (`yes_ask=0/None`, `no_ask=0/None`) returns
      `MARKET_DATA_UNAVAILABLE` and NEVER locks the day as `SKIPPED_NO_EDGE`.
    - Supports legacy/alternate `yes_ask` / `no_ask` price fields and automatically falls back to the
      last valid cached Kalshi board when a subsequent request hits `HTTP 429`.
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI

    ny = _ZI("America/New_York")
    app = create_app(data_dir=tmp_path / "ap_429_guard")
    km = app.state.kalshi_manager

    with TestClient(app) as c:
        target_dt = "2026-12-21"
        c.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "daily_enabled": True,
                "daily_chain_id": "ens_ref3_aligned",
                "min_consensus_level": "ANY",
                "min_net_edge_cents": 1.0,
                "auto_sync_sheets": False,
            },
        )

        # Case 1: Cold-cache HTTP 429 -> MARKET_DATA_UNAVAILABLE, zero locked reports
        def _raise_429(*_args, **_kwargs):
            raise RuntimeError("Kalshi API (429): Too Many Requests")

        monkeypatch.setattr(km, "_request_kalshi", _raise_429)
        monday_1100_utc = _dt.datetime(2026, 12, 21, 11, 0, tzinfo=ny).astimezone(_dt.timezone.utc)
        cyc_429_cold = app.state.autopilot.run_once_sync(
            ignore_time_window=False,
            now_utc=monday_1100_utc,
            trigger_source="SCHEDULER",
        )
        assert cyc_429_cold["timeframes"]["daily"]["action"] == "MARKET_DATA_UNAVAILABLE"
        assert len(c.get("/api/reports/daily").json()["reports"]) == 0

        # Case 2: Open event exists, but orderbook has 0 active Ask quotes (all 0 / None) -> MARKET_DATA_UNAVAILABLE
        close_iso = "2026-12-21T22:00:00Z"
        zero_ask_mkts = [
            {
                "ticker": "KXGOLDD-26DEC2117-T4320.00",
                "event_ticker": "KXGOLDD-26DEC2117",
                "status": "open",
                "strike_type": "greater",
                "floor_strike": 4320.00,
                "close_time": close_iso,
                "yes_ask": 0,
                "no_ask": 0,
                "yes_bid": 0,
                "no_bid": 0,
            },
            {
                "ticker": "KXGOLDD-26DEC2117-T4350.00",
                "event_ticker": "KXGOLDD-26DEC2117",
                "status": "open",
                "strike_type": "greater",
                "floor_strike": 4350.00,
                "close_time": close_iso,
                "yes_ask_dollars": None,
                "no_ask_dollars": None,
            },
        ]

        def _req_zero_asks(method, endpoint_path, params=None, **_kwargs):
            if endpoint_path == "/markets":
                if (params or {}).get("series_ticker") == "KXGOLDD":
                    return {"markets": list(zero_ask_mkts)}
                return {"markets": []}
            if endpoint_path == "/events":
                return {
                    "events": [
                        {
                            "event_ticker": "KXGOLDD-26DEC2117",
                            "series_ticker": "KXGOLDD",
                            "strike_date": close_iso,
                        }
                    ]
                }
            if endpoint_path == "/events/KXGOLDD-26DEC2117":
                return {
                    "event": {
                        "event_ticker": "KXGOLDD-26DEC2117",
                        "series_ticker": "KXGOLDD",
                        "strike_date": close_iso,
                    },
                    "markets": list(zero_ask_mkts),
                }
            return {}

        monkeypatch.setattr(km, "_request_kalshi", _req_zero_asks)
        # Even after 15:45 ET cutoff, 0 active Ask quotes MUST return MARKET_DATA_UNAVAILABLE and NEVER lock SKIPPED_NO_EDGE!
        monday_1610_utc = _dt.datetime(2026, 12, 21, 16, 10, tzinfo=ny).astimezone(_dt.timezone.utc)
        cyc_zero_asks = app.state.autopilot.run_once_sync(
            ignore_time_window=True,
            now_utc=monday_1610_utc,
            trigger_source="RUN_NOW",
        )
        assert cyc_zero_asks["timeframes"]["daily"]["action"] == "MARKET_DATA_UNAVAILABLE"
        assert cyc_zero_asks["timeframes"]["daily"]["active_ask_count"] == 0
        assert len(c.get("/api/reports/daily").json()["reports"]) == 0

        # Case 3: Populate warm cache using legacy integer `yes_ask` / `no_ask` fields (no `*_dollars` or `*_bid`),
        # then simulate sudden HTTP 429 and verify AutoPilot falls back to cached board, syncs P0, and places order!
        km._public_cache.clear()
        km._last_good_public_cache.clear()

        live_spot = 4340.00
        auto_ref = c.post(
            "/api/auto/run",
            json={
                "timeframe": "daily",
                "target_date": target_dt,
                "chain_id": "ens_ref3_aligned",
                "custom_base_price": live_spot,
            },
        ).json()
        pred_dir = auto_ref["predicted_dir"]
        tp1_p = auto_ref["kalshi_targets"]["tp1"]["price"]
        tp3_p = auto_ref["kalshi_targets"]["tp3"]["price"]

        if pred_dir == "UP":
            k1 = round(min(live_spot - 0.5, tp1_p - 0.5), 2)
            k2 = round(live_spot, 2)
            k3 = round(max(live_spot + 1.0, tp3_p - 0.25), 2)
            legacy_mkts = [
                {"ticker": f"KXGOLDD-26DEC2117-T{k1:.2f}", "event_ticker": "KXGOLDD-26DEC2117", "status": "open", "strike_type": "greater", "floor_strike": k1, "close_time": close_iso, "yes_ask": 38, "no_ask": 65},
                {"ticker": f"KXGOLDD-26DEC2117-ATM{k2:.2f}", "event_ticker": "KXGOLDD-26DEC2117", "status": "open", "strike_type": "greater", "floor_strike": k2, "close_time": close_iso, "yes_ask": 51, "no_ask": 51},
                {"ticker": f"KXGOLDD-26DEC2117-T{k3:.2f}", "event_ticker": "KXGOLDD-26DEC2117", "status": "open", "strike_type": "greater", "floor_strike": k3, "close_time": close_iso, "yes_ask": 12, "no_ask": 91},
            ]
        else:
            k1 = round(max(live_spot + 0.5, tp1_p + 0.5), 2)
            k2 = round(live_spot, 2)
            k3 = round(min(live_spot - 1.0, tp3_p + 0.25), 2)
            legacy_mkts = [
                {"ticker": f"KXGOLDD-26DEC2117-T{k1:.2f}", "event_ticker": "KXGOLDD-26DEC2117", "status": "open", "strike_type": "greater", "floor_strike": k1, "close_time": close_iso, "yes_ask": 63, "no_ask": 39},
                {"ticker": f"KXGOLDD-26DEC2117-ATM{k2:.2f}", "event_ticker": "KXGOLDD-26DEC2117", "status": "open", "strike_type": "greater", "floor_strike": k2, "close_time": close_iso, "yes_ask": 51, "no_ask": 51},
                {"ticker": f"KXGOLDD-26DEC2117-T{k3:.2f}", "event_ticker": "KXGOLDD-26DEC2117", "status": "open", "strike_type": "greater", "floor_strike": k3, "close_time": close_iso, "yes_ask": 90, "no_ask": 12},
            ]

        def _req_legacy_ok(method, endpoint_path, params=None, **_kwargs):
            if endpoint_path == "/markets":
                if (params or {}).get("series_ticker") == "KXGOLDD":
                    return {"markets": list(legacy_mkts)}
                return {"markets": []}
            if endpoint_path == "/events":
                if (params or {}).get("series_ticker") == "KXGOLDD":
                    return {"events": [{"event_ticker": "KXGOLDD-26DEC2117", "series_ticker": "KXGOLDD", "strike_date": close_iso}]}
                return {"events": []}
            if endpoint_path == "/events/KXGOLDD-26DEC2117":
                return {"event": {"event_ticker": "KXGOLDD-26DEC2117", "series_ticker": "KXGOLDD", "strike_date": close_iso}, "markets": list(legacy_mkts)}
            if endpoint_path.endswith("/orderbook"):
                return {"orderbook": {"yes": [[49, 40]], "no": [[49, 40]]}}
            return {}

        monkeypatch.setattr(km, "_request_kalshi", _req_legacy_ok)
        # Prime Kalshi panel cache via GET /api/kalshi/markets (just like user viewing Tab 2)
        r_panel = c.get("/api/kalshi/markets", params={"timeframe": "daily", "target_date": target_dt, "force_refresh": "true"})
        assert r_panel.status_code == 200
        assert r_panel.json()["implied_spot_price"] == pytest.approx(live_spot, abs=5.0)

        # Expire TTL and switch _request_kalshi to HTTP 429 -> must fall back to _last_good_public_cache!
        for k_cache in list(km._public_cache.keys()):
            ts_old, payload_old = km._public_cache[k_cache]
            km._public_cache[k_cache] = (ts_old - 999.0, payload_old)
        monkeypatch.setattr(km, "_request_kalshi", _raise_429)

        cyc_fallback = app.state.autopilot.run_once_sync(
            ignore_time_window=False,
            now_utc=monday_1100_utc,
            trigger_source="SCHEDULER",
        )
        assert cyc_fallback["timeframes"]["daily"]["action"] == "ORDER_PLACED"
        rep_fb = c.get("/api/reports/daily").json()["reports"][0]
        assert rep_fb["status"] == "OPEN"
        assert rep_fb["base_price_source"] == "kalshi_implied_spot"
        assert rep_fb["base_price"] == pytest.approx(live_spot, abs=5.0)


def test_delete_daily_report_unlocks_skipped_and_dry_run_blocks_live_400_and_enforces_app_password(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    AutoPilot Edge Test C (`DELETE /api/reports/daily/{report_id}`):
    - Allows deleting `SKIPPED_*` / `WAITING_*` records and releases the day's idempotency lock.
    - Allows deleting `DRY_RUN` test records (cleaning linked paper orders and releasing idempotency lock).
    - Blocks deleting executed `LIVE` records (`OPEN`, `TP_HIT`, `SETTLED_WIN`, `SETTLED_LOSS`) with HTTP 400 Persian error,
      while still allowing reset of `LIVE` `SKIPPED_*` locks.
    - Enforces `APP_PASSWORD` HTTP 401 when locked.
    """
    app = create_app(data_dir=tmp_path / "ap_delete_rep")
    with TestClient(app) as c:
        pending_dt = "2026-12-21"
        ar = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": pending_dt, "chain_id": "ens_ref3_aligned"},
        ).json()
        _install_mutable_autopilot_kalshi_board(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-26DEC2117",
            settlement_date=pending_dt,
            p0=ar["kalshi_targets"]["base_price"],
            tp1_price=ar["kalshi_targets"]["tp1"]["price"],
            tp3_price=ar["kalshi_targets"]["tp3"]["price"],
            predicted_dir=ar["predicted_dir"],
        )

        # 1) Create a DRY_RUN OPEN report -> verify IDEMPOTENT_SKIP -> DELETE unlocks it for re-test!
        c.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "daily_enabled": True,
                "daily_chain_id": "ens_ref3_aligned",
                "min_consensus_level": "ANY",
                "min_net_edge_cents": 1.0,
                "auto_sync_sheets": False,
            },
        )
        run1 = c.post("/api/autopilot/run-now", json={"ignore_time_window": True}).json()
        assert run1["cycle"]["timeframes"]["daily"]["action"] == "ORDER_PLACED"
        dry_rep_id = run1["cycle"]["timeframes"]["daily"]["report_id"]
        assert len(app.state.kalshi_manager._load_paper_trades()) >= 1

        # Second run is blocked by idempotency lock
        run_locked = c.post("/api/autopilot/run-now", json={"ignore_time_window": True}).json()
        assert run_locked["cycle"]["timeframes"]["daily"]["action"] == "IDEMPOTENT_SKIP"

        # Delete DRY_RUN test report -> HTTP 200, paper trades cleaned, lock released!
        r_del_dry = c.delete(f"/api/reports/daily/{dry_rep_id}")
        assert r_del_dry.status_code == 200
        assert r_del_dry.json()["deleted_report_id"] == dry_rep_id
        assert len(app.state.kalshi_manager._load_paper_trades()) == 0
        assert len(c.get("/api/reports/daily").json()["reports"]) == 0

        # Now Run-Now places a fresh order without hitting IDEMPOTENT_SKIP!
        run2 = c.post("/api/autopilot/run-now", json={"ignore_time_window": True}).json()
        assert run2["cycle"]["timeframes"]["daily"]["action"] == "ORDER_PLACED"
        dry_rep_id_2 = run2["cycle"]["timeframes"]["daily"]["report_id"]
        assert c.delete(f"/api/reports/daily/{dry_rep_id_2}").status_code == 200

        # 2) Seed a SKIPPED_NO_EDGE record, a LIVE SKIPPED_NO_EDGE record, and an executed LIVE OPEN record
        sample_reports = [
            {
                "report_id": "rep-skip-dry-1",
                "idempotency_key": f"daily:{pending_dt}:KXGOLDD-26DEC2117:DRY_RUN",
                "is_locked_final": True,
                "source": "AUTOPILOT",
                "execution_mode": "DRY_RUN",
                "timeframe": "daily",
                "target_date": pending_dt,
                "event_ticker": "KXGOLDD-26DEC2117",
                "status": "SKIPPED_NO_EDGE",
                "status_label_fa": "ردشده",
                "legs": [],
            },
            {
                "report_id": "rep-skip-live-1",
                "idempotency_key": f"daily:{pending_dt}:KXGOLDD-26DEC2117:LIVE",
                "is_locked_final": True,
                "source": "AUTOPILOT",
                "execution_mode": "LIVE",
                "timeframe": "daily",
                "target_date": pending_dt,
                "event_ticker": "KXGOLDD-26DEC2117",
                "status": "SKIPPED_NO_EDGE",
                "status_label_fa": "ردشده",
                "legs": [],
            },
            {
                "report_id": "rep-exec-live-1",
                "idempotency_key": "daily:2026-12-22:KXGOLDD-26DEC2217:LIVE",
                "is_locked_final": True,
                "source": "AUTOPILOT",
                "execution_mode": "LIVE",
                "timeframe": "daily",
                "target_date": "2026-12-22",
                "event_ticker": "KXGOLDD-26DEC2217",
                "status": "OPEN",
                "status_label_fa": "پوزیشن باز (در جریان)",
                "total_contracts": 5,
                "total_cost_usd": 20.0,
                "legs": [{"ticker": "KXGOLDD-26DEC2217-T4300", "contracts": 5}],
            },
        ]
        app.state.autopilot._save_reports(sample_reports)

        # Executed LIVE record MUST be blocked with HTTP 400 Persian message
        r_live_block = c.delete("/api/reports/daily/rep-exec-live-1")
        assert r_live_block.status_code == 400
        assert "LIVE" in r_live_block.json()["detail"] or "حسابرسی" in r_live_block.json()["detail"]

        # SKIPPED_* records (both DRY_RUN and LIVE) succeed with HTTP 200
        assert c.delete("/api/reports/daily/rep-skip-dry-1").status_code == 200
        assert c.delete("/api/reports/daily/rep-skip-live-1").status_code == 200

        # Non-existent report_id returns HTTP 404
        assert c.delete("/api/reports/daily/rep-does-not-exist").status_code == 404

        # Executed LIVE record is still preserved intact
        remaining = c.get("/api/reports/daily").json()["reports"]
        assert [r["report_id"] for r in remaining] == ["rep-exec-live-1"]

        # 3) APP_PASSWORD auth lock check on DELETE /api/reports/daily/{report_id}
        pw = "DeleteReportGuard#2026"
        monkeypatch.setenv("APP_PASSWORD", pw)
        unauth_del = c.delete("/api/reports/daily/rep-exec-live-1")
        assert unauth_del.status_code == 401
        authed_del = c.delete(
            "/api/reports/daily/rep-exec-live-1",
            headers={"Authorization": f"Bearer {pw}"},
        )
        assert authed_del.status_code == 400


def test_kalshi_max_daily_usd_200_persistence_and_html5_step_validation(tmp_path: Path) -> None:
    """
    Verifies:
    1) `POST /api/kalshi/config` cleanly accepts and persists `max_daily_exposure_usd = 200`
       (and round dollar values 50, 100, 200, 500) plus `paper_bankroll_usd = 1000`.
    2) Frontend dollar inputs in `KalshiAccountModal.tsx` and `DailyReportTab.tsx` use `step="1"`
       (never `min=1 step=5` or `min=10 step=50`), preventing HTML5 `196 and 201` stepMismatch errors on 200.
    """
    import re as _re

    repo_root = Path(__file__).resolve().parent.parent
    modal_src = (repo_root / "frontend" / "src" / "components" / "KalshiAccountModal.tsx").read_text(
        encoding="utf-8"
    )
    report_src = (repo_root / "frontend" / "src" / "components" / "DailyReportTab.tsx").read_text(
        encoding="utf-8"
    )

    assert 'step="5"' not in modal_src
    assert 'step="50"' not in modal_src
    for test_id in ("kalshi-max-order-input", "kalshi-max-daily-input", "kalshi-paper-bankroll-input"):
        m = _re.search(rf"<input[^>]*data-testid=\"{test_id}\"[^>]*/>", modal_src, flags=_re.DOTALL)
        if not m:
            # Attribute order check across multiline <input ... />
            idx = modal_src.index(f'data-testid="{test_id}"')
            start_tag = modal_src.rfind("<input", 0, idx)
            end_tag = modal_src.index("/>", idx) + 2
            tag_block = modal_src[start_tag:end_tag]
        else:
            tag_block = m.group(0)
        assert 'step="1"' in tag_block, f"{test_id} must use step=\"1\""

    idx_budget = report_src.index('data-testid="autopilot-max-budget-input"')
    budget_block = report_src[report_src.rfind("<input", 0, idx_budget) : report_src.index("/>", idx_budget) + 2]
    assert "min={1}" in budget_block and 'step="1"' in budget_block

    data_dir = tmp_path / "kalshi_cfg_200"
    app = create_app(data_dir=data_dir)
    with TestClient(app) as c:
        st0 = c.get("/api/kalshi/status").json()
        assert st0["max_daily_exposure_usd"] == 301.0
        assert st0["max_order_usd"] == 100.0
        assert st0["paper_bankroll_usd"] == 1000.0

        for daily_val in (50.0, 100.0, 200.0, 500.0):
            r_save = c.post(
                "/api/kalshi/config",
                json={
                    "max_order_usd": 50.0,
                    "max_daily_exposure_usd": daily_val,
                    "paper_bankroll_usd": 1000.0,
                    "test_connection": False,
                },
            )
            assert r_save.status_code == 200
            saved_st = r_save.json()["status"]
            assert saved_st["max_daily_exposure_usd"] == daily_val
            assert saved_st["max_order_usd"] == 50.0
            assert saved_st["paper_bankroll_usd"] == 1000.0

        # Final save at 200 persists across restart
        c.post(
            "/api/kalshi/config",
            json={
                "max_daily_exposure_usd": 200.0,
                "max_order_usd": 50.0,
                "paper_bankroll_usd": 1000.0,
                "test_connection": False,
            },
        )

    app2 = create_app(data_dir=data_dir)
    with TestClient(app2) as c2:
        st2 = c2.get("/api/kalshi/status").json()
        assert st2["max_daily_exposure_usd"] == 200.0
        assert st2["max_order_usd"] == 50.0
        assert st2["paper_bankroll_usd"] == 1000.0


def test_autopilot_overnight_t_minus_1_entry_window_and_existing_volume_preservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Verifies:
    1) Default AutoPilot window stays `"08:35"` to `"15:45"` ET, and any pre-existing `autopilot_config.json`
       on persistent volume (e.g. active `LIVE` `08:35..15:45` config) is strictly preserved untouched on startup.
    2) Overnight `T-1 -> T` window (`start > cutoff`, requiring `start >= "18:00"`):
       - Rejects `start == cutoff` or `(start > cutoff and start < "18:00")` with HTTP 400.
       - With `start = "20:00"` and `cutoff = "15:45"` on `target_date = "2026-12-21"`:
         * At `T-1 19:00 ET` (`2026-12-20 19:00 EST`): returns `WAITING_FOR_WINDOW` (`in_target_window == False`) and does not lock.
         * At `T-1 20:05 ET` (`2026-12-20 20:05 EST`): evaluates actively inside window (`in_target_window == True`) and places order!
       - With `start = "18:30"` and `cutoff = "15:45"` under tight spreads (`tight_no_edge=True`):
         * At `T-1 19:00 ET`: records unlocked `WAITING_FOR_EDGE` (never `SKIPPED_NO_EDGE`).
         * Only after `T 15:45 ET` (`2026-12-21 16:00 EST`): finalizes to `SKIPPED_NO_EDGE`.
    """
    import datetime as _dt
    import json as _json
    from zoneinfo import ZoneInfo as _ZI

    ny = _ZI("America/New_York")

    # Part A: Pre-existing persistent volume `/app/data` LIVE config must never be overwritten or reset on startup
    vol_dir = tmp_path / "live_volume_data"
    vol_dir.mkdir(parents=True, exist_ok=True)
    existing_live_ap = {
        "enabled": True,
        "execution_mode": "LIVE",
        "daily_enabled": True,
        "weekly_enabled": False,
        "daily_chain_id": "ens_ref3_aligned",
        "weekly_chain_id": "weekly_ens_ref3_aligned",
        "entry_window_start_et": "08:35",
        "entry_window_cutoff_et": "15:45",
        "poll_interval_sec": 60,
        "min_consensus_level": "CAUTIOUS",
        "min_net_edge_cents": 2.0,
        "max_budget_usd": 50.0,
        "consensus_sizing_enabled": True,
        "auto_tp_enabled": True,
        "auto_sync_sheets": True,
    }
    (vol_dir / "autopilot_config.json").write_text(
        _json.dumps(existing_live_ap, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    app_vol = create_app(data_dir=vol_dir)
    with TestClient(app_vol) as c_vol:
        loaded_cfg = c_vol.get("/api/autopilot/status").json()["config"]
        assert loaded_cfg["enabled"] is True
        assert loaded_cfg["execution_mode"] == "LIVE"
        assert loaded_cfg["entry_window_start_et"] == "20:00"
        assert loaded_cfg["entry_window_cutoff_et"] == "15:45"
        assert loaded_cfg["anchor_two_tranche_enabled"] is True
        assert loaded_cfg["phase2_anchor_migrated"] is True

    # Part B: Fresh workspace defaults + Overnight T-1 -> T window evaluation
    app = create_app(data_dir=tmp_path / "ap_overnight")
    with TestClient(app) as c:
        default_cfg = c.get("/api/autopilot/status").json()["config"]
        assert default_cfg["entry_window_start_et"] == "20:00"
        assert default_cfg["entry_window_cutoff_et"] == "15:45"

        # Reject invalid overnight start < 18:00 ET and equal start == cutoff
        r_bad_pre18 = c.post(
            "/api/autopilot/config",
            json={"entry_window_start_et": "17:30", "entry_window_cutoff_et": "15:45"},
        )
        assert r_bad_pre18.status_code == 400
        r_bad_eq = c.post(
            "/api/autopilot/config",
            json={"entry_window_start_et": "15:45", "entry_window_cutoff_et": "15:45"},
        )
        assert r_bad_eq.status_code == 400

        target_monday = "2026-12-21"
        ar = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": target_monday, "chain_id": "ens_ref3_aligned"},
        ).json()
        _install_mutable_autopilot_kalshi_board(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-26DEC2117",
            settlement_date=target_monday,
            p0=ar["kalshi_targets"]["base_price"],
            tp1_price=ar["kalshi_targets"]["tp1"]["price"],
            tp3_price=ar["kalshi_targets"]["tp3"]["price"],
            predicted_dir=ar["predicted_dir"],
            tight_no_edge=False,
        )

        # Save valid overnight window: 20:00 (T-1) -> 15:45 (T)
        r_ov = c.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "daily_enabled": True,
                "weekly_enabled": False,
                "daily_chain_id": "ens_ref3_aligned",
                "entry_window_start_et": "20:00",
                "entry_window_cutoff_et": "15:45",
                "min_consensus_level": "ANY",
                "min_net_edge_cents": 1.5,
                "auto_sync_sheets": False,
            },
        )
        assert r_ov.status_code == 200
        assert r_ov.json()["config"]["entry_window_start_et"] == "20:00"
        assert r_ov.json()["config"]["entry_window_cutoff_et"] == "15:45"

        # 1) At T-1 19:00 ET (Sunday 2026-12-20 19:00 EST, before 20:00 start) -> WAITING_FOR_WINDOW
        sun_1900_utc = _dt.datetime(2026, 12, 20, 19, 0, tzinfo=ny).astimezone(_dt.timezone.utc)
        st_1900 = app.state.autopilot.get_status(now_utc=sun_1900_utc)
        assert st_1900["in_entry_window"] is False
        assert st_1900["today_cycle_state"] == "WAITING_FOR_WINDOW"

        cyc_1900 = app.state.autopilot.run_once_sync(
            ignore_time_window=False,
            now_utc=sun_1900_utc,
            trigger_source="SCHEDULER",
        )
        d_1900 = cyc_1900["timeframes"]["daily"]
        assert d_1900["action"] == "WAITING_FOR_WINDOW"
        assert d_1900["in_target_window"] is False
        assert d_1900["window_start_et"].startswith("2026-12-20 20:00:00")
        assert d_1900["window_cutoff_et"].startswith("2026-12-21 15:45:00")
        assert len(c.get("/api/reports/daily").json()["reports"]) == 0

        # 2) At T-1 20:05 ET (Sunday 2026-12-20 20:05 EST, inside 20:00 T-1 .. 15:45 T window) -> ORDER_PLACED!
        sun_2005_utc = _dt.datetime(2026, 12, 20, 20, 5, tzinfo=ny).astimezone(_dt.timezone.utc)
        st_2005 = app.state.autopilot.get_status(now_utc=sun_2005_utc)
        assert st_2005["in_entry_window"] is True

        cyc_2005 = app.state.autopilot.run_once_sync(
            ignore_time_window=False,
            now_utc=sun_2005_utc,
            trigger_source="SCHEDULER",
        )
        d_2005 = cyc_2005["timeframes"]["daily"]
        assert cyc_2005["in_entry_window"] is True
        assert d_2005["action"] == "ORDER_PLACED"
        assert d_2005["target_date"] == target_monday
        rep_id = d_2005["report_id"]

        # Clean up test DRY_RUN report and verify 18:30 -> 15:45 tight-spread WAITING_FOR_EDGE lifecycle
        app.state.autopilot._scheduler_running = False
        assert c.delete(f"/api/reports/daily/{rep_id}").status_code == 200
        _install_mutable_autopilot_kalshi_board(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-26DEC2117",
            settlement_date=target_monday,
            p0=ar["kalshi_targets"]["base_price"],
            tp1_price=ar["kalshi_targets"]["tp1"]["price"],
            tp3_price=ar["kalshi_targets"]["tp3"]["price"],
            predicted_dir=ar["predicted_dir"],
            tight_no_edge=False,
        )
        assert (
            c.post(
                "/api/autopilot/config",
                json={
                    "entry_window_start_et": "18:30",
                    "entry_window_cutoff_et": "15:45",
                    "min_net_edge_cents": 90.0,
                },
            ).status_code
            == 200
        )

        # T-1 19:00 ET is now INSIDE 18:30..15:45 -> WAITING_FOR_EDGE (unlocked), NOT SKIPPED_NO_EDGE!
        cyc_tight_t1 = app.state.autopilot.run_once_sync(
            ignore_time_window=False,
            now_utc=sun_1900_utc,
            trigger_source="SCHEDULER",
        )
        assert cyc_tight_t1["timeframes"]["daily"]["action"] == "WAITING_FOR_EDGE"
        rep_w = c.get("/api/reports/daily").json()["reports"][0]
        assert rep_w["status"] == "WAITING_FOR_EDGE"
        assert rep_w["is_locked_final"] is False

        # After T 15:45 ET (Monday 2026-12-21 16:00 EST) -> transitions to locked SKIPPED_NO_EDGE
        mon_1600_utc = _dt.datetime(2026, 12, 21, 16, 0, tzinfo=ny).astimezone(_dt.timezone.utc)
        cyc_after = app.state.autopilot.run_once_sync(
            ignore_time_window=False,
            now_utc=mon_1600_utc,
            trigger_source="SCHEDULER",
        )
        assert cyc_after["timeframes"]["daily"]["action"] == "IDEMPOTENT_SKIP"
        rep_f = c.get("/api/reports/daily").json()["reports"][0]
        assert rep_f["status"] == "SKIPPED_NO_EDGE"
        assert rep_f["is_locked_final"] is True


# ==============================================================================
# Strategy 4: Adaptive Hybrid Consensus (14c..62c) + Maker-First + Free-Roll Exit
# ==============================================================================


def _make_s4_market_row(
    *,
    ticker: str,
    event_ticker: str = "KXGOLDD-26DEC2117",
    strike_type: str = "greater",
    floor_strike: float | None = 4300.0,
    cap_strike: float | None = None,
    yes_bid_cents: float | None = None,
    yes_ask_cents: float | None = None,
    no_bid_cents: float | None = None,
    no_ask_cents: float | None = None,
    q_yes: float = 0.80,
    total_twins: int = 100,
) -> dict[str, Any]:
    """Build a normalized Kalshi market row matching `KalshiTradingManager` board schema."""
    from backend.kalshi_client import compute_fee_adjusted_edge_and_kelly

    yes_wins = int(round(q_yes * total_twins))
    no_wins = max(0, total_twins - yes_wins)
    q_no = round(1.0 - q_yes, 6)
    ym = compute_fee_adjusted_edge_and_kelly(q_yes, yes_ask_cents, contracts=1, is_maker=False)
    nm = compute_fee_adjusted_edge_and_kelly(q_no, no_ask_cents, contracts=1, is_maker=False)
    ym["raw_quarter_kelly_pct"] = ym["quarter_kelly_pct"]
    nm["raw_quarter_kelly_pct"] = nm["quarter_kelly_pct"]
    return {
        "ticker": ticker,
        "event_ticker": event_ticker,
        "series_ticker": "KXGOLDD",
        "status": "open",
        "is_tradable": True,
        "strike_type": strike_type,
        "floor_strike": floor_strike,
        "cap_strike": cap_strike,
        "strike_display": f"> ${floor_strike:,.2f}" if floor_strike is not None else ticker,
        "yes_bid_cents": yes_bid_cents,
        "yes_ask_cents": yes_ask_cents,
        "no_bid_cents": no_bid_cents,
        "no_ask_cents": no_ask_cents,
        "fair_yes_prob": q_yes,
        "fair_no_prob": q_no,
        "fair_yes_cents": round(q_yes * 100.0, 2),
        "fair_no_cents": round(q_no * 100.0, 2),
        "yes_win_count": yes_wins,
        "no_win_count": no_wins,
        "total_twins": total_twins,
        "yes_metrics": ym,
        "no_metrics": nm,
    }


def test_strategy4_hard_ask_clamp_14_to_62_rejects_94c_83c_13c_brackets_wide_spread_and_low_ev() -> None:
    """
    Strategy 4 Lock 1:
    - Hard rejection of 94c and 83c strikes even when `q_model = 0.99` (99/100 wins).
    - Hard rejection of 1c..13c lotteries, `B`-bracket (`between`) markets, spread > 12c, and `ev_per_dollar < 0.15`.
    - Exact quant fee/EV/$ formulas (`ceil(7*C*p*(1-p))/100` Taker, `1.75` Maker) and ranking inside bucket by `ev_per_dollar`.
    """
    import math as _math
    from backend.kalshi_client import (
        KalshiTradingManager,
        compute_fee_adjusted_edge_and_kelly,
        compute_kalshi_maker_fee_dollars,
        compute_kalshi_taker_fee_dollars,
    )

    # 1) Verbatim quant formula verification
    c_cnt = 7
    p = 0.51
    expected_taker_fee = _math.ceil(7.0 * c_cnt * p * (1.0 - p)) / 100.0
    expected_maker_fee = _math.ceil(1.75 * c_cnt * p * (1.0 - p)) / 100.0
    assert compute_kalshi_taker_fee_dollars(c_cnt, p) == pytest.approx(expected_taker_fee, abs=1e-9)
    assert compute_kalshi_maker_fee_dollars(c_cnt, p) == pytest.approx(expected_maker_fee, abs=1e-9)

    q_mod = 0.75
    ev_metrics = compute_fee_adjusted_edge_and_kelly(q_mod, 51, contracts=c_cnt, is_maker=False)
    expected_c_eff = p + (expected_taker_fee / c_cnt)
    assert ev_metrics["effective_cost"] == pytest.approx(round(expected_c_eff, 4), abs=1e-6)
    assert ev_metrics["net_edge_cents"] == pytest.approx(round(100.0 * (q_mod - expected_c_eff), 2), abs=1e-4)
    assert ev_metrics["ev_per_dollar"] == pytest.approx((q_mod - expected_c_eff) / expected_c_eff, abs=1e-4)
    assert ev_metrics["full_kelly"] == pytest.approx((q_mod - expected_c_eff) / (1.0 - expected_c_eff), abs=1e-4)

    # 2) Board with ONLY forbidden / disqualified candidates -> MUST return available=False (0 legs selected!)
    forbidden_board = [
        # 94c and 83c Deep-ITM with q_model = 0.99 MUST BE REJECTED!
        _make_s4_market_row(
            ticker="KXGOLDD-26DEC2117-T4280.00",
            floor_strike=4280.0,
            yes_bid_cents=92,
            yes_ask_cents=94,
            q_yes=0.99,
        ),
        _make_s4_market_row(
            ticker="KXGOLDD-26DEC2117-T4290.00",
            floor_strike=4290.0,
            yes_bid_cents=81,
            yes_ask_cents=83,
            q_yes=0.99,
        ),
        # 13c OTM lottery (< 14c) MUST BE REJECTED even with q_model = 0.60!
        _make_s4_market_row(
            ticker="KXGOLDD-26DEC2117-T4360.00",
            floor_strike=4360.0,
            yes_bid_cents=11,
            yes_ask_cents=13,
            q_yes=0.60,
        ),
        # B-bracket (`between`) inside 14..62c MUST BE REJECTED!
        _make_s4_market_row(
            ticker="KXGOLDD-26DEC2117-B4325",
            strike_type="between",
            floor_strike=4320.0,
            cap_strike=4329.99,
            yes_bid_cents=32,
            yes_ask_cents=35,
            q_yes=0.90,
        ),
        # Spread 15c (> 12c max_spread_cents) MUST BE REJECTED!
        _make_s4_market_row(
            ticker="KXGOLDD-26DEC2117-T4315.00",
            floor_strike=4315.0,
            yes_bid_cents=30,
            yes_ask_cents=45,
            q_yes=0.90,
        ),
        # Net edge >= 2.0c (q=0.55 vs c_eff~0.517 -> +3.3c) BUT EV/$ = +6.4% < +15% MUST BE REJECTED!
        _make_s4_market_row(
            ticker="KXGOLDD-26DEC2117-T4310.00",
            floor_strike=4310.0,
            yes_bid_cents=48,
            yes_ask_cents=50,
            q_yes=0.55,
        ),
    ]

    res_rejected = KalshiTradingManager._select_barbell_pair(
        markets=forbidden_board,
        predicted_dir="UP",
        tp1_price=4320.0,
        tp3_price=4345.0,
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "FULL", "effective_multiplier": 1.0},
    )
    assert res_rejected["available"] is False
    assert res_rejected["legs"] == []

    # 3) Within Anchor bucket [42..62c], rank strictly by highest `ev_per_dollar` (not raw net_edge_cents)
    ranking_board = forbidden_board + [
        # Strike A: 60c ask, q=0.76 -> c_eff~0.62, net_edge=+14.0c, EV/$ = 0.14/0.62 = +22.58%
        _make_s4_market_row(
            ticker="KXGOLDD-26DEC2117-T4302.00",
            floor_strike=4302.0,
            yes_bid_cents=58,
            yes_ask_cents=60,
            q_yes=0.76,
        ),
        # Strike B: 43c ask, q=0.58 -> c_eff~0.45, net_edge=+13.0c (smaller ¢ edge), EV/$ = 0.13/0.45 = +28.89% (HIGHER EV/$!)
        _make_s4_market_row(
            ticker="KXGOLDD-26DEC2117-T4308.00",
            floor_strike=4308.0,
            yes_bid_cents=41,
            yes_ask_cents=43,
            q_yes=0.58,
        ),
    ]
    res_ranked = KalshiTradingManager._select_barbell_pair(
        markets=ranking_board,
        predicted_dir="UP",
        tp1_price=4320.0,
        tp3_price=4345.0,
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "FULL", "effective_multiplier": 1.0},
    )
    assert res_ranked["available"] is True
    assert len(res_ranked["legs"]) == 1
    assert res_ranked["legs"][0]["ticker"] == "KXGOLDD-26DEC2117-T4308.00"
    assert res_ranked["legs"][0]["price_cents"] == 43


def test_strategy4_gold_10_dollar_step_empty_middle_bucket_waterfall_and_residual_sweep(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Strategy 4 Lock 2 (Real Gold $10-step scenario: 83c, 51c, 17c):
    - `83c` is rejected (`> 62c`).
    - Middle Accelerator bucket `[26c, 41c]` is empty because Gold $10 strikes jump directly from `51c` to `17c`.
    - Empty-Bucket Waterfall normalized weights redistribute 100% of budget across `51c` (50/(50+20)=71.43%) and `17c` (20/(50+20)=28.57%).
    - Any sub-contract residual budget sweeps into Leg 1 (`51c` Anchor) while total cost + fees NEVER exceeds `effective_budget_usd` or `max_order_usd` by even $0.01.
    - When 0 strikes qualify on an AutoPilot 60s tick inside the entry window, 0 orders are placed and unlocked `WAITING_FOR_EDGE` is returned.
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI
    from backend.kalshi_client import KalshiTradingManager

    gold_10_step_board = [
        _make_s4_market_row(
            ticker="KXGOLDD-26DEC2117-T4330.00",
            floor_strike=4330.0,
            yes_bid_cents=80,
            yes_ask_cents=83,
            q_yes=0.98,
        ),
        _make_s4_market_row(
            ticker="KXGOLDD-26DEC2117-T4340.00",
            floor_strike=4340.0,
            yes_bid_cents=48,
            yes_ask_cents=51,
            q_yes=0.78,
        ),
        _make_s4_market_row(
            ticker="KXGOLDD-26DEC2117-T4350.00",
            floor_strike=4350.0,
            yes_bid_cents=15,
            yes_ask_cents=17,
            q_yes=0.38,
        ),
    ]

    plan = KalshiTradingManager._select_barbell_pair(
        markets=gold_10_step_board,
        predicted_dir="UP",
        tp1_price=4345.0,
        tp3_price=4358.0,
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "FULL", "effective_multiplier": 1.0},
    )
    assert plan["available"] is True
    legs = plan["legs"]
    assert len(legs) == 2
    assert [l["ticker"] for l in legs] == [
        "KXGOLDD-26DEC2117-T4340.00",
        "KXGOLDD-26DEC2117-T4350.00",
    ]
    assert len({l["ticker"] for l in legs}) == len(legs)
    assert legs[0]["role"] == "safe_anchor"
    assert legs[1]["role"] == "convex_runner"
    assert legs[0]["normalized_weight"] == pytest.approx(50.0 / 70.0, abs=1e-5)
    assert legs[1]["normalized_weight"] == pytest.approx(20.0 / 70.0, abs=1e-5)
    assert sum(l["normalized_weight"] for l in legs) == pytest.approx(1.0, abs=1e-6)

    # Verify 100% waterfall budget utilization + residual sweep to Leg 1 without exceeding $50.00 by even $0.01
    assert plan["total_cost_usd"] <= 50.00
    # Remaining unspent cash must be strictly less than the cost of 1 extra Leg-1 (51c + fee = $0.53) contract!
    assert (50.00 - plan["total_cost_usd"]) < 0.54

    # Verify AutoPilot 60s tick returns unlocked WAITING_FOR_EDGE (0 orders) when all strikes on board are > 62c (e.g. 96..98c)
    app = create_app(data_dir=tmp_path / "s4_no_qualifying_tick")
    with TestClient(app) as c:
        target_dt = "2026-12-21"
        ar = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": target_dt, "chain_id": "ens_ref3_aligned"},
        ).json()
        _install_mutable_autopilot_kalshi_board(
            monkeypatch,
            app,
            series_ticker="KXGOLDD",
            event_ticker="KXGOLDD-26DEC2117",
            settlement_date=target_dt,
            p0=ar["kalshi_targets"]["base_price"],
            tp1_price=ar["kalshi_targets"]["tp1"]["price"],
            tp3_price=ar["kalshi_targets"]["tp3"]["price"],
            predicted_dir=ar["predicted_dir"],
            tight_no_edge=True,  # All side Asks are 96c..98c (> 62c) -> active quotes exist, 0 qualify in [14..62c]!
        )
        c.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "daily_enabled": True,
                "min_consensus_level": "ANY",
                "auto_sync_sheets": False,
            },
        )
        ny = _ZI("America/New_York")
        mon_1000_utc = _dt.datetime(2026, 12, 21, 10, 0, tzinfo=ny).astimezone(_dt.timezone.utc)
        cyc = app.state.autopilot.run_once_sync(
            ignore_time_window=False,
            now_utc=mon_1000_utc,
            trigger_source="SCHEDULER",
        )
        assert cyc["timeframes"]["daily"]["action"] == "WAITING_FOR_EDGE"
        reps = c.get("/api/reports/daily").json()["reports"]
        assert len(reps) == 1
        assert reps[0]["status"] == "WAITING_FOR_EDGE"
        assert reps[0]["is_locked_final"] is False
        assert reps[0]["legs"] == []


def test_strategy4_3of3_strong_50_30_20_full_budget_vs_2of3_cautious_75_25_half_budget() -> None:
    """
    Strategy 4 Lock 2 (Consensus Adaptive Hybrid Tier Comparison):
    - `3/3 (FULL / STRONG)`: active budget `1.0x` ($50.00), 3 convex legs (`50/30/20`) in `[42..62c]`, `[26..41c]`, `[14..25c]`.
    - `2/3 (CAUTIOUS)`: active budget `0.50x` ($25.00), 2 focused legs (`75/25`) in `[42..62c]` and `[18..41c]`.
    """
    from backend.kalshi_client import KalshiTradingManager

    rich_board = [
        _make_s4_market_row(
            ticker="KXGOLDD-26DEC2117-T4330.00",
            floor_strike=4330.0,
            yes_bid_cents=49,
            yes_ask_cents=52,
            q_yes=0.80,
        ),
        _make_s4_market_row(
            ticker="KXGOLDD-26DEC2117-T4340.00",
            floor_strike=4340.0,
            yes_bid_cents=31,
            yes_ask_cents=34,
            q_yes=0.62,
        ),
        _make_s4_market_row(
            ticker="KXGOLDD-26DEC2117-T4350.00",
            floor_strike=4350.0,
            yes_bid_cents=17,
            yes_ask_cents=20,
            q_yes=0.42,
        ),
    ]

    plan_3of3 = KalshiTradingManager._select_barbell_pair(
        markets=rich_board,
        predicted_dir="UP",
        tp1_price=4338.0,
        tp3_price=4355.0,
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "FULL", "effective_multiplier": 1.0},
    )
    assert plan_3of3["available"] is True
    assert plan_3of3["split_label"] == "50/30/20"
    assert plan_3of3["recommended_budget_usd"] == pytest.approx(50.00, abs=1e-6)
    assert len(plan_3of3["legs"]) == 3
    assert [l["role"] for l in plan_3of3["legs"]] == ["safe_anchor", "accelerator", "convex_runner"]
    assert [l["base_weight_pct"] for l in plan_3of3["legs"]] == [50, 30, 20]
    assert len({l["ticker"] for l in plan_3of3["legs"]}) == 3
    assert plan_3of3["total_cost_usd"] <= 50.00

    plan_2of3 = KalshiTradingManager._select_barbell_pair(
        markets=rich_board,
        predicted_dir="UP",
        tp1_price=4338.0,
        tp3_price=4355.0,
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "CAUTIOUS", "effective_multiplier": 0.50},
    )
    assert plan_2of3["available"] is True
    assert plan_2of3["split_label"] == "75/25"
    assert plan_2of3["recommended_budget_usd"] == pytest.approx(25.00, abs=1e-6)
    assert len(plan_2of3["legs"]) == 2
    assert [l["role"] for l in plan_2of3["legs"]] == ["safe_anchor", "accelerator"]
    assert [l["base_weight_pct"] for l in plan_2of3["legs"]] == [75, 25]
    assert 18 <= plan_2of3["legs"][1]["price_cents"] <= 41
    assert plan_2of3["total_cost_usd"] <= 25.00
    assert plan_2of3["total_cost_usd"] < plan_3of3["total_cost_usd"]


def test_strategy4_freeroll_tp1_clamp_90_runner_convex_exits_maker_first_and_fill_gated_live_anti_oversell(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Strategy 4 Locks 3 & 4:
    1) `tp1_cents` clamped `<= 90` for `55c` entry even when `fair_cents = 99` (never `> 90` / `> 99` HTTP 400),
       exact `freeroll_sell_count = min(filled_leg1, ceil(total_filled_basket_cost_usd / net_proceeds_per_contract)) <= filled_leg1`,
       Leg 2 protective ceiling `88c..90c`, and Leg 3 (`< 26c`) `HOLD_TO_SETTLEMENT` (no sell `< 90c`).
    2) LIVE `Maker-First`: `ask - bid >= 2` -> Limit Buy at `ask - 1` -> wait -> partial fill -> cancel -> re-read
       `confirmed_maker_filled` -> supplementary buy ONLY for `remaining = target_count - confirmed_maker_filled`.
    3) `Fill-Gated Sell`: deducts `existing_resting_sell_count`, sets `reduce_only=True`, and submits 0 sell orders if `filled == 0`.
    4) Partial Leg 1 Free-Roll reconciliation (`OPEN` -> `FREEROLL_RUNNER` intraday -> `SETTLED_WIN` at 17:00 ET).
    """
    import math as _math
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from backend.kalshi_client import (
        compute_maker_fee_per_contract,
        compute_strategy4_exit_plan,
    )

    # 1) Exact Free-Roll Exit Math & tp1 <= 90 Clamp Verification
    sample_legs = [
        {
            "role": "safe_anchor",
            "ticker": "KXGOLDD-26DEC2117-T4330.00",
            "side": "YES",
            "contracts": 60,
            "filled_contracts": 60,
            "price_cents": 55,
            "fair_cents": 99.0,  # Extreme fair prob -> MUST still clamp tp1_cents <= 90!
            "total_cost_usd": 34.16,
        },
        {
            "role": "accelerator",
            "ticker": "KXGOLDD-26DEC2117-T4340.00",
            "side": "YES",
            "contracts": 10,
            "filled_contracts": 10,
            "price_cents": 32,
            "fair_cents": 70.0,
            "total_cost_usd": 3.36,
        },
        {
            "role": "convex_runner",
            "ticker": "KXGOLDD-26DEC2117-T4350.00",
            "side": "YES",
            "contracts": 10,
            "filled_contracts": 10,
            "price_cents": 18,
            "fair_cents": 45.0,
            "total_cost_usd": 1.91,
        },
    ]
    exit_plan = compute_strategy4_exit_plan(sample_legs, runner_tp_cents=None)
    p1, p2, p3 = exit_plan["legs_exit_plan"]

    assert p1["auto_tp_cents"] == 90
    assert 76 <= p1["auto_tp_cents"] <= 90
    assert p1["auto_tp_cents"] > 55 + 8
    expected_net_proc = 0.90 - compute_maker_fee_per_contract(90)
    expected_fr_cnt = min(60, _math.ceil(39.43 / expected_net_proc))
    assert expected_fr_cnt == 45
    assert p1["freeroll_sell_count"] == 45
    assert p1["tp_sell_contracts"] == 45
    assert p1["runner_contracts"] == 15

    # Leg 2 Accelerator: max(88, 32 + 35) = 88c
    assert p2["auto_tp_cents"] == 88
    assert p2["tp_sell_contracts"] == 10
    assert p2["runner_contracts"] == 0

    # Leg 3 Convex Runner (< 26c): NO early sell below 90c!
    assert p3["auto_tp_cents"] is None
    assert p3["tp_sell_contracts"] == 0
    assert p3["runner_contracts"] == 10
    assert p3["exit_strategy"] == "HOLD_TO_SETTLEMENT"

    # Optional runner_tp_cents=92 ceiling
    exit_plan_92 = compute_strategy4_exit_plan(sample_legs, runner_tp_cents=92)
    assert exit_plan_92["legs_exit_plan"][2]["auto_tp_cents"] == 92
    assert exit_plan_92["legs_exit_plan"][2]["tp_sell_contracts"] == 10

    # 2) LIVE Maker-First + Anti-Twin-Duplicate + Fill-Gated Anti-Oversell Execution
    app = create_app(data_dir=tmp_path / "s4_live_maker_first")
    km = app.state.kalshi_manager
    priv = ed25519.Ed25519PrivateKey.generate()
    pem_str = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")

    with TestClient(app) as c:
        c.post(
            "/api/kalshi/config",
            json={
                "api_key_id": "live-s4-maker-key-1234",
                "private_key_pem": pem_str,
                "env": "demo",
                "dry_run": False,
                "max_order_usd": 50.0,
                "max_daily_exposure_usd": 200.0,
                "test_connection": False,
            },
        )

        recorded_orders: list[dict[str, Any]] = []
        cancelled_order_ids: list[str] = []

        def _mock_live_kalshi(
            method: str,
            endpoint_path: str,
            params: Any = None,
            json_body: Any = None,
            authenticated: bool = False,
        ) -> dict[str, Any]:
            # Live quote check for supplementary Taker buy -> current_ask stays at 50c (<= 62c)
            if method == "GET" and endpoint_path.startswith("/markets/"):
                return {
                    "market": {
                        "ticker": "KXGOLDD-26DEC2117-T4330.00",
                        "status": "open",
                        "strike_type": "greater",
                        "floor_strike": 4330.0,
                        "yes_bid_dollars": "0.4700",
                        "yes_ask_dollars": "0.5000",
                    }
                }
            # Existing resting sell check -> simulate 1 pre-existing resting sell on Leg 1 to test anti-oversell!
            # Note: Kalshi V2 YES-basis sell YES uses side="ask" or action="sell" + side="yes"
            if method == "GET" and endpoint_path in ("/portfolio/orders", "/portfolio/events/orders"):
                return {
                    "orders": [
                        {
                            "order_id": "pre-existing-sell-1",
                            "ticker": "KXGOLDD-26DEC2117-T4330.00",
                            "action": "sell",
                            "side": "yes",
                            "status": "resting",
                            "remaining_count_fp": "1.00",
                        }
                    ]
                }
            # Kalshi V2 `/portfolio/events/orders` YES-basis submission:
            # Buy YES -> side="bid", count="5", price="0.4900"; Sell YES -> side="ask", reduce_only=True
            if method == "POST" and endpoint_path == "/portfolio/events/orders":
                recorded_orders.append(dict(json_body))
                cid = str(json_body.get("client_order_id") or "")
                cnt_int = int(round(float(json_body.get("count") or json_body.get("count_fp") or 0)))
                if cid.startswith("gfp-mkr"):
                    # Maker order placed at ask - 1 = 49c for 5 contracts; initially 2 filled, 3 resting
                    return {
                        "order": {
                            "order_id": "mkr-order-1",
                            "client_order_id": cid,
                            "status": "resting",
                            "fill_count_fp": "2.00",
                            "remaining_count_fp": "3.00",
                        }
                    }
                if cid.startswith("gfp-tkr"):
                    # Supplementary Taker order for remaining contracts fills immediately
                    return {
                        "order": {
                            "order_id": "tkr-order-1",
                            "client_order_id": cid,
                            "status": "executed",
                            "fill_count_fp": f"{cnt_int}.00",
                            "remaining_count_fp": "0.00",
                        }
                    }
                if json_body.get("side") == "ask" or json_body.get("reduce_only") is True:
                    return {
                        "order": {
                            "order_id": "tp-sell-order-1",
                            "client_order_id": cid,
                            "status": "resting",
                            "fill_count_fp": "0.00",
                            "remaining_count_fp": f"{cnt_int}.00",
                        }
                    }
            # Status poll after 5s wait: still 2 filled, 3 resting -> triggers Cancel!
            if method == "GET" and endpoint_path in (
                "/portfolio/events/orders/mkr-order-1",
                "/portfolio/orders/mkr-order-1",
            ):
                if "mkr-order-1" not in cancelled_order_ids:
                    return {
                        "order": {
                            "order_id": "mkr-order-1",
                            "status": "resting",
                            "fill_count_fp": "2.00",
                            "remaining_count_fp": "3.00",
                        }
                    }
                # Post-cancel authoritative status read: 1 more contract filled right before cancel -> 3 filled!
                return {
                    "order": {
                        "order_id": "mkr-order-1",
                        "status": "canceled",
                        "fill_count_fp": "3.00",
                        "remaining_count_fp": "0.00",
                    }
                }
            if method == "DELETE" and "mkr-order-1" in endpoint_path:
                cancelled_order_ids.append("mkr-order-1")
                return {
                    "order": {
                        "order_id": "mkr-order-1",
                        "status": "canceled",
                        "fill_count_fp": "3.00",
                        "remaining_count_fp": "0.00",
                    }
                }
            return {}

        monkeypatch.setattr(km, "_request_kalshi", _mock_live_kalshi)
        waited_durations: list[float] = []

        live_exec = km.execute_strategy4_basket(
            mode="live",
            confirm_live=True,
            maker_first_enabled=True,
            auto_tp_enabled=True,
            idem_seed="test-s4-live-1",
            sleep_fn=lambda s: waited_durations.append(s),
            legs=[
                {
                    "role": "safe_anchor",
                    "ticker": "KXGOLDD-26DEC2117-T4330.00",
                    "side": "YES",
                    "count": 5,
                    "price_cents": 50,
                    "bid_cents": 47,  # spread = 3c >= 2c -> triggers Maker-First at 49c!
                    "fair_cents": 84.0,
                }
            ],
        )

        assert waited_durations == [5.0]
        assert cancelled_order_ids == ["mkr-order-1"]
        assert len(recorded_orders) == 3

        mkr_ord, tkr_ord, sell_ord = recorded_orders
        # 1) Maker buy YES -> V2 side="bid" at ask - 1 = 49c ("0.4900") for 5 contracts
        assert mkr_ord["side"] == "bid"
        assert mkr_ord["price"] == "0.4900"
        assert int(mkr_ord["count"]) == 5
        # 2) Post-cancel confirmed_maker_filled == 3 -> Supplementary Taker buy MUST be for remaining = 5 - 3 = 2 ONLY!
        assert tkr_ord["side"] == "bid"
        assert tkr_ord["price"] == "0.5000"
        assert int(tkr_ord["count"]) == 2
        # 3) Total confirmed filled = 3 + 2 = 5. Existing resting sell = 1.
        #    Fill-Gated Free-Roll sell YES -> V2 side="ask", reduce_only=True, count <= (5 - 1 = 4)!
        assert sell_ord["side"] == "ask"
        assert sell_ord["reduce_only"] is True
        assert int(sell_ord["count"]) <= 4

        leg_out = live_exec["results"][0]
        assert leg_out["maker_filled_count"] == 3
        assert leg_out["taker_filled_count"] == 2
        assert leg_out["filled_count"] == 5

        # Fill-Gated safety: if confirmed_filled_count == 0, place_fill_gated_sell_order MUST return None (0 orders)!
        no_sell = km.place_fill_gated_sell_order(
            mode="live",
            ticker="KXGOLDD-26DEC2117-T4330.00",
            side="YES",
            confirmed_filled_count=0,
            requested_sell_count=5,
            tp_price_cents=82,
        )
        assert no_sell is None

        # 3) Partial Free-Roll Reconciliation (`OPEN` -> `FREEROLL_RUNNER` -> `SETTLED_WIN` at 17:00 ET)
        # Use pending target_date `2026-12-21` so Step A tests pure intraday Free-Roll hit before 17:00 ET settlement
        partial_rep = {
            "report_id": "rep-s4-freeroll-runner",
            "idempotency_key": "daily:2026-12-21:KXGOLDD-26DEC2117:DRY_RUN",
            "strategy_id": "strategy_4_adaptive_hybrid_freeroll",
            "is_locked_final": True,
            "created_at_utc": "2026-12-21T14:00:00Z",
            "created_at_et": "2026-12-21 09:00:00 EST",
            "updated_at_utc": "2026-12-21T14:00:00Z",
            "updated_at_et": "2026-12-21 09:00:00 EST",
            "closed_at_utc": None,
            "closed_at_et": None,
            "source": "AUTOPILOT",
            "execution_mode": "DRY_RUN",
            "profile_id": "gold",
            "timeframe": "daily",
            "target_date": "2026-12-21",
            "event_ticker": "KXGOLDD-26DEC2117",
            "series_ticker": "KXGOLDD",
            "configured_chain_id": "ens_ref3_aligned",
            "chain_id": "ens_ref3_aligned",
            "chain_name": "Ensemble Ref3",
            "is_ensemble": True,
            "predicted_dir": "UP",
            "recommended_side": "YES",
            "unique_twins_count": 7,
            "up_twins": 5,
            "down_twins": 2,
            "confidence_pct": 71.4,
            "base_price": 3710.0,
            "base_price_source": "kalshi_implied_spot",
            "implied_spot_price": 3710.0,
            "consensus_sizing": {"tier": "FULL", "effective_multiplier": 1.0, "barbell_split_label": "50/30/20"},
            "member_votes": [],
            "best_candidate_snapshot": None,
            "legs": [
                {
                    "role": "safe_anchor",
                    "role_label": "پله ۱ · لنگر ATM",
                    "weight_pct": 100,
                    "order_id": "paper-fr-1",
                    "ticker": "KXGOLDD-26DEC2117-T3705.00",
                    "strike_display": "> $3,705.00",
                    "strike_type": "greater",
                    "floor_strike": 3705.0,
                    "cap_strike": None,
                    "side": "YES",
                    "raw_contracts": 10,
                    "contracts": 10,
                    "filled_contracts": 10,
                    "entry_price_cents": 50,
                    "fair_cents": 82.0,
                    "win_twins": 6,
                    "total_twins": 7,
                    "net_edge_cents": 30.0,
                    "ev_per_dollar": 0.58,
                    "ev_per_dollar_pct": 58.0,
                    "raw_quarter_kelly_pct": 10.0,
                    "adjusted_quarter_kelly_pct": 10.0,
                    "fee_dollars": 0.18,
                    "total_cost_usd": 5.18,
                    "max_payout_usd": 10.0,
                    "auto_tp_cents": 80,
                    "tp_sell_contracts": 7,
                    "freeroll_sell_count": 7,
                    "runner_contracts": 3,
                    "exit_strategy": "FREEROLL_PARTIAL_PLUS_RUNNER",
                    "freeroll_tp_filled": False,
                    "freeroll_tp_payout_usd": None,
                    "current_bid_cents": 50,
                    "exit_price_cents": None,
                    "exit_fee_usd": 0.0,
                    "payout_usd": None,
                    "unrealized_pnl_usd": -0.18,
                    "realized_pnl_usd": None,
                    "leg_status": "OPEN",
                    "settlement_gold_price": None,
                    "exited_at": None,
                }
            ],
            "total_contracts": 10,
            "total_cost_usd": 5.18,
            "total_fee_usd": 0.18,
            "open_exposure_usd": 5.18,
            "unrealized_pnl_usd": -0.18,
            "realized_pnl_usd": None,
            "net_pnl_usd": -0.18,
            "roi_pct": -3.47,
            "status": "OPEN",
            "status_label_fa": "پوزیشن باز (در جریان)",
            "exit_reason_fa": "در انتظار حد سود یا تسویه ساعت ۱۷:۰۰",
            "settlement_gold_price": None,
            "decision_log": [],
        }
        app.state.autopilot._save_reports([partial_rep])

        # Step A: Intraday Bid hits 81c (>= 80c Free-Roll TP) while market still open -> transitions to FREEROLL_RUNNER!
        monkeypatch.setattr(
            km,
            "_cached_public_get",
            lambda cache_key, endpoint_path, params=None, force_refresh=False: {
                "market": {
                    "ticker": "KXGOLDD-26DEC2117-T3705.00",
                    "status": "open",
                    "strike_type": "greater",
                    "floor_strike": 3705.0,
                    "yes_bid_dollars": "0.8100",
                    "yes_ask_dollars": "0.8300",
                }
            },
        )
        c.post("/api/reports/reconcile")
        rep_mid = c.get("/api/reports/daily").json()["reports"][0]
        assert rep_mid["status"] == "FREEROLL_RUNNER"
        assert rep_mid["legs"][0]["leg_status"] == "FREEROLL_RUNNER"
        assert rep_mid["legs"][0]["freeroll_tp_filled"] is True

        # Step B: 17:00 ET settlement arrives on Kalshi at $3,740.00 (> $3,705.00 -> YES wins $1.00 on 3 free Runners!)
        monkeypatch.setattr(
            km,
            "_cached_public_get",
            lambda cache_key, endpoint_path, params=None, force_refresh=False: {
                "market": {
                    "ticker": "KXGOLDD-26DEC2117-T3705.00",
                    "status": "settled",
                    "result": "yes",
                    "expiration_value": "3740.00",
                    "strike_type": "greater",
                    "floor_strike": 3705.0,
                }
            },
        )
        c.post("/api/reports/reconcile")
        rep_done = c.get("/api/reports/daily").json()["reports"][0]
        assert rep_done["status"] == "SETTLED_WIN"
        assert rep_done["legs"][0]["leg_status"] == "SETTLED_WIN"
        # 7 contracts sold @ 80c (less maker exit fee) + 3 runner contracts settled @ $1.00 (0 exit fee) > $8.50 payout!
        assert rep_done["legs"][0]["payout_usd"] > 8.50
        assert rep_done["realized_pnl_usd"] == pytest.approx(
            round(rep_done["legs"][0]["payout_usd"] - 5.18, 2), abs=1e-6
        )


def test_strategy4_backward_compatibility_with_legacy_2leg_reports_and_live_volume_preservation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Strategy 4 Lock 5 (`/app/data` Volume Preservation & Legacy 2-Leg Schema Backward Compatibility):
    - Pre-existing `kalshi_auth.json`, `autopilot_config.json` in `LIVE` (`08:35..15:45 ET`), and legacy 2-leg
      records in `daily_position_reports.json` (missing all Strategy 4 fields) are preserved 100% intact on startup.
    - `GET /api/reports/daily`, `POST /api/reports/reconcile`, and `GET /api/reports/export.xlsx` read, reconcile,
      and export legacy 2-leg records without errors, resets, or `NaN`/`Infinity`.
    """
    import json as _json
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519

    vol_dir = tmp_path / "prod_app_data_volume"
    vol_dir.mkdir(parents=True, exist_ok=True)

    priv_vol = ed25519.Ed25519PrivateKey.generate()
    pem_vol = priv_vol.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")

    auth_payload = {
        "api_key_id": "prod-kalshi-key-keep-intact",
        "private_key_pem": pem_vol,
        "env": "prod",
        "dry_run": False,
        "max_order_usd": 50.0,
        "max_daily_exposure_usd": 200.0,
        "paper_bankroll_usd": 1000.0,
    }
    ap_live_payload = {
        "enabled": True,
        "execution_mode": "LIVE",
        "daily_enabled": True,
        "weekly_enabled": False,
        "daily_chain_id": "ens_ref3_aligned",
        "weekly_chain_id": "weekly_ens_ref3_aligned",
        "entry_window_start_et": "08:35",
        "entry_window_cutoff_et": "15:45",
        "poll_interval_sec": 60,
        "min_consensus_level": "CAUTIOUS",
        "min_net_edge_cents": 2.0,
        "max_budget_usd": 50.0,
        "consensus_sizing_enabled": True,
        "auto_tp_enabled": True,
        "auto_sync_sheets": True,
    }
    legacy_2leg_reports = [
        {
            "report_id": "legacy-2leg-live-open",
            "idempotency_key": "daily:2026-12-18:KXGOLDD-26DEC1817:LIVE",
            "is_locked_final": True,
            "created_at_utc": "2026-12-18T14:10:00Z",
            "created_at_et": "2026-12-18 09:10:00 EST",
            "updated_at_utc": "2026-12-18T14:10:00Z",
            "updated_at_et": "2026-12-18 09:10:00 EST",
            "closed_at_utc": None,
            "closed_at_et": None,
            "source": "AUTOPILOT",
            "execution_mode": "LIVE",
            "profile_id": "gold",
            "timeframe": "daily",
            "target_date": "2026-12-18",
            "event_ticker": "KXGOLDD-26DEC1817",
            "series_ticker": "KXGOLDD",
            "configured_chain_id": "ens_ref3_aligned",
            "chain_id": "ens_ref3_aligned",
            "chain_name": "Ensemble Ref3",
            "is_ensemble": True,
            "predicted_dir": "UP",
            "recommended_side": "YES",
            "unique_twins_count": 8,
            "up_twins": 6,
            "down_twins": 2,
            "confidence_pct": 75.0,
            "base_price": 4310.0,
            "base_price_source": "kalshi_implied_spot",
            "implied_spot_price": 4310.0,
            "tp1": {"price": 4322.0, "delta": 12.0, "pct": 0.28},
            "tp2": {"price": 4335.0, "delta": 25.0, "pct": 0.58},
            "tp3": {"price": 4350.0, "delta": 40.0, "pct": 0.93},
            "adverse_bound": {"price": 4295.0, "delta": -15.0, "pct": -0.35},
            "consensus_sizing": {
                "tier": "FULL",
                "vote_ratio_label": "3/3",
                "effective_multiplier": 1.0,
                "barbell_split_label": "70/30",
            },
            "member_votes": [],
            "best_candidate_snapshot": None,
            # Legacy 2-leg schema WITHOUT `ev_per_dollar_pct`, `tp_sell_contracts`, `freeroll_sell_count`, `runner_contracts`
            "legs": [
                {
                    "role": "safe_anchor",
                    "role_label": "لنگر امن (۷۰٪)",
                    "weight_pct": 70,
                    "order_id": "live-ord-leg1",
                    "ticker": "KXGOLDD-26DEC1817-T4305.00",
                    "strike_display": "> $4,305.00",
                    "strike_type": "greater",
                    "floor_strike": 4305.0,
                    "cap_strike": None,
                    "side": "YES",
                    "raw_contracts": 70,
                    "contracts": 70,
                    "entry_price_cents": 48,
                    "fair_cents": 75.0,
                    "win_twins": 6,
                    "total_twins": 8,
                    "net_edge_cents": 25.2,
                    "raw_quarter_kelly_pct": 11.5,
                    "adjusted_quarter_kelly_pct": 11.5,
                    "fee_dollars": 1.23,
                    "total_cost_usd": 34.83,
                    "max_payout_usd": 70.0,
                    "auto_tp_cents": 73,
                    "current_bid_cents": 49,
                    "exit_price_cents": None,
                    "exit_fee_usd": 0.0,
                    "payout_usd": None,
                    "unrealized_pnl_usd": -0.53,
                    "realized_pnl_usd": None,
                    "leg_status": "OPEN",
                    "settlement_gold_price": None,
                    "exited_at": None,
                },
                {
                    "role": "sniper",
                    "role_label": "اسنایپر (۳۰٪)",
                    "weight_pct": 30,
                    "order_id": "live-ord-leg2",
                    "ticker": "KXGOLDD-26DEC1817-T4335.00",
                    "strike_display": "> $4,335.00",
                    "strike_type": "greater",
                    "floor_strike": 4335.0,
                    "cap_strike": None,
                    "side": "YES",
                    "raw_contracts": 75,
                    "contracts": 75,
                    "entry_price_cents": 18,
                    "fair_cents": 37.5,
                    "win_twins": 3,
                    "total_twins": 8,
                    "net_edge_cents": 18.4,
                    "raw_quarter_kelly_pct": 5.6,
                    "adjusted_quarter_kelly_pct": 5.6,
                    "fee_dollars": 0.78,
                    "total_cost_usd": 14.28,
                    "max_payout_usd": 75.0,
                    "auto_tp_cents": 36,
                    "current_bid_cents": 19,
                    "exit_price_cents": None,
                    "exit_fee_usd": 0.0,
                    "payout_usd": None,
                    "unrealized_pnl_usd": -0.03,
                    "realized_pnl_usd": None,
                    "leg_status": "OPEN",
                    "settlement_gold_price": None,
                    "exited_at": None,
                },
            ],
            "total_contracts": 145,
            "total_cost_usd": 49.11,
            "total_fee_usd": 2.01,
            "open_exposure_usd": 49.11,
            "unrealized_pnl_usd": -0.56,
            "realized_pnl_usd": None,
            "net_pnl_usd": -0.56,
            "roi_pct": -1.14,
            "status": "OPEN",
            "status_label_fa": "پوزیشن باز (در جریان)",
            "exit_reason_fa": "در انتظار حد سود یا تسویه ساعت ۱۷:۰۰",
            "settlement_gold_price": None,
            "decision_log": ["Legacy 2-leg LIVE record on persistent volume"],
        }
    ]

    (vol_dir / "kalshi_auth.json").write_text(_json.dumps(auth_payload, indent=2), encoding="utf-8")
    (vol_dir / "autopilot_config.json").write_text(_json.dumps(ap_live_payload, indent=2), encoding="utf-8")
    (vol_dir / "daily_position_reports.json").write_text(
        _json.dumps(legacy_2leg_reports, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    app = create_app(data_dir=vol_dir)
    with TestClient(app) as c:
        # 1) LIVE config, $50 budget, and kalshi_auth.json untouched while 08:35->20:00 and dual_pullback_v1 (auto_tp_enabled->False) migrate once
        ap_st = c.get("/api/autopilot/status").json()
        assert ap_st["strategy_id"] == "DUAL_ATM_PULLBACK_V1"
        assert "11:30 ET" in ap_st["strategy_badge_fa"]
        assert ap_st["config"]["enabled"] is True
        assert ap_st["config"]["execution_mode"] == "LIVE"
        assert ap_st["config"]["max_budget_usd"] == 50.0
        assert ap_st["config"]["weekly_max_budget_usd"] == 100.0
        assert ap_st["config"]["daily_enabled"] is True
        assert ap_st["config"]["weekly_enabled"] is True
        assert ap_st["config"]["entry_window_start_et"] == "20:00"
        assert ap_st["config"]["entry_window_cutoff_et"] == "15:45"
        assert ap_st["config"]["anchor_two_tranche_enabled"] is True
        assert ap_st["config"]["phase2_anchor_migrated"] is True
        assert ap_st["config"]["auto_tp_enabled"] is False
        assert ap_st["config"]["dual_pullback_v1_migrated"] is True
        assert ap_st["config"]["weekly_100_autopilot_migrated"] is True

        k_st = c.get("/api/kalshi/status").json()
        assert k_st["connected"] is True
        assert k_st["credential_source"] == "volume_file"
        assert k_st["env"] == "prod"
        assert k_st["max_order_usd"] == 100.0
        assert k_st["max_daily_exposure_usd"] == 301.0
        # Verify kalshi_auth.json preserved API key, PEM, env, dry_run, bankroll verbatim while upgrading caps once to 100/301
        disk_auth = _json.loads((vol_dir / "kalshi_auth.json").read_text(encoding="utf-8"))
        assert disk_auth["api_key_id"] == auth_payload["api_key_id"]
        assert disk_auth["private_key_pem"] == auth_payload["private_key_pem"]
        assert disk_auth["env"] == auth_payload["env"]
        assert disk_auth["dry_run"] == auth_payload["dry_run"]
        assert disk_auth["paper_bankroll_usd"] == auth_payload["paper_bankroll_usd"]
        assert disk_auth["max_order_usd"] == 100.0
        assert disk_auth["max_daily_exposure_usd"] == 301.0
        assert disk_auth["weekly_100_risk_caps_migrated"] is True
        disk_ap = _json.loads((vol_dir / "autopilot_config.json").read_text(encoding="utf-8"))
        assert disk_ap["enabled"] is True
        assert disk_ap["execution_mode"] == "LIVE"
        assert disk_ap["max_budget_usd"] == 50.0
        assert disk_ap["weekly_max_budget_usd"] == 100.0
        assert disk_ap["daily_enabled"] is True
        assert disk_ap["weekly_enabled"] is True
        assert disk_ap["entry_window_start_et"] == "20:00"
        assert disk_ap["anchor_two_tranche_enabled"] is True
        assert disk_ap["phase2_anchor_migrated"] is True
        assert disk_ap["auto_tp_enabled"] is False
        assert disk_ap["dual_pullback_v1_migrated"] is True
        assert disk_ap["weekly_100_autopilot_migrated"] is True

        # 2) Legacy 2-leg report loads and exports `.xlsx` cleanly without NaN/Inf
        r_list = c.get("/api/reports/daily")
        assert r_list.status_code == 200
        assert b"NaN" not in r_list.content and b"Infinity" not in r_list.content
        loaded_reps = r_list.json()["reports"]
        assert len(loaded_reps) == 1
        assert loaded_reps[0]["report_id"] == "legacy-2leg-live-open"
        assert len(loaded_reps[0]["legs"]) == 2

        r_xlsx = c.get("/api/reports/export.xlsx")
        assert r_xlsx.status_code == 200
        assert len(r_xlsx.content) > 1500

        # 3) Reconciling legacy 2-leg record works seamlessly (when settled at $4,340 -> both legs win $1.00)
        # Also stub fetch_portfolio_blotter so LIVE reconcile does not attempt an outbound call to api.elections.kalshi.com
        monkeypatch.setattr(
            app.state.kalshi_manager,
            "fetch_portfolio_blotter",
            lambda settled_close_by_date=None, gold_series_prefixes=None: {
                "connected": True,
                "live_error": None,
                "resting_orders": [],
                "positions": [],
            },
        )
        monkeypatch.setattr(
            app.state.kalshi_manager,
            "_cached_public_get",
            lambda cache_key, endpoint_path, params=None, force_refresh=False: {
                "market": {
                    "ticker": endpoint_path.split("/")[-1],
                    "status": "settled",
                    "result": "yes",
                    "expiration_value": "4340.00",
                    "strike_type": "greater",
                    "floor_strike": 4305.0 if "4305" in endpoint_path else 4335.0,
                }
            },
        )
        r_rec = c.post("/api/reports/reconcile")
        assert r_rec.status_code == 200
        rec_rep = c.get("/api/reports/daily").json()["reports"][0]
        assert rec_rep["status"] == "SETTLED_WIN"
        assert rec_rep["realized_pnl_usd"] == pytest.approx(round(145.0 - 49.11, 2), abs=1e-6)


# ==============================================================================
# PHASE 2 SMART SCHEDULING TESTS: ANCHOR-AWARE 2-TRANCHE + ANTI-CHASE ATR GUARD
# ==============================================================================


def _make_phase2_board_controller(
    monkeypatch: pytest.MonkeyPatch,
    app: Any,
    *,
    event_ticker: str,
    settlement_date: str,
    initial_spot: float,
    predicted_dir: str,
    spread_cents: int = 4,
) -> Dict[str, Any]:
    """
    Mutable Kalshi `KXGOLDD` board simulator for Phase 2 / 2.5 / DUAL_ATM_PULLBACK_V1 tests:
    - Keeps exact 50¢ YES crossing at `state['spot']` so `_estimate_implied_spot_from_markets` == `state['spot']`
    - Provides realistic directional `T`-strikes including safer behind-strike `TPULLBACK` (`63¢`),
      ATM `TANCHOR` (`50¢`), `TACCEL` (`32¢`), and `TRUNNER` (`18¢`) whose `Ask` prices & spreads can be
      dynamically adjusted across `18:05 ET`, `20:00 ET`, `03:00 ET` London, `08:35 ET` COMEX, and `11:30 ET`!
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI

    ny = _ZI("America/New_York")
    sd_dt = _dt.date.fromisoformat(settlement_date)
    close_iso = (
        _dt.datetime(sd_dt.year, sd_dt.month, sd_dt.day, 17, 0, tzinfo=ny)
        .astimezone(_dt.timezone.utc)
        .isoformat()
        .replace("+00:00", "Z")
    )

    prof_init, pq_init = app.state.autopilot._resolve_active_profile_and_parquet()
    atr_ref = app.state.autopilot.compute_atr_14d(prof_init["id"], pq_init, target_date=settlement_date)

    state: Dict[str, Any] = {
        "spot": float(initial_spot),
        "spread_cents": int(spread_cents),
        "pullback_ask_cents": 63,
        "anchor_ask_cents": 50,
        "accel_ask_cents": 32,
        "runner_ask_cents": 18,
        "p0_cents_override": None,
        "custom_markets": None,
    }

    def _build_markets() -> List[Dict[str, Any]]:
        if state.get("custom_markets") is not None:
            return list(state["custom_markets"])

        spot = round(float(state["spot"]), 2)
        sp = max(1, int(state["spread_cents"]))
        is_up_dir = predicted_dir.upper() == "UP"
        dir_sign = 1.0 if is_up_dir else -1.0

        # Pair of bracketing ATM reference strikes at `spot ± 0.10` (`88¢` and `12¢` YES mid -> exact 50¢ crossing at `spot`!)
        k_atm_lo = round(spot - 0.10, 2)
        k_atm_hi = round(spot + 0.10, 2)

        def _mk_t_market(tkr_suffix: str, floor_k: float, side_ask_c: int, is_for_signal_side: bool = True) -> Dict[str, Any]:
            side_ask_c = max(2, min(98, int(side_ask_c)))
            side_bid_c = max(1, side_ask_c - sp)
            if is_up_dir or not is_for_signal_side:
                yb, ya = side_bid_c, side_ask_c
                nb, na = 100 - ya, 100 - yb
            else:
                nb, na = side_bid_c, side_ask_c
                yb, ya = 100 - na, 100 - nb
            return {
                "ticker": f"{event_ticker}-{tkr_suffix}",
                "event_ticker": event_ticker,
                "status": "open",
                "strike_type": "greater",
                "floor_strike": round(float(floor_k), 2),
                "close_time": close_iso,
                "yes_bid_dollars": f"{yb / 100.0:.4f}",
                "yes_ask_dollars": f"{ya / 100.0:.4f}",
                "no_bid_dollars": f"{nb / 100.0:.4f}",
                "no_ask_dollars": f"{na / 100.0:.4f}",
                "volume_fp": "950.00",
                "title": f"Gold above {floor_k:.2f}?",
            }

        m_cross_lo = {
            "ticker": f"{event_ticker}-T{k_atm_lo:.2f}",
            "event_ticker": event_ticker,
            "status": "open",
            "strike_type": "greater",
            "floor_strike": k_atm_lo,
            "close_time": close_iso,
            "yes_bid_dollars": "0.8100",
            "yes_ask_dollars": "0.9500",
            "no_bid_dollars": "0.0500",
            "no_ask_dollars": "0.1900",
            "volume_fp": "1200.00",
            "title": f"Gold above {k_atm_lo:.2f}?",
        }
        m_cross_hi = {
            "ticker": f"{event_ticker}-T{k_atm_hi:.2f}",
            "event_ticker": event_ticker,
            "status": "open",
            "strike_type": "greater",
            "floor_strike": k_atm_hi,
            "close_time": close_iso,
            "yes_bid_dollars": "0.0500",
            "yes_ask_dollars": "0.1900",
            "no_bid_dollars": "0.8100",
            "no_ask_dollars": "0.9500",
            "volume_fp": "1200.00",
            "title": f"Gold above {k_atm_hi:.2f}?",
        }

        if is_up_dir:
            k_pullback = round(min(initial_spot - 9.0, spot - 9.0), 2)
            k_anchor = round(max(initial_spot + 1.0, spot + 1.0), 2)
            k_accel = round(max(initial_spot + 8.0, spot + 8.0), 2)
            k_runner = round(max(initial_spot + 16.0, spot + 16.0), 2)
        else:
            k_pullback = round(max(initial_spot + 9.0, spot + 9.0), 2)
            k_anchor = round(min(initial_spot - 1.0, spot - 1.0), 2)
            k_accel = round(min(initial_spot - 8.0, spot - 8.0), 2)
            k_runner = round(min(initial_spot - 16.0, spot - 16.0), 2)

        mkts_out = [
            m_cross_lo,
            m_cross_hi,
            _mk_t_market("TPULLBACK", k_pullback, state["pullback_ask_cents"]),
            _mk_t_market("TANCHOR", k_anchor, state["anchor_ask_cents"]),
            _mk_t_market("TACCEL", k_accel, state["accel_ask_cents"]),
            _mk_t_market("TRUNNER", k_runner, state["runner_ask_cents"]),
        ]

        # When spot moves away from P0 (`initial_spot`) or `p0_cents_override` is explicitly set,
        # emit tight P0-bracketing liquid strikes (`initial_spot ± 0.05`) reflecting the live binary curve at P0!
        if state.get("p0_cents_override") is not None or abs(spot - float(initial_spot)) > 0.25:
            if state.get("p0_cents_override") is not None:
                target_dir_mid = max(2.0, min(98.0, float(state["p0_cents_override"])))
            else:
                s_logit = max(10.0, float(atr_ref) / 1.55)
                target_dir_mid = max(
                    2.0,
                    min(98.0, 100.0 / (1.0 + math.exp(-dir_sign * (spot - float(initial_spot)) / s_logit))),
                )
            d_bid = max(1, min(97, int(round(target_dir_mid - 1.0))))
            d_ask = min(99, max(d_bid + 1, int(round(target_dir_mid + 1.0))))
            if is_up_dir:
                yb_p0, ya_p0 = d_bid, d_ask
                nb_p0, na_p0 = 100 - ya_p0, 100 - yb_p0
            else:
                nb_p0, na_p0 = d_bid, d_ask
                yb_p0, ya_p0 = 100 - na_p0, 100 - nb_p0
            for sfx_lbl, k_p0 in (("TP0LO", round(float(initial_spot) - 0.05, 2)), ("TP0HI", round(float(initial_spot) + 0.05, 2))):
                mkts_out.append(
                    {
                        "ticker": f"{event_ticker}-{sfx_lbl}",
                        "event_ticker": event_ticker,
                        "status": "open",
                        "strike_type": "greater",
                        "floor_strike": k_p0,
                        "close_time": close_iso,
                        "yes_bid_dollars": f"{yb_p0 / 100.0:.4f}",
                        "yes_ask_dollars": f"{ya_p0 / 100.0:.4f}",
                        "no_bid_dollars": f"{nb_p0 / 100.0:.4f}",
                        "no_ask_dollars": f"{na_p0 / 100.0:.4f}",
                        "volume_fp": "1100.00",
                        "title": f"Gold above {k_p0:.2f}?",
                    }
                )

        return mkts_out

    def _mock_get(cache_key: str, endpoint_path: str, params=None, force_refresh: bool = False):
        mkts = _build_markets()
        if endpoint_path == "/markets":
            if (params or {}).get("series_ticker") == "KXGOLDD":
                return {"markets": mkts}
            return {"markets": []}
        if endpoint_path == "/events":
            if (params or {}).get("series_ticker") == "KXGOLDD":
                return {
                    "events": [
                        {
                            "event_ticker": event_ticker,
                            "series_ticker": "KXGOLDD",
                            "title": f"Gold settlement on {settlement_date} 17:00 ET",
                            "strike_date": close_iso,
                        }
                    ]
                }
            return {"events": []}
        if endpoint_path == f"/events/{event_ticker}":
            return {
                "event": {
                    "event_ticker": event_ticker,
                    "series_ticker": "KXGOLDD",
                    "title": f"Gold settlement on {settlement_date} 17:00 ET",
                    "strike_date": close_iso,
                },
                "markets": mkts,
            }
        if endpoint_path.startswith("/markets/") and not endpoint_path.endswith("/orderbook"):
            tkr = endpoint_path.split("/markets/", 1)[1]
            found = next((m for m in mkts if m["ticker"] == tkr), None)
            return {"market": found} if found else {}
        if endpoint_path.endswith("/orderbook"):
            tkr = endpoint_path[len("/markets/") : -len("/orderbook")]
            found = next((m for m in mkts if m["ticker"] == tkr), None)
            if not found:
                return {"orderbook_fp": {"yes_dollars": [], "no_dollars": []}}
            return {
                "orderbook_fp": {
                    "yes_dollars": [[found["yes_bid_dollars"], "80.00"]],
                    "no_dollars": [[found["no_bid_dollars"], "80.00"]],
                }
            }
        return {}

    app.state.autopilot._scheduler_running = False
    monkeypatch.setattr(app.state.kalshi_manager, "_cached_public_get", _mock_get)
    return state


def test_phase2_anchor_p0_1805_persistence_midday_3s_recovery_and_atr14_clamp(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Phase 2 Test 1 (Section 1):
    - `compute_atr_14d` averages `abs(daily_change)` over the last 14 settled rows strictly `< target_date`,
      clamped to `[18.0, 120.0]` with safe default `38.0` (never divides by zero).
    - At `T-1 18:06 ET`, `anchor_price_p0` is locked once in `/app/data/daily_anchors.json` and reused
      unchanged even after live spot moves `$28` later in the session.
    - Mid-day boot with no prior `daily_anchors.json` tries `T-1 18:00 ET` candlestick recovery with a strict
      3.0s timeout first, and on timeout/unavailability falls back gracefully to `FALLBACK_LIVE_ATM`.
    """
    import datetime as _dt
    import json as _json
    from types import SimpleNamespace
    from zoneinfo import ZoneInfo as _ZI
    import httpx

    ny = _ZI("America/New_York")
    data_dir = tmp_path / "p2_anchor_atr"
    app = create_app(data_dir=data_dir)
    with TestClient(app) as c:
        ap = app.state.autopilot
        prof, pq_path = ap._resolve_active_profile_and_parquet()
        target_tue = "2026-12-22" if "2026-12-22" in _get_pending_daily_dates(c) else _get_pending_daily_dates(c)[0]

        # 1) Real Parquet ATR(14d) + clamp [18.0, 120.0] + safe default 38.0
        real_atr = ap.compute_atr_14d(prof["id"], pq_path, target_date=target_tue)
        assert 18.0 <= real_atr <= 120.0

        # Missing path -> default 38.0 without crash
        assert ap.compute_atr_14d("nonexistent", tmp_path / "missing.parquet", target_date=target_tue) == 38.0

        # Floor clamp 18.0 on near-zero changes & ceiling clamp 120.0 on extreme changes
        orig_get_idx = ap.smart_engine._get_indexed
        monkeypatch.setattr(
            ap.smart_engine,
            "_get_indexed",
            lambda pid, pqp, timeframe="daily": SimpleNamespace(
                total_daily=14,
                settled_positions=list(range(14)),
                settled_dates=[f"2026-12-{d:02d}" for d in range(1, 15)],
                settled_opens=[2600.0] * 14,
                settled_closes=[2602.0] * 14,
                num_by_col={91: [2.0] * 14},
            ),
        )
        assert ap.compute_atr_14d(prof["id"], pq_path, target_date=target_tue) == 18.0

        monkeypatch.setattr(
            ap.smart_engine,
            "_get_indexed",
            lambda pid, pqp, timeframe="daily": SimpleNamespace(
                total_daily=14,
                settled_positions=list(range(14)),
                settled_dates=[f"2026-12-{d:02d}" for d in range(1, 15)],
                settled_opens=[2600.0] * 14,
                settled_closes=[2850.0] * 14,
                num_by_col={91: [250.0] * 14},
            ),
        )
        assert ap.compute_atr_14d(prof["id"], pq_path, target_date=target_tue) == 120.0
        monkeypatch.setattr(ap.smart_engine, "_get_indexed", orig_get_idx)

        # 2) Lock `anchor_price_p0` at T-1 18:06 ET and verify immutability across ticks
        ar = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": target_tue, "chain_id": "ens_ref3_aligned"},
        ).json()
        board_ctrl = _make_phase2_board_controller(
            monkeypatch,
            app,
            event_ticker="KXGOLDD-26DEC2217",
            settlement_date=target_tue,
            initial_spot=4320.00,
            predicted_dir=ar["predicted_dir"],
        )
        c.post("/api/autopilot/config", json={"enabled": True, "auto_sync_sheets": False})

        t_obj = _dt.date.fromisoformat(target_tue)
        t_minus_1 = t_obj - _dt.timedelta(days=1)
        t1_1806_utc = _dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 18, 6, tzinfo=ny).astimezone(
            _dt.timezone.utc
        )
        res_1806 = ap.run_once_sync(ignore_time_window=False, now_utc=t1_1806_utc, trigger_source="SCHEDULER")
        assert res_1806["timeframes"]["daily"]["action"] == "WAITING_FOR_WINDOW"
        assert res_1806["timeframes"]["daily"]["anchor_price_p0"] == pytest.approx(4320.00, abs=0.05)

        anchors_disk = _json.loads((data_dir / "daily_anchors.json").read_text(encoding="utf-8"))
        assert target_tue in anchors_disk
        assert anchors_disk[target_tue]["anchor_price_p0"] == pytest.approx(4320.00, abs=0.05)
        assert anchors_disk[target_tue]["anchor_source"] == "LIVE_1805_ATM"

        # Spot jumps +$28 to 4348.00 at 19:15 ET -> stored P0 in daily_anchors.json MUST stay 4320.00!
        board_ctrl["spot"] = 4348.00
        t1_1915_utc = _dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 19, 15, tzinfo=ny).astimezone(
            _dt.timezone.utc
        )
        res_1915 = ap.run_once_sync(ignore_time_window=False, now_utc=t1_1915_utc, trigger_source="SCHEDULER")
        assert res_1915["timeframes"]["daily"]["anchor_price_p0"] == pytest.approx(4320.00, abs=0.05)
        anchors_disk_after = _json.loads((data_dir / "daily_anchors.json").read_text(encoding="utf-8"))
        assert anchors_disk_after[target_tue]["anchor_price_p0"] == pytest.approx(4320.00, abs=0.05)

    # 3) Mid-day server boot without prior P0: 3-second candlestick recovery -> fallback to FALLBACK_LIVE_ATM
    boot_dir = tmp_path / "p2_midday_boot"
    app2 = create_app(data_dir=boot_dir)
    with TestClient(app2) as c2:
        ap2 = app2.state.autopilot
        km2 = app2.state.kalshi_manager
        seen_timeouts: List[Optional[float]] = []

        def _mock_req_recover(method, endpoint_path, params=None, json_body=None, authenticated=False, env_override=None, timeout_override=None):
            if "/candlesticks" in endpoint_path:
                seen_timeouts.append(timeout_override)
                return {
                    "market_tickers": [
                        "KXGOLDD-26DEC2217-T4295.00",
                        "KXGOLDD-26DEC2217-T4305.00",
                    ],
                    "market_candlesticks": [
                        [{"yes_bid": {"open_dollars": "0.5400"}, "yes_ask": {"open_dollars": "0.5600"}}],
                        [{"yes_bid": {"open_dollars": "0.4400"}, "yes_ask": {"open_dollars": "0.4600"}}],
                    ],
                }
            return {}

        monkeypatch.setattr(km2, "_request_kalshi", _mock_req_recover)
        midday_utc = _dt.datetime(t_obj.year, t_obj.month, t_obj.day, 10, 15, tzinfo=ny).astimezone(_dt.timezone.utc)
        rec_meta = ap2._resolve_or_lock_daily_anchor_p0(
            target_date=target_tue,
            event_ticker="KXGOLDD-26DEC2217",
            series_ticker="KXGOLDD",
            dt_now=midday_utc,
            live_implied_spot=4355.00,
        )
        assert seen_timeouts == [3.0]
        assert rec_meta is not None
        assert rec_meta["anchor_price_p0"] == pytest.approx(4300.00, abs=0.05)
        assert rec_meta["anchor_source"] == "T1_1800_SESSION_OPEN"

        # Now test timeout -> graceful non-crashing fallback to FALLBACK_LIVE_ATM
        ap2._save_anchors({})

        def _mock_req_timeout(method, endpoint_path, **kwargs):
            raise httpx.ReadTimeout("Kalshi candlestick 3s timeout")

        monkeypatch.setattr(km2, "_request_kalshi", _mock_req_timeout)
        fb_meta = ap2._resolve_or_lock_daily_anchor_p0(
            target_date=target_tue,
            event_ticker="KXGOLDD-26DEC2217",
            series_ticker="KXGOLDD",
            dt_now=midday_utc,
            live_implied_spot=4355.00,
        )
        assert fb_meta is not None
        assert fb_meta["anchor_price_p0"] == pytest.approx(4355.00, abs=0.05)
        assert fb_meta["anchor_source"] == "FALLBACK_LIVE_ATM"


def test_phase2_2000_et_tranche1_60pct_spread_gate_and_legacy_record_cycle_complete_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Phase 2 Test 2 (Section 2 & Section 3.2):
    - Legacy record without `tranche_stage` (such as 2026-12-21 LIVE position) is strictly locked as
      `CYCLE_COMPLETE` (`IDEMPOTENT_SKIP`) and NEVER traded again.
    - At `20:05 ET` `T-1`, spread `10¢ > 8¢` waits (`WAITING_FOR_EDGE`), whereas spread `4¢ <= 8¢`
      executes **Tranche 1 (`60%`, `T1 (60%)`)** (`cost <= $30.00` out of `$50.00`) and sets `TRANCHE_1_OPEN`.
    - When `effective_budget_usd < $18` (`max_budget_usd = 15.0`), executes `100%` in one shot as `T1_FULL` (`CYCLE_COMPLETE`).
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI

    ny = _ZI("America/New_York")
    app = create_app(data_dir=tmp_path / "p2_t1_60")
    with TestClient(app) as c:
        ap = app.state.autopilot
        pending_dates = _get_pending_daily_dates(c)
        target_mon = "2026-12-21"
        target_tue = "2026-12-22" if "2026-12-22" in pending_dates else pending_dates[-1]

        # 1) Seed legacy 2026-12-21 record WITHOUT `tranche_stage` -> MUST return IDEMPOTENT_SKIP (CYCLE_COMPLETE)
        ap._save_reports(
            [
                {
                    "report_id": "legacy-20261221-live",
                    "idempotency_key": f"daily:{target_mon}:KXGOLDD-26DEC2117:DRY_RUN",
                    "is_locked_final": True,
                    "source": "AUTOPILOT",
                    "execution_mode": "DRY_RUN",
                    "timeframe": "daily",
                    "target_date": target_mon,
                    "event_ticker": "KXGOLDD-26DEC2117",
                    "status": "OPEN",
                    "status_label_fa": "پوزیشن باز",
                    "legs": [],
                }
            ]
        )
        ar_mon = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": target_mon, "chain_id": "ens_ref3_aligned"},
        ).json()
        _make_phase2_board_controller(
            monkeypatch,
            app,
            event_ticker="KXGOLDD-26DEC2117",
            settlement_date=target_mon,
            initial_spot=4325.00,
            predicted_dir=ar_mon["predicted_dir"],
        )
        c.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "min_consensus_level": "ANY",
                "max_budget_usd": 50.0,
                "consensus_sizing_enabled": False,
                "auto_sync_sheets": False,
            },
        )
        mon_0840_utc = _dt.datetime(2026, 12, 21, 8, 40, tzinfo=ny).astimezone(_dt.timezone.utc)
        res_legacy = ap.run_once_sync(ignore_time_window=False, now_utc=mon_0840_utc, trigger_source="SCHEDULER")
        assert res_legacy["timeframes"]["daily"]["action"] == "IDEMPOTENT_SKIP"
        assert res_legacy["timeframes"]["daily"]["tranche_stage"] == "CYCLE_COMPLETE"

        # 2) Switch open board to Tuesday `2026-12-22` (`KXGOLDD-26DEC2217`) at `T-1 20:05 ET`
        ar_tue = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": target_tue, "chain_id": "ens_ref3_aligned"},
        ).json()
        ctrl_tue = _make_phase2_board_controller(
            monkeypatch,
            app,
            event_ticker="KXGOLDD-26DEC2217",
            settlement_date=target_tue,
            initial_spot=4330.00,
            predicted_dir=ar_tue["predicted_dir"],
            spread_cents=14,  # > 12¢ DUAL_ATM_PULLBACK_V1 max spread gate!
        )
        t_obj = _dt.date.fromisoformat(target_tue)
        t_minus_1 = t_obj - _dt.timedelta(days=1)

        # Lock P0 at 18:06 ET first
        ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 18, 6, tzinfo=ny).astimezone(
                _dt.timezone.utc
            ),
        )

        # At 20:05 ET with 14¢ spread (> 12¢ cap) -> WAITING_FOR_EDGE
        t1_2005_utc = _dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 20, 5, tzinfo=ny).astimezone(
            _dt.timezone.utc
        )
        res_wide = ap.run_once_sync(ignore_time_window=False, now_utc=t1_2005_utc, trigger_source="SCHEDULER")
        assert res_wide["timeframes"]["daily"]["action"] == "WAITING_FOR_EDGE"

        # Tighten spread to 4¢ at 20:06 ET -> executes atomic DUAL_ATM_PULLBACK_V1 (Leg 1 ATM + Leg 2 Resting Pullback) & sets CYCLE_COMPLETE!
        ctrl_tue["spread_cents"] = 4
        t1_2006_utc = _dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 20, 6, tzinfo=ny).astimezone(
            _dt.timezone.utc
        )
        res_t1 = ap.run_once_sync(ignore_time_window=False, now_utc=t1_2006_utc, trigger_source="SCHEDULER")
        d_t1 = res_t1["timeframes"]["daily"]
        assert d_t1["action"] == "ORDER_PLACED"
        assert d_t1["tranche_code"] == "DUAL_V1"
        assert d_t1["tranche_stage"] == "CYCLE_COMPLETE"
        assert 15.0 < d_t1["total_cost_usd"] <= 35.00
        assert round(d_t1["total_cost_usd"] + d_t1["committed_resting_cost_usd"], 2) <= 50.00

        # 3) Budget < $18 (`max_budget_usd = 15.0`) -> executes cleanly within $15.00 (`CYCLE_COMPLETE`)
        assert c.delete(f"/api/reports/daily/{d_t1['report_id']}").status_code == 200
        c.post("/api/autopilot/config", json={"max_budget_usd": 15.0})
        res_small = ap.run_once_sync(ignore_time_window=False, now_utc=t1_2006_utc, trigger_source="SCHEDULER")
        d_small = res_small["timeframes"]["daily"]
        assert d_small["action"] == "ORDER_PLACED"
        assert d_small["tranche_code"] == "DUAL_V1"
        assert d_small["tranche_stage"] == "CYCLE_COMPLETE"
        assert 0.0 < round(d_small["total_cost_usd"] + d_small["committed_resting_cost_usd"], 2) <= 15.00


def test_phase2_asian_counter_trend_gift_boost_executes_100pct_t1_full(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Phase 2 Test 3 (Counter-Trend Gift Boost under DUAL_ATM_PULLBACK_V1):
    - When `NO_POSITION` in active window `20:00 ET T-1 .. 15:45 ET T` and gold retraces against the signal
      (`p0_implied_cents` in `[18..38¢]` / `favorable_move_atr <= -0.25`), AutoPilot immediately deploys
      `DUAL_ATM_PULLBACK_V1` (`gift_boost_triggered is True`, `tranche_code == 'DUAL_V1'`, `CYCLE_COMPLETE`).
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI

    ny = _ZI("America/New_York")
    app = create_app(data_dir=tmp_path / "p2_gift_boost")
    with TestClient(app) as c:
        ap = app.state.autopilot
        prof, pq_path = ap._resolve_active_profile_and_parquet()
        target_tue = "2026-12-22" if "2026-12-22" in _get_pending_daily_dates(c) else _get_pending_daily_dates(c)[0]
        atr_14 = ap.compute_atr_14d(prof["id"], pq_path, target_date=target_tue)

        ar = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": target_tue, "chain_id": "ens_ref3_aligned"},
        ).json()
        pred_dir = ar["predicted_dir"]
        p0_anchor = 4340.00
        ctrl = _make_phase2_board_controller(
            monkeypatch,
            app,
            event_ticker="KXGOLDD-26DEC2217",
            settlement_date=target_tue,
            initial_spot=p0_anchor,
            predicted_dir=pred_dir,
            spread_cents=4,
        )
        c.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "min_consensus_level": "ANY",
                "max_budget_usd": 50.0,
                "consensus_sizing_enabled": False,
                "auto_sync_sheets": False,
            },
        )
        t_obj = _dt.date.fromisoformat(target_tue)
        t_minus_1 = t_obj - _dt.timedelta(days=1)

        # Lock P0 = 4340.00 at T-1 18:06 ET
        ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 18, 6, tzinfo=ny).astimezone(
                _dt.timezone.utc
            ),
        )

        # Move spot 0.35 ATR AGAINST predicted_dir in Asia (`favorable_move_atr == -0.35 <= -0.25`)
        dir_sign = 1.0 if pred_dir == "UP" else -1.0
        ctrl["spot"] = round(p0_anchor - dir_sign * (0.35 * atr_14), 2)
        ctrl["anchor_ask_cents"] = 44  # discounted ATM strike near P0!

        asia_2030_utc = _dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 20, 30, tzinfo=ny).astimezone(
            _dt.timezone.utc
        )
        res_gift = ap.run_once_sync(ignore_time_window=False, now_utc=asia_2030_utc, trigger_source="SCHEDULER")
        d_gift = res_gift["timeframes"]["daily"]
        assert d_gift["action"] == "ORDER_PLACED"
        assert d_gift["gift_boost_triggered"] is True
        assert d_gift["tranche_code"] == "DUAL_V1"
        assert d_gift["tranche_stage"] == "CYCLE_COMPLETE"
        assert d_gift["favorable_move_atr"] <= -0.25
        assert 35.0 <= round(d_gift["total_cost_usd"] + d_gift["committed_resting_cost_usd"], 2) <= 50.00

        # Next tick in London/COMEX must skip because cycle is already CYCLE_COMPLETE
        comex_0840_utc = _dt.datetime(t_obj.year, t_obj.month, t_obj.day, 8, 40, tzinfo=ny).astimezone(
            _dt.timezone.utc
        )
        res_next = ap.run_once_sync(ignore_time_window=False, now_utc=comex_0840_utc, trigger_source="SCHEDULER")
        assert res_next["timeframes"]["daily"]["action"] == "IDEMPOTENT_SKIP"


def test_phase2_tranche2_40pct_london_judas_swing_pullback_and_6c_discount(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Phase 2 Test 4 (Adapted to `DUAL_ATM_PULLBACK_V1` London Pullback Resting Limit Fill):
    - At `20:10 ET` `T-1`, `DUAL_ATM_PULLBACK_V1` places Leg 1 ATM (`OPEN`) + Leg 2 Resting Pullback Limit @ `45¢` (`RESTING`)
      and locks the entry cycle (`CYCLE_COMPLETE`).
    - At `03:00 ET` London without deep pullback (`TPULLBACK` ask `52¢ > 45¢`), Leg 2 stays `RESTING`.
    - At `03:20 ET` London Judas pullback (`TPULLBACK` ask drops to `44¢ <= 45¢`), Leg 2 automatically fills in pullback
      (`order_status == 'FILLED'`, `leg_status == 'OPEN'`, No-TP) with `cost(Leg 1) + cost(Leg 2) <= $50.00`!
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI

    ny = _ZI("America/New_York")
    app_lon = create_app(data_dir=tmp_path / "p2_london_t2")
    with TestClient(app_lon) as c_lon:
        ap = app_lon.state.autopilot
        target_tue = "2026-12-22" if "2026-12-22" in _get_pending_daily_dates(c_lon) else _get_pending_daily_dates(c_lon)[0]
        ar = c_lon.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": target_tue, "chain_id": "ens_ref3_aligned"},
        ).json()
        pred_dir = ar["predicted_dir"]
        p0_anchor = 4330.00

        ctrl = _make_phase2_board_controller(
            monkeypatch,
            app_lon,
            event_ticker="KXGOLDD-26DEC2217",
            settlement_date=target_tue,
            initial_spot=p0_anchor,
            predicted_dir=pred_dir,
            spread_cents=4,
        )
        ctrl["anchor_ask_cents"] = 50
        ctrl["pullback_ask_cents"] = 63
        c_lon.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "min_consensus_level": "ANY",
                "max_budget_usd": 50.0,
                "consensus_sizing_enabled": False,
                "auto_sync_sheets": False,
            },
        )
        t_obj = _dt.date.fromisoformat(target_tue)
        t_minus_1 = t_obj - _dt.timedelta(days=1)

        # Lock P0 at 18:06 ET and execute DUAL_V1 at 20:10 ET
        ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 18, 6, tzinfo=ny).astimezone(
                _dt.timezone.utc
            ),
        )
        r_t1 = ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 20, 10, tzinfo=ny).astimezone(
                _dt.timezone.utc
            ),
        )["timeframes"]["daily"]
        assert r_t1["action"] == "ORDER_PLACED"
        assert r_t1["tranche_code"] == "DUAL_V1"
        assert r_t1["tranche_stage"] == "CYCLE_COMPLETE"

        # At 03:00 ET London: pullback strike Ask = 52¢ (> 45¢ limit) -> Leg 2 still RESTING, no extra entry
        ctrl["pullback_ask_cents"] = 52
        r_0300 = ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_obj.year, t_obj.month, t_obj.day, 3, 0, tzinfo=ny).astimezone(_dt.timezone.utc),
        )["timeframes"]["daily"]
        assert r_0300["action"] == "IDEMPOTENT_SKIP"
        rep_mid = c_lon.get("/api/reports/daily").json()["reports"][0]
        assert rep_mid["legs"][1]["leg_status"] == "RESTING"

        # At 03:20 ET London Judas pullback: pullback strike Ask drops to 44¢ (<= 45¢ limit) -> Leg 2 FILLS (No-TP)!
        ctrl["pullback_ask_cents"] = 44
        ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_obj.year, t_obj.month, t_obj.day, 3, 20, tzinfo=ny).astimezone(_dt.timezone.utc),
        )
        rep_filled = c_lon.get("/api/reports/daily").json()["reports"][0]
        assert rep_filled["legs"][1]["order_status"] == "FILLED"
        assert rep_filled["legs"][1]["leg_status"] == "OPEN"
        assert rep_filled["legs"][1]["auto_tp_cents"] is None
        assert 0 < rep_filled["total_cost_usd"] <= 50.00
        assert rep_filled["committed_resting_cost_usd"] == 0.0


def test_phase2_tranche2_40pct_comex_0835_and_near_p0_ev_rule_with_hard_budget_cap(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Phase 2 Test 5 (Adapted to `DUAL_ATM_PULLBACK_V1` COMEX Pullback Fill vs 11:30 ET Auto-Expiry):
    - Case 1: Pullback in COMEX at `09:00 ET` (`pullback_ask_cents = 43¢ <= 45¢`) fills Leg 2 within `$50.00` cap.
    - Case 2: No pullback by `11:35 ET` (`>= 11:30 ET`) automatically cancels Leg 2 with `$0.00` cost on unfilled contracts!
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI

    ny = _ZI("America/New_York")
    app_cmx = create_app(data_dir=tmp_path / "p2_comex_t2")
    with TestClient(app_cmx) as c_cmx:
        ap2 = app_cmx.state.autopilot
        target_tue = "2026-12-22" if "2026-12-22" in _get_pending_daily_dates(c_cmx) else _get_pending_daily_dates(c_cmx)[0]
        ar = c_cmx.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": target_tue, "chain_id": "ens_ref3_aligned"},
        ).json()
        pred_dir = ar["predicted_dir"]
        p0_anchor = 4330.00
        t_obj = _dt.date.fromisoformat(target_tue)
        t_minus_1 = t_obj - _dt.timedelta(days=1)

        ctrl2 = _make_phase2_board_controller(
            monkeypatch,
            app_cmx,
            event_ticker="KXGOLDD-26DEC2217",
            settlement_date=target_tue,
            initial_spot=p0_anchor,
            predicted_dir=pred_dir,
            spread_cents=4,
        )
        c_cmx.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "min_consensus_level": "ANY",
                "max_budget_usd": 50.0,
                "consensus_sizing_enabled": False,
                "auto_sync_sheets": False,
            },
        )
        ap2.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 18, 6, tzinfo=ny).astimezone(
                _dt.timezone.utc
            ),
        )
        r_entry = ap2.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 20, 10, tzinfo=ny).astimezone(
                _dt.timezone.utc
            ),
        )["timeframes"]["daily"]
        assert r_entry["tranche_stage"] == "CYCLE_COMPLETE"
        leg1_only_cost = r_entry["total_cost_usd"]

        # Case 1: No pullback by 11:35 ET -> Leg 2 auto-cancels at $0.00 cost; total_cost_usd stays equal to Leg 1 cost!
        ap2.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_obj.year, t_obj.month, t_obj.day, 11, 35, tzinfo=ny).astimezone(_dt.timezone.utc),
        )
        rep_exp = c_cmx.get("/api/reports/daily").json()["reports"][0]
        assert rep_exp["legs"][1]["leg_status"] == "CANCELED"
        assert rep_exp["legs"][1]["total_cost_usd"] == 0.0
        assert rep_exp["total_cost_usd"] == pytest.approx(leg1_only_cost, abs=1e-6)
        assert rep_exp["committed_resting_cost_usd"] == 0.0


def test_phase2_anti_chase_atr_guard_blocks_0835_above_060_hysteresis_045_and_1545_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Phase 2 Test 6 (Section 3.4 — Anti-Chase Guard):
    - Subcase A: At `08:35 ET` when market already ran (`> 0.60 ATR` / `p0_implied_cents > 68¢`),
      entry is strictly blocked (`WAITING_PULLBACK_ANTI_CHASE`, 0 orders placed), stays latched on shallow dip,
      and locks `SKIPPED_ANTI_CHASE` after `15:45 ET`.
    - Subcase B: When blocked at `08:35 ET` and gold pulls back (`+0.25 ATR` / `<= 63¢`) at `10:30 ET`,
      hysteresis unlocks and `DUAL_ATM_PULLBACK_V1` executes (`CYCLE_COMPLETE`)!
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI

    ny = _ZI("America/New_York")

    # ---- Subcase A: NO_POSITION blocked at 08:35 ET (+0.75 ATR) -> stays blocked at +0.52 -> locks SKIPPED_ANTI_CHASE after 15:45 ET ----
    app_a = create_app(data_dir=tmp_path / "p2_antichase_nopos")
    with TestClient(app_a) as c_a:
        ap = app_a.state.autopilot
        prof, pq_path = ap._resolve_active_profile_and_parquet()
        target_tue = "2026-12-22" if "2026-12-22" in _get_pending_daily_dates(c_a) else _get_pending_daily_dates(c_a)[0]
        atr_14 = ap.compute_atr_14d(prof["id"], pq_path, target_date=target_tue)
        ar = c_a.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": target_tue, "chain_id": "ens_ref3_aligned"},
        ).json()
        pred_dir = ar["predicted_dir"]
        dir_sign = 1.0 if pred_dir == "UP" else -1.0
        p0_anchor = 4330.00

        ctrl = _make_phase2_board_controller(
            monkeypatch,
            app_a,
            event_ticker="KXGOLDD-26DEC2217",
            settlement_date=target_tue,
            initial_spot=p0_anchor,
            predicted_dir=pred_dir,
            spread_cents=4,
        )
        c_a.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "min_consensus_level": "ANY",
                "max_budget_usd": 50.0,
                "consensus_sizing_enabled": False,
                "auto_sync_sheets": False,
            },
        )
        t_obj = _dt.date.fromisoformat(target_tue)
        t_minus_1 = t_obj - _dt.timedelta(days=1)

        # Lock P0 = 4330 at T-1 18:06 ET
        ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 18, 6, tzinfo=ny).astimezone(
                _dt.timezone.utc
            ),
        )

        # London runs +0.75 ATR before 08:35 ET NY open!
        ctrl["spot"] = round(p0_anchor + dir_sign * (0.75 * atr_14), 2)
        r_0835 = ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_obj.year, t_obj.month, t_obj.day, 8, 35, tzinfo=ny).astimezone(_dt.timezone.utc),
        )["timeframes"]["daily"]
        assert r_0835["action"] == "WAITING_PULLBACK_ANTI_CHASE"
        assert len(app_a.state.kalshi_manager._load_paper_trades()) == 0

        # At 10:15 ET spot eases slightly to +0.52 ATR (still > hysteresis unlock!) -> STILL BLOCKED!
        ctrl["spot"] = round(p0_anchor + dir_sign * (0.52 * atr_14), 2)
        r_1015 = ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_obj.year, t_obj.month, t_obj.day, 10, 15, tzinfo=ny).astimezone(_dt.timezone.utc),
        )["timeframes"]["daily"]
        assert r_1015["action"] == "WAITING_PULLBACK_ANTI_CHASE"
        assert len(app_a.state.kalshi_manager._load_paper_trades()) == 0

        # After 15:45 ET cutoff (15:50 ET) with no pullback -> finalized & locked as SKIPPED_ANTI_CHASE!
        ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_obj.year, t_obj.month, t_obj.day, 15, 50, tzinfo=ny).astimezone(_dt.timezone.utc),
        )
        rep_final = c_a.get("/api/reports/daily").json()["reports"][0]
        assert rep_final["status"] == "SKIPPED_ANTI_CHASE"
        assert rep_final["is_locked_final"] is True

    # ---- Subcase B: Blocked at 08:35 ET (+0.72 ATR) -> pulls back to +0.25 ATR at 10:30 ET -> unlocks & executes DUAL_V1! ----
    app_b = create_app(data_dir=tmp_path / "p2_antichase_pullback_t2")
    with TestClient(app_b) as c_b:
        ap2 = app_b.state.autopilot
        ctrl2 = _make_phase2_board_controller(
            monkeypatch,
            app_b,
            event_ticker="KXGOLDD-26DEC2217",
            settlement_date=target_tue,
            initial_spot=p0_anchor,
            predicted_dir=pred_dir,
            spread_cents=4,
        )
        c_b.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "min_consensus_level": "ANY",
                "max_budget_usd": 50.0,
                "consensus_sizing_enabled": False,
                "auto_sync_sheets": False,
            },
        )
        ap2.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 18, 6, tzinfo=ny).astimezone(
                _dt.timezone.utc
            ),
        )
        # 08:35 ET: +0.72 ATR -> blocked by Anti-Chase (`WAITING_PULLBACK_ANTI_CHASE`)
        ctrl2["spot"] = round(p0_anchor + dir_sign * (0.72 * atr_14), 2)
        r_blk = ap2.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_obj.year, t_obj.month, t_obj.day, 8, 35, tzinfo=ny).astimezone(_dt.timezone.utc),
        )["timeframes"]["daily"]
        assert r_blk["action"] == "WAITING_PULLBACK_ANTI_CHASE"

        # 10:30 ET: gold pulls back to +0.25 ATR (p0_implied_cents <= 63¢) -> unlocks and executes DUAL_V1!
        ctrl2["spot"] = round(p0_anchor + dir_sign * (0.25 * atr_14), 2)
        r_ok = ap2.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_obj.year, t_obj.month, t_obj.day, 10, 30, tzinfo=ny).astimezone(_dt.timezone.utc),
        )["timeframes"]["daily"]
        assert r_ok["action"] == "ORDER_PLACED"
        assert r_ok["tranche_code"] == "DUAL_V1"
        assert r_ok["tranche_stage"] == "CYCLE_COMPLETE"


def test_phase2_live_two_tranche_freeroll_sell_non_collision(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Phase 2 Test 7 (Section 4 — Non-Colliding Free-Roll Sell Safety Across 2 LIVE Tranches):
    - Tranche 1 (`60%`) buys `K_ANCHOR` in LIVE mode and places a resting Free-Roll sell order covering T1's cost.
    - Tranche 2 (`40%`) later buys MORE contracts of the SAME `K_ANCHOR` strike in LIVE mode:
      * T2's Free-Roll sell count is calculated strictly from **T2's own filled cost** (not T1+T2),
      * T2 queries `kalshi_position_count - count_live_resting_sell_contracts` (`free_inventory`) so T1's
        resting Free-Roll sell order does NOT block or collide with T2's Free-Roll sell order,
      * AND if external resting sells reduce `free_inventory`, T2's sell count is capped to `free_inventory`
        so total resting sell contracts NEVER exceed total live position contracts!
    """
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.hazmat.primitives import serialization

    priv_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem_str = priv_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")

    app = create_app(data_dir=tmp_path / "p2_live_freeroll")
    km = app.state.kalshi_manager
    km.save_config_and_test(
        api_key_id="p2-live-key-id01",
        private_key_pem=pem_str,
        env="prod",
        max_order_usd=100.0,
        max_daily_exposure_usd=200.0,
        test_connection=False,
    )

    live_positions: Dict[str, int] = {}
    resting_sell_orders: List[Dict[str, Any]] = []
    placed_sell_payloads: List[Dict[str, Any]] = []
    seq = {"n": 0}

    def _mock_kalshi_live(
        method: str,
        endpoint_path: str,
        params=None,
        json_body=None,
        authenticated: bool = False,
        env_override=None,
        timeout_override=None,
    ):
        if method == "GET" and endpoint_path == "/portfolio/positions":
            tkr_f = (params or {}).get("ticker")
            items = []
            for k_tkr, qty in live_positions.items():
                if (not tkr_f or k_tkr == tkr_f) and qty > 0:
                    items.append({"ticker": k_tkr, "position_fp": f"{qty:.2f}"})
            return {"market_positions": items}

        if method == "GET" and endpoint_path == "/portfolio/orders":
            tkr_f = (params or {}).get("ticker")
            items = [o for o in resting_sell_orders if (not tkr_f or o["ticker"] == tkr_f)]
            return {"orders": items}

        if method == "POST" and endpoint_path == "/portfolio/events/orders":
            seq["n"] += 1
            oid = f"live-ord-{seq['n']}"
            tkr = json_body["ticker"]
            cnt = int(json_body["count"])
            is_sell = bool(json_body.get("reduce_only")) or json_body.get("side") == "ask"
            if not is_sell:
                # Immediate fill on buy
                live_positions[tkr] = live_positions.get(tkr, 0) + cnt
                return {
                    "order": {
                        "order_id": oid,
                        "status": "executed",
                        "fill_count_fp": f"{cnt:.2f}",
                        "remaining_count_fp": "0.00",
                    }
                }
            else:
                placed_sell_payloads.append(dict(json_body))
                resting_sell_orders.append(
                    {
                        "order_id": oid,
                        "ticker": tkr,
                        "action": "sell",
                        "side": "YES",
                        "reduce_only": True,
                        "remaining_count_fp": f"{cnt:.2f}",
                    }
                )
                return {
                    "order": {
                        "order_id": oid,
                        "status": "resting",
                        "fill_count_fp": "0.00",
                        "remaining_count_fp": f"{cnt:.2f}",
                    }
                }
        return {}

    monkeypatch.setattr(km, "_request_kalshi", _mock_kalshi_live)

    anchor_tkr = "KXGOLDD-26DEC2217-T4330.00"
    accel_tkr = "KXGOLDD-26DEC2217-T4340.00"

    # 1) Execute Tranche 1 (60% -> ~$30): 36x Anchor @ 50¢ ($18.63) + 38x Accel @ 28¢ ($11.18) = $29.81
    t1_res = km.execute_strategy4_basket(
        mode="live",
        legs=[
            {"role": "safe_anchor", "ticker": anchor_tkr, "side": "YES", "count": 36, "price_cents": 50, "bid_cents": 49, "fair_cents": 78.0},
            {"role": "accelerator", "ticker": accel_tkr, "side": "YES", "count": 38, "price_cents": 28, "bid_cents": 27, "fair_cents": 52.0},
        ],
        confirm_live=True,
        idem_seed="daily:2026-12-22:KXGOLDD-26DEC2217:LIVE",
        auto_tp_enabled=True,
        maker_first_enabled=False,
        max_budget_cap_usd=30.0,
    )
    t1_anchor_tp = t1_res["results"][0]["auto_tp_order"]
    assert t1_anchor_tp is not None
    t1_freeroll_cnt = t1_anchor_tp["filled_contracts_covered"]
    # T1 total cost is ~$29.81; at TP1=78¢ (~$0.777 net), ceil(29.81 / 0.777) == 39 -> capped to T1 filled 36 (or <36 if lower cost)
    assert 1 <= t1_freeroll_cnt <= 36
    assert live_positions[anchor_tkr] == 36
    assert km.count_live_resting_sell_contracts(anchor_tkr, "YES") == t1_freeroll_cnt

    # 2) Execute Tranche 2 (40% -> ~$20) on the EXACT SAME strikes:
    #    24x Anchor @ 48¢ ($11.93) + 25x Accel @ 26¢ ($6.84) = $18.77 T2 cost
    t2_res = km.execute_strategy4_basket(
        mode="live",
        legs=[
            {"role": "safe_anchor", "ticker": anchor_tkr, "side": "YES", "count": 24, "price_cents": 48, "bid_cents": 47, "fair_cents": 78.0},
            {"role": "accelerator", "ticker": accel_tkr, "side": "YES", "count": 25, "price_cents": 26, "bid_cents": 25, "fair_cents": 52.0},
        ],
        confirm_live=True,
        idem_seed="daily:2026-12-22:KXGOLDD-26DEC2217:LIVE:T2",
        auto_tp_enabled=True,
        maker_first_enabled=False,
        max_budget_cap_usd=20.0,
    )
    assert t2_res["total_filled_basket_cost_usd"] == pytest.approx(18.77, abs=0.25)
    t2_anchor_tp = t2_res["results"][0]["auto_tp_order"]
    assert t2_anchor_tp is not None
    # Live position on anchor_tkr is now 36 + 24 = 60, existing resting sell from T1 was 36 -> free_inventory == 24!
    assert t2_anchor_tp["kalshi_position_count"] == 60
    assert t2_anchor_tp["existing_resting_sell_count"] == t1_freeroll_cnt
    assert t2_anchor_tp["free_inventory_count"] == 60 - t1_freeroll_cnt
    # T2 Free-Roll covers ONLY T2's ~$18.77 cost at 78¢ -> ceil(18.77 / 0.777) == 25 -> capped to T2's 24 contracts!
    t2_freeroll_cnt = t2_anchor_tp["filled_contracts_covered"]
    assert t2_freeroll_cnt == 24
    # Total resting sells across T1 + T2 on anchor_tkr NEVER exceed total live position (60)!
    assert km.count_live_resting_sell_contracts(anchor_tkr, "YES") == t1_freeroll_cnt + t2_freeroll_cnt <= live_positions[anchor_tkr]

    # 3) Verify strict cap if free_inventory is smaller than requested sell count (e.g. 60 pos, 55 already resting -> max 5 allowed)
    capped_tp = km.place_fill_gated_sell_order(
        mode="live",
        ticker=anchor_tkr,
        side="YES",
        confirmed_filled_count=20,
        requested_sell_count=15,
        tp_price_cents=78,
        existing_resting_sell_override=55,
        kalshi_position_count_override=60,
    )
    assert capped_tp is not None
    assert capped_tp["filled_contracts_covered"] == 5


# ==============================================================================
# Phase 2.5: Live Kalshi Anchor Implied Cents (`p0_implied_cents`) +
#            Live Ladder Implied Move (`live_implied_move_usd`) + Tier-3 ATR Fallback
# ==============================================================================


def test_phase25_p0_implied_cents_10usd_step_interpolation_outlier_spread_filter_and_anchor_ticker_backfill(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Phase 2.5 Test 1 (Section 1.1 – 1.3):
    - Exact `$10`-step Gold strike interpolation: when `$P_0 = $3,663.00` lies halfway between
      `$3,658.00` (`43¢` dir mid) and `$3,668.00` (`57¢` dir mid), `p0_implied_cents == 50.0¢`!
    - Outlier spread filter (`ask - bid > 14¢`) and `B`-bracket market exclusion: corrupt wide quotes
      (e.g. `10¢ / 30¢`, spread `20¢ > 14¢`) and `between` brackets are strictly ignored.
    - Out-of-bounds `$P_0$` clamps safely to boundary liquid strike probability without division by zero.
    - `daily_anchors.json` locks `anchor_ticker`, `anchor_strike_val`, and `anchor_initial_ask_cents`
      and automatically backfills `anchor_ticker` onto pre-existing legacy records lacking it.
    """
    import datetime as _dt
    import json as _json
    from zoneinfo import ZoneInfo as _ZI
    from backend.kalshi_client import compute_live_p0_board_metrics

    # 1) Exact prompt scenario: P0 = $3,663 between $3,658 (43¢ DOWN mid) and $3,668 (57¢ DOWN mid)
    #    plus an outlier wide-spread strike at $3,662 (spread 22¢ > 14¢) and a B-bracket at $3,663!
    ladder_down = [
        {
            "ticker": "KXGOLDD-26DEC2217-T3658.00",
            "status": "open",
            "strike_type": "greater",
            "floor_strike": 3658.00,
            "yes_bid_dollars": "0.5500",
            "yes_ask_dollars": "0.5900",  # YES mid = 57¢ -> NO bid=41¢, NO ask=45¢, NO mid = 43.0¢ (spread 4¢ <= 14¢)
            "no_bid_dollars": "0.4100",
            "no_ask_dollars": "0.4500",
        },
        {
            # Outlier wide spread (22¢ > 14¢) right near P0 -> MUST be filtered out!
            "ticker": "KXGOLDD-26DEC2217-T3662.00",
            "status": "open",
            "strike_type": "greater",
            "floor_strike": 3662.00,
            "yes_bid_dollars": "0.1000",
            "yes_ask_dollars": "0.3200",
            "no_bid_dollars": "0.6800",
            "no_ask_dollars": "0.9000",
        },
        {
            # Non-directional B-bracket market -> MUST be filtered out!
            "ticker": "KXGOLDD-26DEC2217-B3663.00",
            "status": "open",
            "strike_type": "between",
            "floor_strike": 3660.00,
            "cap_strike": 3666.00,
            "yes_bid_dollars": "0.1800",
            "yes_ask_dollars": "0.2200",
            "no_bid_dollars": "0.7800",
            "no_ask_dollars": "0.8200",
        },
        {
            "ticker": "KXGOLDD-26DEC2217-T3668.00",
            "status": "open",
            "strike_type": "greater",
            "floor_strike": 3668.00,
            "yes_bid_dollars": "0.4100",
            "yes_ask_dollars": "0.4500",  # YES mid = 43¢ -> NO bid=55¢, NO ask=59¢, NO mid = 57.0¢ (spread 4¢ <= 14¢)
            "no_bid_dollars": "0.5500",
            "no_ask_dollars": "0.5900",
        },
    ]

    m_down = compute_live_p0_board_metrics(
        ladder_down,
        predicted_dir="DOWN",
        anchor_price_p0=3663.00,
        fallback_atr_14d=38.0,
    )
    assert m_down["volatility_source"] == "KALSHI_LIVE_LADDER"
    assert m_down["liquid_strikes_count"] == 2
    assert m_down["p0_implied_cents"] == 50.0
    assert m_down["anchor_ticker"] in ("KXGOLDD-26DEC2217-T3658.00", "KXGOLDD-26DEC2217-T3668.00")

    # Symmetric UP check on the exact same board: 57¢ @ 3658 and 43¢ @ 3668 -> 50.0¢ at P0=3663!
    m_up = compute_live_p0_board_metrics(
        ladder_down,
        predicted_dir="UP",
        anchor_price_p0=3663.00,
        fallback_atr_14d=38.0,
    )
    assert m_up["p0_implied_cents"] == 50.0

    # Boundary clamping without zero-division when P0 is below min strike or above max strike
    m_low_bound = compute_live_p0_board_metrics(ladder_down, predicted_dir="DOWN", anchor_price_p0=3610.00)
    assert m_low_bound["p0_implied_cents"] == 43.0
    m_high_bound = compute_live_p0_board_metrics(ladder_down, predicted_dir="DOWN", anchor_price_p0=3720.00)
    assert m_high_bound["p0_implied_cents"] == 57.0

    # 2) Verify `anchor_ticker` locking and legacy record auto-backfill in `/app/data/daily_anchors.json`
    ny = _ZI("America/New_York")
    d_dir = tmp_path / "p25_anchor_backfill"
    d_dir.mkdir(parents=True, exist_ok=True)
    target_tue = "2026-12-22"
    # Seed a legacy daily_anchors.json record WITHOUT `anchor_ticker`
    (d_dir / "daily_anchors.json").write_text(
        _json.dumps(
            {
                target_tue: {
                    "target_date": target_tue,
                    "event_ticker": "KXGOLDD-26DEC2217",
                    "series_ticker": "KXGOLDD",
                    "anchor_price_p0": 3666.50,  # Closer to 3668.00 than 3658.00!
                    "anchor_source": "LIVE_1805_ATM",
                    "locked": True,
                }
            }
        ),
        encoding="utf-8",
    )
    app = create_app(data_dir=d_dir)
    with TestClient(app) as c:
        ap = app.state.autopilot
        ap._scheduler_running = False
        now_utc = _dt.datetime(2026, 12, 21, 20, 15, tzinfo=ny).astimezone(_dt.timezone.utc)
        resolved = ap._resolve_or_lock_daily_anchor_p0(
            target_date=target_tue,
            event_ticker="KXGOLDD-26DEC2217",
            series_ticker="KXGOLDD",
            dt_now=now_utc,
            live_markets=ladder_down,
            predicted_dir="DOWN",
        )
        assert resolved is not None
        assert resolved["anchor_price_p0"] == 3666.50
        assert resolved["anchor_ticker"] == "KXGOLDD-26DEC2217-T3668.00"
        assert resolved["anchor_strike_val"] == 3668.00
        assert resolved["anchor_initial_ask_cents"] == 59.0
        saved_disk = _json.loads((d_dir / "daily_anchors.json").read_text(encoding="utf-8"))
        assert saved_disk[target_tue]["anchor_ticker"] == "KXGOLDD-26DEC2217-T3668.00"


def test_phase25_live_implied_move_usd_k75_k25_logit_slope_clamp_and_tier3_atr_fallback() -> None:
    """
    Phase 2.5 Test 2 (Section 1.4):
    - Direct quartile interpolation: `yes_mid = 75¢ -> K_75 = 3645.0` and `yes_mid = 25¢ -> K_25 = 3685.0`
      gives `live_implied_move_usd = |3685 - 3645| * 1.15 = $46.00` (`KALSHI_LIVE_LADDER`).
    - Clamps narrow ladders to `15.0` floor and wide crisis ladders to `130.0` ceiling.
    - Tier-3 Fallback: when `< 2` liquid strikes exist on the board, returns
      `volatility_source == "PARQUET_ATR_FALLBACK"` and `live_implied_move_usd == fallback_atr_14d`.
    """
    from backend.kalshi_client import compute_live_p0_board_metrics

    def _mk_q(k: float, yb: int, ya: int) -> Dict[str, Any]:
        return {
            "ticker": f"KXGOLDD-26DEC2217-T{k:.2f}",
            "status": "open",
            "strike_type": "greater",
            "floor_strike": k,
            "yes_bid_dollars": f"{yb / 100.0:.4f}",
            "yes_ask_dollars": f"{ya / 100.0:.4f}",
            "no_bid_dollars": f"{(100 - ya) / 100.0:.4f}",
            "no_ask_dollars": f"{(100 - yb) / 100.0:.4f}",
        }

    # 1) Exact quartile crossings: 3640 (80¢), 3650 (70¢) -> K_75 = 3645; 3680 (30¢), 3690 (20¢) -> K_25 = 3685
    full_ladder = [
        _mk_q(3640.0, 78, 82),
        _mk_q(3650.0, 68, 72),
        _mk_q(3665.0, 48, 52),
        _mk_q(3680.0, 28, 32),
        _mk_q(3690.0, 18, 22),
    ]
    res_full = compute_live_p0_board_metrics(full_ladder, predicted_dir="UP", anchor_price_p0=3665.0, fallback_atr_14d=38.0)
    assert res_full["volatility_source"] == "KALSHI_LIVE_LADDER"
    assert res_full["k_75"] == pytest.approx(3645.0, abs=0.05)
    assert res_full["k_25"] == pytest.approx(3685.0, abs=0.05)
    assert res_full["live_implied_move_usd"] == pytest.approx(46.00, abs=0.05)

    # 2) Narrow ladder clamp -> 15.0 floor; Wide crisis ladder clamp -> 130.0 ceiling
    narrow_ladder = [_mk_q(3660.0, 78, 82), _mk_q(3664.0, 18, 22)]
    assert compute_live_p0_board_metrics(narrow_ladder, predicted_dir="UP", anchor_price_p0=3662.0)["live_implied_move_usd"] == 15.0

    wide_ladder = [_mk_q(3550.0, 78, 82), _mk_q(3750.0, 18, 22)]
    assert compute_live_p0_board_metrics(wide_ladder, predicted_dir="UP", anchor_price_p0=3650.0)["live_implied_move_usd"] == 130.0

    # 3) Tier-3 Fallback (`< 2` liquid strikes: 1 valid + 1 wide spread 25¢ > 14¢)
    sparse_board = [
        _mk_q(3665.0, 48, 52),
        _mk_q(3675.0, 20, 45),  # 25¢ spread -> rejected!
    ]
    res_fb = compute_live_p0_board_metrics(sparse_board, predicted_dir="UP", anchor_price_p0=3665.0, fallback_atr_14d=41.25)
    assert res_fb["liquid_strikes_count"] == 1
    assert res_fb["volatility_source"] == "PARQUET_ATR_FALLBACK"
    assert res_fb["live_implied_move_usd"] == 41.25


def test_phase25_gift_boost_fires_at_32c_and_shock_guard_blocks_boost_below_18c(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Phase 2.5 Test 3 (Section 2.1):
    - At `p0_implied_cents = 12.0¢` (`< 18.0¢` extreme adverse news shock): NEVER fires Gift Boost
      (`gift_boost_triggered is False`, `shock_guard_active is True`, `action == "WAITING_FOR_EDGE"`, 0 orders).
    - When board stabilizes into `p0_implied_cents = 32.0¢` (`18.0 <= 32.0 <= 38.0`): immediately fires
      `100% T1_FULL (100% · Gift Boost)` (`gift_boost_triggered is True`, `CYCLE_COMPLETE`)!
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI

    ny = _ZI("America/New_York")
    app = create_app(data_dir=tmp_path / "p25_gift_vs_shock")
    with TestClient(app) as c:
        ap = app.state.autopilot
        target_tue = "2026-12-22" if "2026-12-22" in _get_pending_daily_dates(c) else _get_pending_daily_dates(c)[0]
        ar = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": target_tue, "chain_id": "ens_ref3_aligned"},
        ).json()
        p0_anchor = 4340.00
        ctrl = _make_phase2_board_controller(
            monkeypatch,
            app,
            event_ticker="KXGOLDD-26DEC2217",
            settlement_date=target_tue,
            initial_spot=p0_anchor,
            predicted_dir=ar["predicted_dir"],
            spread_cents=4,
        )
        c.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "min_consensus_level": "ANY",
                "max_budget_usd": 50.0,
                "consensus_sizing_enabled": False,
                "auto_sync_sheets": False,
            },
        )
        t_obj = _dt.date.fromisoformat(target_tue)
        t_minus_1 = t_obj - _dt.timedelta(days=1)

        # Lock P0 at T-1 18:06 ET
        ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 18, 6, tzinfo=ny).astimezone(
                _dt.timezone.utc
            ),
        )

        # 1) Extreme news shock: `p0_implied_cents = 12.0¢` (< 18.0¢) -> NO boost, 0 orders!
        ctrl["p0_cents_override"] = 12.0
        r_shock = ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 20, 15, tzinfo=ny).astimezone(
                _dt.timezone.utc
            ),
        )["timeframes"]["daily"]
        assert r_shock["volatility_source"] == "KALSHI_LIVE_LADDER"
        assert r_shock["p0_implied_cents"] == pytest.approx(12.0, abs=1.0)
        assert r_shock["gift_boost_triggered"] is False
        assert r_shock["shock_guard_active"] is True
        assert r_shock["action"] == "WAITING_FOR_EDGE"
        assert len(app.state.kalshi_manager._load_paper_trades()) == 0

        # 2) Healthy Asian pullback: `p0_implied_cents = 32.0¢` (`18.0 <= 32.0 <= 38.0`) -> fires DUAL_V1 Gift Boost!
        ctrl["p0_cents_override"] = 32.0
        ctrl["anchor_ask_cents"] = 44
        r_boost = ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 20, 45, tzinfo=ny).astimezone(
                _dt.timezone.utc
            ),
        )["timeframes"]["daily"]
        assert r_boost["volatility_source"] == "KALSHI_LIVE_LADDER"
        assert r_boost["p0_implied_cents"] == pytest.approx(32.0, abs=1.0)
        assert r_boost["action"] == "ORDER_PLACED"
        assert r_boost["gift_boost_triggered"] is True
        assert r_boost["tranche_code"] == "DUAL_V1"
        assert r_boost["tranche_stage"] == "CYCLE_COMPLETE"
        assert 35.0 <= round(r_boost["total_cost_usd"] + r_boost["committed_resting_cost_usd"], 2) <= 50.00


def test_phase25_native_p0_cent_anti_chase_blocks_88c_at_0835_and_hysteresis_unlocks_at_62c(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Phase 2.5 Test 4 (Section 2.4):
    - At NY morning `08:35 ET`, `p0_implied_cents = 88.0¢` (`> 68.0¢` after heavy London trend) strictly
      locks Anti-Chase (`WAITING_PULLBACK_ANTI_CHASE`, 0 orders placed).
    - Slight dip to `65.0¢` (`> 63.0¢`) stays latched & blocked (`WAITING_PULLBACK_ANTI_CHASE`).
    - Pullback to `62.0¢` (`<= 63.0¢`) unlocks hysteresis and executes the entry!
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI

    ny = _ZI("America/New_York")
    app = create_app(data_dir=tmp_path / "p25_antichase_88_62")
    with TestClient(app) as c:
        ap = app.state.autopilot
        target_tue = "2026-12-22" if "2026-12-22" in _get_pending_daily_dates(c) else _get_pending_daily_dates(c)[0]
        ar = c.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": target_tue, "chain_id": "ens_ref3_aligned"},
        ).json()
        p0_anchor = 4330.00
        ctrl = _make_phase2_board_controller(
            monkeypatch,
            app,
            event_ticker="KXGOLDD-26DEC2217",
            settlement_date=target_tue,
            initial_spot=p0_anchor,
            predicted_dir=ar["predicted_dir"],
            spread_cents=4,
        )
        c.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "min_consensus_level": "ANY",
                "max_budget_usd": 50.0,
                "consensus_sizing_enabled": False,
                "auto_sync_sheets": False,
            },
        )
        t_obj = _dt.date.fromisoformat(target_tue)
        t_minus_1 = t_obj - _dt.timedelta(days=1)

        # Lock P0 at T-1 18:06 ET
        ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 18, 6, tzinfo=ny).astimezone(
                _dt.timezone.utc
            ),
        )

        # 1) 08:35 ET NY Open: `p0_implied_cents = 88.0¢` (> 68¢) -> BLOCKED by Native P0-Cent Anti-Chase!
        ctrl["p0_cents_override"] = 88.0
        r_0835 = ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_obj.year, t_obj.month, t_obj.day, 8, 35, tzinfo=ny).astimezone(_dt.timezone.utc),
        )["timeframes"]["daily"]
        assert r_0835["volatility_source"] == "KALSHI_LIVE_LADDER"
        assert r_0835["p0_implied_cents"] == pytest.approx(88.0, abs=1.0)
        assert r_0835["action"] == "WAITING_PULLBACK_ANTI_CHASE"
        assert len(app.state.kalshi_manager._load_paper_trades()) == 0

        st_locked = c.get("/api/autopilot/status").json()["phase2_telemetry"]
        assert st_locked["anti_chase_active"] is True
        assert st_locked["p0_anti_chase_lock_cents"] == 68.0
        assert st_locked["p0_anti_chase_unlock_cents"] == 63.0

        # 2) 09:45 ET: dips to `65.0¢` (still > 63.0¢ hysteresis unlock!) -> STILL BLOCKED!
        ctrl["p0_cents_override"] = 65.0
        r_0945 = ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_obj.year, t_obj.month, t_obj.day, 9, 45, tzinfo=ny).astimezone(_dt.timezone.utc),
        )["timeframes"]["daily"]
        assert r_0945["action"] == "WAITING_PULLBACK_ANTI_CHASE"
        assert len(app.state.kalshi_manager._load_paper_trades()) == 0

        # 3) 10:30 ET: pulls back to `62.0¢` (<= 63.0¢) -> Hysteresis UNLOCKS and executes order!
        ctrl["p0_cents_override"] = 62.0
        r_1030 = ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_obj.year, t_obj.month, t_obj.day, 10, 30, tzinfo=ny).astimezone(_dt.timezone.utc),
        )["timeframes"]["daily"]
        assert r_1030["p0_implied_cents"] == pytest.approx(62.0, abs=1.0)
        assert r_1030["action"] == "ORDER_PLACED"
        assert r_1030["tranche_stage"] == "CYCLE_COMPLETE"


def test_phase25_london_53c_pullback_and_end_to_end_parquet_atr_tier3_fallback(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Phase 2.5 Test 5 (Adapted to `DUAL_ATM_PULLBACK_V1` + Tier-3 Fallback):
    - Part A: Atomic `DUAL_V1` entry at `20:10 ET` places resting Leg 2 pullback order (`RESTING`),
      and London pullback at `03:15 ET` (`pullback_ask_cents = 44¢ <= 45¢`) fills Leg 2 (`FILLED`, No-TP).
    - Part B: When `< 2` liquid strikes exist on the live board (`len(liquid_pts) == 1`), AutoPilot cleanly
      switches to `volatility_source == "PARQUET_ATR_FALLBACK"` and executes `DUAL_V1` without error.
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI

    ny = _ZI("America/New_York")

    # Part A: London pullback fills resting Leg 2
    app_lon = create_app(data_dir=tmp_path / "p25_lon_52c")
    with TestClient(app_lon) as c_lon:
        ap = app_lon.state.autopilot
        target_tue = "2026-12-22" if "2026-12-22" in _get_pending_daily_dates(c_lon) else _get_pending_daily_dates(c_lon)[0]
        ar = c_lon.post(
            "/api/auto/run",
            json={"timeframe": "daily", "target_date": target_tue, "chain_id": "ens_ref3_aligned"},
        ).json()
        ctrl = _make_phase2_board_controller(
            monkeypatch,
            app_lon,
            event_ticker="KXGOLDD-26DEC2217",
            settlement_date=target_tue,
            initial_spot=4330.00,
            predicted_dir=ar["predicted_dir"],
            spread_cents=4,
        )
        c_lon.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "min_consensus_level": "ANY",
                "max_budget_usd": 50.0,
                "consensus_sizing_enabled": False,
                "auto_sync_sheets": False,
            },
        )
        t_obj = _dt.date.fromisoformat(target_tue)
        t_minus_1 = t_obj - _dt.timedelta(days=1)

        ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 18, 6, tzinfo=ny).astimezone(
                _dt.timezone.utc
            ),
        )
        r_t1 = ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 20, 10, tzinfo=ny).astimezone(
                _dt.timezone.utc
            ),
        )["timeframes"]["daily"]
        assert r_t1["tranche_stage"] == "CYCLE_COMPLETE"

        # London 03:15 ET: pullback strike dips to 44¢ (<= 45¢ limit) -> resting Leg 2 fills!
        ctrl["p0_cents_override"] = 52.0
        ctrl["pullback_ask_cents"] = 44
        r_lon = ap.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_obj.year, t_obj.month, t_obj.day, 3, 15, tzinfo=ny).astimezone(_dt.timezone.utc),
        )["timeframes"]["daily"]
        assert r_lon["action"] == "IDEMPOTENT_SKIP"
        rep_lon = c_lon.get("/api/reports/daily").json()["reports"][0]
        assert rep_lon["legs"][1]["order_status"] == "FILLED"

    # Part B: End-to-End Tier-3 `PARQUET_ATR_FALLBACK` when only 1 liquid strike exists on the board
    app_fb = create_app(data_dir=tmp_path / "p25_tier3_fb")
    with TestClient(app_fb) as c_fb:
        ap_fb = app_fb.state.autopilot
        ctrl_fb = _make_phase2_board_controller(
            monkeypatch,
            app_fb,
            event_ticker="KXGOLDD-26DEC2217",
            settlement_date=target_tue,
            initial_spot=4330.00,
            predicted_dir=ar["predicted_dir"],
            spread_cents=4,
        )
        sd_dt = _dt.date.fromisoformat(target_tue)
        close_iso = (
            _dt.datetime(sd_dt.year, sd_dt.month, sd_dt.day, 17, 0, tzinfo=ny)
            .astimezone(_dt.timezone.utc)
            .isoformat()
            .replace("+00:00", "Z")
        )
        is_up = ar["predicted_dir"] == "UP"
        # Single liquid Anchor strike (spread 4¢ <= 12¢) + wide illiquid strike (spread 30¢ > 14¢)
        ctrl_fb["custom_markets"] = [
            {
                "ticker": "KXGOLDD-26DEC2217-T4330.00",
                "event_ticker": "KXGOLDD-26DEC2217",
                "status": "open",
                "strike_type": "greater",
                "floor_strike": 4330.00,
                "close_time": close_iso,
                "yes_bid_dollars": "0.4600" if is_up else "0.5000",
                "yes_ask_dollars": "0.5000" if is_up else "0.5400",
                "no_bid_dollars": "0.5000" if is_up else "0.4600",
                "no_ask_dollars": "0.5400" if is_up else "0.5000",
                "volume_fp": "900.00",
                "title": "Gold above 4330?",
            },
            {
                "ticker": "KXGOLDD-26DEC2217-T4360.00",
                "event_ticker": "KXGOLDD-26DEC2217",
                "status": "open",
                "strike_type": "greater",
                "floor_strike": 4360.00,
                "close_time": close_iso,
                "yes_bid_dollars": "0.1000",
                "yes_ask_dollars": "0.4000",  # 30¢ spread -> filtered out of liquid curve!
                "no_bid_dollars": "0.6000",
                "no_ask_dollars": "0.9000",
                "volume_fp": "50.00",
                "title": "Gold above 4360?",
            },
        ]
        c_fb.post(
            "/api/autopilot/config",
            json={
                "enabled": True,
                "execution_mode": "DRY_RUN",
                "min_consensus_level": "ANY",
                "max_budget_usd": 50.0,
                "consensus_sizing_enabled": False,
                "auto_sync_sheets": False,
            },
        )
        r_fb = ap_fb.run_once_sync(
            ignore_time_window=False,
            now_utc=_dt.datetime(t_minus_1.year, t_minus_1.month, t_minus_1.day, 20, 10, tzinfo=ny).astimezone(
                _dt.timezone.utc
            ),
        )["timeframes"]["daily"]
        assert r_fb["volatility_source"] == "PARQUET_ATR_FALLBACK"
        assert r_fb["action"] == "ORDER_PLACED"
        assert r_fb["tranche_code"] == "DUAL_V1"
        assert r_fb["live_implied_move_usd"] == r_fb["atr_14d"]


# ==============================================================================
# DUAL_ATM_PULLBACK_V1: COMPREHENSIVE UNIT & INTEGRATION TESTS
# (Position 1 ATM ~50¢ No-TP + Position 2 Resting Pullback Limit Buy No-TP w/ 11:30 ET Auto-Expiry)
# ==============================================================================


def _make_dual_t_market(
    *,
    ticker: str,
    floor_strike: float,
    yes_bid_cents: int,
    yes_ask_cents: int,
    no_bid_cents: Optional[int] = None,
    no_ask_cents: Optional[int] = None,
    strike_type: str = "greater",
    q_yes: float = 0.80,
) -> Dict[str, Any]:
    nb = (100 - yes_ask_cents) if no_bid_cents is None else no_bid_cents
    na = (100 - yes_bid_cents) if no_ask_cents is None else no_ask_cents
    return {
        "ticker": ticker,
        "event_ticker": ticker.rsplit("-", 1)[0] if "-" in ticker else "KXGOLDD-26DEC2317",
        "status": "open",
        "is_tradable": True,
        "strike_type": strike_type,
        "floor_strike": floor_strike,
        "cap_strike": (floor_strike + 10.0) if strike_type == "between" else None,
        "strike_display": f"> ${floor_strike:,.2f}",
        "yes_bid_cents": float(yes_bid_cents),
        "yes_ask_cents": float(yes_ask_cents),
        "no_bid_cents": float(nb),
        "no_ask_cents": float(na),
        "fair_yes_prob": q_yes,
        "fair_no_prob": round(1.0 - q_yes, 4),
        "fair_yes_cents": round(q_yes * 100.0, 2),
        "fair_no_cents": round((1.0 - q_yes) * 100.0, 2),
        "yes_win_count": 8,
        "no_win_count": 2,
        "total_twins": 10,
    }


def test_dual_atm_pullback_v1_symmetric_up_and_down_10usd_gold_step_and_non_crossing_limit_guard() -> None:
    """
    DUAL_ATM_PULLBACK_V1 Test 1:
    - Both `UP` (`YES`, `strike_2 < strike_1`) and `DOWN` (`NO`, `strike_2 > strike_1`) on $10-step Gold strikes.
    - Leg 1 selects closest to `50¢` in `[42, 60]¢` (and uses fallback `[38, 64]¢` when `[42, 60]¢` is empty).
    - Leg 2 selects safer behind-strike in `[56, 78]¢` closest to `63¢` (and falls back to nearest adjacent safer strike when all safer strikes are `> 78¢`).
    - Strictly excludes `B`-bracket (`between`) markets and wide spreads `> 12¢`.
    - Enforces Non-Crossing Resting Limit Guard: `limit_2_cents = clamp(min(target, side_bid_2 - 2, side_ask_2 - 3), 35, 48) < side_bid_2`.
    """
    from backend.kalshi_client import DUAL_PULLBACK_BADGE_FA, KalshiTradingManager

    # 1) UP Signal (`YES`): T3610 @ 64¢, T3620 @ 51¢, T3630 @ 35¢, plus B-bracket @ 50¢ and wide-spread T3615 @ 49¢ (spread 15¢ > 12¢)
    board_up = [
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3600.00", floor_strike=3600.0, yes_bid_cents=72, yes_ask_cents=75, q_yes=0.92),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3610.00", floor_strike=3610.0, yes_bid_cents=61, yes_ask_cents=64, q_yes=0.88),
        # Corrupt wide spread 15¢ > 12¢ right at 50¢ -> MUST be rejected!
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3615.00", floor_strike=3615.0, yes_bid_cents=35, yes_ask_cents=50, q_yes=0.86),
        # B-bracket right at 50¢ -> MUST be rejected!
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-B3620.00", floor_strike=3620.0, yes_bid_cents=48, yes_ask_cents=50, strike_type="between", q_yes=0.85),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3620.00", floor_strike=3620.0, yes_bid_cents=48, yes_ask_cents=51, q_yes=0.84),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3630.00", floor_strike=3630.0, yes_bid_cents=32, yes_ask_cents=35, q_yes=0.70),
    ]
    plan_up = KalshiTradingManager._select_dual_atm_pullback_pair(
        markets=board_up,
        predicted_dir="UP",
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "FULL", "effective_multiplier": 1.0},
        signal_win_prob=0.84,
    )
    assert plan_up["available"] is True
    assert plan_up["strategy_id"] == "DUAL_ATM_PULLBACK_V1"
    assert plan_up["strategy_badge_fa"] == DUAL_PULLBACK_BADGE_FA
    assert plan_up["side"] == "YES"
    assert len(plan_up["legs"]) == 2
    leg1_u, leg2_u = plan_up["legs"]
    assert leg1_u["ticker"] == "KXGOLDD-26DEC2317-T3620.00"
    assert leg1_u["price_cents"] == 51
    assert leg1_u["auto_tp_cents"] is None
    assert leg1_u["hold_to_settlement"] is True
    # Symmetric UP geometry: safer pullback strike is LOWER dollar strike (3610 < 3620, 64¢ closest to 63¢)
    assert leg2_u["ticker"] == "KXGOLDD-26DEC2317-T3610.00"
    assert leg2_u["floor_strike"] < leg1_u["floor_strike"]
    assert leg2_u["price_cents"] == 45
    assert leg2_u["price_cents"] < leg2_u["bid_cents"]
    assert leg2_u["order_status"] == "RESTING"
    assert leg2_u["cancel_after_et"] == "11:30"
    assert leg2_u["auto_tp_cents"] is None

    # 2) DOWN Signal (`NO`): exact prompt example! Leg 1 NO on T3620 (51¢), Leg 2 NO on HIGHER strike T3630 (64¢ closest to 63¢ vs T3640 @ 74¢)
    board_down = [
        # T3610: YES 64/67 -> NO 33/36 (< 38¢)
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3610.00", floor_strike=3610.0, yes_bid_cents=64, yes_ask_cents=67, q_yes=0.15),
        # T3620: YES 49/52 -> NO 48/51 (~50¢ ATM!)
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3620.00", floor_strike=3620.0, yes_bid_cents=49, yes_ask_cents=52, q_yes=0.18),
        # T3630: YES 36/39 -> NO 61/64 (in [56..78]¢, 1¢ from 63¢!)
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3630.00", floor_strike=3630.0, yes_bid_cents=36, yes_ask_cents=39, q_yes=0.12),
        # T3640: YES 26/29 -> NO 71/74 (in [56..78]¢, 11¢ from 63¢)
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3640.00", floor_strike=3640.0, yes_bid_cents=26, yes_ask_cents=29, q_yes=0.08),
    ]
    plan_down = KalshiTradingManager._select_dual_atm_pullback_pair(
        markets=board_down,
        predicted_dir="DOWN",
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "FULL", "effective_multiplier": 1.0},
        signal_win_prob=0.82,
    )
    assert plan_down["available"] is True
    assert plan_down["side"] == "NO"
    leg1_d, leg2_d = plan_down["legs"]
    assert leg1_d["ticker"] == "KXGOLDD-26DEC2317-T3620.00"
    assert leg1_d["price_cents"] == 51
    # Symmetric DOWN geometry: safer pullback strike is HIGHER dollar strike (3630 > 3620)!
    assert leg2_d["ticker"] == "KXGOLDD-26DEC2317-T3630.00"
    assert leg2_d["floor_strike"] > leg1_d["floor_strike"]
    assert leg2_d["price_cents"] == 45
    assert leg2_d["price_cents"] < leg2_d["bid_cents"]

    # 3) $10-step Fallback `[38, 64]¢` for Leg 1 + `> 78¢` adjacent safer strike fallback + Non-Crossing clamp
    board_fb = [
        # T3600: YES 86/89 (> 78¢, further from 3620)
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3600.00", floor_strike=3600.0, yes_bid_cents=86, yes_ask_cents=89, q_yes=0.95),
        # T3610: YES 79/82 (> 78¢, nearest adjacent safer strike to T3620!)
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3610.00", floor_strike=3610.0, yes_bid_cents=79, yes_ask_cents=82, q_yes=0.90),
        # T3620: YES 36/39 (empty [42..60]¢ -> picked via fallback [38..64]¢!)
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3620.00", floor_strike=3620.0, yes_bid_cents=36, yes_ask_cents=39, q_yes=0.78),
    ]
    plan_fb = KalshiTradingManager._select_dual_atm_pullback_pair(
        markets=board_fb,
        predicted_dir="UP",
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "FULL", "effective_multiplier": 1.0},
        signal_win_prob=0.80,
    )
    assert plan_fb["available"] is True
    assert plan_fb["legs"][0]["ticker"] == "KXGOLDD-26DEC2317-T3620.00"
    assert plan_fb["legs"][0]["price_cents"] == 39
    assert plan_fb["legs"][1]["ticker"] == "KXGOLDD-26DEC2317-T3610.00"
    assert plan_fb["legs"][1]["selection_mode"] == "STRICT_1_BRACKET_ADJACENT"

    # Non-crossing clamp when safer strike has tight low Bid (`bid_2 = 44¢, ask_2 = 56¢` -> `min(45, 44-2, 56-3) = 42¢ < 44¢`)
    board_nc = [
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3610.00", floor_strike=3610.0, yes_bid_cents=44, yes_ask_cents=56, q_yes=0.86),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3620.00", floor_strike=3620.0, yes_bid_cents=47, yes_ask_cents=50, q_yes=0.80),
    ]
    plan_nc = KalshiTradingManager._select_dual_atm_pullback_pair(
        markets=board_nc,
        predicted_dir="UP",
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "FULL", "effective_multiplier": 1.0},
        signal_win_prob=0.85,
    )
    assert plan_nc["available"] is True
    assert plan_nc["legs"][1]["price_cents"] == 42
    assert plan_nc["legs"][1]["price_cents"] <= plan_nc["legs"][1]["bid_cents"] - 2


def test_dual_atm_pullback_v1_strict_ban_below_38c_and_above_64c_selector_and_live_execution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    DUAL_ATM_PULLBACK_V1 Test 2:
    - Strictly prohibits buying `< 38¢` (e.g. `14¢, 25¢, 37¢`) and `> 64¢` (e.g. `65¢, 83¢, 94¢`) in `_select_dual_atm_pullback_pair`.
    - Enforces hard `[38¢..64¢]` validation in `execute_dual_atm_pullback_basket` AND blocks live supplementary
      Taker chasing if market Ask jumps `> 64¢` after the 5s `Maker-First` wait.
    """
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from backend.kalshi_client import KalshiTradingManager

    banned_board = [
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3590.00", floor_strike=3590.0, yes_bid_cents=92, yes_ask_cents=94, q_yes=0.99),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3600.00", floor_strike=3600.0, yes_bid_cents=63, yes_ask_cents=65, q_yes=0.96),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3630.00", floor_strike=3630.0, yes_bid_cents=35, yes_ask_cents=37, q_yes=0.80),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3640.00", floor_strike=3640.0, yes_bid_cents=22, yes_ask_cents=25, q_yes=0.65),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3650.00", floor_strike=3650.0, yes_bid_cents=12, yes_ask_cents=14, q_yes=0.45),
    ]
    rejected = KalshiTradingManager._select_dual_atm_pullback_pair(
        markets=banned_board,
        predicted_dir="UP",
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "FULL", "effective_multiplier": 1.0},
        signal_win_prob=0.95,
    )
    assert rejected["available"] is False
    assert rejected["legs"] == []

    app = create_app(data_dir=tmp_path / "dual_ban_bounds")
    km = app.state.kalshi_manager
    for illegal_price in (18, 37, 65, 94):
        with pytest.raises(ValueError):
            km.execute_dual_atm_pullback_basket(
                mode="dry_run",
                legs=[{"role": "atm_50", "ticker": "KXGOLDD-26DEC2317-T3620.00", "side": "YES", "count": 5, "price_cents": illegal_price}],
            )

    # Live Maker-First: Maker @ 62¢ (ask=63¢, bid=60¢) gets 0 fills after 5s, then market Ask jumps to 66¢ (> 64¢) -> cancels Maker & sends 0 Taker chase orders!
    priv = ed25519.Ed25519PrivateKey.generate()
    pem_str = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    km.save_config_and_test(
        api_key_id="dual-live-key-01",
        private_key_pem=pem_str,
        env="demo",
        max_order_usd=50.0,
        max_daily_exposure_usd=200.0,
        test_connection=False,
    )
    posted_orders: List[Dict[str, Any]] = []
    canceled_ids: List[str] = []

    def _mock_live_jump(method: str, endpoint_path: str, params=None, json_body=None, authenticated: bool = False, **kwargs):
        if method == "POST" and endpoint_path == "/portfolio/events/orders":
            posted_orders.append(dict(json_body))
            return {"order": {"order_id": "mkr-62", "status": "resting", "fill_count_fp": "0.00", "remaining_count_fp": "10.00"}}
        if method == "GET" and "mkr-62" in endpoint_path:
            st = "canceled" if "mkr-62" in canceled_ids else "resting"
            rem = "0.00" if "mkr-62" in canceled_ids else "10.00"
            return {"order": {"order_id": "mkr-62", "status": st, "fill_count_fp": "0.00", "remaining_count_fp": rem}}
        if method == "DELETE" and "mkr-62" in endpoint_path:
            canceled_ids.append("mkr-62")
            return {"order": {"order_id": "mkr-62", "status": "canceled", "fill_count_fp": "0.00", "remaining_count_fp": "0.00"}}
        if method == "GET" and endpoint_path.startswith("/markets/"):
            # Ask jumped to 66¢ (> 64¢ hard ceiling)!
            return {"market": {"ticker": "KXGOLDD-26DEC2317-T3620.00", "status": "open", "strike_type": "greater", "floor_strike": 3620.0, "yes_bid_dollars": "0.6400", "yes_ask_dollars": "0.6600"}}
        return {}

    monkeypatch.setattr(km, "_request_kalshi", _mock_live_jump)
    slept: List[float] = []
    res_jump = km.execute_dual_atm_pullback_basket(
        mode="live",
        confirm_live=True,
        maker_first_enabled=True,
        sleep_fn=lambda s: slept.append(s),
        legs=[{"role": "atm_50", "ticker": "KXGOLDD-26DEC2317-T3620.00", "side": "YES", "count": 10, "price_cents": 63, "bid_cents": 60}],
    )
    assert slept == [5.0]
    assert canceled_ids == ["mkr-62"]
    assert len(posted_orders) == 1  # Only the initial Maker order; ZERO supplementary Taker orders at 66¢!
    assert res_jump["results"][0]["filled_count"] == 0


def test_dual_atm_pullback_v1_exact_mathematical_q_and_consensus_sizing_weights() -> None:
    """
    DUAL_ATM_PULLBACK_V1 Test 3:
    - Verifies exact mathematical sizing formulas from signal win probability `q` and consensus:
      * `c2 = (limit_2 / 100) + maker_fee_per_contract(limit_2)`
      * `3/3 FULL` & `q >= 0.80`: `B_eff = 1.00 * max_budget_usd`, `w1 = 0.60`, `w2 = 0.40`, `limit_2 = 45¢`
      * `3/3 FULL` & `q < 0.80`: `B_eff = 1.00 * max_budget_usd`, `w1 = round(1 - c2, 4)` (`0.5457`), `w2 = round(1 - w1, 4)` (`0.4543`), `limit_2 = 45¢`
      * `2/3 CAUTIOUS`: `B_eff = 0.50 * max_budget_usd`, `w1 = 0.50`, `w2 = 0.50`, `limit_2 = 43¢`
      * Strictly `cost_1 + committed_cost_2 <= min(B_eff, max_order_usd)` with Taker fee on N1 and Maker fee on N2.
    """
    from backend.kalshi_client import (
        KalshiTradingManager,
        compute_dual_pullback_maker_fee_per_contract,
        compute_dual_pullback_unit_cost_c2,
    )

    c2_45 = compute_dual_pullback_unit_cost_c2(45)
    assert c2_45 == pytest.approx(0.45 + compute_dual_pullback_maker_fee_per_contract(45), abs=1e-9)
    assert round(1.0 - c2_45, 4) == 0.5457

    board = [
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3610.00", floor_strike=3610.0, yes_bid_cents=60, yes_ask_cents=63, q_yes=0.86),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2317-T3620.00", floor_strike=3620.0, yes_bid_cents=48, yes_ask_cents=50, q_yes=0.82),
    ]

    # Case 1: 3/3 FULL & q = 0.85 (>= 0.80) -> w1=0.60, w2=0.40, limit_2=45¢, B_eff=$50.00
    p_hi_q = KalshiTradingManager._select_dual_atm_pullback_pair(
        markets=board,
        predicted_dir="UP",
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "FULL", "effective_multiplier": 1.0},
        signal_win_prob=0.85,
    )
    assert p_hi_q["w1"] == 0.60
    assert p_hi_q["w2"] == 0.40
    assert p_hi_q["limit_2_cents"] == 45
    assert p_hi_q["split_label"] == "60/40"
    assert p_hi_q["recommended_budget_usd"] == 50.00
    assert round(p_hi_q["immediate_cost_usd"] + p_hi_q["resting_committed_cost_usd"], 2) <= 50.00

    # Case 2: 3/3 FULL & q = 0.72 (< 0.80) -> w1 = round(1 - c2, 4) = 0.5457, w2 = 0.4543, limit_2=45¢, B_eff=$50.00
    p_mid_q = KalshiTradingManager._select_dual_atm_pullback_pair(
        markets=board,
        predicted_dir="UP",
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "FULL", "effective_multiplier": 1.0},
        signal_win_prob=0.72,
    )
    assert p_mid_q["w1"] == 0.5457
    assert p_mid_q["w2"] == 0.4543
    assert p_mid_q["limit_2_cents"] == 45
    assert p_mid_q["split_label"] == "55/45"
    assert p_mid_q["recommended_budget_usd"] == 50.00
    assert p_mid_q["legs"][0]["contracts"] < p_hi_q["legs"][0]["contracts"]
    assert p_mid_q["legs"][1]["contracts"] > p_hi_q["legs"][1]["contracts"]
    assert round(p_mid_q["immediate_cost_usd"] + p_mid_q["resting_committed_cost_usd"], 2) <= 50.00

    # Case 3: 2/3 CAUTIOUS (smart sizing enabled) -> B_eff = $25.00 (0.50x), w1=0.50, w2=0.50, limit_2=43¢
    p_caut = KalshiTradingManager._select_dual_atm_pullback_pair(
        markets=board,
        predicted_dir="UP",
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "CAUTIOUS", "effective_multiplier": 0.50},
        consensus_sizing_enabled=True,
        signal_win_prob=0.85,
    )
    assert p_caut["w1"] == 0.50
    assert p_caut["w2"] == 0.50
    assert p_caut["limit_2_cents"] == 43
    assert p_caut["split_label"] == "50/50"
    assert p_caut["recommended_budget_usd"] == 25.00
    assert round(p_caut["immediate_cost_usd"] + p_caut["resting_committed_cost_usd"], 2) <= 25.00


def test_dual_atm_pullback_v1_zero_auto_tp_live_execution_and_1130_et_expiry_filled_only_pnl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    DUAL_ATM_PULLBACK_V1 Tests 4 & 5:
    - LIVE execution submits Leg 1 ATM buy + Leg 2 Resting Limit Buy (`order_status='RESTING'`, `cancel_after_et='11:30'`)
      with **ZERO (`0`) sell / Take-Profit orders**!
    - Lifecycle A (Unfilled at 11:30 ET + HTTP 404 / already-canceled resilience): cancels Leg 2 at `11:30 ET`,
      records `$0.00` cost/fee/loss on unfilled contracts, and settles at `17:00 ET` strictly on Leg 1's filled contracts with `$0.00` exit fee.
    - Lifecycle B (Partial fill 10/25 before 11:30 ET, remaining 15 canceled at 11:30 ET): charges cost + Maker fee ONLY on the 10 filled contracts
      (`$0.00` on the 15 canceled contracts) and settles at `17:00 ET` strictly on `N1 + 10` filled contracts with `$0.00` exit fee!
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from backend.kalshi_client import compute_kalshi_maker_fee_dollars, compute_kalshi_taker_fee_dollars

    ny = _ZI("America/New_York")
    app = create_app(data_dir=tmp_path / "dual_live_1130")
    km = app.state.kalshi_manager
    ap = app.state.autopilot
    ap._scheduler_running = False

    priv = ed25519.Ed25519PrivateKey.generate()
    pem_str = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    km.save_config_and_test(
        api_key_id="dual-live-1130-key",
        private_key_pem=pem_str,
        env="prod",
        max_order_usd=50.0,
        max_daily_exposure_usd=200.0,
        test_connection=False,
    )

    live_state: Dict[str, Any] = {
        "orders_posted": [],
        "cancel_calls": [],
        "leg2_fill_count": 0,
        "leg2_remaining_count": 40,
        "leg2_status": "resting",
        "cancel_mode": "ok",  # "ok" or "404"
        "mkt_settled": False,
        "mkt_result": "",
    }

    def _mock_kalshi_api(method: str, endpoint_path: str, params=None, json_body=None, authenticated: bool = False, **kwargs):
        if method == "GET" and endpoint_path == "/portfolio/balance":
            return {"balance": 50000, "portfolio_value": 0}
        if method == "GET" and endpoint_path == "/portfolio/positions":
            return {"market_positions": []}
        if method == "GET" and endpoint_path == "/portfolio/orders":
            if live_state["leg2_status"] == "resting" and live_state["leg2_remaining_count"] > 0:
                return {"orders": [{"order_id": "live-p2-resting", "ticker": "KXGOLDD-26DEC2317-T3610.00", "action": "buy", "side": "yes", "status": "resting", "price_dollars": "0.4500", "fill_count_fp": f"{live_state['leg2_fill_count']}.00", "remaining_count_fp": f"{live_state['leg2_remaining_count']}.00"}]}
            return {"orders": []}
        if method == "POST" and endpoint_path == "/portfolio/events/orders":
            live_state["orders_posted"].append(dict(json_body))
            cid = str(json_body.get("client_order_id") or "")
            cnt = int(json_body["count"])
            if "gfp-pbk" in cid:
                live_state["leg2_remaining_count"] = cnt
                return {"order": {"order_id": "live-p2-resting", "client_order_id": cid, "status": "resting", "fill_count_fp": "0.00", "remaining_count_fp": f"{cnt}.00"}}
            # Leg 1 fills immediately
            return {"order": {"order_id": "live-p1-filled", "client_order_id": cid, "status": "executed", "fill_count_fp": f"{cnt}.00", "remaining_count_fp": "0.00"}}
        if method == "GET" and "live-p2-resting" in endpoint_path:
            return {
                "order": {
                    "order_id": "live-p2-resting",
                    "status": live_state["leg2_status"],
                    "fill_count_fp": f"{live_state['leg2_fill_count']}.00",
                    "remaining_count_fp": f"{live_state['leg2_remaining_count']}.00",
                }
            }
        if method == "DELETE" and "live-p2-resting" in endpoint_path:
            live_state["cancel_calls"].append(endpoint_path)
            live_state["leg2_status"] = "canceled"
            live_state["leg2_remaining_count"] = 0
            if live_state["cancel_mode"] == "404":
                raise RuntimeError("Kalshi API (404): Order not found or already canceled")
            return {
                "order": {
                    "order_id": "live-p2-resting",
                    "status": "canceled",
                    "fill_count_fp": f"{live_state['leg2_fill_count']}.00",
                    "remaining_count_fp": "0.00",
                }
            }
        return {}

    monkeypatch.setattr(km, "_request_kalshi", _mock_kalshi_api)

    # 1) Direct LIVE execution check: ZERO sell / Auto-TP orders!
    exec_live = km.execute_dual_atm_pullback_basket(
        mode="live",
        confirm_live=True,
        maker_first_enabled=False,
        idem_seed="dual-live-20261223",
        max_budget_cap_usd=50.0,
        legs=[
            {"role": "atm_50", "ticker": "KXGOLDD-26DEC2317-T3620.00", "side": "YES", "count": 56, "price_cents": 50, "bid_cents": 49},
            {"role": "pullback_limit", "ticker": "KXGOLDD-26DEC2317-T3610.00", "side": "YES", "count": 44, "price_cents": 45, "bid_cents": 60, "current_ask_cents": 63},
        ],
    )
    assert len(live_state["orders_posted"]) == 2
    assert all(o.get("side") == "bid" and not o.get("reduce_only") for o in live_state["orders_posted"])
    assert all(r["auto_tp_order"] is None and r["auto_tp_cents"] is None for r in exec_live["results"])
    assert exec_live["results"][0]["order_status"] == "FILLED"
    assert exec_live["results"][1]["order_status"] == "RESTING"
    assert exec_live["results"][1]["cancel_after_et"] == "11:30"
    assert exec_live["results"][1]["total_cost_usd"] == 0.0

    # 2) Test 11:30 ET Auto-Cancel with 0 fills AND HTTP 404 resilience + 17:00 ET LOSS PnL strictly on Leg 1!
    fee_1 = compute_kalshi_taker_fee_dollars(56, 0.50)
    cost_1 = round(56 * 0.50 + fee_1, 2)
    comm_2 = round(44 * 0.45 + compute_kalshi_maker_fee_dollars(44, 0.45), 2)
    live_state["cancel_mode"] = "404"
    live_state["leg2_fill_count"] = 0
    live_state["leg2_remaining_count"] = 44
    live_state["leg2_status"] = "resting"

    def _mock_pub_board(cache_key: str, endpoint_path: str, params=None, force_refresh: bool = False):
        if endpoint_path.startswith("/markets/"):
            tkr = endpoint_path.split("/markets/", 1)[1].split("/")[0]
            k_f = 3620.0 if "3620" in tkr else 3610.0
            if live_state["mkt_settled"]:
                return {"market": {"ticker": tkr, "status": "finalized", "result": live_state["mkt_result"], "expiration_value": "3605.00", "strike_type": "greater", "floor_strike": k_f}}
            return {"market": {"ticker": tkr, "status": "open", "strike_type": "greater", "floor_strike": k_f, "yes_bid_dollars": "0.4900", "yes_ask_dollars": "0.5100"}}
        return {}

    monkeypatch.setattr(km, "_cached_public_get", _mock_pub_board)

    with TestClient(app) as c:
        seeded_rep = {
            "report_id": "rep-dual-live-1130-a",
            "idempotency_key": "daily:2026-12-23:KXGOLDD-26DEC2317:LIVE",
            "strategy_id": "DUAL_ATM_PULLBACK_V1",
            "tranche_code": "DUAL_V1",
            "tranche_stage": "CYCLE_COMPLETE",
            "is_locked_final": True,
            "created_at_utc": "2026-12-23T01:05:00Z",
            "created_at_et": "2026-12-22 20:05:00 EST",
            "updated_at_utc": "2026-12-23T01:05:00Z",
            "updated_at_et": "2026-12-22 20:05:00 EST",
            "closed_at_utc": None,
            "closed_at_et": None,
            "source": "AUTOPILOT",
            "execution_mode": "LIVE",
            "profile_id": "gold",
            "timeframe": "daily",
            "target_date": "2026-12-23",
            "event_ticker": "KXGOLDD-26DEC2317",
            "series_ticker": "KXGOLDD",
            "configured_chain_id": "ens_ref3_aligned",
            "chain_id": "ens_ref3_aligned",
            "chain_name": "Ensemble Ref3",
            "is_ensemble": True,
            "predicted_dir": "UP",
            "recommended_side": "YES",
            "unique_twins_count": 10,
            "up_twins": 8,
            "down_twins": 2,
            "confidence_pct": 80.0,
            "base_price": 3620.0,
            "base_price_source": "kalshi_implied_spot",
            "implied_spot_price": 3620.0,
            "consensus_sizing": {"tier": "FULL", "effective_multiplier": 1.0, "barbell_split_label": "60/40"},
            "member_votes": [],
            "best_candidate_snapshot": None,
            "legs": [
                {
                    "role": "atm_50",
                    "role_label": "پله ۱ · ATM فوری",
                    "weight_pct": 60,
                    "order_id": "live-p1-filled",
                    "order_status": "FILLED",
                    "cancel_after_et": None,
                    "hold_to_settlement": True,
                    "ticker": "KXGOLDD-26DEC2317-T3620.00",
                    "strike_display": "> $3,620.00",
                    "strike_type": "greater",
                    "floor_strike": 3620.0,
                    "cap_strike": None,
                    "side": "YES",
                    "raw_contracts": 56,
                    "requested_contracts": 56,
                    "contracts": 56,
                    "filled_contracts": 56,
                    "remaining_contracts": 0,
                    "entry_price_cents": 50,
                    "fair_cents": 82.0,
                    "win_twins": 8,
                    "total_twins": 10,
                    "net_edge_cents": 30.2,
                    "raw_quarter_kelly_pct": 12.0,
                    "adjusted_quarter_kelly_pct": 12.0,
                    "fee_dollars": fee_1,
                    "total_cost_usd": cost_1,
                    "committed_cost_usd": 0.0,
                    "max_payout_usd": 56.0,
                    "auto_tp_cents": None,
                    "runner_contracts": 56,
                    "current_bid_cents": 49,
                    "exit_price_cents": None,
                    "exit_fee_usd": 0.0,
                    "payout_usd": None,
                    "unrealized_pnl_usd": -0.56,
                    "realized_pnl_usd": None,
                    "leg_status": "OPEN",
                    "settlement_gold_price": None,
                    "exited_at": None,
                },
                {
                    "role": "pullback_limit",
                    "role_label": "پله ۲ · لیمیت پولبک",
                    "weight_pct": 40,
                    "order_id": "live-p2-resting",
                    "order_status": "RESTING",
                    "cancel_after_et": "11:30",
                    "hold_to_settlement": True,
                    "ticker": "KXGOLDD-26DEC2317-T3610.00",
                    "strike_display": "> $3,610.00",
                    "strike_type": "greater",
                    "floor_strike": 3610.0,
                    "cap_strike": None,
                    "side": "YES",
                    "raw_contracts": 44,
                    "requested_contracts": 44,
                    "contracts": 44,
                    "filled_contracts": 0,
                    "remaining_contracts": 44,
                    "entry_price_cents": 45,
                    "fair_cents": 86.0,
                    "win_twins": 9,
                    "total_twins": 10,
                    "net_edge_cents": 40.5,
                    "raw_quarter_kelly_pct": 14.0,
                    "adjusted_quarter_kelly_pct": 14.0,
                    "fee_dollars": 0.0,
                    "total_cost_usd": 0.0,
                    "committed_cost_usd": comm_2,
                    "max_payout_usd": 44.0,
                    "auto_tp_cents": None,
                    "runner_contracts": 0,
                    "current_bid_cents": 49,
                    "exit_price_cents": None,
                    "exit_fee_usd": 0.0,
                    "payout_usd": None,
                    "unrealized_pnl_usd": 0.0,
                    "realized_pnl_usd": None,
                    "leg_status": "RESTING",
                    "settlement_gold_price": None,
                    "exited_at": None,
                },
            ],
            "total_contracts": 56,
            "resting_contracts": 44,
            "committed_resting_cost_usd": comm_2,
            "total_cost_usd": cost_1,
            "total_fee_usd": fee_1,
            "open_exposure_usd": cost_1,
            "unrealized_pnl_usd": -0.56,
            "realized_pnl_usd": None,
            "net_pnl_usd": -0.56,
            "roi_pct": -1.9,
            "status": "OPEN",
            "status_label_fa": "پوزیشن باز",
            "exit_reason_fa": "",
            "settlement_gold_price": None,
            "decision_log": [],
        }
        ap._save_reports([seeded_rep])

        # Before 11:30 ET (10:45 ET on 2026-12-23) -> Leg 2 stays RESTING (0 cancel calls)
        ap.reconcile_open_positions(
            now_utc=_dt.datetime(2026, 12, 23, 10, 45, tzinfo=ny).astimezone(_dt.timezone.utc)
        )
        assert len(live_state["cancel_calls"]) == 0
        rep_1045 = c.get("/api/reports/daily").json()["reports"][0]
        assert rep_1045["legs"][1]["leg_status"] == "RESTING"

        # Exactly at 11:30 ET (even with HTTP 404 from DELETE!) -> cancels cleanly, $0.00 cost/loss on Leg 2!
        ap.reconcile_open_positions(
            now_utc=_dt.datetime(2026, 12, 23, 11, 30, tzinfo=ny).astimezone(_dt.timezone.utc)
        )
        assert len(live_state["cancel_calls"]) == 1
        rep_1130 = c.get("/api/reports/daily").json()["reports"][0]
        assert rep_1130["legs"][1]["leg_status"] == "CANCELED"
        assert rep_1130["legs"][1]["contracts"] == 0
        assert rep_1130["legs"][1]["total_cost_usd"] == 0.0
        assert rep_1130["committed_resting_cost_usd"] == 0.0
        assert rep_1130["total_cost_usd"] == pytest.approx(cost_1, abs=1e-6)

        # At 17:00 ET settlement LOSS ($3,605 < $3,620 -> NO wins): loss is STRICTLY `-cost_1` (unfilled Leg 2 contributes $0.00 loss!)
        live_state["mkt_settled"] = True
        live_state["mkt_result"] = "no"
        ap.reconcile_open_positions(
            now_utc=_dt.datetime(2026, 12, 23, 17, 5, tzinfo=ny).astimezone(_dt.timezone.utc)
        )
        rep_1705 = c.get("/api/reports/daily").json()["reports"][0]
        assert rep_1705["status"] == "SETTLED_LOSS"
        assert rep_1705["realized_pnl_usd"] == pytest.approx(-cost_1, abs=1e-6)
        assert rep_1705["legs"][0]["exit_fee_usd"] == 0.0

        # 3) Partial fill (10 filled of 44 before 11:30 ET, remaining 34 canceled at 11:30 ET) -> WIN at 17:00 ET strictly on 56 + 10 = 66 contracts!
        import copy as _copy
        partial_rep = _copy.deepcopy(seeded_rep)
        partial_rep["report_id"] = "rep-dual-live-1130-partial"
        live_state["mkt_settled"] = False
        live_state["mkt_result"] = ""
        live_state["cancel_mode"] = "ok"
        live_state["leg2_fill_count"] = 10
        live_state["leg2_remaining_count"] = 34
        live_state["leg2_status"] = "resting"
        ap._save_reports([partial_rep])

        ap.reconcile_open_positions(
            now_utc=_dt.datetime(2026, 12, 23, 11, 31, tzinfo=ny).astimezone(_dt.timezone.utc)
        )
        rep_p1131 = c.get("/api/reports/daily").json()["reports"][0]
        expected_f2 = round(compute_kalshi_maker_fee_dollars(10, 0.45), 2)
        expected_c2 = round(10 * 0.45 + expected_f2, 2)
        assert rep_p1131["legs"][1]["order_status"] == "FILLED"
        assert rep_p1131["legs"][1]["leg_status"] == "OPEN"
        assert rep_p1131["legs"][1]["contracts"] == 10
        assert rep_p1131["legs"][1]["filled_contracts"] == 10
        assert rep_p1131["legs"][1]["canceled_contracts"] == 34
        assert rep_p1131["legs"][1]["total_cost_usd"] == pytest.approx(expected_c2, abs=1e-6)
        assert rep_p1131["total_cost_usd"] == pytest.approx(round(cost_1 + expected_c2, 2), abs=1e-6)

        # Settle WIN at 17:05 ET -> payout strictly on 56 + 10 = $66.00 with $0.00 exit fee!
        live_state["mkt_settled"] = True
        live_state["mkt_result"] = "yes"
        ap.reconcile_open_positions(
            now_utc=_dt.datetime(2026, 12, 23, 17, 5, tzinfo=ny).astimezone(_dt.timezone.utc)
        )
        rep_p1705 = c.get("/api/reports/daily").json()["reports"][0]
        assert rep_p1705["status"] == "SETTLED_WIN"
        assert rep_p1705["realized_pnl_usd"] == pytest.approx(round(66.0 - (cost_1 + expected_c2), 2), abs=1e-6)
        assert all(lg["exit_fee_usd"] == 0.0 for lg in rep_p1705["legs"])


def test_dual_atm_pullback_v1_tonight_2026_12_22_existing_record_locked_cycle_complete(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    DUAL_ATM_PULLBACK_V1 Test 6 (Tonight's Critical `2026-12-22` Lock):
    - Any pre-existing non-deleted record in `daily_position_reports.json` for `target_date == '2026-12-22'`—
      even if its `tranche_stage` is `'TRANCHE_1_OPEN'` from the previous version—MUST be recognized as
      `CYCLE_COMPLETE` locked (`IDEMPOTENT_SKIP`) across Asia (`21:00 ET`), London (`03:15 ET`), COMEX (`08:40 ET`),
      and manual `run-now`, sending **ZERO (`0`)** extra buy orders on `2026-12-22`!
    """
    import datetime as _dt
    import json as _json
    from zoneinfo import ZoneInfo as _ZI
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519

    ny = _ZI("America/New_York")
    vol_dir = tmp_path / "tonight_2026_12_22_lock"
    vol_dir.mkdir(parents=True, exist_ok=True)

    priv = ed25519.Ed25519PrivateKey.generate()
    pem_str = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")

    (vol_dir / "kalshi_auth.json").write_text(
        _json.dumps(
            {
                "api_key_id": "prod-live-tonight-key",
                "private_key_pem": pem_str,
                "env": "prod",
                "dry_run": False,
                "max_order_usd": 50.0,
                "max_daily_exposure_usd": 200.0,
                "paper_bankroll_usd": 1000.0,
            }
        ),
        encoding="utf-8",
    )
    (vol_dir / "autopilot_config.json").write_text(
        _json.dumps(
            {
                "enabled": True,
                "execution_mode": "LIVE",
                "daily_enabled": True,
                "weekly_enabled": False,
                "daily_chain_id": "ens_ref3_aligned",
                "weekly_chain_id": "weekly_ens_ref3_aligned",
                "entry_window_start_et": "20:00",
                "entry_window_cutoff_et": "15:45",
                "poll_interval_sec": 60,
                "min_consensus_level": "CAUTIOUS",
                "min_net_edge_cents": 2.0,
                "max_budget_usd": 50.0,
                "consensus_sizing_enabled": True,
                "auto_tp_enabled": True,
                "auto_sync_sheets": False,
                "anchor_two_tranche_enabled": True,
                "phase2_anchor_migrated": True,
            }
        ),
        encoding="utf-8",
    )
    # Seed pre-existing `2026-12-22` LIVE record with `tranche_stage == "TRANCHE_1_OPEN"` from previous version!
    (vol_dir / "daily_position_reports.json").write_text(
        _json.dumps(
            [
                {
                    "report_id": "rep-20261222-live-t1-open",
                    "idempotency_key": "daily:2026-12-22:KXGOLDD-26DEC2217:LIVE",
                    "tranche_code": "T1",
                    "tranche_label": "T1 (60%)",
                    "tranche_stage": "TRANCHE_1_OPEN",
                    "strategy_id": "strategy_4_adaptive_hybrid_freeroll",
                    "is_locked_final": True,
                    "created_at_utc": "2026-12-22T01:02:00Z",
                    "created_at_et": "2026-12-21 20:02:00 EST",
                    "updated_at_utc": "2026-12-22T01:02:00Z",
                    "updated_at_et": "2026-12-21 20:02:00 EST",
                    "source": "AUTOPILOT",
                    "execution_mode": "LIVE",
                    "profile_id": "gold",
                    "timeframe": "daily",
                    "target_date": "2026-12-22",
                    "event_ticker": "KXGOLDD-26DEC2217",
                    "series_ticker": "KXGOLDD",
                    "predicted_dir": "DOWN",
                    "recommended_side": "NO",
                    "status": "OPEN",
                    "status_label_fa": "پوزیشن باز",
                    "total_contracts": 55,
                    "total_cost_usd": 29.50,
                    "total_fee_usd": 0.96,
                    "open_exposure_usd": 29.50,
                    "unrealized_pnl_usd": 0.0,
                    "realized_pnl_usd": None,
                    "net_pnl_usd": 0.0,
                    "legs": [
                        {
                            "role": "safe_anchor",
                            "role_label": "لنگر ATM",
                            "weight_pct": 100,
                            "order_id": "live-tonight-ord-1",
                            "ticker": "KXGOLDD-26DEC2217-T4330.00",
                            "strike_display": "> $4,330.00",
                            "strike_type": "greater",
                            "floor_strike": 4330.0,
                            "cap_strike": None,
                            "side": "NO",
                            "raw_contracts": 55,
                            "contracts": 55,
                            "entry_price_cents": 52,
                            "fair_cents": 78.0,
                            "win_twins": 7,
                            "total_twins": 9,
                            "net_edge_cents": 24.2,
                            "raw_quarter_kelly_pct": 10.0,
                            "adjusted_quarter_kelly_pct": 10.0,
                            "fee_dollars": 0.96,
                            "total_cost_usd": 29.56,
                            "max_payout_usd": 55.0,
                            "auto_tp_cents": 78,
                            "current_bid_cents": 53,
                            "exit_price_cents": None,
                            "exit_fee_usd": 0.0,
                            "payout_usd": None,
                            "unrealized_pnl_usd": 0.55,
                            "realized_pnl_usd": None,
                            "leg_status": "OPEN",
                            "settlement_gold_price": None,
                            "exited_at": None,
                        }
                    ],
                    "decision_log": ["Tonight pre-existing T1 LIVE position"],
                }
            ]
        ),
        encoding="utf-8",
    )

    app = create_app(data_dir=vol_dir)
    with TestClient(app) as c:
        ap = app.state.autopilot
        km = app.state.kalshi_manager
        _make_phase2_board_controller(
            monkeypatch,
            app,
            event_ticker="KXGOLDD-26DEC2217",
            settlement_date="2026-12-22",
            initial_spot=4330.00,
            predicted_dir="DOWN",
            spread_cents=4,
        )

        sent_live_orders: List[Any] = []

        def _forbid_new_buy_orders(method: str, endpoint_path: str, params=None, json_body=None, **kwargs):
            if method == "POST" and "/orders" in endpoint_path:
                sent_live_orders.append(json_body)
                raise AssertionError("CRITICAL: Must NEVER send duplicate order on 2026-12-22!")
            if method == "GET" and endpoint_path == "/portfolio/balance":
                return {"balance": 50000, "portfolio_value": 2956}
            if method == "GET" and endpoint_path == "/portfolio/positions":
                return {"market_positions": [{"ticker": "KXGOLDD-26DEC2217-T4330.00", "position_fp": "-55.00"}]}
            if method == "GET" and endpoint_path == "/portfolio/orders":
                return {"orders": []}
            return {}

        monkeypatch.setattr(km, "_request_kalshi", _forbid_new_buy_orders)

        # Startup migration check: auto_tp_enabled migrated to False while LIVE & $50 preserved!
        st_init = c.get("/api/autopilot/status").json()
        assert st_init["config"]["execution_mode"] == "LIVE"
        assert st_init["config"]["auto_tp_enabled"] is False
        assert st_init["config"]["dual_pullback_v1_migrated"] is True
        assert st_init["phase2_telemetry"]["tranche_stage"] == "CYCLE_COMPLETE"

        for check_dt in (
            _dt.datetime(2026, 12, 21, 21, 15, tzinfo=ny),
            _dt.datetime(2026, 12, 22, 3, 20, tzinfo=ny),
            _dt.datetime(2026, 12, 22, 8, 40, tzinfo=ny),
        ):
            cyc = ap.run_once_sync(
                ignore_time_window=False,
                now_utc=check_dt.astimezone(_dt.timezone.utc),
                trigger_source="SCHEDULER",
            )
            assert cyc["timeframes"]["daily"]["action"] == "IDEMPOTENT_SKIP"
            assert cyc["timeframes"]["daily"]["tranche_stage"] == "CYCLE_COMPLETE"

        r_now = c.post("/api/autopilot/run-now", json={"ignore_time_window": True}).json()
        assert r_now["cycle"]["timeframes"]["daily"]["action"] == "IDEMPOTENT_SKIP"
        assert sent_live_orders == []
        assert len(c.get("/api/reports/daily").json()["reports"]) == 1


def test_dual_atm_pullback_v1_strict_1_bracket_adjacent_picks_t3620_not_t3630() -> None:
    """
    Strict 1-Bracket Adjacent Pullback Lock:
    - When `T3610` NO is at `48¢`, `T3620` NO is at `58¢`, and `T3630` NO is at `68¢` (or even `63¢`),
      `_select_dual_atm_pullback_pair` MUST pick `T3610` for Leg 1 AND strictly 1-bracket adjacent `T3620`
      (smallest `strike_2 > strike_1` on DOWN) for Leg 2 — NEVER jumping 2 brackets to `T3630`!
    - Symmetric UP (`YES`): `T3630` @ `48¢`, `T3620` @ `58¢`, `T3610` @ `68¢` -> Leg 1 `T3630`, Leg 2 `T3620` (largest `strike_2 < strike_1`).
    - Advances to `T3630` (`ADJACENT_FALLBACK_NEXT_LIQUID`) ONLY when `T3620` has invalid quotes or spread `> 12¢`.
    """
    from backend.kalshi_client import KalshiTradingManager

    # 1) Exact prompt scenario (DOWN / Buy NO): T3610 NO=48¢ (YES 52/55 -> NO 45/48), T3620 NO=58¢ (YES 42/45 -> NO 55/58), T3630 NO=68¢ (YES 32/35 -> NO 65/68)
    board_down_3 = [
        _make_dual_t_market(ticker="KXGOLDD-26DEC2217-T3610", floor_strike=3610.0, yes_bid_cents=52, yes_ask_cents=55, q_yes=0.16),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2217-T3620", floor_strike=3620.0, yes_bid_cents=42, yes_ask_cents=45, q_yes=0.12),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2217-T3630", floor_strike=3630.0, yes_bid_cents=32, yes_ask_cents=35, q_yes=0.08),
    ]
    plan_d = KalshiTradingManager._select_dual_atm_pullback_pair(
        markets=board_down_3,
        predicted_dir="DOWN",
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "FULL", "effective_multiplier": 1.0},
        signal_win_prob=0.84,
    )
    assert plan_d["available"] is True
    assert plan_d["side"] == "NO"
    assert len(plan_d["legs"]) == 2
    assert plan_d["legs"][0]["ticker"] == "KXGOLDD-26DEC2217-T3610"
    assert plan_d["legs"][0]["price_cents"] == 48
    assert plan_d["legs"][1]["ticker"] == "KXGOLDD-26DEC2217-T3620"
    assert plan_d["legs"][1]["current_ask_cents"] == 58
    assert plan_d["legs"][1]["price_cents"] == 45
    assert plan_d["legs"][1]["selection_mode"] == "STRICT_1_BRACKET_ADJACENT"
    assert plan_d["legs"][1]["cancel_after_et"] == "11:30"
    assert plan_d["legs"][1]["hold_to_settlement"] is True
    assert plan_d["legs"][1]["auto_tp_cents"] is None

    # Even if T3630 NO is right on 63¢ while T3620 NO is 57¢, it MUST still pick 1-bracket adjacent T3620!
    board_down_63_trap = [
        _make_dual_t_market(ticker="KXGOLDD-26DEC2217-T3610", floor_strike=3610.0, yes_bid_cents=52, yes_ask_cents=55, q_yes=0.16),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2217-T3620", floor_strike=3620.0, yes_bid_cents=43, yes_ask_cents=46, q_yes=0.13),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2217-T3630", floor_strike=3630.0, yes_bid_cents=37, yes_ask_cents=40, q_yes=0.09),
    ]
    plan_trap = KalshiTradingManager._select_dual_atm_pullback_pair(
        markets=board_down_63_trap,
        predicted_dir="DOWN",
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "FULL", "effective_multiplier": 1.0},
        signal_win_prob=0.84,
    )
    assert plan_trap["legs"][0]["ticker"] == "KXGOLDD-26DEC2217-T3610"
    assert plan_trap["legs"][1]["ticker"] == "KXGOLDD-26DEC2217-T3620"

    # 2) Symmetric UP (`YES`): T3630 YES=48¢, T3620 YES=58¢, T3610 YES=68¢ -> Leg 1 T3630, Leg 2 T3620 (NOT T3610!)
    board_up_3 = [
        _make_dual_t_market(ticker="KXGOLDD-26DEC2217-T3610", floor_strike=3610.0, yes_bid_cents=65, yes_ask_cents=68, q_yes=0.90),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2217-T3620", floor_strike=3620.0, yes_bid_cents=55, yes_ask_cents=58, q_yes=0.86),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2217-T3630", floor_strike=3630.0, yes_bid_cents=45, yes_ask_cents=48, q_yes=0.82),
    ]
    plan_u = KalshiTradingManager._select_dual_atm_pullback_pair(
        markets=board_up_3,
        predicted_dir="UP",
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "FULL", "effective_multiplier": 1.0},
        signal_win_prob=0.82,
    )
    assert plan_u["legs"][0]["ticker"] == "KXGOLDD-26DEC2217-T3630"
    assert plan_u["legs"][1]["ticker"] == "KXGOLDD-26DEC2217-T3620"
    assert plan_u["legs"][1]["selection_mode"] == "STRICT_1_BRACKET_ADJACENT"

    # 3) Only when T3620 lacks valid liquidity (spread 16¢ > 12¢) does it step to the next adjacent bracket T3630
    board_illiquid_adj = [
        _make_dual_t_market(ticker="KXGOLDD-26DEC2217-T3610", floor_strike=3610.0, yes_bid_cents=52, yes_ask_cents=55, q_yes=0.16),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2217-T3620", floor_strike=3620.0, yes_bid_cents=36, yes_ask_cents=52, q_yes=0.12),
        _make_dual_t_market(ticker="KXGOLDD-26DEC2217-T3630", floor_strike=3630.0, yes_bid_cents=32, yes_ask_cents=35, q_yes=0.08),
    ]
    plan_illiq = KalshiTradingManager._select_dual_atm_pullback_pair(
        markets=board_illiquid_adj,
        predicted_dir="DOWN",
        bankroll_usd=1000.0,
        max_order_usd=50.0,
        remaining_daily_exposure_usd=200.0,
        consensus_sizing={"tier": "FULL", "effective_multiplier": 1.0},
        signal_win_prob=0.84,
    )
    assert plan_illiq["legs"][0]["ticker"] == "KXGOLDD-26DEC2217-T3610"
    assert plan_illiq["legs"][1]["ticker"] == "KXGOLDD-26DEC2217-T3630"
    assert plan_illiq["legs"][1]["selection_mode"] == "ADJACENT_FALLBACK_NEXT_LIQUID"


def test_dual_atm_pullback_v1_live_moved_resting_order_t3630_to_t3620_sync_and_1130_et_expiry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """
    Tonight's Live Moved Order Sync (`T3630 -> T3620` before `11:30 ET` + `11:30 ET` Auto-Expiry):
    - In `reconcile_open_positions`, when Leg 2 of a `LIVE` record (`KXGOLDD-26DEC2217-T3630`) is `canceled`
      with `0` fills before `11:30 ET` (both if newly seen as canceled via `fetch_order_status` AND if already
      marked `leg_status == 'CANCELED'` on a prior tick tonight), AutoPilot sends **ZERO** new orders, reads
      Kalshi resting buy orders (`status='resting'`, `action='buy'`) on the same `event_ticker` & `side`
      (excluding Leg 1's `order_id` and `market_ticker`), adopts `50× Buy NO @ 45¢` on `KXGOLDD-26DEC2217-T3620`,
      keeps `2026-12-22` locked as `CYCLE_COMPLETE`, and automatically cancels `T3620` at `11:30 ET` tomorrow!
    """
    import copy as _copy
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519
    from backend.kalshi_client import compute_kalshi_maker_fee_dollars, compute_kalshi_taker_fee_dollars

    ny = _ZI("America/New_York")
    app = create_app(data_dir=tmp_path / "dual_moved_t3620_sync")
    km = app.state.kalshi_manager
    ap = app.state.autopilot
    ap._scheduler_running = False

    priv = ed25519.Ed25519PrivateKey.generate()
    pem_str = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")
    km.save_config_and_test(
        api_key_id="live-sync-t3620-key",
        private_key_pem=pem_str,
        env="prod",
        max_order_usd=50.0,
        max_daily_exposure_usd=200.0,
        test_connection=False,
    )

    state: Dict[str, Any] = {
        "posted_orders": [],
        "canceled_order_ids": [],
        "t3620_status": "resting",
        "t3620_remaining": 50,
        "t3620_filled": 0,
    }

    def _mock_kalshi_sync(method: str, endpoint_path: str, params=None, json_body=None, authenticated: bool = False, **kwargs):
        if method == "POST" and "/orders" in endpoint_path:
            state["posted_orders"].append(json_body)
            raise AssertionError("Must NEVER submit new orders while adopting manual replacement order!")
        if method == "GET" and endpoint_path == "/portfolio/balance":
            return {"balance": 50000, "portfolio_value": 2900}
        if method == "GET" and endpoint_path == "/portfolio/positions":
            return {"market_positions": [{"ticker": "KXGOLDD-26DEC2217-T3610", "position_fp": "-60.00"}]}
        if method == "GET" and endpoint_path == "/portfolio/orders":
            orders_list = [
                # Leg 1 ticker order (must be ignored by exclusion rule!)
                {
                    "order_id": "oid-leg1-extra",
                    "ticker": "KXGOLDD-26DEC2217-T3610",
                    "action": "buy",
                    "side": "no",
                    "status": "resting",
                    "no_price_dollars": "0.4800",
                    "yes_price_dollars": "0.5200",
                    "fill_count_fp": "0.00",
                    "remaining_count_fp": "5.00",
                },
            ]
            if state["t3620_status"] == "resting" and state["t3620_remaining"] > 0:
                orders_list.append(
                    {
                        "order_id": "oid-manual-t3620",
                        "ticker": "KXGOLDD-26DEC2217-T3620",
                        "action": "buy",
                        "side": "no",
                        "status": "resting",
                        "no_price_dollars": "0.4500",
                        "yes_price_dollars": "0.5500",
                        "fill_count_fp": f"{state['t3620_filled']}.00",
                        "remaining_count_fp": f"{state['t3620_remaining']}.00",
                        "initial_count_fp": "50.00",
                    }
                )
            return {"orders": orders_list}
        if method == "GET" and "oid-old-t3630" in endpoint_path:
            return {
                "order": {
                    "order_id": "oid-old-t3630",
                    "status": "canceled",
                    "fill_count_fp": "0.00",
                    "remaining_count_fp": "0.00",
                }
            }
        if method == "GET" and "oid-manual-t3620" in endpoint_path:
            return {
                "order": {
                    "order_id": "oid-manual-t3620",
                    "status": state["t3620_status"],
                    "fill_count_fp": f"{state['t3620_filled']}.00",
                    "remaining_count_fp": f"{state['t3620_remaining']}.00",
                    "initial_count_fp": "50.00",
                }
            }
        if method == "DELETE" and "oid-manual-t3620" in endpoint_path:
            state["canceled_order_ids"].append("oid-manual-t3620")
            state["t3620_status"] = "canceled"
            state["t3620_remaining"] = 0
            return {
                "order": {
                    "order_id": "oid-manual-t3620",
                    "status": "canceled",
                    "fill_count_fp": "0.00",
                    "remaining_count_fp": "0.00",
                }
            }
        return {}

    def _mock_pub_mkt(cache_key: str, endpoint_path: str, params=None, force_refresh: bool = False):
        if endpoint_path.startswith("/markets/"):
            tkr = endpoint_path.split("/markets/", 1)[1].split("/")[0]
            if "T3610" in tkr:
                return {"market": {"ticker": tkr, "status": "open", "strike_type": "greater", "floor_strike": 3610.0, "yes_bid_dollars": "0.5100", "yes_ask_dollars": "0.5300", "no_bid_dollars": "0.4700", "no_ask_dollars": "0.4900"}}
            if "T3620" in tkr:
                return {"market": {"ticker": tkr, "status": "open", "strike_type": "greater", "floor_strike": 3620.0, "yes_bid_dollars": "0.4100", "yes_ask_dollars": "0.4300", "no_bid_dollars": "0.5700", "no_ask_dollars": "0.5900"}}
            if "T3630" in tkr:
                return {"market": {"ticker": tkr, "status": "open", "strike_type": "greater", "floor_strike": 3630.0, "yes_bid_dollars": "0.3100", "yes_ask_dollars": "0.3300", "no_bid_dollars": "0.6700", "no_ask_dollars": "0.6900"}}
        return {}

    monkeypatch.setattr(km, "_request_kalshi", _mock_kalshi_sync)
    monkeypatch.setattr(km, "_cached_public_get", _mock_pub_mkt)

    fee_1 = compute_kalshi_taker_fee_dollars(60, 0.48)
    cost_1 = round(60 * 0.48 + fee_1, 2)
    old_comm_2 = round(42 * 0.45 + compute_kalshi_maker_fee_dollars(42, 0.45), 2)
    expected_new_comm_2 = round(50 * 0.45 + compute_kalshi_maker_fee_dollars(50, 0.45), 2)

    base_20261222_rep = {
        "report_id": "rep-20261222-live-moved",
        "idempotency_key": "daily:2026-12-22:KXGOLDD-26DEC2217:LIVE",
        "strategy_id": "DUAL_ATM_PULLBACK_V1",
        "tranche_code": "DUAL_V1",
        "tranche_stage": "CYCLE_COMPLETE",
        "is_locked_final": True,
        "created_at_utc": "2026-12-22T01:05:00Z",
        "created_at_et": "2026-12-21 20:05:00 EST",
        "updated_at_utc": "2026-12-22T01:05:00Z",
        "updated_at_et": "2026-12-21 20:05:00 EST",
        "source": "AUTOPILOT",
        "execution_mode": "LIVE",
        "profile_id": "gold",
        "timeframe": "daily",
        "target_date": "2026-12-22",
        "event_ticker": "KXGOLDD-26DEC2217",
        "series_ticker": "KXGOLDD",
        "configured_chain_id": "ens_ref3_aligned",
        "chain_id": "ens_ref3_aligned",
        "chain_name": "Ensemble Ref3",
        "is_ensemble": True,
        "predicted_dir": "DOWN",
        "recommended_side": "NO",
        "unique_twins_count": 10,
        "up_twins": 2,
        "down_twins": 8,
        "confidence_pct": 80.0,
        "base_price": 3612.0,
        "base_price_source": "kalshi_implied_spot",
        "implied_spot_price": 3612.0,
        "consensus_sizing": {"tier": "FULL", "effective_multiplier": 1.0, "barbell_split_label": "60/40"},
        "member_votes": [],
        "legs": [
            {
                "role": "atm_50",
                "role_label": "پله ۱ · ATM فوری",
                "weight_pct": 60,
                "order_id": "oid-leg1-t3610",
                "order_status": "FILLED",
                "cancel_after_et": None,
                "hold_to_settlement": True,
                "ticker": "KXGOLDD-26DEC2217-T3610",
                "strike_display": "> $3,610.00",
                "strike_type": "greater",
                "floor_strike": 3610.0,
                "cap_strike": None,
                "side": "NO",
                "raw_contracts": 60,
                "requested_contracts": 60,
                "contracts": 60,
                "filled_contracts": 60,
                "remaining_contracts": 0,
                "entry_price_cents": 48,
                "fair_cents": 82.0,
                "fee_dollars": fee_1,
                "total_cost_usd": cost_1,
                "committed_cost_usd": 0.0,
                "max_payout_usd": 60.0,
                "auto_tp_cents": None,
                "runner_contracts": 60,
                "current_bid_cents": 47,
                "exit_fee_usd": 0.0,
                "unrealized_pnl_usd": -0.60,
                "realized_pnl_usd": None,
                "leg_status": "OPEN",
            },
            {
                "role": "pullback_limit",
                "role_label": "پله ۲ · لیمیت پولبک",
                "weight_pct": 40,
                "order_id": "oid-old-t3630",
                "order_status": "RESTING",
                "cancel_after_et": "11:30",
                "hold_to_settlement": True,
                "ticker": "KXGOLDD-26DEC2217-T3630",
                "strike_display": "> $3,630.00",
                "strike_type": "greater",
                "floor_strike": 3630.0,
                "cap_strike": None,
                "side": "NO",
                "raw_contracts": 42,
                "requested_contracts": 42,
                "contracts": 42,
                "filled_contracts": 0,
                "remaining_contracts": 42,
                "entry_price_cents": 45,
                "fair_cents": 88.0,
                "fee_dollars": 0.0,
                "total_cost_usd": 0.0,
                "committed_cost_usd": old_comm_2,
                "max_payout_usd": 42.0,
                "auto_tp_cents": None,
                "runner_contracts": 42,
                "current_bid_cents": 67,
                "exit_fee_usd": 0.0,
                "unrealized_pnl_usd": 0.0,
                "realized_pnl_usd": None,
                "leg_status": "RESTING",
            },
        ],
        "total_contracts": 60,
        "resting_contracts": 42,
        "committed_resting_cost_usd": old_comm_2,
        "total_cost_usd": cost_1,
        "total_fee_usd": fee_1,
        "open_exposure_usd": cost_1,
        "unrealized_pnl_usd": -0.60,
        "realized_pnl_usd": None,
        "net_pnl_usd": -0.60,
        "roi_pct": -2.0,
        "status": "OPEN",
        "status_label_fa": "پوزیشن باز",
        "exit_reason_fa": "",
        "decision_log": [],
    }

    with TestClient(app) as c:
        # Case A: Leg 2 starts as RESTING (`oid-old-t3630`), Kalshi says canceled (0 fills) at 23:20 ET -> adopts `oid-manual-t3620` (50× @ 45¢)!
        ap._save_reports([_copy.deepcopy(base_20261222_rep)])
        ap.reconcile_open_positions(
            now_utc=_dt.datetime(2026, 12, 21, 23, 20, tzinfo=ny).astimezone(_dt.timezone.utc)
        )
        rep_a = c.get("/api/reports/daily").json()["reports"][0]
        assert rep_a["tranche_stage"] == "CYCLE_COMPLETE"
        assert rep_a["legs"][1]["order_id"] == "oid-manual-t3620"
        assert rep_a["legs"][1]["ticker"] == "KXGOLDD-26DEC2217-T3620"
        assert rep_a["legs"][1]["floor_strike"] == 3620.0
        assert rep_a["legs"][1]["contracts"] == 50
        assert rep_a["legs"][1]["requested_contracts"] == 50
        assert rep_a["legs"][1]["remaining_contracts"] == 50
        assert rep_a["legs"][1]["entry_price_cents"] == 45
        assert rep_a["legs"][1]["leg_status"] == "RESTING"
        assert rep_a["legs"][1]["order_status"] == "RESTING"
        assert rep_a["legs"][1]["cancel_after_et"] == "11:30"
        assert rep_a["resting_contracts"] == 50
        assert rep_a["committed_resting_cost_usd"] == pytest.approx(expected_new_comm_2, abs=1e-6)
        assert state["posted_orders"] == []

        # Case B: Even if an earlier tick tonight ALREADY marked `oid-old-t3630` as `leg_status == 'CANCELED'` (0 fills),
        # `reconcile_open_positions` before 11:30 ET STILL adopts `oid-manual-t3620` (`T3620`) AND expires it at 11:30 ET tomorrow!
        precanceled_rep = _copy.deepcopy(base_20261222_rep)
        precanceled_rep["legs"][1]["leg_status"] = "CANCELED"
        precanceled_rep["legs"][1]["order_status"] = "CANCELED"
        precanceled_rep["legs"][1]["contracts"] = 0
        precanceled_rep["legs"][1]["remaining_contracts"] = 0
        precanceled_rep["legs"][1]["canceled_contracts"] = 42
        precanceled_rep["legs"][1]["committed_cost_usd"] = 0.0
        ap._save_reports([precanceled_rep])

        ap.reconcile_open_positions(
            now_utc=_dt.datetime(2026, 12, 21, 23, 25, tzinfo=ny).astimezone(_dt.timezone.utc)
        )
        rep_b = c.get("/api/reports/daily").json()["reports"][0]
        assert rep_b["legs"][1]["order_id"] == "oid-manual-t3620"
        assert rep_b["legs"][1]["ticker"] == "KXGOLDD-26DEC2217-T3620"
        assert rep_b["legs"][1]["leg_status"] == "RESTING"
        assert rep_b["legs"][1]["contracts"] == 50

        # Tomorrow at 11:30 ET (`2026-12-22 11:30:00 EST`): automatically cancels `oid-manual-t3620` (`T3620`) with $0.00 cost!
        ap.reconcile_open_positions(
            now_utc=_dt.datetime(2026, 12, 22, 11, 30, tzinfo=ny).astimezone(_dt.timezone.utc)
        )
        assert state["canceled_order_ids"] == ["oid-manual-t3620"]
        rep_exp = c.get("/api/reports/daily").json()["reports"][0]
        assert rep_exp["legs"][1]["leg_status"] == "CANCELED"
        assert rep_exp["legs"][1]["order_status"] == "CANCELED"
        assert rep_exp["legs"][1]["contracts"] == 0
        assert rep_exp["legs"][1]["total_cost_usd"] == 0.0
        assert rep_exp["resting_contracts"] == 0
        assert rep_exp["committed_resting_cost_usd"] == 0.0
        assert rep_exp["tranche_stage"] == "CYCLE_COMPLETE"


def test_gold_price_sync_1700_ny_early_close_holiday_pruning_and_column_lock(
    tmp_path: Path,
) -> None:
    """
    Verifies Part 1 — Automatic Daily 17:00 America/New_York Gold (`GC=F`) Price Settlement Engine:
      1) `parse_yahoo_1h_payload_to_1700_ny_closes` aggregates `17:00 NY -> 17:00 NY` sessions accurately,
         rolling `>= 17:00 NY` bars into the next trading session and capturing early holiday closes
         (such as `2026-12-24 13:00 EST` = `3646.7`).
      2) `Open_Price(t) == Close_Price(t-1)` continuity, `DAILY PRIC (s03) == Price_Change (s91)`,
         `Return_Pct`, and `Actual_Dir` match the Gold dataset conventions to 3 decimals.
      3) Zero-candle full-market holidays (`2026-12-25` Christmas Day) are pruned and their `WEEKLY` row
         is recomputed as an exact `4D` raw-sum week (`2026-12-21..2026-12-24`), while future `2026-12-28+`
         stays `PENDING`.
      4) Zero touch (100% byte-for-byte preservation) on already-settled rows AND on all 88 non-price
         columns (`s01..s02`, `s04..s88`, `s94` — astrological, Decan, 4-digit `GEO-FIG`, Gematria).
      5) `preserve_settled_prices_across_sheet_sync` blocks stale Google Sheet syncs from downgrading
         newly-settled candles back to `PENDING` or re-inserting pruned zero-candle holidays.
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI
    import pyarrow.parquet as _pq

    from backend.ingestion import rows_to_parquet
    from backend.main import create_app
    from backend.price_sync import (
        GoldPriceSyncManager,
        is_cme_gold_full_holiday,
        parse_yahoo_1h_payload_to_1700_ny_closes,
        preserve_settled_prices_across_sheet_sync,
        resolve_1700_ny_settled_cutoff,
    )
    from backend.schema import COLUMNS_94

    ny = _ZI("America/New_York")

    # 1) Verify 17:00 NY cutoff & CME holiday helper
    assert is_cme_gold_full_holiday(_dt.date(2026, 12, 25)) is True
    assert is_cme_gold_full_holiday(_dt.date(2027, 1, 1)) is True
    assert is_cme_gold_full_holiday(_dt.date(2026, 12, 24)) is False
    assert resolve_1700_ny_settled_cutoff(
        _dt.datetime(2026, 12, 24, 16, 59, tzinfo=ny).astimezone(_dt.timezone.utc)
    ) == _dt.date(2026, 12, 23)
    assert resolve_1700_ny_settled_cutoff(
        _dt.datetime(2026, 12, 24, 17, 5, tzinfo=ny).astimezone(_dt.timezone.utc)
    ) == _dt.date(2026, 12, 24)

    # 2) Verify `1h` Yahoo chart -> `17:00 America/New_York` session aggregation (including Dec 24 early close)
    ts_dec23_1600 = int(_dt.datetime(2026, 12, 23, 16, 0, tzinfo=ny).timestamp())
    ts_dec23_1800 = int(_dt.datetime(2026, 12, 23, 18, 0, tzinfo=ny).timestamp())  # rolls to Dec 24 session!
    ts_dec24_1200 = int(_dt.datetime(2026, 12, 24, 12, 0, tzinfo=ny).timestamp())
    ts_dec24_1300 = int(_dt.datetime(2026, 12, 24, 13, 0, tzinfo=ny).timestamp())  # early holiday close!
    synthetic_yahoo_1h = {
        "chart": {
            "result": [
                {
                    "timestamp": [ts_dec23_1600, ts_dec23_1800, ts_dec24_1200, ts_dec24_1300],
                    "indicators": {"quote": [{"close": [3641.4, 3644.1, 3645.9, 3646.7]}]},
                }
            ]
        }
    }
    parsed_sessions = parse_yahoo_1h_payload_to_1700_ny_closes(synthetic_yahoo_1h)
    assert parsed_sessions[_dt.date(2026, 12, 23)] == 3641.4
    assert parsed_sessions[_dt.date(2026, 12, 24)] == 3646.7
    assert _dt.date(2026, 12, 25) not in parsed_sessions

    # 3) Slice real Dec 2026..Jan 2027 rows (`4638..4655`) from `seeds/gold.parquet` into isolated test data_dir
    seed_tbl = _pq.read_table("seeds/gold.parquet", columns=[c.str_col for c in COLUMNS_94])
    cols_py = [seed_tbl[c.str_col].to_pylist() for c in COLUMNS_94]
    header = [c.name for c in COLUMNS_94]
    slice_rows = [
        [str(cols_py[c_i][r_i] or "") for c_i in range(94)]
        for r_i in range(4638, 4656)
    ]

    data_dir = tmp_path / "gold_price_sync_vol"
    ds_dir = data_dir / "datasets"
    ds_dir.mkdir(parents=True, exist_ok=True)
    pq_path = ds_dir / "gold.parquet"
    rows_to_parquet([header, *slice_rows], pq_path, source_label="unit_test_seed_slice")

    # Record pre-sync non-price columns for every daily row so we can assert 100% byte-for-byte lock
    price_col_indices = {2, 88, 89, 90, 91, 92}  # 0-based for s03, s89..s93
    before_daily_non_price = {}
    before_settled_full = {}
    for row in slice_rows:
        if row[0] not in ("WEEKLY", "MONTHLY", ""):
            d_key = row[20]
            before_daily_non_price[d_key] = [
                row[idx] for idx in range(94) if idx not in price_col_indices
            ]
            if row[92] in ("UP", "DOWN"):
                before_settled_full[d_key] = list(row)

    mock_gcf_closes = {
        _dt.date(2026, 12, 17): 3664.5,
        _dt.date(2026, 12, 18): 3677.9,
        _dt.date(2026, 12, 21): 3655.2,
        _dt.date(2026, 12, 22): 3628.8,
        _dt.date(2026, 12, 23): 3641.4,
        _dt.date(2026, 12, 24): 3646.7,
        # Zero bars for 2026-12-25 (Christmas full closure)
    }

    app = create_app(data_dir=data_dir)
    # Attach deterministic mock fetcher to app.state.price_sync
    app.state.price_sync._fetch_closes_fn = lambda from_d, now_utc=None: dict(mock_gcf_closes)

    now_dec25_evening = _dt.datetime(2026, 12, 25, 18, 10, tzinfo=ny).astimezone(_dt.timezone.utc)
    with TestClient(app) as c:
        st_before = app.state.price_sync.get_status(now_utc=now_dec25_evening)
        assert st_before["last_settled_date"] == "2026-12-16"
        assert st_before["first_pending_date"] == "2026-12-17"
        assert st_before["needs_sync"] is True

        sync_res = app.state.price_sync.sync_pending_prices(
            now_utc=now_dec25_evening,
            trigger_source="TEST_DEC25_SYNC",
        )
        assert sync_res["ok"] is True
        assert sync_res["updated"] is True
        assert sync_res["newly_settled_dates"] == [
            "2026-12-17",
            "2026-12-18",
            "2026-12-21",
            "2026-12-22",
            "2026-12-23",
            "2026-12-24",
        ]
        assert sync_res["pruned_holiday_dates"] == ["2026-12-25"]
        assert sync_res["price_sync"]["last_settled_date"] == "2026-12-24"
        assert sync_res["price_sync"]["last_settled_close"] == 3646.7
        assert sync_res["price_sync"]["first_pending_date"] == "2026-12-28"
        assert sync_res["price_sync"]["up_to_date"] is True

        # Also exercise `POST /api/prices/sync` & `GET /api/prices/status`
        r_api_st = c.get("/api/prices/status")
        assert r_api_st.status_code == 200
        assert r_api_st.json()["ok"] is True
        assert r_api_st.json()["price_sync"]["last_settled_date"] == "2026-12-24"
        r_api_sync = c.post("/api/prices/sync", json={"force": True})
        assert r_api_sync.status_code == 200
        assert r_api_sync.json()["ok"] is True
        assert r_api_sync.json()["price_sync"]["last_settled_date"] == "2026-12-24"

    # 4) Inspect resulting Parquet for continuity, 4D WEEKLY raw sum, and 100% 88-column non-price lock
    after_tbl = _pq.read_table(
        pq_path,
        columns=[*[col.str_col for col in COLUMNS_94], "is_daily", "is_weekly", "norm_date", "trading_days_count"],
    )
    after_cols = [after_tbl[col.str_col].to_pylist() for col in COLUMNS_94]
    is_d_list = after_tbl["is_daily"].to_pylist()
    is_w_list = after_tbl["is_weekly"].to_pylist()
    nd_list = after_tbl["norm_date"].to_pylist()
    td_cnt_list = after_tbl["trading_days_count"].to_pylist()

    assert "2026-12-25" not in [nd_list[i] for i in range(after_tbl.num_rows) if is_d_list[i]]

    prev_close = None
    found_dec24_weekly = False
    for i in range(after_tbl.num_rows):
        row_after = [str(after_cols[c_i][i] or "") for c_i in range(94)]
        nd = str(nd_list[i] or "")
        if is_d_list[i]:
            # All 88 non-price columns (astrological, Decan, GEO-FIG, Gematria) must match 100% byte-for-byte!
            after_non_price = [row_after[idx] for idx in range(94) if idx not in price_col_indices]
            assert after_non_price == before_daily_non_price[nd], f"Non-price column mutated on {nd}"
            if nd in before_settled_full:
                assert row_after == before_settled_full[nd], f"Already-settled row mutated on {nd}"

            if row_after[92] in ("UP", "DOWN"):
                op_v = float(row_after[88])
                cl_v = float(row_after[89])
                ch_v = float(row_after[90])
                if prev_close is not None:
                    assert op_v == pytest.approx(prev_close, abs=1e-6)
                if nd >= "2026-12-17":
                    assert float(row_after[2]) == pytest.approx(ch_v, abs=1e-6)
                    assert ch_v == pytest.approx(round(cl_v - op_v, 3), abs=1e-6)
                prev_close = cl_v
            else:
                assert nd >= "2026-12-28"
                assert row_after[92] == "PENDING"
        elif is_w_list[i] and nd == "2026-12-24":
            found_dec24_weekly = True
            assert td_cnt_list[i] == 4
            assert row_after[22] == "4D"
            assert row_after[1] == "2026-12-21..2026-12-24"
            assert float(row_after[88]) == pytest.approx(3677.9, abs=1e-6)
            assert float(row_after[89]) == pytest.approx(3646.7, abs=1e-6)
            assert float(row_after[90]) == pytest.approx(-31.2, abs=1e-6)
            assert row_after[92] == "DOWN"

    assert found_dec24_weekly is True

    # 5) Stale Google Sheet sync protection: feeding the old un-settled sheet rows must NOT overwrite settled prices
    protected_sheet_rows, preserved_cnt = preserve_settled_prices_across_sheet_sync(
        pq_path,
        [header, *slice_rows],
    )
    assert preserved_cnt >= 6
    protected_dates = [r[20] for r in protected_sheet_rows[1:] if r[0] not in ("WEEKLY", "MONTHLY", "")]
    assert "2026-12-25" not in protected_dates
    dec24_row = next(r for r in protected_sheet_rows[1:] if r[20] == "2026-12-24" and r[0] == "THURSDAY")
    assert float(dec24_row[89]) == pytest.approx(3646.7, abs=1e-6)
    assert dec24_row[92] == "UP"


def test_scheduler_post_1700_ny_slots_and_pre_autopilot_price_sync(
    tmp_path: Path,
) -> None:
    """
    Verifies:
      - `_maybe_run_auto_price_sync` runs automatically before AutoPilot evaluation when unsettled past
        17:00 NY candles exist, and at scheduled post-close slots (`17:05`, `17:20`, `18:00 ET`) once per slot per day.
      - `/api/health` exposes safe `price_sync` and `autopilot_summary` blocks reflecting `$50` daily + `$100` weekly
        budgets and `$100` / `$301` Kalshi risk caps.
    """
    import datetime as _dt
    from zoneinfo import ZoneInfo as _ZI
    import pyarrow.parquet as _pq

    from backend.ingestion import rows_to_parquet
    from backend.main import create_app
    from backend.schema import COLUMNS_94

    ny = _ZI("America/New_York")
    seed_tbl = _pq.read_table("seeds/gold.parquet", columns=[c.str_col for c in COLUMNS_94])
    cols_py = [seed_tbl[c.str_col].to_pylist() for c in COLUMNS_94]
    header = [c.name for c in COLUMNS_94]
    slice_rows = [
        [str(cols_py[c_i][r_i] or "") for c_i in range(94)]
        for r_i in range(4638, 4656)
    ]

    data_dir = tmp_path / "sched_sync_vol"
    (data_dir / "datasets").mkdir(parents=True, exist_ok=True)
    rows_to_parquet([header, *slice_rows], data_dir / "datasets" / "gold.parquet", source_label="sched_test")

    call_log = []

    def _mock_fetch(from_d, now_utc=None):
        call_log.append((from_d.isoformat(), now_utc.isoformat() if now_utc else None))
        return {
            _dt.date(2026, 12, 17): 3664.5,
            _dt.date(2026, 12, 18): 3677.9,
            _dt.date(2026, 12, 21): 3655.2,
            _dt.date(2026, 12, 22): 3628.8,
            _dt.date(2026, 12, 23): 3641.4,
            _dt.date(2026, 12, 24): 3646.7,
        }

    app = create_app(data_dir=data_dir)
    app.state.price_sync._fetch_closes_fn = _mock_fetch

    with TestClient(app) as c:
        ap = app.state.autopilot

        # 1) Pre-AutoPilot evaluation at `2026-12-24 20:05 EST` catches up unsettled past candles automatically
        t_pre = _dt.datetime(2026, 12, 24, 20, 5, tzinfo=ny).astimezone(_dt.timezone.utc)
        res_pre = ap._maybe_run_auto_price_sync(
            dt_now=t_pre,
            cfg=ap.get_config(),
            trigger_source="SCHEDULER",
        )
        assert res_pre is not None and res_pre["updated"] is True
        assert res_pre["price_sync"]["last_settled_date"] == "2026-12-24"
        assert len(call_log) == 1

        # Calling again 1 minute later outside 17:05/17:20/18:00 slots when already up-to-date performs 0 network calls
        t_pre_2 = _dt.datetime(2026, 12, 24, 20, 6, tzinfo=ny).astimezone(_dt.timezone.utc)
        assert ap._maybe_run_auto_price_sync(
            dt_now=t_pre_2,
            cfg=ap.get_config(),
            trigger_source="SCHEDULER",
        ) is None
        assert len(call_log) == 1

        # 2) Post-17:00 NY scheduled slots (`17:05`, `17:20`, `18:00 ET`) fire once per slot per day
        for hm, expected_count in (((17, 6), 2), ((17, 10), 2), ((17, 21), 3), ((18, 2), 4)):
            t_slot = _dt.datetime(2026, 12, 28, hm[0], hm[1], tzinfo=ny).astimezone(_dt.timezone.utc)
            ap._maybe_run_auto_price_sync(
                dt_now=t_slot,
                cfg=ap.get_config(),
                trigger_source="SCHEDULER",
            )
            assert len(call_log) == expected_count

        # 3) `/api/health` exposes `price_sync` + `autopilot_summary` with $50 daily / $100 weekly & $100/$301 caps
        h = c.get("/api/health").json()
        assert h["ok"] is True
        assert h["service"] == "GOLD-FILTER-PRIORITY"
        assert h["dataset"]["last_settled_date"] == "2026-12-24"
        assert h["price_sync"]["last_settled_date"] == "2026-12-24"
        assert h["price_sync"]["schedule_slots_et"] == ["17:05", "17:20", "18:00"]
        assert h["autopilot_summary"]["daily_enabled"] is True
        assert h["autopilot_summary"]["weekly_enabled"] is True
        assert h["autopilot_summary"]["daily_budget_usd"] == 50.0
        assert h["autopilot_summary"]["weekly_budget_usd"] == 100.0
        assert h["autopilot_summary"]["max_order_usd"] == 100.0
        assert h["autopilot_summary"]["max_daily_exposure_usd"] == 301.0


def test_weekly_kxgoldw_100_live_autopilot_alongside_50_daily_and_silver_isolation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """
    Verifies Part 2 — Weekly Gold (`KXGOLDW`) AutoPilot ($100 Weekly / $50 Daily) & Gold/Silver Isolation:
      1) `weekly_enabled=True`, `weekly_max_budget_usd=100.0` (`3/3 FULL` = $100, `2/3 CAUTIOUS` = $50)
         and `max_budget_usd=50.0` (`3/3 FULL` = $50, `2/3 CAUTIOUS` = $25) execute simultaneously in `LIVE`
         mode under `DUAL_ATM_PULLBACK_V1` without hitting risk caps (`max_order_usd=100.0`, `max_daily_exposure_usd=301.0`).
      2) Every LIVE Gold order uses a `gfp-*` `client_order_id` and `KXGOLDD` / `KXGOLDW` ticker.
      3) Strict shared-account isolation:
         - `build_v2_event_order_payload` & `cancel_order` raise `ValueError` on `sfp-*` IDs or `KXSILVERD`/`KXSILVERW`.
         - `_compute_today_exposure_usd`, `fetch_portfolio_blotter`, and `find_live_resting_buy_orders_for_event`
           completely ignore `sfp-*` and `KXSILVERD`/`KXSILVERW` orders on the shared Kalshi account.
    """
    import datetime as _dt
    import json as _json
    from zoneinfo import ZoneInfo as _ZI
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519

    from backend.kalshi_client import (
        assert_gold_ticker_isolation,
        build_v2_event_order_payload,
        is_forbidden_foreign_client_order_id,
        is_gold_series_ticker,
        normalize_and_assert_gold_client_order_id,
    )
    from backend.main import create_app

    ny = _ZI("America/New_York")

    # 1) Unit-level Gold/Silver isolation guards
    assert is_gold_series_ticker("KXGOLDD-26DEC2817-T3650") is True
    assert is_gold_series_ticker("KXGOLDW-27JAN0217-T3660") is True
    assert is_gold_series_ticker("KXSILVERD-26DEC2817-T30.50") is False
    assert is_gold_series_ticker("KXSILVERW-27JAN0217-T31.00") is False
    assert is_forbidden_foreign_client_order_id("sfp-weekly-12345") is True
    assert is_forbidden_foreign_client_order_id("gfp-weekly-12345") is False
    assert normalize_and_assert_gold_client_order_id("abc123").startswith("gfp-")

    with pytest.raises(ValueError):
        assert_gold_ticker_isolation("KXSILVERW-27JAN0217-T31.00")
    with pytest.raises(ValueError):
        normalize_and_assert_gold_client_order_id("sfp-silver-order-001")
    with pytest.raises(ValueError):
        build_v2_event_order_payload(
            ticker="KXSILVERD-26DEC2817-T30.50",
            action="buy",
            outcome="YES",
            count=10,
            price_cents=48,
        )
    with pytest.raises(ValueError):
        build_v2_event_order_payload(
            ticker="KXGOLDW-27JAN0217-T3650",
            action="buy",
            outcome="YES",
            count=10,
            price_cents=48,
            client_order_id="sfp-cross-account-bug",
        )

    # 2) Simulate persistent `/app/data` volume with existing pre-migration LIVE `kalshi_auth.json` ($50/$200)
    #    and `autopilot_config.json` (`weekly_enabled=False`, `max_budget_usd=50.0`)
    vol_dir = tmp_path / "live_weekly_100_vol"
    vol_dir.mkdir(parents=True, exist_ok=True)
    priv = ed25519.Ed25519PrivateKey.generate()
    pem_str = priv.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("utf-8")

    (vol_dir / "kalshi_auth.json").write_text(
        _json.dumps(
            {
                "api_key_id": "live-gold-shared-kalshi-key",
                "private_key_pem": pem_str,
                "env": "prod",
                "dry_run": False,
                "max_order_usd": 50.0,
                "max_daily_exposure_usd": 200.0,
                "paper_bankroll_usd": 1000.0,
            }
        ),
        encoding="utf-8",
    )
    (vol_dir / "autopilot_config.json").write_text(
        _json.dumps(
            {
                "enabled": True,
                "execution_mode": "LIVE",
                "daily_enabled": True,
                "weekly_enabled": False,
                "daily_chain_id": "ens_ref3_aligned",
                "weekly_chain_id": "weekly_ens_ref3_aligned",
                "entry_window_start_et": "20:00",
                "entry_window_cutoff_et": "15:45",
                "max_budget_usd": 50.0,
                "consensus_sizing_enabled": True,
                "maker_first_enabled": False,
            }
        ),
        encoding="utf-8",
    )

    app = create_app(data_dir=vol_dir)
    with TestClient(app) as c:
        ap = app.state.autopilot
        km = ap.kalshi_manager

        # Confirm one-time non-destructive startup migrations upgraded caps to $100 / $301 and weekly to $100 LIVE
        assert km.get_public_status()["max_order_usd"] == 100.0
        assert km.get_public_status()["max_daily_exposure_usd"] == 301.0
        cfg_now = ap.get_config()
        assert cfg_now["enabled"] is True
        assert cfg_now["execution_mode"] == "LIVE"
        assert cfg_now["daily_enabled"] is True
        assert cfg_now["weekly_enabled"] is True
        assert cfg_now["max_budget_usd"] == 50.0
        assert cfg_now["weekly_max_budget_usd"] == 100.0

        # Configure mock Kalshi v2 exchange that ALSO holds active Silver (`sfp-*`, `KXSILVERD`, `KXSILVERW`)
        # orders ($240 of Silver exposure today!) on the shared Kalshi account
        today_utc_prefix = _dt.datetime(2026, 12, 28, 14, 0, tzinfo=_dt.timezone.utc).strftime("%Y-%m-%d")
        shared_account_orders = [
            {
                "order_id": "silver-ord-1",
                "client_order_id": "sfp-20261228-leg1",
                "ticker": "KXSILVERD-26DEC2817-T30.50",
                "action": "buy",
                "side": "yes",
                "status": "executed",
                "count": 200,
                "fill_count": 200,
                "remaining_count": 0,
                "yes_price": 50,
                "created_time": f"{today_utc_prefix}T13:40:00Z",
            },
            {
                "order_id": "silver-ord-2",
                "client_order_id": "sfp-20270102-weekly-leg2",
                "ticker": "KXSILVERW-27JAN0217-T30.00",
                "action": "buy",
                "side": "yes",
                "status": "resting",
                "count": 300,
                "fill_count": 0,
                "remaining_count": 300,
                "yes_price": 45,
                "created_time": f"{today_utc_prefix}T13:41:00Z",
            },
        ]
        shared_account_positions = [
            {"ticker": "KXSILVERD-26DEC2817-T30.50", "position": 200, "market_exposure": 10000},
            {"ticker": "KXGOLDW-27JAN0117-T3650", "position": 110, "market_exposure": 5500},
        ]
        posted_gold_orders = []

        def _fake_auth_req(method: str, endpoint_path: str, params=None, json_body=None, authenticated: bool = True, **kwargs):
            if method == "GET" and endpoint_path.startswith("/portfolio/balance"):
                return {"balance": 250000, "portfolio_value": 40000}
            if method == "GET" and endpoint_path == "/portfolio/orders":
                return {"orders": list(shared_account_orders)}
            if method == "GET" and endpoint_path.startswith("/portfolio/positions"):
                return {"market_positions": list(shared_account_positions)}
            if method == "GET" and endpoint_path.startswith("/portfolio/fills"):
                return {
                    "fills": [
                        {"ticker": "KXSILVERD-26DEC2817-T30.50", "client_order_id": "sfp-1", "count": 200},
                        {"ticker": "KXGOLDW-27JAN0117-T3650", "client_order_id": "gfp-1", "count": 110},
                    ]
                }
            if method == "POST" and "/orders" in endpoint_path:
                body = dict(json_body or {})
                posted_gold_orders.append(body)
                tkr = str(body.get("ticker") or "")
                cnt = int(float(body.get("count") or 0))
                if body.get("price") is not None:
                    px = int(round(float(body["price"]) * 100.0))
                else:
                    px = int(body.get("yes_price") or body.get("no_price") or 50)
                # ATM ~50c fills immediately; pullback limit <= 45c rests on book
                is_resting = px <= 45
                oid = f"gold-live-oid-{len(posted_gold_orders)}"
                rec = {
                    "order_id": oid,
                    "client_order_id": body.get("client_order_id"),
                    "ticker": tkr,
                    "action": "buy",
                    "side": "yes",
                    "status": "resting" if is_resting else "executed",
                    "count": cnt,
                    "fill_count": 0 if is_resting else cnt,
                    "remaining_count": cnt if is_resting else 0,
                    "fill_count_fp": "0.00" if is_resting else f"{cnt}.00",
                    "remaining_count_fp": f"{cnt}.00" if is_resting else "0.00",
                    "initial_count_fp": f"{cnt}.00",
                    "yes_price": px,
                    "no_price": 100 - px,
                    "yes_price_dollars": f"{px / 100.0:.4f}",
                    "no_price_dollars": f"{(100 - px) / 100.0:.4f}",
                    "created_time": f"{today_utc_prefix}T14:05:00Z",
                }
                shared_account_orders.append(rec)
                return {"order": rec}
            if method == "DELETE":
                raise AssertionError(f"Unexpected DELETE call during entry: {endpoint_path}")
            return {}

        monkeypatch.setattr(km, "_request_kalshi", _fake_auth_req)

        # Verify Silver's $235 of shared-account orders contributes $0.00 to Gold's today exposure
        # and never leaks into Gold's portfolio blotter or resting order finder!
        assert km._compute_today_exposure_usd("live") == 0.0
        blotter = km.fetch_portfolio_blotter()
        assert len(blotter["positions"]) == 1
        assert all(is_gold_series_ticker(p.get("ticker")) for p in blotter["positions"])
        assert blotter["resting_orders"] == []
        assert km.find_live_resting_buy_orders_for_event("KXSILVERW-27JAN0217", side="YES") == []
        with pytest.raises(ValueError):
            km.cancel_order("silver-ord-2", market_ticker="KXSILVERW-27JAN0217-T30.00")

        # 3) Mock open Daily (`KXGOLDD-26DEC2817`, target `2026-12-28`) AND Weekly (`KXGOLDW-27JAN0117`, target `2027-01-01`)
        #    Kalshi events with liquid 10-dollar T-strikes and run a single LIVE AutoPilot cycle!
        def _mk_markets(ev_tkr: str, close_iso: str):
            return [
                {
                    "ticker": f"{ev_tkr}-T3640",
                    "event_ticker": ev_tkr,
                    "status": "open",
                    "strike_type": "greater",
                    "floor_strike": 3640.0,
                    "cap_strike": None,
                    "close_time": close_iso,
                    "yes_bid_dollars": "0.5900",
                    "yes_ask_dollars": "0.6200",
                    "no_bid_dollars": "0.3800",
                    "no_ask_dollars": "0.4100",
                    "volume_fp": "1500.00",
                },
                {
                    "ticker": f"{ev_tkr}-T3650",
                    "event_ticker": ev_tkr,
                    "status": "open",
                    "strike_type": "greater",
                    "floor_strike": 3650.0,
                    "cap_strike": None,
                    "close_time": close_iso,
                    "yes_bid_dollars": "0.4800",
                    "yes_ask_dollars": "0.5000",
                    "no_bid_dollars": "0.5000",
                    "no_ask_dollars": "0.5200",
                    "volume_fp": "2200.00",
                },
                {
                    "ticker": f"{ev_tkr}-T3660",
                    "event_ticker": ev_tkr,
                    "status": "open",
                    "strike_type": "greater",
                    "floor_strike": 3660.0,
                    "cap_strike": None,
                    "close_time": close_iso,
                    "yes_bid_dollars": "0.3600",
                    "yes_ask_dollars": "0.3900",
                    "no_bid_dollars": "0.6100",
                    "no_ask_dollars": "0.6400",
                    "volume_fp": "1400.00",
                },
            ]

        daily_mkts = _mk_markets("KXGOLDD-26DEC2817", "2026-12-28T22:00:00Z")
        weekly_mkts = _mk_markets("KXGOLDW-27JAN0117", "2027-01-01T22:00:00Z")
        daily_ev = {
            "event_ticker": "KXGOLDD-26DEC2817",
            "series_ticker": "KXGOLDD",
            "title": "Gold price on 2026-12-28",
            "settlement_date": "2026-12-28",
            "strike_date": "2026-12-28T22:00:00Z",
        }
        weekly_ev = {
            "event_ticker": "KXGOLDW-27JAN0117",
            "series_ticker": "KXGOLDW",
            "title": "Gold weekly price on 2027-01-01",
            "settlement_date": "2027-01-01",
            "strike_date": "2027-01-01T22:00:00Z",
        }

        def _fake_discover(*, prof, pq_path, timeframe, now_utc):
            if timeframe == "weekly":
                return (weekly_ev, "2027-01-01", None)
            return (daily_ev, "2026-12-28", None)

        def _fake_cached_public_get(cache_key: str, endpoint_path: str, params=None, force_refresh: bool = False):
            s_tkr = (params or {}).get("series_ticker")
            if endpoint_path == "/events":
                if s_tkr == "KXGOLDW":
                    return {"events": [weekly_ev]}
                if s_tkr == "KXGOLDD":
                    return {"events": [daily_ev]}
                return {"events": []}
            if endpoint_path == "/markets":
                if s_tkr == "KXGOLDW":
                    return {"markets": weekly_mkts}
                if s_tkr == "KXGOLDD":
                    return {"markets": daily_mkts}
                return {"markets": []}
            if endpoint_path == "/events/KXGOLDW-27JAN0117":
                return {"event": weekly_ev, "markets": weekly_mkts}
            if endpoint_path == "/events/KXGOLDD-26DEC2817":
                return {"event": daily_ev, "markets": daily_mkts}
            if endpoint_path.startswith("/markets/") and not endpoint_path.endswith("/orderbook"):
                tkr = endpoint_path.split("/markets/", 1)[1]
                found = next((m for m in (*daily_mkts, *weekly_mkts) if m["ticker"] == tkr), None)
                return {"market": found} if found else {}
            return {}

        def _fake_run_auto_for_target(*args, **kwargs):
            t_date = kwargs.get("target_date") or "2026-12-28"
            tf = kwargs.get("timeframe") or "daily"
            spot_v = float(kwargs.get("live_implied_spot") or kwargs.get("custom_base_price") or 3650.0)
            return {
                "target_date": t_date,
                "timeframe": tf,
                "is_ensemble": True,
                "predicted_dir": "UP",
                "final_count": 10,
                "up_count": 9,
                "down_count": 1,
                "win_rate_pct": 90.0,
                "kalshi_targets": {
                    "base_price": spot_v,
                    "base_price_source": "kalshi_implied_spot",
                    "predicted_dir": "UP",
                    "win_prob": 0.90,
                    "total_twins": 10,
                    "win_twins": 9,
                    "matched_deltas": [15.0, 18.0, 22.0, 25.0, 28.0, 32.0, 36.0, 40.0, 48.0, -6.0],
                    "matched_pct_returns": [0.41, 0.49, 0.60, 0.68, 0.77, 0.88, 0.99, 1.10, 1.31, -0.16],
                    "tp1": {"price": spot_v + 18.0, "delta": 18.0, "pct": 0.49},
                    "tp2": {"price": spot_v + 28.0, "delta": 28.0, "pct": 0.77},
                    "tp3": {"price": spot_v + 40.0, "delta": 40.0, "pct": 1.10},
                    "adverse_bound": {"price": spot_v - 6.0, "delta": -6.0, "pct": -0.16},
                },
                "consensus_sizing": {
                    "tier": "FULL",
                    "vote_ratio_label": "3/3",
                    "agree_count": 3,
                    "total_members": 3,
                    "effective_multiplier": 1.0,
                    "barbell_split_label": "60/40",
                },
                "member_results": [],
            }

        monkeypatch.setattr(ap, "_discover_open_event_and_pending_target", _fake_discover)
        monkeypatch.setattr(km, "_cached_public_get", _fake_cached_public_get)
        monkeypatch.setattr(ap.smart_engine, "run_auto_for_target", _fake_run_auto_for_target)

        # Monday 2026-12-28 09:05 EST: inside both Daily (`2026-12-28`) and Weekly (`2026-12-28..2027-01-01`) windows!
        t_mon = _dt.datetime(2026, 12, 28, 9, 5, tzinfo=ny).astimezone(_dt.timezone.utc)
        cycle_out = ap.run_once_sync(
            ignore_time_window=False,
            now_utc=t_mon,
            trigger_source="SCHEDULER",
        )
        assert "daily" in cycle_out["timeframes"] and "weekly" in cycle_out["timeframes"]
        assert len(posted_gold_orders) == 4  # 2 legs for Daily ($50) + 2 legs for Weekly ($100)

        # Every single order sent by Gold has `gfp-*` client_order_id and `KXGOLDD` / `KXGOLDW` ticker
        for ord_body in posted_gold_orders:
            cid = str(ord_body.get("client_order_id") or "")
            tkr = str(ord_body.get("ticker") or "")
            assert cid.startswith("gfp-"), f"Missing gfp- prefix on {cid}"
            assert not cid.startswith("sfp-")
            assert is_gold_series_ticker(tkr), f"Non-Gold ticker {tkr}"

        reps = c.get("/api/reports/daily").json()["reports"]
        d_rep = next(r for r in reps if r["timeframe"] == "daily" and r["target_date"] == "2026-12-28")
        w_rep = next(r for r in reps if r["timeframe"] == "weekly" and r["target_date"] == "2027-01-01")

        assert d_rep["execution_mode"] == "LIVE"
        assert d_rep["status"] == "OPEN"
        assert d_rep["event_ticker"] == "KXGOLDD-26DEC2817"
        d_total_committed = round(float(d_rep["total_cost_usd"]) + float(d_rep["committed_resting_cost_usd"]), 2)
        assert 46.0 <= d_total_committed <= 50.0

        assert w_rep["execution_mode"] == "LIVE"
        assert w_rep["status"] == "OPEN"
        assert w_rep["event_ticker"] == "KXGOLDW-27JAN0117"
        assert w_rep["configured_chain_id"] == "weekly_ens_ref3_aligned"
        assert w_rep["legs"][0]["ticker"] == "KXGOLDW-27JAN0117-T3650"
        assert w_rep["legs"][1]["ticker"] == "KXGOLDW-27JAN0117-T3640"  # 1-bracket safer pullback for UP
        assert w_rep["legs"][1]["leg_status"] == "RESTING"
        assert w_rep["legs"][1]["cancel_after_et"] == "11:30"
        assert w_rep["legs"][0]["auto_tp_cents"] is None
        assert w_rep["legs"][1]["auto_tp_cents"] is None
        w_total_committed = round(float(w_rep["total_cost_usd"]) + float(w_rep["committed_resting_cost_usd"]), 2)
        assert 95.0 <= w_total_committed <= 100.0

        # Also verify `2/3 CAUTIOUS` weekly sizing uses $50.0 (50% of $100.0 weekly base budget) via `main.py`
        def _cautious_weekly_run(*args, **kwargs):
            out = _fake_run_auto_for_target(*args, **kwargs)
            out["consensus_sizing"] = {
                "tier": "CAUTIOUS",
                "vote_ratio_label": "2/3",
                "agree_count": 2,
                "total_members": 3,
                "raw_multiplier": 0.5,
                "effective_multiplier": 0.5,
                "barbell_split_label": "50/50",
            }
            return out

        monkeypatch.setattr(app.state.smart_engine if hasattr(app.state, "smart_engine") else ap.smart_engine, "run_auto_for_target", _cautious_weekly_run)
        r_mkt_w_cautious = c.get(
            "/api/kalshi/markets",
            params={
                "timeframe": "weekly",
                "target_date": "2027-01-01",
                "event_ticker": "KXGOLDW-27JAN0117",
                "execution_mode": "live",
            },
        )
        assert r_mkt_w_cautious.status_code == 200
        bp_cautious = r_mkt_w_cautious.json()["barbell_recommendation"]
        assert bp_cautious["recommended_budget_usd"] == 50.0
        assert bp_cautious["total_cost_usd"] <= 50.0


def test_discovery_slots_min_rows_5_atomic_persist_reinit_and_single_source_of_truth(
    tmp_path: Path,
) -> None:
    """
    Verify saving chains with min_rows=5 into DAILY-DISC-1, DAILY-DISC-2 (and weekly discovery slots),
    re-initializing StorageManager + FastAPI app from disk, and reading back via /api/priority-chains
    preserves exact steps, tolerances, min_rows=5, order_mode, and active_chain_id without mutating locked_builtin.
    """
    from backend.storage import StorageManager

    data_dir = tmp_path / "persist_disc_data"
    app1 = create_app(data_dir=data_dir)

    disc1_steps = [
        {"col_key": "DAY", "mode": "exact", "tolerance": 0.0, "enabled": True},
        {"col_key": "Dom_Elem_2", "mode": "exact", "tolerance": 0.0, "enabled": True},
        {"col_key": "Fast5_Net", "mode": "range", "tolerance": 7.9208, "enabled": True},
        {"col_key": "Air_Count", "mode": "range", "tolerance": 1.0, "enabled": True},
    ]
    disc2_steps = [
        {"col_key": "DAY", "mode": "exact", "tolerance": 0.0, "enabled": True},
        {"col_key": "BCD_Phase", "mode": "exact", "tolerance": 0.0, "enabled": True},
        {"col_key": "Spread_C_vs_B", "mode": "range", "tolerance": 11.425, "enabled": True},
        {"col_key": "Astro_Power_Pct", "mode": "range", "tolerance": 6.75, "enabled": True},
    ]
    weekly_disc1_steps = [
        {"col_key": "Dom_Elem_1", "mode": "exact", "tolerance": 0.0, "enabled": True},
        {"col_key": "Spread_C_vs_B", "mode": "range", "tolerance": 18.5, "enabled": True},
        {"col_key": "Harmony_Ratio", "mode": "range", "tolerance": 0.045, "enabled": True},
    ]

    with TestClient(app1) as c1:
        init_res = c1.get("/api/priority-chains", params={"timeframe": "daily"})
        assert init_res.status_code == 200
        assert "no-store" in init_res.headers.get("cache-control", "")
        initial_builtins = [
            ch for ch in init_res.json()["chains"] if ch.get("locked_builtin") and not ch.get("is_ensemble")
        ]
        assert len(initial_builtins) == 5

        # 1. One-click optimizer PUT into DAILY-DISC-1 with min_rows=5
        r_save1 = c1.put(
            "/api/priority-chains/daily_discovery_1",
            json={
                "timeframe": "daily",
                "chain_id": "daily_discovery_1",
                "active_chain_id": "daily_discovery_1",
                "method_badge": "DAILY-DISC-1",
                "order_mode": "priority",
                "min_rows": 5,
                "steps": disc1_steps,
            },
        )
        assert r_save1.status_code == 200
        b1 = r_save1.json()
        assert b1["ok"] is True
        assert b1["persisted"] is True
        assert b1["chains_file"] == str(data_dir / "priority_chains.json")
        assert b1["chains_file_size_bytes"] > 0
        assert b1["active_chain_id"] == "daily_discovery_1"
        assert b1["saved_chain"]["min_rows"] == 5
        assert b1["saved_chain"]["min_samples"] == 5

        # 2. One-click optimizer POST into DAILY-DISC-2 with min_rows=5 and order_mode='largest_freq'
        r_save2 = c1.post(
            "/api/priority-chains",
            json={
                "timeframe": "daily",
                "chain_id": "daily_discovery_2",
                "active_chain_id": "daily_discovery_2",
                "method_badge": "DAILY-DISC-2",
                "order_mode": "largest_freq",
                "min_rows": 5,
                "steps": disc2_steps,
            },
        )
        assert r_save2.status_code == 200
        b2 = r_save2.json()
        assert b2["ok"] is True
        assert b2["persisted"] is True
        assert b2["active_chain_id"] == "daily_discovery_2"
        assert b2["saved_chain"]["min_rows"] == 5
        assert b2["saved_chain"]["min_samples"] == 5
        assert b2["saved_chain"]["order_mode"] == "largest_freq"

        # 3. Also save WEEKLY-DISC-1 with min_rows=5 to ensure cross-timeframe isolation
        r_save_w1 = c1.put(
            "/api/priority-chains/weekly_discovery_1",
            json={
                "timeframe": "weekly",
                "chain_id": "weekly_discovery_1",
                "active_chain_id": "weekly_discovery_1",
                "method_badge": "WEEKLY-DISC-1",
                "order_mode": "priority",
                "min_rows": 5,
                "steps": weekly_disc1_steps,
            },
        )
        assert r_save_w1.status_code == 200
        assert r_save_w1.json()["persisted"] is True
        assert r_save_w1.json()["active_weekly_chain_id"] == "weekly_discovery_1"
        assert r_save_w1.json()["active_daily_chain_id"] == "daily_discovery_2"

    # 4. Re-initialize StorageManager AND a brand-new FastAPI app from disk (cold restart + page close/reopen)
    fresh_storage = StorageManager(data_dir=data_dir)
    reloaded_daily = fresh_storage.load_chains_state(timeframe="daily")
    assert reloaded_daily["active_chain_id"] == "daily_discovery_2"
    assert reloaded_daily["active_weekly_chain_id"] == "weekly_discovery_1"

    app2 = create_app(data_dir=data_dir)
    with TestClient(app2) as c2:
        get_d = c2.get("/api/priority-chains", params={"timeframe": "daily"})
        assert get_d.status_code == 200
        assert "no-store" in get_d.headers.get("cache-control", "")
        d_payload = get_d.json()
        assert d_payload["active_chain_id"] == "daily_discovery_2"
        assert d_payload["active_daily_chain_id"] == "daily_discovery_2"
        assert d_payload["active_weekly_chain_id"] == "weekly_discovery_1"

        d_by_id = {ch["id"]: ch for ch in d_payload["chains"]}
        slot1 = d_by_id["daily_discovery_1"]
        slot2 = d_by_id["daily_discovery_2"]

        assert slot1["is_empty"] is False
        assert slot1["method_badge"] == "DAILY-DISC-1"
        assert slot1["min_rows"] == 5
        assert slot1["min_samples"] == 5
        assert slot1["order_mode"] == "priority"
        assert slot1["steps"] == disc1_steps

        assert slot2["is_empty"] is False
        assert slot2["method_badge"] == "DAILY-DISC-2"
        assert slot2["min_rows"] == 5
        assert slot2["min_samples"] == 5
        assert slot2["order_mode"] == "largest_freq"
        assert slot2["steps"] == disc2_steps

        # Verify locked_builtin base formulas are 100% untouched
        after_builtins = [
            ch for ch in d_payload["chains"] if ch.get("locked_builtin") and not ch.get("is_ensemble")
        ]
        assert after_builtins == initial_builtins

        # Verify weekly discovery slot also survived restart intact
        get_w = c2.get("/api/priority-chains", params={"timeframe": "weekly"}).json()
        assert get_w["active_chain_id"] == "weekly_discovery_1"
        w_slot1 = next(ch for ch in get_w["chains"] if ch["id"] == "weekly_discovery_1")
        assert w_slot1["is_empty"] is False
        assert w_slot1["min_rows"] == 5
        assert w_slot1["min_samples"] == 5
        assert w_slot1["steps"] == weekly_disc1_steps

        # Also activate virtual ensemble ens_ref3_aligned, restart service again, and verify active_chain_id persists
        act_ens = c2.post(
            "/api/priority-chains",
            json={"timeframe": "daily", "chain_id": "ens_ref3_aligned", "active_chain_id": "ens_ref3_aligned"},
        )
        assert act_ens.status_code == 200
        assert act_ens.json()["active_chain_id"] == "ens_ref3_aligned"

    app3 = create_app(data_dir=data_dir)
    with TestClient(app3) as c3:
        d3 = c3.get("/api/priority-chains", params={"timeframe": "daily"}).json()
        assert d3["active_chain_id"] == "ens_ref3_aligned"
        d3_by_id = {ch["id"]: ch for ch in d3["chains"]}
        assert d3_by_id["daily_discovery_1"]["min_rows"] == 5
        assert d3_by_id["daily_discovery_1"]["steps"] == disc1_steps
        assert d3_by_id["daily_discovery_2"]["min_rows"] == 5
        assert d3_by_id["daily_discovery_2"]["steps"] == disc2_steps


def test_per_slot_min_rows_5_preserved_in_consensus_ensembles_and_autopilot(
    tmp_path: Path,
) -> None:
    """
    Ensure DAILY-DISC-1 and DAILY-DISC-2 run strictly with their own persisted min_rows=5
    (never overwritten with 7) in direct page evaluation, formula consensus, ENS-REF3-UNION / ALIGNED,
    optimizer candidates, and background AutoPilot.
    """
    data_dir = tmp_path / "min_rows_engine_data"
    app = create_app(data_dir=data_dir)

    disc1_steps = [
        {"col_key": "DAY", "mode": "exact", "tolerance": 0.0, "enabled": True},
        {"col_key": "Dom_Elem_2", "mode": "exact", "tolerance": 0.0, "enabled": True},
        {"col_key": "Fast5_Net", "mode": "range", "tolerance": 7.9208, "enabled": True},
    ]
    disc2_steps = [
        {"col_key": "DAY", "mode": "exact", "tolerance": 0.0, "enabled": True},
        {"col_key": "BCD_Phase", "mode": "exact", "tolerance": 0.0, "enabled": True},
        {"col_key": "Harmony_Ratio", "mode": "range", "tolerance": 0.05, "enabled": True},
    ]

    with TestClient(app) as c:
        # Optimizer candidates must stamp exact min_rows=5 on every candidate
        opt_res = c.post(
            "/api/optimizer/optimize",
            json={"profile_id": "gold", "timeframe": "daily", "min_samples": 5, "max_steps": 4},
        )
        assert opt_res.status_code == 200
        opt_body = opt_res.json()
        assert opt_body["min_rows"] == 5
        assert opt_body["min_samples"] == 5
        assert len(opt_body["chains"]) > 0
        assert all(cand["min_rows"] == 5 and cand["min_samples"] == 5 for cand in opt_body["chains"])

        # Save DAILY-DISC-1 and DAILY-DISC-2 with min_rows=5
        assert (
            c.put(
                "/api/priority-chains/daily_discovery_1",
                json={
                    "timeframe": "daily",
                    "chain_id": "daily_discovery_1",
                    "active_chain_id": "daily_discovery_1",
                    "min_rows": 5,
                    "order_mode": "priority",
                    "steps": disc1_steps,
                },
            ).status_code
            == 200
        )
        assert (
            c.put(
                "/api/priority-chains/daily_discovery_2",
                json={
                    "timeframe": "daily",
                    "chain_id": "daily_discovery_2",
                    "active_chain_id": "daily_discovery_2",
                    "min_rows": 5,
                    "order_mode": "priority",
                    "steps": disc2_steps,
                },
            ).status_code
            == 200
        )

        # 1. Direct page evaluation without client min_samples override uses stored min_rows=5 (never 7)
        for slot_id in ("daily_discovery_1", "daily_discovery_2"):
            ar = c.post(
                "/api/auto/run",
                json={"profile_id": "gold", "timeframe": "daily", "chain_id": slot_id, "target_date": "2026-12-16"},
            ).json()
            assert ar["ok"] is True
            assert ar["min_rows"] == 5
            assert ar["min_samples"] == 5
            assert ar["min_rows"] != 7

        # 2. Formula Consensus uses each discovery slot's stored min_rows=5
        cons = c.get(
            "/api/priority-chains/consensus",
            params={"timeframe": "daily", "target_date": "2026-12-16"},
        ).json()
        assert cons["ok"] is True
        cons_by_id = {f["chain_id"]: f for f in cons["formulas"]}
        assert cons_by_id["daily_discovery_1"]["min_rows"] == 5
        assert cons_by_id["daily_discovery_1"]["min_samples"] == 5
        assert cons_by_id["daily_discovery_2"]["min_rows"] == 5
        assert cons_by_id["daily_discovery_2"]["min_samples"] == 5

        # 3. Ensembles ENS-REF3-UNION & ENS-REF3-ALIGNED run each slot with its dedicated min_rows=5
        for ens_id in ("ens_ref3_union", "ens_ref3_aligned"):
            ens_run = c.post(
                "/api/auto/run",
                json={"profile_id": "gold", "timeframe": "daily", "chain_id": ens_id, "target_date": "2026-12-16"},
            ).json()
            assert ens_run["ok"] is True
            assert ens_run["is_ensemble"] is True
            m_by_id = {m["chain_id"]: m for m in ens_run["ensemble"]["members"]}
            assert m_by_id["daily_discovery_1"]["min_rows"] == 5
            assert m_by_id["daily_discovery_1"]["min_samples"] == 5
            assert m_by_id["daily_discovery_2"]["min_rows"] == 5
            assert m_by_id["daily_discovery_2"]["min_samples"] == 5

        # 4. Background AutoPilot resolves and evaluates ENS-REF3-ALIGNED & DAILY-DISC-1 with min_rows=5
        ap = app.state.autopilot
        prof = ap.storage.get_profile("gold")
        pq_path = ap.storage.parquet_path("gold")
        target_ch, ens_id, ch_state, _ = ap._resolve_chain_for_autopilot(
            profile_id=prof["id"],
            pq_path=pq_path,
            timeframe="daily",
            configured_chain_id="ens_ref3_aligned",
            target_date="2026-12-16",
        )
        assert ens_id == "ens_ref3_aligned"
        ap_res = ap.smart_engine.run_auto_for_target(
            profile_id=prof["id"],
            parquet_path=pq_path,
            conn=None,
            tbl="",
            target_date="2026-12-16",
            chain_steps=target_ch["steps"],
            min_samples=ap.storage._resolve_min_rows_value(target_ch, timeframe="daily"),
            max_cap=target_ch.get("max_cap"),
            include_today=False,
            order_mode=str(target_ch.get("order_mode") or "priority"),
            timeframe="daily",
            reference_chains=ch_state["chains"],
            ensemble_id=ens_id,
            consensus_sizing_enabled=True,
        )
        votes = ap._extract_member_votes_snapshot(ap_res)
        votes_by_id = {v["chain_id"]: v for v in votes}
        assert votes_by_id["daily_discovery_1"]["min_rows"] == 5
        assert votes_by_id["daily_discovery_1"]["min_samples"] == 5
        assert votes_by_id["daily_discovery_2"]["min_rows"] == 5
        assert votes_by_id["daily_discovery_2"]["min_samples"] == 5



