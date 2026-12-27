"""
100% Database-Driven Smart Narrowing Search Engine, 94-Column Excel AutoFilter Facets & Walk-Forward Priority Optimizer.

Key Guarantees:
  1. Zero external coupling & zero astronomical/regression math — 100% read from 94-col Parquet/DuckDB.
  2. 100% Trading Day Coverage (Zero Dropped Days):
     For every target trading day T (both Walk-Forward `< T` settled backtests and all 52 `PENDING` forward days),
     row T's real values are read from the 94-column database and narrowed step-by-step in priority order
     within actual Excel bounds [max(Excel_Min, val(T) - tol), min(Excel_Max, val(T) + tol)].
     If any priority column would drop matching neighbors below `min_samples` (e.g. 1, 3, 4, or 5),
     that step is marked `SKIPPED` and the next priority column is tested on the surviving Excel subset.
  3. Deterministic Excel-Subset Tie-Breaking (Zero Linear Formulas):
     If `UP == DOWN` in the final surviving Excel subset, the tie is broken first by testing remaining
     priority columns at relaxed `min_samples=1` inside that subset, and if still tied, by the closest
     feature-matching historical Excel row(s) / net price sum strictly inside that surviving Excel subset.
  4. Universal 94-Column Excel AutoFilter Facets:
     Computes exact per-value `count`, `up_count`, `down_count`, `win_rate_pct`, `is_target`, and `[excel_min, excel_max]`
     for any of the 94 columns (`A` through `CP`) in < 3ms using bitmask intersections.
"""
from __future__ import annotations

import bisect
import datetime
import math
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import duckdb

from .schema import BY_INDEX, COLUMNS_94, CORE_3X3_COLUMNS, KEY_GRID_COLUMNS, ColumnSpec, resolve_column

# Predictive column indices eligible for Walk-Forward Priority Optimization
# Strictly excludes raw dates, row IDs, blank separators (D, I, N), and Group 7 outcome/settlement columns (88..94)
NON_PREDICTIVE_INDICES = {2, 3, 4, 9, 14, 20, 21, 23} | set(range(88, 95))
# In WEEKLY mode, DAY (1) and Weekday (22) are constant 'WEEKLY', whereas Is_Same_Weekday (23) holds '5D'/'4D' trading days
NON_PREDICTIVE_INDICES_WEEKLY = {1, 2, 3, 4, 9, 14, 20, 21, 22} | set(range(88, 95))

PERSIAN_WEEKDAY_LABELS: Dict[str, str] = {
    "MONDAY": "دوشنبه (Mon)",
    "TUESDAY": "سه‌شنبه (Tue)",
    "WEDNESDAY": "چهارشنبه (Wed)",
    "THURSDAY": "پنجشنبه (Thu)",
    "FRIDAY": "جمعه (Fri)",
    "WEEKLY": "هفتگی (Weekly)",
}

PERSIAN_WEEKLY_DAYS_LABELS: Dict[str, str] = {
    "5D": "هفته کامل ۵ روزه (5D)",
    "4D": "هفته تعطیل ۴ روزه (4D)",
    "3D": "هفته ۳ روزه (3D)",
}

PRIORITY_CHAINS_SCHEMA_VERSION = 4

# Verified Walk-Forward (`Date < Target`) Daily Priority Formulas on GOLD_TAB3_MERGED_2012_2027 (100% Day Coverage)
DEFAULT_PRIORITY_CHAINS: List[Dict[str, Any]] = [
    {
        "id": "gold-weekly-90plus",
        "timeframe": "daily",
        "locked_builtin": True,
        "is_discovery_slot": False,
        "is_empty": False,
        "slot_type": "builtin",
        "name": "فرمول اولویت ۱ · طلایی هفتگی (DAY ← Dom_Elem_2 ← Fast5_Net ← Channel_B ← PRIM-3 ← Retro ← Air)",
        "method_badge": "GOLD-WEEKLY-90+",
        "order_mode": "priority",
        "min_samples": 5,
        "max_cap": None,
        "steps": [
            {"col_key": "DAY", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Dom_Elem_2", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Fast5_Net", "mode": "range", "tolerance": 7.9208, "enabled": True},
            {"col_key": "Channel_B_Score", "mode": "range", "tolerance": 6.94, "enabled": True},
            {"col_key": "ELE-PRIM-3", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Retro_Count", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Air_Count", "mode": "range", "tolerance": 1.0, "enabled": True},
        ],
    },
    {
        "id": "gold-day-harmony-weekly",
        "timeframe": "daily",
        "locked_builtin": True,
        "is_discovery_slot": False,
        "is_empty": False,
        "slot_type": "builtin",
        "name": "فرمول اولویت ۲ · روز و هارمونی زوایا (DAY ← Dom_Elem_2 ← Fire_Count ← Harmony ← Friend_W ← PRIM-3)",
        "method_badge": "DAY-HARMONY",
        "order_mode": "priority",
        "min_samples": 4,
        "max_cap": None,
        "steps": [
            {"col_key": "DAY", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Dom_Elem_2", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Fire_Count", "mode": "range", "tolerance": 1.0, "enabled": True},
            {"col_key": "Harmony_Ratio", "mode": "range", "tolerance": 0.0285, "enabled": True},
            {"col_key": "Friend_Weight", "mode": "range", "tolerance": 2.24, "enabled": True},
            {"col_key": "ELE-PRIM-3", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Same_Weight", "mode": "range", "tolerance": 2.64, "enabled": True},
        ],
    },
    {
        "id": "gold-smart-optimal",
        "timeframe": "daily",
        "locked_builtin": True,
        "is_discovery_slot": False,
        "is_empty": False,
        "slot_type": "builtin",
        "name": "فرمول اولویت ۳ · چندلایه بدون قفل روز (Dom_Elem_2 ← ELE-P-2 ← Spread_C_B ← Channel_B ← Opposite)",
        "method_badge": "SMART-MULTI",
        "order_mode": "priority",
        "min_samples": 5,
        "max_cap": None,
        "steps": [
            {"col_key": "Dom_Elem_2", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-P-2", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Spread_C_vs_B", "mode": "range", "tolerance": 14.56, "enabled": True},
            {"col_key": "Channel_B_Score", "mode": "range", "tolerance": 12.145, "enabled": True},
            {"col_key": "Opposite_Count", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Channel_C_Score", "mode": "range", "tolerance": 7.08, "enabled": True},
            {"col_key": "Soft_Aspect_Count", "mode": "range", "tolerance": 1.0, "enabled": True},
        ],
    },
    {
        "id": "gold-largest-freq-step",
        "timeframe": "daily",
        "locked_builtin": True,
        "is_discovery_slot": False,
        "is_empty": False,
        "slot_type": "builtin",
        "name": "فرمول اولویت ۴ · گام‌به‌گام بیشترین تکرار همزادها (DAY ← PRIM/FINAL/ELE-P/GEO پنجره ۵ تا ۸)",
        "method_badge": "AUTO-STEP-5-8",
        "order_mode": "largest_freq",
        "min_samples": 5,
        "max_cap": 8,
        "steps": [
            {"col_key": "DAY", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "GEO-FIG", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-PRIM-1", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-PRIM-2", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-PRIM-3", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-PRIM-4", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-FINAL-1", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-FINAL-2", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-FINAL-3", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-FINAL-4", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-P-1", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-P-2", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-P-3", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-P-4", "mode": "exact", "tolerance": 0.0, "enabled": True},
        ],
    },
    {
        "id": "gold-day-bcd-astro",
        "timeframe": "daily",
        "locked_builtin": True,
        "is_discovery_slot": False,
        "is_empty": False,
        "slot_type": "builtin",
        "name": "فرمول اولویت ۵ · فاز BCD و قدرت نجومی (DAY ← BCD_Phase ← Polarity_Lock ← Spread ← Astro_Power)",
        "method_badge": "BCD-ASTRO",
        "order_mode": "priority",
        "min_samples": 5,
        "max_cap": None,
        "steps": [
            {"col_key": "DAY", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "BCD_Phase", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Polarity_Lock", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Spread_C_vs_B", "mode": "range", "tolerance": 14.56, "enabled": True},
            {"col_key": "Harmony_Ratio", "mode": "range", "tolerance": 0.08, "enabled": True},
            {"col_key": "Astro_Power_Pct", "mode": "range", "tolerance": 8.0, "enabled": True},
        ],
    },
]

# Verified Leak-Free Walk-Forward (`Week_End_Date < Target`) Weekly Priority Formulas on 790 Raw-Sum WEEKLY Rows (Zero DAY step)
DEFAULT_WEEKLY_PRIORITY_CHAINS: List[Dict[str, Any]] = [
    {
        "id": "gold-weekly-raw-default",
        "timeframe": "weekly",
        "locked_builtin": True,
        "is_discovery_slot": False,
        "is_empty": False,
        "slot_type": "builtin",
        "name": "فرمول هفتگی ۱ · پیش‌فرض جمع خام (Channel_D ← Fast5_Net ← ELE-P-3 ← Fast_Outer_Sync ← Opposite_W ← Fire_Cnt)",
        "method_badge": "GOLD-WEEKLY-RAW-DEFAULT",
        "order_mode": "priority",
        "min_samples": 4,
        "max_cap": None,
        "steps": [
            {"col_key": "Channel_D_Score", "mode": "range", "tolerance": 14.625, "enabled": True},
            {"col_key": "Fast5_Net", "mode": "range", "tolerance": 18.984, "enabled": True},
            {"col_key": "ELE-P-3", "mode": "range", "tolerance": 1.0, "enabled": True},
            {"col_key": "Fast_Outer_Sync", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Opposite_Weight", "mode": "range", "tolerance": 11.55, "enabled": True},
            {"col_key": "Fire_Count", "mode": "range", "tolerance": 6.7, "enabled": True},
        ],
    },
    {
        "id": "gold-weekly-bcd-raw",
        "timeframe": "weekly",
        "locked_builtin": True,
        "is_discovery_slot": False,
        "is_empty": False,
        "slot_type": "builtin",
        "name": "فرمول هفتگی ۲ · فاز BCD و هم‌فازی حاکم (BCD_Phase ← PRIM-1 ← Ruler_Sync ← Water_Cnt ← Same_Pct ← Fire_Cnt)",
        "method_badge": "WEEKLY-BCD-RAW",
        "order_mode": "priority",
        "min_samples": 5,
        "max_cap": None,
        "steps": [
            {"col_key": "BCD_Phase", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-PRIM-1", "mode": "range", "tolerance": 1.0, "enabled": True},
            {"col_key": "Ruler_Sync", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Water_Count", "mode": "range", "tolerance": 1.0, "enabled": True},
            {"col_key": "Same_Pct", "mode": "range", "tolerance": 5.3916, "enabled": True},
            {"col_key": "Fire_Count", "mode": "range", "tolerance": 4.02, "enabled": True},
        ],
    },
    {
        "id": "gold-weekly-largest-freq",
        "timeframe": "weekly",
        "locked_builtin": True,
        "is_discovery_slot": False,
        "is_empty": False,
        "slot_type": "builtin",
        "name": "فرمول هفتگی ۳ · گام‌به‌گام بیشترین تکرار همزادهای هفتگی (GEO/BCD/Dom_Elem/PRIM پنجره ۵ تا ۸)",
        "method_badge": "WEEKLY-STEP-5-8",
        "order_mode": "largest_freq",
        "min_samples": 5,
        "max_cap": 8,
        "steps": [
            {"col_key": "GEO-FIG", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "BCD_Phase", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Dom_Elem_1", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Dom_Elem_2", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Polarity_Lock", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-PRIM-1", "mode": "range", "tolerance": 1.0, "enabled": True},
            {"col_key": "ELE-PRIM-2", "mode": "range", "tolerance": 1.0, "enabled": True},
            {"col_key": "ELE-PRIM-3", "mode": "range", "tolerance": 1.0, "enabled": True},
            {"col_key": "ELE-PRIM-4", "mode": "range", "tolerance": 1.0, "enabled": True},
            {"col_key": "ELE-FINAL-1", "mode": "range", "tolerance": 1.0, "enabled": True},
            {"col_key": "ELE-FINAL-2", "mode": "range", "tolerance": 1.0, "enabled": True},
            {"col_key": "ELE-FINAL-3", "mode": "range", "tolerance": 1.0, "enabled": True},
            {"col_key": "ELE-FINAL-4", "mode": "range", "tolerance": 1.0, "enabled": True},
        ],
    },
    {
        "id": "gold-weekly-astro-spread",
        "timeframe": "weekly",
        "locked_builtin": True,
        "is_discovery_slot": False,
        "is_empty": False,
        "slot_type": "builtin",
        "name": "فرمول هفتگی ۴ · قدرت نجومی و رژیم اسپرد (Astro_Power_Pct ← Spread_Regime ← Polarity_Lock ← Channel_C ← Harmony_Ratio)",
        "method_badge": "WEEKLY-ASTRO-SPREAD",
        "order_mode": "priority",
        "min_samples": 4,
        "max_cap": None,
        "steps": [
            {"col_key": "Astro_Power_Pct", "mode": "range", "tolerance": 8.0, "enabled": True},
            {"col_key": "Spread_Regime", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Polarity_Lock", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Channel_C_Score", "mode": "range", "tolerance": 14.0, "enabled": True},
            {"col_key": "Harmony_Ratio", "mode": "range", "tolerance": 0.08, "enabled": True},
        ],
    },
    {
        "id": "gold-weekly-dom-outer",
        "timeframe": "weekly",
        "locked_builtin": True,
        "is_discovery_slot": False,
        "is_empty": False,
        "slot_type": "builtin",
        "name": "فرمول هفتگی ۵ · عناصر غالب و سیارات بیرونی (Dom_Elem_1 ← Dom_Elem_2 ← Outer5_Net ← Interaction_Regime ← ELE-FINAL-1)",
        "method_badge": "WEEKLY-DOM-OUTER",
        "order_mode": "priority",
        "min_samples": 4,
        "max_cap": None,
        "steps": [
            {"col_key": "Dom_Elem_1", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Dom_Elem_2", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "Outer5_Net", "mode": "range", "tolerance": 14.0, "enabled": True},
            {"col_key": "Interaction_Regime", "mode": "exact", "tolerance": 0.0, "enabled": True},
            {"col_key": "ELE-FINAL-1", "mode": "range", "tolerance": 1.0, "enabled": True},
        ],
    },
]

BUILTIN_DAILY_CHAIN_IDS: Tuple[str, ...] = tuple(c["id"] for c in DEFAULT_PRIORITY_CHAINS)
BUILTIN_WEEKLY_CHAIN_IDS: Tuple[str, ...] = tuple(c["id"] for c in DEFAULT_WEEKLY_PRIORITY_CHAINS)
ALL_BUILTIN_CHAIN_IDS: set[str] = set(BUILTIN_DAILY_CHAIN_IDS) | set(BUILTIN_WEEKLY_CHAIN_IDS)

ENSEMBLE_CHAIN_SPECS: Dict[str, Tuple[Dict[str, Any], ...]] = {
    "daily": (
        {
            "id": "ens_base3_union",
            "name": "🔒 توافق ۳ پایه (۱+۲+۳) · استخر یکتای کل (Union)",
            "method_badge": "ENS-BASE3-UNION",
            "ensemble_group": "base3",
            "pool_mode": "union",
        },
        {
            "id": "ens_base3_aligned",
            "name": "🔒 توافق ۳ پایه (۱+۲+۳) · استخر هم‌جهت اکثریت (Aligned)",
            "method_badge": "ENS-BASE3-ALIGNED",
            "ensemble_group": "base3",
            "pool_mode": "aligned",
        },
        {
            "id": "ens_ref3_union",
            "name": "🔒 توافق مرجع (پایه ۱ + کشف ۱ و ۲) · استخر یکتای کل (Union)",
            "method_badge": "ENS-REF3-UNION",
            "ensemble_group": "ref3",
            "pool_mode": "union",
        },
        {
            "id": "ens_ref3_aligned",
            "name": "🔒 توافق مرجع (پایه ۱ + کشف ۱ و ۲) · استخر هم‌جهت اکثریت (Aligned)",
            "method_badge": "ENS-REF3-ALIGNED",
            "ensemble_group": "ref3",
            "pool_mode": "aligned",
        },
        {
            "id": "ens_base5_union",
            "name": "🔒 اَبَرتوافق ۵ پایه (۱ تا ۵) · استخر یکتای کل (Union)",
            "method_badge": "ENS-BASE5-UNION",
            "ensemble_group": "base5",
            "pool_mode": "union",
        },
        {
            "id": "ens_base5_aligned",
            "name": "🔒 اَبَرتوافق ۵ پایه (۱ تا ۵) · استخر هم‌جهت اکثریت (Aligned)",
            "method_badge": "ENS-BASE5-ALIGNED",
            "ensemble_group": "base5",
            "pool_mode": "aligned",
        },
    ),
    "weekly": (
        {
            "id": "weekly_ens_base3_union",
            "name": "🔒 توافق ۳ پایه (۱+۲+۳) · استخر یکتای کل (Union)",
            "method_badge": "W-ENS-BASE3-UNION",
            "ensemble_group": "base3",
            "pool_mode": "union",
        },
        {
            "id": "weekly_ens_base3_aligned",
            "name": "🔒 توافق ۳ پایه (۱+۲+۳) · استخر هم‌جهت اکثریت (Aligned)",
            "method_badge": "W-ENS-BASE3-ALIGNED",
            "ensemble_group": "base3",
            "pool_mode": "aligned",
        },
        {
            "id": "weekly_ens_ref3_union",
            "name": "🔒 توافق مرجع (پایه ۱ + کشف ۱ و ۲) · استخر یکتای کل (Union)",
            "method_badge": "W-ENS-REF3-UNION",
            "ensemble_group": "ref3",
            "pool_mode": "union",
        },
        {
            "id": "weekly_ens_ref3_aligned",
            "name": "🔒 توافق مرجع (پایه ۱ + کشف ۱ و ۲) · استخر هم‌جهت اکثریت (Aligned)",
            "method_badge": "W-ENS-REF3-ALIGNED",
            "ensemble_group": "ref3",
            "pool_mode": "aligned",
        },
        {
            "id": "weekly_ens_base5_union",
            "name": "🔒 اَبَرتوافق ۵ پایه (۱ تا ۵) · استخر یکتای کل (Union)",
            "method_badge": "W-ENS-BASE5-UNION",
            "ensemble_group": "base5",
            "pool_mode": "union",
        },
        {
            "id": "weekly_ens_base5_aligned",
            "name": "🔒 اَبَرتوافق ۵ پایه (۱ تا ۵) · استخر هم‌جهت اکثریت (Aligned)",
            "method_badge": "W-ENS-BASE5-ALIGNED",
            "ensemble_group": "base5",
            "pool_mode": "aligned",
        },
    ),
}

ENSEMBLE_SPECS_BY_ID: Dict[str, Dict[str, Any]] = {
    spec["id"]: {"timeframe": tf_k, **spec}
    for tf_k, specs in ENSEMBLE_CHAIN_SPECS.items()
    for spec in specs
}
ALL_ENSEMBLE_CHAIN_IDS: set[str] = set(ENSEMBLE_SPECS_BY_ID.keys())


def _resolve_chain_min_rows(ch_obj: Dict[str, Any], tf: str) -> int:
    """Resolve dedicated min_rows / min_samples stored on a chain/slot (never overwriting with 7)."""
    fallback = 4 if str(tf or "daily").strip().lower() == "weekly" else 5
    for key in ("min_rows", "min_samples"):
        val = ch_obj.get(key)
        if val is not None:
            try:
                parsed = int(val)
                if parsed >= 1:
                    return parsed
            except (TypeError, ValueError):
                continue
    return fallback


def build_virtual_ensemble_chains(timeframe: str = "daily") -> List[Dict[str, Any]]:
    """Build the 6 read-only locked virtual ensemble chains for the requested timeframe."""
    tf_k = "weekly" if str(timeframe or "daily").strip().lower() == "weekly" else "daily"
    def_min = 4 if tf_k == "weekly" else 5
    out: List[Dict[str, Any]] = []
    for spec in ENSEMBLE_CHAIN_SPECS[tf_k]:
        out.append(
            {
                "id": spec["id"],
                "timeframe": tf_k,
                "locked_builtin": True,
                "is_ensemble": True,
                "is_discovery_slot": False,
                "is_empty": False,
                "slot_type": "ensemble",
                "ensemble_group": spec["ensemble_group"],
                "pool_mode": spec["pool_mode"],
                "name": spec["name"],
                "method_badge": spec["method_badge"],
                "order_mode": "priority",
                "min_samples": def_min,
                "min_rows": def_min,
                "max_cap": None,
                "steps": [],
            }
        )
    return out


DISCOVERY_SLOT_SPECS: Dict[str, Tuple[Tuple[str, int, str, str], ...]] = {
    "daily": (
        ("daily_discovery_1", 1, "🧪 فرمول کشف ۱", "DAILY-DISC-1"),
        ("daily_discovery_2", 2, "🧪 فرمول کشف ۲", "DAILY-DISC-2"),
    ),
    "weekly": (
        ("weekly_discovery_1", 1, "🧪 فرمول کشف ۱", "WEEKLY-DISC-1"),
        ("weekly_discovery_2", 2, "🧪 فرمول کشف ۲", "WEEKLY-DISC-2"),
    ),
}
ALL_DISCOVERY_SLOT_IDS: Dict[str, Tuple[str, int, str, str]] = {
    slot_id: (tf_key, slot_num, prefix_lbl, badge_code)
    for tf_key, items in DISCOVERY_SLOT_SPECS.items()
    for (slot_id, slot_num, prefix_lbl, badge_code) in items
}


def build_empty_discovery_slot(slot_id: str) -> Dict[str, Any]:
    tf_key, slot_num, prefix_lbl, badge_code = ALL_DISCOVERY_SLOT_IDS[slot_id]
    def_min = 4 if tf_key == "weekly" else 5
    return {
        "id": slot_id,
        "timeframe": tf_key,
        "locked_builtin": False,
        "is_discovery_slot": True,
        "discovery_slot": slot_num,
        "is_empty": True,
        "slot_type": f"discovery_{slot_num}",
        "name": f"{prefix_lbl} (خالی — آماده ذخیره از بهینه‌ساز)",
        "method_badge": badge_code,
        "order_mode": "priority",
        "min_samples": def_min,
        "min_rows": def_min,
        "max_cap": None,
        "steps": [],
    }


def build_discovery_slot_title(slot_id: str, steps: Sequence[Dict[str, Any]], custom_suffix: Optional[str] = None) -> str:
    _, _, prefix_lbl, _ = ALL_DISCOVERY_SLOT_IDS[slot_id]
    enabled_cols = [
        str(s.get("col_key") or "").replace("ELE-", "")
        for s in steps
        if s.get("col_key") and s.get("enabled", True)
    ]
    if not enabled_cols:
        enabled_cols = [str(s.get("col_key") or "").replace("ELE-", "") for s in steps if s.get("col_key")]
    if not enabled_cols:
        return f"{prefix_lbl} (خالی — آماده ذخیره از بهینه‌ساز)"
    chain_preview = " ← ".join(enabled_cols[:4])
    if len(enabled_cols) > 4:
        chain_preview += "…"
    if custom_suffix and custom_suffix.strip():
        clean = custom_suffix.strip()
        if clean.startswith(prefix_lbl):
            return clean
        return f"{prefix_lbl} · {clean}"
    return f"{prefix_lbl} · {chain_preview}"


def get_column_family_info(spec: ColumnSpec) -> Tuple[str, str]:
    """Return deterministic `(family_key, persian_family_label)` for any 94-col predictor."""
    if spec.index in (85, 86, 87):
        return "astro_power", "قدرت نجومی"
    if spec.group_id == 4:
        return "bcd_channel", "کانال BCD"
    if spec.index == 19:
        return "geomancy", "شکل رمل GEO"
    if spec.group_id == 1 and spec.index >= 5:
        return "elements_prim_p", "عناصر PRIM/P"
    if spec.index in (1, 22, 23, 24, 25, 26, 27, 28):
        return "calendar_ruler", "تقویم و حاکم"
    if spec.index in (40, 41, 42, 43):
        return "polarity_5x5", "قطبیت ۵×۵"
    if spec.group_id == 3:
        return "dom_elements", "عناصر غالب"
    if spec.group_id == 5:
        return "interaction", "برهم‌کنش"
    if spec.group_id == 6:
        return "planets_fast_outer", "سیارات Fast/Outer"
    return f"group_{spec.group_id}", spec.group_title


def weekly_candidate_sort_key(cand: Dict[str, Any], target_window: str = "composite") -> Tuple[Any, ...]:
    """
    Authoritative anti-overfit comparator for weekly optimizer candidates:
    When 13W and 26W win rates are tied, strictly breaks ties by:
      52W Win Rate ➔ 104W Win Rate ➔ TP1 Hit % ➔ 1Y PnL ($) ➔ Avg Confidence % ➔ Fewer Steps.
    """
    w1_wr = float(cand.get("w1_win_rate", cand.get("win_rate_1m", 0.0)))
    w2_wr = float(cand.get("w2_win_rate", cand.get("win_rate_6m", cand.get("win_rate_3m", 0.0))))
    w3_wr = float(cand.get("w3_win_rate", cand.get("win_rate_1y", 0.0)))
    w4_wr = float(cand.get("w4_win_rate", cand.get("win_rate_2y", 0.0)))
    tp1_pct = float(cand.get("tp1_hit_pct", 0.0))
    pnl_1y = float(cand.get("pnl_1y_usd", cand.get("w3_pnl_usd", 0.0)))
    avg_conf = float(cand.get("avg_confidence_pct", 0.0))
    steps_n = int(cand.get("steps_count", len(cand.get("steps") or [])))

    if target_window == "6m":
        primary = round(w2_wr, 4)
    elif target_window == "1y":
        primary = round(w3_wr, 4)
    elif target_window == "2y":
        primary = round(w4_wr, 4)
    elif target_window == "6m_1y":
        primary = round(w2_wr * 0.50 + w3_wr * 0.50, 4)
    else:
        # 'composite' / '3m_6m': short/medium blend first, then strict 52W -> 104W -> TP1 -> 1Y PnL -> Avg Conf
        primary = round(w1_wr * 0.45 + w2_wr * 0.55, 4)

    return (
        -primary,
        -round(w2_wr, 4),
        -round(w1_wr, 4),
        -round(w3_wr, 4),
        -round(w4_wr, 4),
        -round(tp1_pct, 4),
        -round(pnl_1y, 2),
        -round(avg_conf, 4),
        steps_n,
    )


def _clean_timeframe(timeframe: Optional[str]) -> str:
    return "weekly" if str(timeframe or "daily").strip().lower() == "weekly" else "daily"


def _iso_week_monday(iso_date: str) -> Tuple[str, str]:
    """Return (monday_iso, friday_iso) of the trading week containing iso_date."""
    dt = datetime.date.fromisoformat(iso_date)
    mon = dt - datetime.timedelta(days=dt.weekday())
    fri = mon + datetime.timedelta(days=4)
    return mon.isoformat(), fri.isoformat()


class _IndexedDataset:
    """Fast in-memory representation of a 94-column DAILY (3,914) or WEEKLY (790) slice for bitmask narrowing."""

    def __init__(self, parquet_path: Path, timeframe: str = "daily") -> None:
        self.timeframe = _clean_timeframe(timeframe)
        str_cols = ", ".join(c.str_col for c in COLUMNS_94)
        num_specs = [c for c in COLUMNS_94 if c.has_numeric]
        num_cols = ", ".join(c.num_col for c in num_specs)
        escaped_pq = str(parquet_path).replace("'", "''")

        local_conn = duckdb.connect(database=":memory:")
        try:
            pq_cols = {
                r[0]
                for r in local_conn.execute(
                    f"DESCRIBE SELECT * FROM read_parquet('{escaped_pq}')"
                ).fetchall()
            }
            has_week_meta = {"is_weekly", "week_start_date", "week_end_date", "trading_days_count"}.issubset(pq_cols)
            meta_expr = (
                "week_start_date, week_end_date, trading_days_count"
                if has_week_meta
                else "'' AS week_start_date, '' AS week_end_date, 1 AS trading_days_count"
            )
            if self.timeframe == "weekly":
                where_slice = "is_weekly AND norm_date <> ''" if "is_weekly" in pq_cols else "s01 = 'WEEKLY' AND norm_date <> ''"
            else:
                where_slice = "is_daily AND norm_date <> ''"

            rows = local_conn.execute(
                f"""
                SELECT row_order, norm_date, actual_dir_norm, {meta_expr}, {str_cols}, {num_cols}
                FROM read_parquet('{escaped_pq}')
                WHERE {where_slice}
                ORDER BY norm_date ASC, row_order ASC
                """
            ).fetchall()
        finally:
            local_conn.close()

        self.total_daily = len(rows)
        self.row_orders: List[int] = []
        self.dates: List[str] = []
        self.actual_dirs: List[str] = []
        self.week_start_dates: List[str] = []
        self.week_end_dates: List[str] = []
        self.trading_days_counts: List[int] = []
        self.str_by_col: Dict[int, List[str]] = {c.index: [] for c in COLUMNS_94}
        self.num_by_col: Dict[int, List[Optional[float]]] = {c.index: [] for c in num_specs}

        str_offset = 6
        num_offset = 6 + 94
        for r in rows:
            self.row_orders.append(int(r[0]))
            nd = r[1] or ""
            self.dates.append(nd)
            self.actual_dirs.append(r[2] or "")
            self.week_start_dates.append(r[3] or nd)
            self.week_end_dates.append(r[4] or nd)
            self.trading_days_counts.append(int(r[5] or (5 if self.timeframe == "weekly" else 1)))
            for idx_0, c in enumerate(COLUMNS_94):
                self.str_by_col[c.index].append(r[str_offset + idx_0] or "")
            for n_i, c in enumerate(num_specs):
                val = r[num_offset + n_i]
                self.num_by_col[c.index].append(float(val) if val is not None else None)

        self.date_to_pos: Dict[str, int] = {d: i for i, d in enumerate(self.dates)}

        # Settled subset indices (actual_dir in UP, DOWN)
        self.settled_positions: List[int] = [
            i for i, ad in enumerate(self.actual_dirs) if ad in ("UP", "DOWN")
        ]
        self.pending_positions: List[int] = [
            i for i, ad in enumerate(self.actual_dirs) if ad == "PENDING"
        ]
        self.num_settled = len(self.settled_positions)

        self.settled_dates: List[str] = [self.dates[p] for p in self.settled_positions]
        self.up_mask: int = 0
        self.valid_settled_mask: int = 0
        self.settled_opens: List[Optional[float]] = []
        self.settled_closes: List[Optional[float]] = []
        self.settled_price_changes: List[float] = []
        self.settled_returns: List[float] = []
        p_open_list = self.num_by_col.get(89, [None] * self.total_daily)
        p_close_list = self.num_by_col.get(90, [None] * self.total_daily)
        p_chg_list = self.num_by_col.get(91, [None] * self.total_daily)
        p_ret_list = self.num_by_col.get(92, [None] * self.total_daily)

        for s_bit, pos in enumerate(self.settled_positions):
            if self.actual_dirs[pos] == "UP":
                self.up_mask |= 1 << s_bit
            op_v = p_open_list[pos]
            cl_v = p_close_list[pos]
            ch_v = p_chg_list[pos]
            rt_v = p_ret_list[pos]
            self.settled_opens.append(op_v)
            self.settled_closes.append(cl_v)
            self.settled_price_changes.append(float(ch_v) if ch_v is not None else 0.0)
            self.settled_returns.append(float(rt_v) if rt_v is not None else 0.0)
            if (
                op_v is not None
                and op_v > 0
                and cl_v is not None
                and cl_v > 0
                and ch_v is not None
                and rt_v is not None
                and not (math.isnan(op_v) or math.isnan(cl_v) or math.isnan(ch_v) or math.isnan(rt_v))
                and not (math.isinf(op_v) or math.isinf(cl_v) or math.isinf(ch_v) or math.isinf(rt_v))
            ):
                self.valid_settled_mask |= 1 << s_bit
        self.down_mask: int = ((1 << self.num_settled) - 1) ^ self.up_mask

        # Pre-index exact formatted string masks over settled_positions for ALL non-blank columns (1..94)
        # and sorted prefix-XOR numeric range indexes for all numeric columns
        self.cat_masks: Dict[int, Dict[str, int]] = {}
        self.col_bounds: Dict[int, Tuple[float, float]] = {}
        self.sorted_num_index: Dict[int, Tuple[List[float], List[int]]] = {}

        non_pred = NON_PREDICTIVE_INDICES_WEEKLY if self.timeframe == "weekly" else NON_PREDICTIVE_INDICES
        # Similarity columns used only for deterministic tie-breaking inside a tied Excel subset
        self.tie_feature_cols: List[int] = [
            c.index
            for c in COLUMNS_94
            if c.index not in non_pred and c.kind in ("categorical", "discrete_numeric")
        ]

        for c in COLUMNS_94:
            if c.kind == "blank":
                continue
            by_str: Dict[str, int] = {}
            c_strs = self.str_by_col[c.index]
            for s_bit, pos in enumerate(self.settled_positions):
                sv = c_strs[pos]
                if sv != "":
                    by_str[sv] = by_str.get(sv, 0) | (1 << s_bit)
            self.cat_masks[c.index] = by_str

            if c.has_numeric:
                c_nums = self.num_by_col[c.index]
                pairs: List[Tuple[float, int]] = []
                for s_bit, pos in enumerate(self.settled_positions):
                    nv = c_nums[pos]
                    if nv is not None:
                        pairs.append((nv, s_bit))
                if pairs:
                    pairs.sort(key=lambda x: x[0])
                    s_vals = [p[0] for p in pairs]
                    prefix_masks: List[int] = [0] * (len(pairs) + 1)
                    acc = 0
                    for idx_p, (_, bit_i) in enumerate(pairs):
                        acc |= 1 << bit_i
                        prefix_masks[idx_p + 1] = acc
                    self.col_bounds[c.index] = (s_vals[0], s_vals[-1])
                    self.sorted_num_index[c.index] = (s_vals, prefix_masks)

    def range_bitmask(self, col_index: int, lo: float, hi: float) -> int:
        """O(log N) exact bitmask of all settled rows where lo <= num_val <= hi."""
        entry = self.sorted_num_index.get(col_index)
        if not entry:
            return 0
        s_vals, prefix_masks = entry
        left = bisect.bisect_left(s_vals, lo - 1e-9)
        right = bisect.bisect_right(s_vals, hi + 1e-9)
        if right <= left:
            return 0
        return prefix_masks[right] ^ prefix_masks[left]

    def walk_forward_pool_mask(self, target_date: str, include_today: bool = False) -> int:
        """Bitmask of settled rows strictly before target_date (or all settled if include_today=True)."""
        if include_today:
            return (1 << self.num_settled) - 1
        cutoff = bisect.bisect_left(self.settled_dates, target_date)
        if cutoff <= 0:
            return 0
        return (1 << cutoff) - 1

    def resolve_nearest_date(self, requested_date: Optional[str]) -> str:
        """
        Resolve `requested_date` to an exact date in `self.dates` (for WEEKLY mode, maps any intra-week date
        like '2026-12-16' to its enclosing week's `week_end_date` '2026-12-18', or falls back to last settled date).
        """
        t_date = (requested_date or "").strip()
        if t_date in self.date_to_pos:
            return t_date
        if t_date and self.timeframe == "weekly" and self.dates:
            idx = bisect.bisect_left(self.dates, t_date)
            if idx < len(self.dates):
                # Check if t_date falls within [week_start_date, week_end_date] of idx
                ws = self.week_start_dates[idx]
                we = self.week_end_dates[idx]
                if ws <= t_date <= we:
                    return self.dates[idx]
                # Or closest weekly end date >= t_date if within 6 days
                try:
                    d_req = datetime.date.fromisoformat(t_date)
                    d_we = datetime.date.fromisoformat(self.dates[idx])
                    if abs((d_we - d_req).days) <= 6:
                        return self.dates[idx]
                except ValueError:
                    pass
        return self.settled_dates[-1] if self.settled_dates else self.dates[-1]

    def format_row_summary(
        self,
        daily_pos: int,
        compact: bool = True,
        extra_keys: Sequence[str] = (),
    ) -> Dict[str, Any]:
        """Format a single daily or weekly row into UI-friendly dictionary."""
        close_p = self.num_by_col[90][daily_pos]
        open_p = self.num_by_col[89][daily_pos]
        chg_p = self.num_by_col[91][daily_pos]
        ret_p = self.num_by_col[92][daily_pos]
        price_val = close_p if close_p is not None else open_p

        if compact:
            wanted = set(KEY_GRID_COLUMNS) | set(CORE_3X3_COLUMNS) | set(extra_keys) | {"Is_Same_Weekday", "Ruler_Sync"}
            cells = {
                c.col_key: self.str_by_col[c.index][daily_pos]
                for c in COLUMNS_94
                if c.col_key in wanted
            }
        else:
            cells = {c.col_key: self.str_by_col[c.index][daily_pos] for c in COLUMNS_94}

        return {
            "row_order": self.row_orders[daily_pos],
            "timeframe": self.timeframe,
            "date": self.dates[daily_pos],
            "date_raw": self.str_by_col[2][daily_pos] or self.dates[daily_pos],
            "week_start_date": self.week_start_dates[daily_pos],
            "week_end_date": self.week_end_dates[daily_pos],
            "trading_days_count": self.trading_days_counts[daily_pos],
            "days_badge": self.str_by_col[23][daily_pos] if self.timeframe == "weekly" else "",
            "day": self.str_by_col[1][daily_pos],
            "weekday": self.str_by_col[22][daily_pos],
            "price": price_val,
            "open_price": open_p,
            "close_price": close_p,
            "price_change": chg_p,
            "return_pct": ret_p,
            "actual_dir": self.actual_dirs[daily_pos],
            "prim": [
                self.str_by_col[15][daily_pos],
                self.str_by_col[16][daily_pos],
                self.str_by_col[17][daily_pos],
                self.str_by_col[18][daily_pos],
            ],
            "final": [
                self.str_by_col[10][daily_pos],
                self.str_by_col[11][daily_pos],
                self.str_by_col[12][daily_pos],
                self.str_by_col[13][daily_pos],
            ],
            "ele_p": [
                self.str_by_col[5][daily_pos],
                self.str_by_col[6][daily_pos],
                self.str_by_col[7][daily_pos],
                self.str_by_col[8][daily_pos],
            ],
            "geo_fig": self.str_by_col[19][daily_pos],
            "cells": cells,
        }


class SmartNarrowingEngine:
    """High-speed 100% database-driven Smart Narrowing, 94-Col Excel AutoFilter & Walk-Forward Optimizer."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._cache: Dict[Tuple[str, str], Tuple[int, _IndexedDataset]] = {}
        self._member_eval_cache: Dict[Tuple[Any, ...], Dict[int, Dict[str, Any]]] = {}
        self._ensemble_window_cache: Dict[Tuple[Any, ...], Dict[str, Any]] = {}

    def _get_indexed(
        self,
        profile_id: str,
        parquet_path: Path,
        conn: Optional[duckdb.DuckDBPyConnection] = None,
        tbl: str = "",
        timeframe: str = "daily",
    ) -> _IndexedDataset:
        tf = _clean_timeframe(timeframe)
        mtime = parquet_path.stat().st_mtime_ns
        cache_key = (profile_id, tf)
        with self._lock:
            cached = self._cache.get(cache_key)
            if cached and cached[0] == mtime:
                return cached[1]
            indexed = _IndexedDataset(parquet_path, timeframe=tf)
            self._cache[cache_key] = (mtime, indexed)
            return indexed

    def invalidate(self, profile_id: str) -> None:
        with self._lock:
            for k in list(self._cache.keys()):
                if k[0] == profile_id:
                    self._cache.pop(k, None)
            for mk in list(self._member_eval_cache.keys()):
                if mk[0] == profile_id:
                    self._member_eval_cache.pop(mk, None)
            for ek in list(self._ensemble_window_cache.keys()):
                if ek[0] == profile_id:
                    self._ensemble_window_cache.pop(ek, None)

    def invalidate_chain_caches(self) -> None:
        """Clear cached member & ensemble evaluations after discovery/custom priority chain updates."""
        with self._lock:
            self._member_eval_cache.clear()
            self._ensemble_window_cache.clear()

    def get_settled_closes_map(self, profile_id: str, parquet_path: Path) -> Dict[str, float]:
        """Return `{date_str: close_price}` for all valid settled daily & weekly rows in O(N) memory scan."""
        out: Dict[str, float] = {}
        for tf in ("daily", "weekly"):
            idx_ds = self._get_indexed(profile_id, parquet_path, timeframe=tf)
            for d_str, cl in zip(idx_ds.settled_dates, idx_ds.settled_closes):
                if cl is not None and not math.isnan(cl) and not math.isinf(cl) and cl > 0:
                    out[d_str] = round(float(cl), 2)
        return out

    def get_column_default_tolerances(
        self,
        profile_id: str,
        parquet_path: Path,
        timeframe: str = "daily",
    ) -> Dict[str, Dict[str, Any]]:
        """
        Compute empirical default step mode (`exact` vs `range`) and `±tolerance` strictly from
        the real Excel distribution (`col_bounds`) of the active `daily` or `weekly` dataset.
        """
        tf = _clean_timeframe(timeframe)
        idx_ds = self._get_indexed(profile_id, parquet_path, timeframe=tf)
        non_pred = NON_PREDICTIVE_INDICES_WEEKLY if tf == "weekly" else NON_PREDICTIVE_INDICES
        out: Dict[str, Dict[str, Any]] = {}
        for c in COLUMNS_94:
            if c.kind == "blank" or c.is_outcome:
                continue
            fam_key, fam_lbl = get_column_family_info(c)
            eligible = c.index not in non_pred
            if c.has_numeric and c.index in idx_ds.col_bounds:
                mn, mx = idx_ds.col_bounds[c.index]
                span = mx - mn if mx > mn else 0.0
                if c.kind == "discrete_numeric":
                    tol = 1.0 if span <= 35.0 else float(max(1.0, round(span * 0.08)))
                elif c.index == 28:
                    # Weekly Ruler_Sync integer count 0..5
                    tol = 1.0
                else:
                    tol = round(span * 0.08, 4)
                mode = "range" if tol > 0 else "exact"
                out[c.col_key] = {
                    "col_key": c.col_key,
                    "eligible": eligible,
                    "mode": mode,
                    "tolerance": tol,
                    "has_numeric_bounds": True,
                    "excel_min": round(float(mn), 4),
                    "excel_max": round(float(mx), 4),
                    "family_key": fam_key,
                    "family_label": fam_lbl,
                }
            else:
                out[c.col_key] = {
                    "col_key": c.col_key,
                    "eligible": eligible,
                    "mode": "exact",
                    "tolerance": 0.0,
                    "has_numeric_bounds": False,
                    "excel_min": None,
                    "excel_max": None,
                    "family_key": fam_key,
                    "family_label": fam_lbl,
                }
        return out

    def compute_formula_consensus(
        self,
        profile_id: str,
        parquet_path: Path,
        chains_for_tf: Sequence[Dict[str, Any]],
        target_date: Optional[str] = None,
        timeframe: str = "daily",
    ) -> Dict[str, Any]:
        """
        Evaluate leak-free Walk-Forward (`Date < Target` / `Week_End_Date < Target`) signals across
        the active reference formulas:
          1. Base Formula 1 (`فرمول پایه ۱`)
          2. Discovery Slot 1 (`🧪 فرمول کشف ۱`, when populated)
          3. Discovery Slot 2 (`🧪 فرمول کشف ۲`, when populated)
        """
        t0 = time.perf_counter()
        tf = _clean_timeframe(timeframe)
        idx_ds = self._get_indexed(profile_id, parquet_path, timeframe=tf)
        if idx_ds.total_daily == 0:
            raise ValueError("دیتابیس خالی است.")

        t_date = idx_ds.resolve_nearest_date(target_date)
        t_pos = idx_ds.date_to_pos[t_date]
        strict_pool = idx_ds.walk_forward_pool_mask(t_date, include_today=False)

        base_id = "gold-weekly-raw-default" if tf == "weekly" else "gold-weekly-90plus"
        disc1_id = "weekly_discovery_1" if tf == "weekly" else "daily_discovery_1"
        disc2_id = "weekly_discovery_2" if tf == "weekly" else "daily_discovery_2"

        by_id = {str(ch.get("id") or ""): ch for ch in chains_for_tf}
        base_chain = by_id.get(base_id) or next(
            (ch for ch in chains_for_tf if ch.get("locked_builtin")),
            (DEFAULT_WEEKLY_PRIORITY_CHAINS[0] if tf == "weekly" else DEFAULT_PRIORITY_CHAINS[0]),
        )

        ref_specs: List[Tuple[str, str, Dict[str, Any]]] = [("builtin_1", "پایه ۱", base_chain)]
        for slot_type, short_lbl, sid in (
            ("discovery_1", "کشف ۱", disc1_id),
            ("discovery_2", "کشف ۲", disc2_id),
        ):
            ch_obj = by_id.get(sid)
            if ch_obj and not ch_obj.get("is_empty", False) and (ch_obj.get("steps") or []):
                ref_specs.append((slot_type, short_lbl, ch_obj))

        formulas_out: List[Dict[str, Any]] = []
        up_votes = 0
        down_votes = 0

        for slot_type, short_lbl, ch_obj in ref_specs:
            resolved = self._resolve_chain_steps(ch_obj.get("steps") or [])
            safe_min = _resolve_chain_min_rows(ch_obj, tf)
            max_cap = ch_obj.get("max_cap")
            ord_mode = str(ch_obj.get("order_mode") or "priority")

            ev = self._evaluate_day_narrowing(
                idx_ds=idx_ds,
                target_pos=t_pos,
                initial_pool_mask=strict_pool,
                resolved_chain=resolved,
                safe_min=safe_min,
                max_cap=max_cap,
                order_mode=ord_mode,
                record_trace=False,
            )
            p_mask = ev["pool_mask"]
            up_c = ev["up_count"]
            dn_c = ev["down_count"]
            fin_n = ev["final_count"]
            p_dir = ev["predicted_dir"]
            conf_pct = round(max(up_c, dn_c) / fin_n * 100.0, 1) if fin_n > 0 else 50.0

            # Extract highest twin date in p_mask to guarantee strict Date < Target auditability
            # Exclude fallback only when t_pos is very first historical row (strict_pool == 0)
            max_twin_dt: Optional[str] = None
            if strict_pool != 0 and p_mask != 0:
                msb = p_mask.bit_length() - 1
                if 0 <= msb < len(idx_ds.settled_dates):
                    max_twin_dt = idx_ds.settled_dates[msb]

            if p_dir == "UP":
                up_votes += 1
            else:
                down_votes += 1

            formulas_out.append(
                {
                    "chain_id": str(ch_obj.get("id") or ""),
                    "slot_type": slot_type,
                    "short_label": short_lbl,
                    "name": str(ch_obj.get("name") or short_lbl),
                    "order_mode": ord_mode,
                    "min_samples": safe_min,
                    "min_rows": safe_min,
                    "predicted_dir": p_dir,
                    "confidence_pct": conf_pct,
                    "up_count": up_c,
                    "down_count": dn_c,
                    "final_count": fin_n,
                    "max_twin_date": max_twin_dt,
                }
            )

        total_eval = len(formulas_out)
        if up_votes > down_votes:
            consensus_dir = "UP"
            agree_cnt = up_votes
        elif down_votes > up_votes:
            consensus_dir = "DOWN"
            agree_cnt = down_votes
        else:
            # 1 vs 1 split when only 1 discovery slot is populated: anchor direction to higher confidence or Base 1
            best_f = max(formulas_out, key=lambda x: x["confidence_pct"]) if formulas_out else None
            consensus_dir = best_f["predicted_dir"] if best_f else "UP"
            agree_cnt = 1

        is_unanimous = agree_cnt == total_eval
        badge_text = (
            f"توافق {agree_cnt} از {total_eval}: {consensus_dir} ★"
            if is_unanimous
            else f"توافق {agree_cnt} از {total_eval}: {consensus_dir} ⚠️"
        )

        return {
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "timeframe": tf,
            "target_date": t_date,
            "strict_walk_forward": True,
            "consensus_dir": consensus_dir,
            "agree_count": agree_cnt,
            "total_evaluated": total_eval,
            "up_votes": up_votes,
            "down_votes": down_votes,
            "is_unanimous": is_unanimous,
            "has_discovery": total_eval >= 2,
            "badge_text": badge_text,
            "formulas": formulas_out,
        }

    @staticmethod
    def build_consensus_sizing_meta(
        predicted_dir: str,
        is_ensemble: bool = False,
        ensemble_meta: Optional[Dict[str, Any]] = None,
        formula_consensus: Optional[Dict[str, Any]] = None,
        consensus_sizing_enabled: bool = True,
    ) -> Dict[str, Any]:
        """
        Pure 100% empirical Consensus-Scaled Quarter-Kelly & Dynamic Barbell Split metadata:
          - Ensemble active (`is_ensemble=True`, 3 or 5 members):
              * 3/3 or 5/5 (unanimous) -> FULL     | multiplier=1.00 | Barbell 70/30
              * 4/5                    -> STRONG   | multiplier=0.80 | Barbell 80/20
              * 2/3 or 3/5             -> CAUTIOUS | multiplier=0.50 | Barbell 85/15
          - Single chain / Manual active (`is_ensemble=False`), compared leak-free against 3 reference formulas:
              * Aligned with unanimous ref (3/3) -> FULL       | multiplier=1.00 | Barbell 70/30
              * Aligned with majority ref  (2/3) -> CAUTIOUS   | multiplier=0.50 | Barbell 85/15
              * Opposing majority ref (1/3, 0/3) -> CONTRARIAN | multiplier=0.25 | Barbell 100/0 (0 Sniper)
          - When `consensus_sizing_enabled=False`, effective_multiplier reverts to 1.00 and Barbell split to 70/30.
        """
        fa_digits = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")

        def _fa(num: int) -> str:
            return str(int(num)).translate(fa_digits)

        pred = "DOWN" if str(predicted_dir or "UP").strip().upper() == "DOWN" else "UP"
        enabled = bool(consensus_sizing_enabled)

        if is_ensemble and isinstance(ensemble_meta, dict):
            source = "ensemble"
            total_members = max(1, int(ensemble_meta.get("total_members") or 1))
            agree_count = max(1, min(total_members, int(ensemble_meta.get("agree_count") or 1)))
            aligned_votes = agree_count
            ref_agree_count = agree_count
            cons_dir = pred
            is_aligned = True

            if agree_count >= total_members:
                tier = "FULL"
                raw_mult = 1.00
                raw_anchor_pct, raw_sniper_pct = 70, 30
                badge_text = (
                    f"توافق کامل {_fa(agree_count)} از {_fa(total_members)} ★ · "
                    f"سایز ۱۰۰٪ (1.00x) · باربل ۷۰/۳۰"
                )
            elif total_members == 5 and agree_count == 4:
                tier = "STRONG"
                raw_mult = 0.80
                raw_anchor_pct, raw_sniper_pct = 80, 20
                badge_text = (
                    f"توافق قوی {_fa(agree_count)} از {_fa(total_members)} · "
                    f"سایز ۸۰٪ (0.80x) · باربل ۸۰/۲۰"
                )
            else:
                tier = "CAUTIOUS"
                raw_mult = 0.50
                raw_anchor_pct, raw_sniper_pct = 85, 15
                badge_text = (
                    f"توافق مرزی {_fa(agree_count)} از {_fa(total_members)} ⚠️ · "
                    f"سایز احتیاطی ۵۰٪ (0.50x) · باربل دفاعی ۸۵/۱۵"
                )
        elif isinstance(formula_consensus, dict) and int(formula_consensus.get("total_evaluated") or 0) > 0:
            source = "reference_consensus"
            total_members = max(1, int(formula_consensus.get("total_evaluated") or 1))
            cons_dir = (
                "DOWN"
                if str(formula_consensus.get("consensus_dir") or pred).strip().upper() == "DOWN"
                else "UP"
            )
            up_v = int(formula_consensus.get("up_votes") or 0)
            dn_v = int(formula_consensus.get("down_votes") or 0)
            aligned_votes = up_v if pred == "UP" else dn_v
            ref_agree_count = max(1, int(formula_consensus.get("agree_count") or max(up_v, dn_v, 1)))
            agree_count = aligned_votes
            is_aligned = pred == cons_dir

            if not is_aligned:
                tier = "CONTRARIAN"
                raw_mult = 0.25
                raw_anchor_pct, raw_sniper_pct = 100, 0
                badge_text = (
                    f"خلاف اجماع مرجع ({_fa(aligned_votes)} از {_fa(total_members)}) ⛔ · "
                    f"سایز حداقلی ۲۵٪ (0.25x) · فقط لنگر امن ۱۰۰/۰"
                )
            elif aligned_votes >= total_members:
                tier = "FULL"
                raw_mult = 1.00
                raw_anchor_pct, raw_sniper_pct = 70, 30
                badge_text = (
                    f"توافق کامل {_fa(aligned_votes)} از {_fa(total_members)} ★ · "
                    f"سایز ۱۰۰٪ (1.00x) · باربل ۷۰/۳۰"
                )
            else:
                tier = "CAUTIOUS"
                raw_mult = 0.50
                raw_anchor_pct, raw_sniper_pct = 85, 15
                badge_text = (
                    f"توافق مرزی {_fa(aligned_votes)} از {_fa(total_members)} ⚠️ · "
                    f"سایز احتیاطی ۵۰٪ (0.50x) · باربل دفاعی ۸۵/۱۵"
                )
        else:
            source = "reference_consensus"
            total_members = 1
            agree_count = 1
            aligned_votes = 1
            ref_agree_count = 1
            cons_dir = pred
            is_aligned = True
            tier = "FULL"
            raw_mult = 1.00
            raw_anchor_pct, raw_sniper_pct = 70, 30
            badge_text = "توافق کامل ۱ از ۱ ★ · سایز ۱۰۰٪ (1.00x) · باربل ۷۰/۳۰"

        eff_mult = round(float(raw_mult if enabled else 1.00), 2)
        eff_anchor_pct = int(raw_anchor_pct if enabled else 70)
        eff_sniper_pct = int(raw_sniper_pct if enabled else 30)
        eff_split_label = f"{eff_anchor_pct}/{eff_sniper_pct}"
        raw_split_label = f"{raw_anchor_pct}/{raw_sniper_pct}"

        return {
            "enabled": enabled,
            "consensus_sizing_enabled": enabled,
            "source": source,
            "tier": tier,
            "predicted_dir": pred,
            "consensus_dir": cons_dir,
            "is_aligned_with_consensus": is_aligned,
            "agree_count": agree_count,
            "aligned_votes": aligned_votes,
            "reference_agree_count": ref_agree_count,
            "total_members": total_members,
            "vote_ratio_label": f"{aligned_votes}/{total_members}",
            "raw_multiplier": round(float(raw_mult), 2),
            "effective_multiplier": eff_mult,
            "multiplier": eff_mult,
            "raw_anchor_weight_pct": int(raw_anchor_pct),
            "raw_sniper_weight_pct": int(raw_sniper_pct),
            "anchor_weight_pct": eff_anchor_pct,
            "sniper_weight_pct": eff_sniper_pct,
            "raw_barbell_split_label": raw_split_label,
            "barbell_split_label": eff_split_label,
            "badge_text": badge_text,
            "effective_badge_text": (
                badge_text
                if enabled
                else f"ضریب هوشمند غیرفعال · سایز ۱۰۰٪ (1.00x) · باربل ۷۰/۳۰ [وضعیت توافق: {tier}]"
            ),
        }

    # ---- Virtual Locked Ensemble Engine (6 Read-Only Multi-Base & Reference Ensembles: Union vs Aligned) ----
    def _compile_member_chain(
        self,
        ch_obj: Dict[str, Any],
        slot_type: str,
        short_label: str,
        tf: str,
    ) -> Dict[str, Any]:
        resolved = self._resolve_chain_steps(ch_obj.get("steps") or [])
        safe_min = _resolve_chain_min_rows(ch_obj, tf)
        raw_cap = ch_obj.get("max_cap")
        max_cap = int(raw_cap) if (raw_cap is not None and int(raw_cap) > 0) else None
        ord_mode = str(ch_obj.get("order_mode") or "priority")
        cid = str(ch_obj.get("id") or short_label)
        sig = (
            cid,
            ord_mode,
            safe_min,
            max_cap,
            tuple((sp.col_key, md, round(tl, 6)) for sp, md, tl in resolved),
        )
        return {
            "chain_id": cid,
            "slot_type": slot_type,
            "short_label": short_label,
            "name": str(ch_obj.get("name") or short_label),
            "method_badge": str(ch_obj.get("method_badge") or cid.upper()),
            "order_mode": ord_mode,
            "min_samples": safe_min,
            "min_rows": safe_min,
            "max_cap": max_cap,
            "resolved_chain": resolved,
            "member_sig": sig,
        }

    def _resolve_ensemble_members(
        self,
        ensemble_id: str,
        tf: str,
        chains_for_tf: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> Tuple[Dict[str, Any], List[Dict[str, Any]], List[str]]:
        ens_spec = ENSEMBLE_SPECS_BY_ID.get(str(ensemble_id or "").strip())
        if ens_spec is None:
            raise KeyError(f"فرمول توافقی '{ensemble_id}' یافت نشد.")
        base_list = DEFAULT_WEEKLY_PRIORITY_CHAINS if tf == "weekly" else DEFAULT_PRIORITY_CHAINS
        by_id = {str(ch.get("id") or ""): ch for ch in (chains_for_tf or [])}
        persian_nums = ("۱", "۲", "۳", "۴", "۵")

        group = ens_spec["ensemble_group"]
        compiled: List[Dict[str, Any]] = []
        empty_slots: List[str] = []

        if group == "base3":
            for idx_b in range(min(3, len(base_list))):
                b_ch = base_list[idx_b]
                compiled.append(
                    self._compile_member_chain(
                        b_ch,
                        f"builtin_{idx_b + 1}",
                        f"پایه {persian_nums[idx_b]}",
                        tf,
                    )
                )
        elif group == "base5":
            for idx_b in range(min(5, len(base_list))):
                b_ch = base_list[idx_b]
                compiled.append(
                    self._compile_member_chain(
                        b_ch,
                        f"builtin_{idx_b + 1}",
                        f"پایه {persian_nums[idx_b]}",
                        tf,
                    )
                )
        else:
            # 'ref3': Base 1 + live Discovery 1 + live Discovery 2 (dynamically synced with top Formula Consensus)
            compiled.append(
                self._compile_member_chain(base_list[0], "builtin_1", "پایه ۱", tf)
            )
            disc1_id = "weekly_discovery_1" if tf == "weekly" else "daily_discovery_1"
            disc2_id = "weekly_discovery_2" if tf == "weekly" else "daily_discovery_2"
            for slot_type, short_lbl, sid in (
                ("discovery_1", "کشف ۱", disc1_id),
                ("discovery_2", "کشف ۲", disc2_id),
            ):
                ch_obj = by_id.get(sid)
                if ch_obj and not ch_obj.get("is_empty", False) and (ch_obj.get("steps") or []):
                    compiled.append(self._compile_member_chain(ch_obj, slot_type, short_lbl, tf))
                else:
                    empty_slots.append(short_lbl)

        return ens_spec, compiled, empty_slots

    def _get_cached_member_eval(
        self,
        profile_id: str,
        pq_mtime: int,
        idx_ds: _IndexedDataset,
        member: Dict[str, Any],
        target_pos: int,
        initial_pool_mask: int,
        use_cache: bool = True,
    ) -> Dict[str, Any]:
        cache_key = (profile_id, idx_ds.timeframe, pq_mtime, member["member_sig"])
        if use_cache:
            with self._lock:
                by_pos = self._member_eval_cache.get(cache_key)
                if by_pos is not None and target_pos in by_pos:
                    return by_pos[target_pos]

        ev = self._evaluate_day_narrowing(
            idx_ds=idx_ds,
            target_pos=target_pos,
            initial_pool_mask=initial_pool_mask,
            resolved_chain=member["resolved_chain"],
            safe_min=member["min_samples"],
            max_cap=member["max_cap"],
            order_mode=member["order_mode"],
            record_trace=False,
        )
        p_mask = ev["pool_mask"]
        if initial_pool_mask != 0:
            p_mask &= initial_pool_mask
        up_c = (p_mask & idx_ds.up_mask).bit_count()
        fin_n = p_mask.bit_count()
        dn_c = fin_n - up_c
        p_dir = ev["predicted_dir"]
        conf_pct = round(max(up_c, dn_c) / fin_n * 100.0, 1) if fin_n > 0 else 50.0
        max_twin_dt: Optional[str] = None
        if initial_pool_mask != 0 and p_mask != 0:
            msb = p_mask.bit_length() - 1
            if 0 <= msb < len(idx_ds.settled_dates):
                max_twin_dt = idx_ds.settled_dates[msb]

        compact_ev = {
            "pool_mask": p_mask,
            "up_count": up_c,
            "down_count": dn_c,
            "final_count": fin_n,
            "predicted_dir": p_dir,
            "confidence_pct": conf_pct,
            "tie_broken_by": ev["tie_broken_by"],
            "applied_steps": ev["applied_steps"],
            "skipped_steps": ev["skipped_steps"],
            "applied_summary": ev["applied_summary"],
            "max_twin_date": max_twin_dt,
        }
        if use_cache:
            with self._lock:
                bucket = self._member_eval_cache.setdefault(cache_key, {})
                if len(bucket) > 5000:
                    bucket.clear()
                bucket[target_pos] = compact_ev
        return compact_ev

    def _evaluate_ensemble_at_pos(
        self,
        profile_id: str,
        pq_mtime: int,
        idx_ds: _IndexedDataset,
        target_pos: int,
        initial_pool_mask: int,
        ens_spec: Dict[str, Any],
        compiled_members: Sequence[Dict[str, Any]],
        empty_slots: Sequence[str] = (),
        use_cache: bool = True,
        build_details: bool = False,
    ) -> Dict[str, Any]:
        raw_evals: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []
        up_votes = 0
        down_votes = 0

        for m_def in compiled_members:
            m_ev = self._get_cached_member_eval(
                profile_id=profile_id,
                pq_mtime=pq_mtime,
                idx_ds=idx_ds,
                member=m_def,
                target_pos=target_pos,
                initial_pool_mask=initial_pool_mask,
                use_cache=use_cache,
            )
            if m_ev["predicted_dir"] == "UP":
                up_votes += 1
            else:
                down_votes += 1
            raw_evals.append((m_def, m_ev))

        tie_broken_by: Optional[str] = None
        if up_votes > down_votes:
            pred_dir = "UP"
        elif down_votes > up_votes:
            pred_dir = "DOWN"
        else:
            # Only reachable in ref3 when exactly 1 discovery slot is populated (2 members, 1-1 split)
            best_pair = max(raw_evals, key=lambda pair: pair[1]["confidence_pct"])
            pred_dir = best_pair[1]["predicted_dir"]
            tie_broken_by = (
                f"تساوی ۱-۱ مرجع ← خلوص بالاتر {best_pair[0]['short_label']} ({best_pair[1]['confidence_pct']}%)"
            )

        pool_mode = ens_spec["pool_mode"]
        union_mask = 0
        aligned_mask = 0
        raw_included_sum = 0
        included_pairs: List[Tuple[Dict[str, Any], Dict[str, Any]]] = []

        for m_def, m_ev in raw_evals:
            pm = m_ev["pool_mask"]
            union_mask |= pm
            is_al = m_ev["predicted_dir"] == pred_dir
            if is_al:
                aligned_mask |= pm
            if pool_mode == "union" or is_al:
                raw_included_sum += m_ev["final_count"]
                included_pairs.append((m_def, m_ev))

        final_pool_mask = union_mask if pool_mode == "union" else (aligned_mask if aligned_mask != 0 else union_mask)
        if initial_pool_mask != 0:
            final_pool_mask &= initial_pool_mask

        final_n = final_pool_mask.bit_count()
        up_c = (final_pool_mask & idx_ds.up_mask).bit_count()
        dn_c = final_n - up_c
        dedup_removed = max(0, raw_included_sum - final_n)
        total_members = len(raw_evals)
        agree_cnt = up_votes if pred_dir == "UP" else down_votes
        is_unanimous = agree_cnt == total_members

        if not build_details:
            return {
                "pool_mask": final_pool_mask,
                "up_count": up_c,
                "down_count": dn_c,
                "final_count": final_n,
                "predicted_dir": pred_dir,
                "tie_broken_by": tie_broken_by,
                "up_votes": up_votes,
                "down_votes": down_votes,
                "agree_count": agree_cnt,
                "total_members": total_members,
                "is_unanimous": is_unanimous,
                "raw_twins_sum": raw_included_sum,
                "deduplicated_overlap_removed": dedup_removed,
                "applied_steps": agree_cnt,
                "skipped_steps": total_members - agree_cnt,
                "applied_summary": [
                    f"توافق {agree_cnt}/{total_members} ({pool_mode.upper()})",
                    f"N={final_n} یکتا",
                ],
                "steps_trace": [],
            }

        members_out: List[Dict[str, Any]] = []
        steps_trace: List[Dict[str, Any]] = []
        for step_idx, (m_def, m_ev) in enumerate(raw_evals, start=1):
            is_al = m_ev["predicted_dir"] == pred_dir
            p_status = "INCLUDED" if (pool_mode == "union" or is_al) else "EXCLUDED_MINORITY"
            preview_str = " ➔ ".join(m_ev["applied_summary"][:4]) or "پایه کل تاریخچه"
            members_out.append(
                {
                    "member_index": step_idx,
                    "chain_id": m_def["chain_id"],
                    "slot_type": m_def["slot_type"],
                    "short_label": m_def["short_label"],
                    "name": m_def["name"],
                    "method_badge": m_def["method_badge"],
                    "order_mode": m_def["order_mode"],
                    "min_samples": m_def["min_samples"],
                    "min_rows": m_def["min_samples"],
                    "max_cap": m_def["max_cap"],
                    "predicted_dir": m_ev["predicted_dir"],
                    "confidence_pct": m_ev["confidence_pct"],
                    "up_count": m_ev["up_count"],
                    "down_count": m_ev["down_count"],
                    "final_count": m_ev["final_count"],
                    "applied_steps": m_ev["applied_steps"],
                    "skipped_steps": m_ev["skipped_steps"],
                    "applied_preview": preview_str,
                    "is_aligned": is_al,
                    "pool_status": p_status,
                    "max_twin_date": m_ev["max_twin_date"],
                }
            )
            steps_trace.append(
                {
                    "step": step_idx,
                    "col_key": m_def["chain_id"],
                    "excel_letter": f"M{step_idx}",
                    "name": m_def["short_label"],
                    "persian_label": m_def["name"],
                    "mode": m_def["order_mode"],
                    "tolerance": 0.0,
                    "applied_value": f"{m_ev['predicted_dir']} ({m_ev['confidence_pct']}%) · {preview_str}",
                    "clamped_bounds": None,
                    "before_count": m_ev["final_count"],
                    "after_count": final_n if p_status == "INCLUDED" else 0,
                    "raw_candidate_count": m_ev["final_count"],
                    "status": "APPLIED" if p_status == "INCLUDED" else "SKIPPED",
                    "status_label": (
                        "✓ INCLUDED (هم‌سو با اکثریت)"
                        if is_al
                        else (
                            "✓ INCLUDED (استخر Union)"
                            if p_status == "INCLUDED"
                            else "✕ EXCLUDED_MINORITY (حذف اقلیت)"
                        )
                    ),
                }
            )

        # Compute exact per-twin overlap count (1..5) and matched member labels
        overlap_by_pos: Dict[int, Dict[str, Any]] = {}
        overlap_by_date: Dict[str, Dict[str, Any]] = {}
        overlap_dist: Dict[str, int] = {}
        m_iter = final_pool_mask
        while m_iter:
            lsb = m_iter & -m_iter
            sb = lsb.bit_length() - 1
            r_pos = idx_ds.settled_positions[sb]
            r_dt = idx_ds.settled_dates[sb]
            inc_labels = [
                m_def["short_label"]
                for m_def, m_ev in included_pairs
                if (m_ev["pool_mask"] >> sb) & 1
            ]
            all_ov = sum(1 for _, m_ev in raw_evals if (m_ev["pool_mask"] >> sb) & 1)
            ov_cnt = max(1, len(inc_labels))
            ov_key = str(ov_cnt)
            overlap_dist[ov_key] = overlap_dist.get(ov_key, 0) + 1
            meta_row = {
                "overlap_count": ov_cnt,
                "total_member_overlap_count": max(ov_cnt, all_ov),
                "matched_members": inc_labels,
            }
            overlap_by_pos[r_pos] = meta_row
            overlap_by_date[r_dt] = meta_row
            m_iter ^= lsb

        vote_badge = (
            f"توافق {agree_cnt} از {total_members}: {pred_dir} ★"
            if is_unanimous
            else f"توافق {agree_cnt} از {total_members}: {pred_dir} ⚠️"
        )
        ensemble_meta = {
            "ensemble_id": ens_spec["id"],
            "name": ens_spec["name"],
            "method_badge": ens_spec["method_badge"],
            "ensemble_group": ens_spec["ensemble_group"],
            "pool_mode": pool_mode,
            "predicted_dir": pred_dir,
            "up_votes": up_votes,
            "down_votes": down_votes,
            "agree_count": agree_cnt,
            "total_members": total_members,
            "included_members_count": len(included_pairs),
            "excluded_members_count": total_members - len(included_pairs),
            "is_unanimous": is_unanimous,
            "vote_badge": vote_badge,
            "raw_twins_sum": raw_included_sum,
            "unique_twins_count": final_n,
            "deduplicated_overlap_removed": dedup_removed,
            "empty_discovery_slots": list(empty_slots),
            "overlap_distribution": overlap_dist,
            "members": members_out,
        }

        return {
            "pool_mask": final_pool_mask,
            "up_count": up_c,
            "down_count": dn_c,
            "final_count": final_n,
            "predicted_dir": pred_dir,
            "tie_broken_by": tie_broken_by,
            "up_votes": up_votes,
            "down_votes": down_votes,
            "agree_count": agree_cnt,
            "total_members": total_members,
            "is_unanimous": is_unanimous,
            "raw_twins_sum": raw_included_sum,
            "deduplicated_overlap_removed": dedup_removed,
            "applied_steps": agree_cnt,
            "skipped_steps": total_members - agree_cnt,
            "applied_summary": [
                f"توافق {agree_cnt}/{total_members} ({pool_mode.upper()})",
                f"N={final_n} یکتا",
            ],
            "steps_trace": steps_trace,
            "ensemble_meta": ensemble_meta,
            "overlap_by_pos": overlap_by_pos,
            "overlap_by_date": overlap_by_date,
        }

    @staticmethod
    def _fast_settled_tp1_tp2_hits(
        idx_ds: _IndexedDataset,
        sb_target: int,
        pool_mask: int,
        predicted_dir: str,
    ) -> Tuple[int, int]:
        """
        Bit-for-bit identical TP1 (P25) and TP2 (P50) empirical hit check on a settled row `sb_target`
        using the exact `pct` scaling and strict Walk-Forward `Date < Target` formula of `_compute_kalshi_empirical_targets`.
        """
        pos = idx_ds.settled_positions[sb_target]
        actual_open = idx_ds.num_by_col[89][pos]
        actual_close = idx_ds.num_by_col[90][pos]
        if actual_close is None or math.isnan(actual_close) or math.isinf(actual_close) or actual_close <= 0:
            return 0, 0

        t_date = idx_ds.settled_dates[sb_target]
        if actual_open is not None and not math.isnan(actual_open) and not math.isinf(actual_open) and actual_open > 0:
            base_price = round(float(actual_open), 2)
        else:
            cutoff_sb = bisect.bisect_left(idx_ds.settled_dates, t_date)
            base_price = 0.0
            for sb_chk in range(cutoff_sb - 1, -1, -1):
                cl_chk = idx_ds.settled_closes[sb_chk]
                if cl_chk is not None and not math.isnan(cl_chk) and not math.isinf(cl_chk) and cl_chk > 0:
                    base_price = round(round(float(cl_chk), 4), 2)
                    break
        if base_price <= 0:
            return 0, 0

        price_dec = 2 if base_price >= 50.0 else 4
        wf_mask = idx_ds.walk_forward_pool_mask(t_date, include_today=False)
        safe_mask = pool_mask & wf_mask & idx_ds.valid_settled_mask
        if safe_mask == 0:
            return 0, 0

        is_down = predicted_dir == "DOWN"
        aligned_mask = safe_mask & (idx_ds.down_mask if is_down else idx_ds.up_mask)
        mags: List[float] = []
        m_iter = aligned_mask
        while m_iter:
            lsb = m_iter & -m_iter
            sb = lsb.bit_length() - 1
            ret_v = idx_ds.settled_returns[sb]
            p_close = base_price * (1.0 + ret_v / 100.0)
            p_delta = p_close - base_price
            mags.append((-p_delta) if is_down else p_delta)
            m_iter ^= lsb

        if not mags:
            # Conservative zero-move anchor fallback when aligned subset is empty
            t_p = round(base_price, price_dec)
            hit = 1 if ((actual_close <= t_p + 1e-9) if is_down else (actual_close >= t_p - 1e-9)) else 0
            return hit, hit

        mags.sort()
        m_len = len(mags)

        def _hit_at_q(q: float) -> int:
            pos_f = q * (m_len - 1)
            lo_i = int(math.floor(pos_f))
            hi_i = int(math.ceil(pos_f))
            frac = pos_f - lo_i
            mag_q = mags[lo_i] + frac * (mags[hi_i] - mags[lo_i])
            raw_delta = -mag_q if is_down else mag_q
            t_price = round(base_price + raw_delta, price_dec)
            if is_down:
                return 1 if (actual_close <= t_price + 1e-9) else 0
            return 1 if (actual_close >= t_price - 1e-9) else 0

        return _hit_at_q(0.25), _hit_at_q(0.50)

    def compute_ensemble_leaderboard(
        self,
        profile_id: str,
        parquet_path: Path,
        chains_for_tf: Sequence[Dict[str, Any]],
        timeframe: str = "daily",
        target_date: Optional[str] = None,
        include_self: bool = False,
    ) -> Dict[str, Any]:
        """
        Evaluate & cache the up-to-7 unique member formulas (`پایه ۱..۵` + `کشف ۱ و ۲`) ONCE in strict
        Walk-Forward (`Date < Target` / `Week_End_Date < Target`) and synthesize the 4-horizon scorecard,
        TP1/TP2 Hit %, Avg Confidence %, Avg Unique Twins, 1Y PnL ($), Anti-Overfit Composite Score,
        and Target Date Preview for all 6 virtual ensemble formulas in < 50ms.
        """
        t0 = time.perf_counter()
        tf = _clean_timeframe(timeframe)
        pq_mtime = parquet_path.stat().st_mtime_ns
        idx_ds = self._get_indexed(profile_id, parquet_path, timeframe=tf)
        if idx_ds.num_settled < 5:
            raise ValueError("تعداد ردیف‌های تسویه‌شده دیتابیس کافی نیست.")

        t_date = idx_ds.resolve_nearest_date(target_date)
        t_pos = idx_ds.date_to_pos[t_date]
        preview_pool_mask = idx_ds.walk_forward_pool_mask(t_date, include_today=bool(include_self))

        if tf == "weekly":
            win_keys = ("3m", "6m", "1y", "2y")
            win_labels = (
                "برد ۳ ماه (۱۳ هفته)",
                "برد ۶ ماه (۲۶ هفته)",
                "برد ۱ سال (۵۲ هفته)",
                "برد ۲ سال (۱۰۴ هفته)",
            )
            start_w1 = max(1, idx_ds.num_settled - 13)
            start_w2 = max(1, idx_ds.num_settled - 26)
            start_w3 = max(1, idx_ds.num_settled - 52)
            start_w4 = max(1, idx_ds.num_settled - 104)
        else:
            win_keys = ("1m", "3m", "6m", "1y")
            win_labels = (
                "برد ۱ ماه (~۲۲ روز)",
                "برد ۳ ماه (~۶۵ روز)",
                "برد ۶ ماه (~۱۳۰ روز)",
                "برد ۱ سال (~۲۶۰ روز)",
            )
            last_dt = datetime.date.fromisoformat(idx_ds.settled_dates[-1])
            d_1m, _ = _iso_week_monday((last_dt - datetime.timedelta(days=31)).isoformat())
            d_3m, _ = _iso_week_monday((last_dt - datetime.timedelta(days=92)).isoformat())
            d_6m, _ = _iso_week_monday((last_dt - datetime.timedelta(days=183)).isoformat())
            d_1y, _ = _iso_week_monday((last_dt - datetime.timedelta(days=365)).isoformat())
            start_w1 = max(1, bisect.bisect_left(idx_ds.settled_dates, d_1m))
            start_w2 = max(1, bisect.bisect_left(idx_ds.settled_dates, d_3m))
            start_w3 = max(1, bisect.bisect_left(idx_ds.settled_dates, d_6m))
            start_w4 = max(1, bisect.bisect_left(idx_ds.settled_dates, d_1y))

        eval_s_bits = list(range(start_w4, idx_ds.num_settled))
        n_eval = len(eval_s_bits)
        off_w1 = bisect.bisect_left(eval_s_bits, start_w1)
        off_w2 = bisect.bisect_left(eval_s_bits, start_w2)
        off_w3 = bisect.bisect_left(eval_s_bits, start_w3)

        # Resolve all 6 ensemble specs and warm the unique up-to-7 member evaluations ONCE
        ens_resolved: List[Tuple[Dict[str, Any], List[Dict[str, Any]], List[str]]] = []
        unique_members: Dict[Tuple[Any, ...], Dict[str, Any]] = {}
        for spec in ENSEMBLE_CHAIN_SPECS[tf]:
            e_spec, c_members, emp_slots = self._resolve_ensemble_members(spec["id"], tf, chains_for_tf)
            ens_resolved.append((e_spec, c_members, emp_slots))
            for cm in c_members:
                unique_members[cm["member_sig"]] = cm

        wf_init_masks = [
            idx_ds.walk_forward_pool_mask(idx_ds.settled_dates[sb], include_today=False)
            for sb in eval_s_bits
        ]
        eval_positions = [idx_ds.settled_positions[sb] for sb in eval_s_bits]

        # Dense per-member array over eval_s_bits for ultra-fast O(1) lookup across all 6 ensembles
        dense_member_evals: Dict[Tuple[Any, ...], List[Dict[str, Any]]] = {}
        for m_sig, cm in unique_members.items():
            cache_key = (profile_id, tf, pq_mtime, m_sig)
            with self._lock:
                bucket = self._member_eval_cache.setdefault(cache_key, {})
            arr: List[Dict[str, Any]] = []
            for k_i, pos in enumerate(eval_positions):
                cached_ev = bucket.get(pos)
                if cached_ev is None:
                    cached_ev = self._get_cached_member_eval(
                        profile_id=profile_id,
                        pq_mtime=pq_mtime,
                        idx_ds=idx_ds,
                        member=cm,
                        target_pos=pos,
                        initial_pool_mask=wf_init_masks[k_i],
                        use_cache=True,
                    )
                arr.append(cached_ev)
            dense_member_evals[m_sig] = arr

        disc1_id = "weekly_discovery_1" if tf == "weekly" else "daily_discovery_1"
        disc2_id = "weekly_discovery_2" if tf == "weekly" else "daily_discovery_2"
        by_id = {str(ch.get("id") or ""): ch for ch in (chains_for_tf or [])}
        has_disc1 = bool(
            by_id.get(disc1_id)
            and not by_id[disc1_id].get("is_empty", False)
            and (by_id[disc1_id].get("steps") or [])
        )
        has_disc2 = bool(
            by_id.get(disc2_id)
            and not by_id[disc2_id].get("is_empty", False)
            and (by_id[disc2_id].get("steps") or [])
        )

        up_mask_global = idx_ds.up_mask
        actual_dirs_eval = [idx_ds.actual_dirs[pos] for pos in eval_positions]
        pchg_eval = [float(idx_ds.num_by_col[91][pos] or 0.0) for pos in eval_positions]
        tp_hit_memo: Dict[Tuple[int, int, str], Tuple[int, int]] = {}

        ensembles_out: List[Dict[str, Any]] = []
        for e_spec, c_members, emp_slots in ens_resolved:
            pool_mode = e_spec["pool_mode"]
            m_count = len(c_members)
            win_cache_key = (
                profile_id,
                tf,
                pq_mtime,
                pool_mode,
                tuple(cm["member_sig"] for cm in c_members),
            )
            with self._lock:
                cached_win_bundle = self._ensemble_window_cache.get(win_cache_key)

            if cached_win_bundle is not None:
                s1 = cached_win_bundle["s1"]
                s2 = cached_win_bundle["s2"]
                s3 = cached_win_bundle["s3"]
                s4 = cached_win_bundle["s4"]
                tp1_pct_val = cached_win_bundle["tp1_pct_val"]
                tp2_pct_val = cached_win_bundle["tp2_pct_val"]
                avg_conf_val = cached_win_bundle["avg_conf_val"]
                avg_twins_val = cached_win_bundle["avg_twins_val"]
                pnl_1y_val = cached_win_bundle["pnl_1y_val"]
                comp_score = cached_win_bundle["comp_score"]
            else:
                m_arrays = [dense_member_evals[cm["member_sig"]] for cm in c_members]

                # Per-eval tuple: (is_win, pnl_usd, tp1_hit, tp2_hit, conf_pct, unique_twins)
                per_k: List[Tuple[int, float, int, int, float, int]] = []
                for k_i, sb in enumerate(eval_s_bits):
                    u_votes = 0
                    d_votes = 0
                    u_mask = 0
                    best_conf = -1.0
                    best_dir = "UP"
                    for m_arr in m_arrays:
                        mev = m_arr[k_i]
                        mdir = mev["predicted_dir"]
                        if mdir == "UP":
                            u_votes += 1
                        else:
                            d_votes += 1
                        u_mask |= mev["pool_mask"]
                        if mev["confidence_pct"] > best_conf:
                            best_conf = mev["confidence_pct"]
                            best_dir = mdir

                    if u_votes > d_votes:
                        p_dir = "UP"
                    elif d_votes > u_votes:
                        p_dir = "DOWN"
                    else:
                        p_dir = best_dir

                    if pool_mode == "union":
                        fin_mask = u_mask
                    else:
                        al_mask = 0
                        for m_arr in m_arrays:
                            mev = m_arr[k_i]
                            if mev["predicted_dir"] == p_dir:
                                al_mask |= mev["pool_mask"]
                        fin_mask = al_mask if al_mask != 0 else u_mask

                    fin_mask &= wf_init_masks[k_i]
                    fin_n = fin_mask.bit_count()
                    up_c = (fin_mask & up_mask_global).bit_count()
                    dn_c = fin_n - up_c
                    aligned_c = up_c if p_dir == "UP" else dn_c
                    conf_v = (aligned_c / fin_n * 100.0) if fin_n > 0 else 50.0

                    is_win = 1 if p_dir == actual_dirs_eval[k_i] else 0
                    chg = pchg_eval[k_i]
                    d_pnl = chg if p_dir == "UP" else -chg
                    memo_k = (sb, fin_mask, p_dir)
                    tp_pair = tp_hit_memo.get(memo_k)
                    if tp_pair is None:
                        tp_pair = self._fast_settled_tp1_tp2_hits(idx_ds, sb, fin_mask, p_dir)
                        tp_hit_memo[memo_k] = tp_pair
                    per_k.append((is_win, d_pnl, tp_pair[0], tp_pair[1], conf_v, fin_n))

                def _agg_window(start_off: int, w_key: str, w_lbl: str) -> Dict[str, Any]:
                    sub = per_k[start_off:]
                    cnt = len(sub)
                    if cnt == 0:
                        return {
                            "key": w_key,
                            "label": w_lbl,
                            "wins": 0,
                            "losses": 0,
                            "days": 0,
                            "dropped": 0,
                            "win_rate_pct": 0.0,
                            "pnl_usd": 0.0,
                            "tp1_hits": 0,
                            "tp1_hit_pct": 0.0,
                            "tp2_hits": 0,
                            "tp2_hit_pct": 0.0,
                            "avg_confidence_pct": 50.0,
                            "avg_unique_twins": 0.0,
                        }
                    wins = sum(x[0] for x in sub)
                    losses = cnt - wins
                    pnl = round(sum(x[1] for x in sub), 2)
                    tp1_h = sum(x[2] for x in sub)
                    tp2_h = sum(x[3] for x in sub)
                    avg_c = round(sum(x[4] for x in sub) / cnt, 1)
                    avg_tw = round(sum(x[5] for x in sub) / cnt, 1)
                    return {
                        "key": w_key,
                        "label": w_lbl,
                        "wins": wins,
                        "losses": losses,
                        "days": cnt,
                        "dropped": 0,
                        "win_rate_pct": round(wins / cnt * 100.0, 2),
                        "pnl_usd": pnl,
                        "tp1_hits": tp1_h,
                        "tp1_hit_pct": round(tp1_h / cnt * 100.0, 1),
                        "tp2_hits": tp2_h,
                        "tp2_hit_pct": round(tp2_h / cnt * 100.0, 1),
                        "avg_confidence_pct": avg_c,
                        "avg_unique_twins": avg_tw,
                    }

                s1 = _agg_window(off_w1, win_keys[0], win_labels[0])
                s2 = _agg_window(off_w2, win_keys[1], win_labels[1])
                s3 = _agg_window(off_w3, win_keys[2], win_labels[2])
                s4 = _agg_window(0, win_keys[3], win_labels[3])

                # 1-Year benchmark slice (`52W` = s3 in weekly; `~260D` = s4 in daily)
                bench_1y = s3 if tf == "weekly" else s4
                tp1_pct_val = bench_1y["tp1_hit_pct"]
                tp2_pct_val = bench_1y["tp2_hit_pct"]
                avg_conf_val = bench_1y["avg_confidence_pct"]
                avg_twins_val = bench_1y["avg_unique_twins"]
                pnl_1y_val = bench_1y["pnl_usd"]

                if tf == "weekly":
                    comp_score = round(
                        s1["win_rate_pct"] * 0.26
                        + s2["win_rate_pct"] * 0.34
                        + s3["win_rate_pct"] * 0.26
                        + s4["win_rate_pct"] * 0.14
                        + tp1_pct_val * 0.04
                        + (avg_conf_val - 50.0) * 0.03,
                        2,
                    )
                else:
                    comp_score = round(
                        s1["win_rate_pct"] * 0.36
                        + s2["win_rate_pct"] * 0.28
                        + s3["win_rate_pct"] * 0.20
                        + s4["win_rate_pct"] * 0.16
                        + tp1_pct_val * 0.04
                        + (avg_conf_val - 50.0) * 0.03,
                        2,
                    )

                with self._lock:
                    self._ensemble_window_cache[win_cache_key] = {
                        "s1": s1,
                        "s2": s2,
                        "s3": s3,
                        "s4": s4,
                        "tp1_pct_val": tp1_pct_val,
                        "tp2_pct_val": tp2_pct_val,
                        "avg_conf_val": avg_conf_val,
                        "avg_twins_val": avg_twins_val,
                        "pnl_1y_val": pnl_1y_val,
                        "comp_score": comp_score,
                    }

            # Compute Target Preview on t_date
            t_ev = self._evaluate_ensemble_at_pos(
                profile_id=profile_id,
                pq_mtime=pq_mtime,
                idx_ds=idx_ds,
                target_pos=t_pos,
                initial_pool_mask=preview_pool_mask,
                ens_spec=e_spec,
                compiled_members=c_members,
                empty_slots=emp_slots,
                use_cache=not include_self,
                build_details=False,
            )
            t_kt = self._compute_kalshi_empirical_targets(
                idx_ds=idx_ds,
                target_pos=t_pos,
                pool_mask=t_ev["pool_mask"],
                predicted_dir=t_ev["predicted_dir"],
                scaling_mode="pct",
                include_ladder=False,
                include_twins=False,
            )
            t_act = idx_ds.actual_dirs[t_pos]
            if t_act == "PENDING":
                t_outcome = "PENDING"
            elif t_act in ("UP", "DOWN"):
                t_outcome = "WIN" if t_ev["predicted_dir"] == t_act else "LOSS"
            else:
                t_outcome = "UNKNOWN"

            t_fin = t_ev["final_count"]
            t_aligned_c = t_ev["up_count"] if t_ev["predicted_dir"] == "UP" else t_ev["down_count"]
            t_conf = round(t_aligned_c / t_fin * 100.0, 1) if t_fin > 0 else 50.0

            target_preview = {
                "target_date": t_date,
                "actual_dir": t_act,
                "outcome": t_outcome,
                "predicted_dir": t_ev["predicted_dir"],
                "up_votes": t_ev["up_votes"],
                "down_votes": t_ev["down_votes"],
                "agree_count": t_ev["agree_count"],
                "total_members": m_count,
                "is_unanimous": t_ev["is_unanimous"],
                "vote_badge": f"{t_ev['agree_count']} از {m_count}",
                "unique_twins": t_fin,
                "raw_twins_sum": t_ev["raw_twins_sum"],
                "deduplicated_overlap_removed": t_ev["deduplicated_overlap_removed"],
                "up_twins": t_ev["up_count"],
                "down_twins": t_ev["down_count"],
                "confidence_pct": t_conf,
                "base_price": t_kt["base_price"],
                "tp1_price": t_kt["tp1"]["price"] if t_kt["tp1"] else None,
                "tp1_pct": t_kt["tp1"]["pct"] if t_kt["tp1"] else None,
                "tp2_price": t_kt["tp2"]["price"] if t_kt["tp2"] else None,
                "tp2_pct": t_kt["tp2"]["pct"] if t_kt["tp2"] else None,
            }

            ensembles_out.append(
                {
                    "rank": 0,
                    "chain_id": e_spec["id"],
                    "name": e_spec["name"],
                    "method_badge": e_spec["method_badge"],
                    "timeframe": tf,
                    "is_ensemble": True,
                    "locked_builtin": True,
                    "ensemble_group": e_spec["ensemble_group"],
                    "pool_mode": pool_mode,
                    "members_count": m_count,
                    "member_labels": [cm["short_label"] for cm in c_members],
                    "empty_discovery_slots": list(emp_slots),
                    "dropped": 0,
                    "coverage_pct": 100.0,
                    "windows": {
                        win_keys[0]: s1,
                        win_keys[1]: s2,
                        win_keys[2]: s3,
                        win_keys[3]: s4,
                    },
                    "w1_key": win_keys[0],
                    "w2_key": win_keys[1],
                    "w3_key": win_keys[2],
                    "w4_key": win_keys[3],
                    "w1_label": win_labels[0],
                    "w2_label": win_labels[1],
                    "w3_label": win_labels[2],
                    "w4_label": win_labels[3],
                    "w1_win_rate": s1["win_rate_pct"],
                    "w1_wins": s1["wins"],
                    "w1_days": s1["days"],
                    "w1_dropped": 0,
                    "w1_pnl_usd": s1["pnl_usd"],
                    "w2_win_rate": s2["win_rate_pct"],
                    "w2_wins": s2["wins"],
                    "w2_days": s2["days"],
                    "w2_dropped": 0,
                    "w2_pnl_usd": s2["pnl_usd"],
                    "w3_win_rate": s3["win_rate_pct"],
                    "w3_wins": s3["wins"],
                    "w3_days": s3["days"],
                    "w3_dropped": 0,
                    "w3_pnl_usd": s3["pnl_usd"],
                    "w4_win_rate": s4["win_rate_pct"],
                    "w4_wins": s4["wins"],
                    "w4_days": s4["days"],
                    "w4_dropped": 0,
                    "w4_pnl_usd": s4["pnl_usd"],
                    "tp1_hit_pct": tp1_pct_val,
                    "tp2_hit_pct": tp2_pct_val,
                    "avg_confidence_pct": avg_conf_val,
                    "avg_unique_twins": avg_twins_val,
                    "pnl_1y_usd": pnl_1y_val,
                    "composite_score": comp_score,
                    "target_preview": target_preview,
                }
            )

        ensembles_out.sort(
            key=lambda item: (
                -item["composite_score"],
                -item["w3_win_rate"],
                -item["w4_win_rate"],
                -item["tp1_hit_pct"],
                -item["pnl_1y_usd"],
                -item["avg_confidence_pct"],
            )
        )
        for idx_r, item in enumerate(ensembles_out, start=1):
            item["rank"] = idx_r

        return {
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "timeframe": tf,
            "target_date": t_date,
            "include_self": bool(include_self),
            "strict_walk_forward": True,
            "dropped": 0,
            "window_keys": list(win_keys),
            "window_labels": list(win_labels),
            "evaluated_members_count": len(unique_members),
            "has_discovery_1": has_disc1,
            "has_discovery_2": has_disc2,
            "count": len(ensembles_out),
            "ensembles": ensembles_out,
        }

    @staticmethod
    def _decode_pool_stats(idx_ds: _IndexedDataset, pool_mask: int) -> Tuple[int, int, float, float, float, List[int]]:
        """Extract exact up_count, down_count, avg_up, avg_down, sum_chg, and daily positions from bitmask."""
        settled_bits: List[int] = []
        m = pool_mask
        sum_up = 0.0
        cnt_up = 0
        sum_dn = 0.0
        cnt_dn = 0
        while m:
            lsb = m & -m
            s_bit = lsb.bit_length() - 1
            settled_bits.append(s_bit)
            chg = idx_ds.settled_price_changes[s_bit]
            if (idx_ds.up_mask >> s_bit) & 1:
                cnt_up += 1
                sum_up += chg
            else:
                cnt_dn += 1
                sum_dn += chg
            m ^= lsb

        avg_up = round(sum_up / cnt_up, 2) if cnt_up > 0 else 0.0
        avg_dn = round(sum_dn / cnt_dn, 2) if cnt_dn > 0 else 0.0
        daily_positions = [idx_ds.settled_positions[sb] for sb in reversed(settled_bits)]
        return cnt_up, cnt_dn, avg_up, avg_dn, round(sum_up + sum_dn, 3), daily_positions

    def _step_match_mask_for_day(
        self,
        idx_ds: _IndexedDataset,
        spec: ColumnSpec,
        target_pos: int,
        mode: str,
        tolerance: float,
    ) -> Tuple[int, str, Optional[Tuple[float, float]]]:
        """Compute bitmask & human-readable Excel-bounded label for one step on target_pos."""
        t_str = idx_ds.str_by_col[spec.index][target_pos]
        use_range = (mode == "range" or tolerance > 0) and spec.has_numeric and spec.index in idx_ds.col_bounds

        if use_range:
            t_num = idx_ds.num_by_col[spec.index][target_pos]
            if t_num is None:
                return 0, "N/A", None
            ex_min, ex_max = idx_ds.col_bounds[spec.index]
            lo = round(max(ex_min, t_num - float(tolerance)), 4)
            hi = round(min(ex_max, t_num + float(tolerance)), 4)
            mask = idx_ds.range_bitmask(spec.index, lo, hi)
            if float(tolerance) == 0.0:
                lbl = t_str
            elif spec.index in range(5, 19):
                elem_part = t_str.split(" ")[-1] if " " in t_str else ""
                lbl = f"{t_str} [{int(round(lo))}..{int(round(hi))} {elem_part}]".strip()
            else:
                lbl = f"{t_str} [{lo:g} .. {hi:g}]"
            return mask, lbl, (lo, hi)

        if not t_str or t_str == "N/A":
            return 0, t_str or "—", None
        mask = idx_ds.cat_masks.get(spec.index, {}).get(t_str, 0)
        return mask, t_str, None

    def _break_tie_in_excel_subset(
        self,
        idx_ds: _IndexedDataset,
        target_pos: int,
        pool_mask: int,
        skipped_candidates: Sequence[Tuple[ColumnSpec, int, str]],
    ) -> Tuple[str, str]:
        """
        Deterministic tie-breaker strictly from the surviving Excel rows when up_count == down_count:
          1. Test skipped/unused priority columns on `pool_mask` at relaxed `min_samples=1`;
             the first column that yields a non-tied subset inside `pool_mask` decides `UP` or `DOWN`.
          2. Otherwise, rank the surviving Excel rows inside `pool_mask` by exact discrete/categorical
             feature overlap with Target Day `T` (most similar Excel twin first, breaking ties by most recent),
             and take the top closest neighbor's direction (or net price change sum of `pool_mask`).
        """
        if pool_mask == 0:
            # Fallback to full historical majority before target_pos if initial pool was empty
            full_up = idx_ds.up_mask.bit_count()
            full_dn = idx_ds.num_settled - full_up
            return ("UP" if full_up >= full_dn else "DOWN"), "اکثریت کل تاریخچه اکسل"

        # Level 1: Next priority step inside surviving Excel subset (relaxed min_samples=1)
        for sp, step_m, lbl in skipped_candidates:
            sub_m = pool_mask & step_m
            sub_n = sub_m.bit_count()
            if sub_n >= 1:
                sub_u = (sub_m & idx_ds.up_mask).bit_count()
                sub_d = sub_n - sub_u
                if sub_u != sub_d:
                    winner = "UP" if sub_u > sub_d else "DOWN"
                    return winner, f"گره‌گشایی با ستون اولویت {sp.name}={lbl} ({sub_u}U/{sub_d}D)"

        # Level 2: Closest Excel neighbor(s) inside surviving pool_mask by 94-col feature overlap
        best_score = -1
        best_s_bit = -1
        sum_chg = 0.0
        m = pool_mask
        while m:
            lsb = m & -m
            s_bit = lsb.bit_length() - 1
            c_pos = idx_ds.settled_positions[s_bit]
            sum_chg += idx_ds.settled_price_changes[s_bit]
            sim = 0
            for f_col in idx_ds.tie_feature_cols:
                tv = idx_ds.str_by_col[f_col][target_pos]
                if tv and tv == idx_ds.str_by_col[f_col][c_pos]:
                    sim += 1
            # Prefer higher feature overlap; on equal overlap prefer more recent Excel neighbor (higher s_bit)
            if sim > best_score or (sim == best_score and s_bit > best_s_bit):
                best_score = sim
                best_s_bit = s_bit
            m ^= lsb

        if best_s_bit >= 0 and best_score > 0:
            closest_dir = "UP" if ((idx_ds.up_mask >> best_s_bit) & 1) else "DOWN"
            closest_dt = idx_ds.settled_dates[best_s_bit]
            return closest_dir, f"نزدیک‌ترین همسایه در زیرمجموعه اکسل ({closest_dt} · {best_score} ستون مشترک)"

        return ("UP" if sum_chg >= 0 else "DOWN"), "برآیند دلاری زیرمجموعه اکسل"

    def _evaluate_day_narrowing(
        self,
        idx_ds: _IndexedDataset,
        target_pos: int,
        initial_pool_mask: int,
        resolved_chain: Sequence[Tuple[ColumnSpec, str, float]],
        safe_min: int,
        max_cap: Optional[int] = None,
        order_mode: str = "priority",
        record_trace: bool = False,
    ) -> Dict[str, Any]:
        """
        Single authoritative progressive narrowing routine shared identically across:
          - Single-day Auto Run (`/api/auto/run`)
          - Week-by-Week & 52-Day Forward Schedule (`/api/weekly/schedule`)
          - Walk-Forward Priority Optimizer (`/api/optimizer/optimize`)
        Guarantees 100% day coverage (Zero Dropped Days) and bit-for-bit identical signals everywhere.
        """
        pool_mask = initial_pool_mask
        # Fallback if target_date is the very first row of dataset (0 prior rows): use full settled excluding self
        if pool_mask == 0 and idx_ds.num_settled > 1:
            pool_mask = (1 << idx_ds.num_settled) - 1
            if idx_ds.actual_dirs[target_pos] in ("UP", "DOWN"):
                sb_self = bisect.bisect_left(idx_ds.settled_positions, target_pos)
                if sb_self < idx_ds.num_settled and idx_ds.settled_positions[sb_self] == target_pos:
                    pool_mask &= ~(1 << sb_self)

        steps_trace: List[Dict[str, Any]] = []
        applied_summary: List[str] = []
        skipped_for_tiebreak: List[Tuple[ColumnSpec, int, str]] = []
        applied_cnt = 0
        skipped_cnt = 0

        if order_mode == "largest_freq":
            # Step-by-step dynamic largest-count frequency (matching manual Excel largest-count narrowing):
            # Keep DAY/GEO-FIG anchor first if enabled at start of chain, then iteratively pick largest count >= safe_min
            remaining_indices = list(range(len(resolved_chain)))
            step_num = 0
            # Anchor step 0 if it is DAY
            if remaining_indices and resolved_chain[remaining_indices[0]][0].col_key == "DAY":
                i0 = remaining_indices.pop(0)
                sp, mode, tol = resolved_chain[i0]
                step_num += 1
                before_cnt = pool_mask.bit_count()
                step_m, lbl, bounds = self._step_match_mask_for_day(idx_ds, sp, target_pos, mode, tol)
                cand_m = pool_mask & step_m
                after_cnt = cand_m.bit_count()
                if step_m and after_cnt >= safe_min:
                    pool_mask = cand_m
                    applied_cnt += 1
                    applied_summary.append(f"{sp.name.replace('ELE-', '')}={lbl}")
                    st_status, st_reason = "APPLIED", "✓ اعمال شد (پایه روز)"
                else:
                    skipped_cnt += 1
                    if step_m:
                        skipped_for_tiebreak.append((sp, step_m, lbl))
                    st_status, st_reason = "SKIPPED", f"Skip (< {safe_min} نمونه)"
                if record_trace:
                    steps_trace.append({
                        "step": step_num,
                        "col_key": sp.col_key,
                        "excel_letter": sp.excel_letter,
                        "name": sp.name,
                        "persian_label": sp.persian_label,
                        "mode": mode,
                        "tolerance": tol,
                        "applied_value": lbl,
                        "clamped_bounds": bounds,
                        "before_count": before_cnt,
                        "after_count": after_cnt if st_status == "APPLIED" else before_cnt,
                        "raw_candidate_count": after_cnt,
                        "status": st_status,
                        "status_label": st_reason,
                    })

            cap_stop = int(max_cap) if max_cap else max(safe_min + 3, 8)
            while remaining_indices and pool_mask.bit_count() > cap_stop:
                cur_cnt = pool_mask.bit_count()
                best_pos_in_rem = -1
                best_after_cnt = -1
                best_pack: Optional[Tuple[ColumnSpec, str, float, int, int, str, Optional[Tuple[float, float]]]] = None

                zero_drop_indices: List[int] = []
                for r_idx, chain_i in enumerate(remaining_indices):
                    sp, mode, tol = resolved_chain[chain_i]
                    step_m, lbl, bounds = self._step_match_mask_for_day(idx_ds, sp, target_pos, mode, tol)
                    if step_m == 0:
                        continue
                    cand_m = pool_mask & step_m
                    c_cnt = cand_m.bit_count()
                    if c_cnt == cur_cnt:
                        zero_drop_indices.append(chain_i)
                        continue
                    if c_cnt >= safe_min:
                        # Avoid turning a clear majority into an exact 50/50 tie when cur_cnt <= 18
                        cur_u = (pool_mask & idx_ds.up_mask).bit_count()
                        sub_u = (cand_m & idx_ds.up_mask).bit_count()
                        if cur_cnt <= 18 and (cur_u * 2 != cur_cnt) and (sub_u * 2 == c_cnt):
                            continue
                        if c_cnt > best_after_cnt:
                            best_after_cnt = c_cnt
                            best_pos_in_rem = r_idx
                            best_pack = (sp, mode, tol, step_m, cand_m, lbl, bounds)

                for z_i in zero_drop_indices:
                    if z_i in remaining_indices:
                        remaining_indices.remove(z_i)

                if best_pack is None:
                    # Record remaining unapplied columns for tie-break / trace
                    for chain_i in remaining_indices:
                        sp, mode, tol = resolved_chain[chain_i]
                        step_m, lbl, bounds = self._step_match_mask_for_day(idx_ds, sp, target_pos, mode, tol)
                        skipped_cnt += 1
                        if step_m:
                            skipped_for_tiebreak.append((sp, step_m, lbl))
                        if record_trace:
                            step_num += 1
                            raw_c = (pool_mask & step_m).bit_count() if step_m else 0
                            steps_trace.append({
                                "step": step_num,
                                "col_key": sp.col_key,
                                "excel_letter": sp.excel_letter,
                                "name": sp.name,
                                "persian_label": sp.persian_label,
                                "mode": mode,
                                "tolerance": tol,
                                "applied_value": lbl,
                                "clamped_bounds": bounds,
                                "before_count": pool_mask.bit_count(),
                                "after_count": pool_mask.bit_count(),
                                "raw_candidate_count": raw_c,
                                "status": "SKIPPED",
                                "status_label": f"Skip (< {safe_min} نمونه)" if step_m else "مقدار خالی",
                            })
                    break

                sp, mode, tol, step_m, cand_m, lbl, bounds = best_pack
                before_cnt = pool_mask.bit_count()
                pool_mask = cand_m
                applied_cnt += 1
                applied_summary.append(f"{sp.name.replace('ELE-', '')}={lbl}")
                if best_pos_in_rem < len(remaining_indices):
                    chosen_ci = remaining_indices[best_pos_in_rem]
                    remaining_indices.remove(chosen_ci)
                if record_trace:
                    step_num += 1
                    steps_trace.append({
                        "step": step_num,
                        "col_key": sp.col_key,
                        "excel_letter": sp.excel_letter,
                        "name": sp.name,
                        "persian_label": sp.persian_label,
                        "mode": mode,
                        "tolerance": tol,
                        "applied_value": lbl,
                        "clamped_bounds": bounds,
                        "before_count": before_cnt,
                        "after_count": best_after_cnt,
                        "raw_candidate_count": best_after_cnt,
                        "status": "APPLIED",
                        "status_label": "✓ اعمال شد (بیشترین تکرار)",
                    })
        else:
            # Ordered Priority Chain Narrowing (Priority 1 -> Priority 2 -> Priority 3 -> ...)
            step_num = 0
            stopped_by_cap = False
            for sp, mode, tol in resolved_chain:
                step_num += 1
                before_cnt = pool_mask.bit_count()
                step_mask, val_label, bounds = self._step_match_mask_for_day(idx_ds, sp, target_pos, mode, tol)

                if stopped_by_cap:
                    if step_mask:
                        skipped_for_tiebreak.append((sp, step_mask, val_label))
                    continue

                cand_mask = pool_mask & step_mask
                after_cnt = cand_mask.bit_count()

                if step_mask == 0:
                    status = "SKIPPED"
                    reason = "مقدار خالی"
                    skipped_cnt += 1
                elif after_cnt >= safe_min:
                    pool_mask = cand_mask
                    status = "APPLIED"
                    reason = "✓ اعمال شد"
                    applied_cnt += 1
                    applied_summary.append(f"{sp.name.replace('ELE-', '')}={val_label}")
                else:
                    status = "SKIPPED"
                    reason = f"Skip (< {safe_min} نمونه)"
                    skipped_cnt += 1
                    skipped_for_tiebreak.append((sp, step_mask, val_label))

                if record_trace:
                    steps_trace.append(
                        {
                            "step": step_num,
                            "col_key": sp.col_key,
                            "excel_letter": sp.excel_letter,
                            "name": sp.name,
                            "persian_label": sp.persian_label,
                            "mode": mode,
                            "tolerance": tol,
                            "applied_value": val_label,
                            "clamped_bounds": bounds,
                            "before_count": before_cnt,
                            "after_count": after_cnt if status == "APPLIED" else before_cnt,
                            "raw_candidate_count": after_cnt,
                            "status": status,
                            "status_label": reason,
                        }
                    )
                if status == "APPLIED" and max_cap and pool_mask.bit_count() <= int(max_cap):
                    stopped_by_cap = True

        up_c = (pool_mask & idx_ds.up_mask).bit_count()
        final_n = pool_mask.bit_count()
        dn_c = final_n - up_c
        tie_broken_by: Optional[str] = None

        if up_c > dn_c:
            pred_dir = "UP"
        elif dn_c > up_c:
            pred_dir = "DOWN"
        else:
            pred_dir, tie_broken_by = self._break_tie_in_excel_subset(
                idx_ds, target_pos, pool_mask, skipped_for_tiebreak
            )

        return {
            "pool_mask": pool_mask,
            "up_count": up_c,
            "down_count": dn_c,
            "final_count": final_n,
            "predicted_dir": pred_dir,
            "tie_broken_by": tie_broken_by,
            "applied_steps": applied_cnt,
            "skipped_steps": skipped_cnt,
            "applied_summary": applied_summary,
            "steps_trace": steps_trace,
        }

    @staticmethod
    def _resolve_chain_steps(chain_steps: Sequence[Dict[str, Any]]) -> List[Tuple[ColumnSpec, str, float]]:
        resolved: List[Tuple[ColumnSpec, str, float]] = []
        for raw_st in chain_steps:
            if not raw_st.get("enabled", True):
                continue
            try:
                sp = resolve_column(raw_st["col_key"])
            except KeyError:
                continue
            if sp.kind == "blank":
                continue
            tol = float(raw_st.get("tolerance") or 0.0)
            mode = str(raw_st.get("mode") or ("range" if tol > 0 else "exact"))
            resolved.append((sp, mode, tol))
        return resolved

    # ---- Kalshi 17:00 ET Empirical Barbell Target & Strike Fair-Value Engine ----
    @staticmethod
    def _count_weekdays_between(earlier_iso: Optional[str], later_iso: Optional[str]) -> int:
        """Count Mon..Fri business weekdays strictly in `(earlier_iso, later_iso]`."""
        if not earlier_iso or not later_iso or later_iso <= earlier_iso:
            return 0
        try:
            d0 = datetime.date.fromisoformat(earlier_iso)
            d1 = datetime.date.fromisoformat(later_iso)
        except ValueError:
            return 0
        total_days = (d1 - d0).days
        if total_days <= 0:
            return 0
        if total_days > 30:
            return total_days * 5 // 7
        cnt = 0
        for step_d in range(1, total_days + 1):
            if (d0 + datetime.timedelta(days=step_d)).weekday() < 5:
                cnt += 1
        return cnt

    def _compute_kalshi_empirical_targets(
        self,
        idx_ds: _IndexedDataset,
        target_pos: int,
        pool_mask: int,
        predicted_dir: str,
        custom_base_price: Optional[float] = None,
        scaling_mode: str = "pct",
        strike_step: float = 10.0,
        custom_strike: Optional[float] = None,
        include_ladder: bool = True,
        include_twins: bool = True,
        live_implied_spot: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Pure 100% empirical database target & Kalshi 17:00 ET strike fair-value engine.
        - Strictly enforces Walk-Forward `Date < Target` and valid settled price/return fields (zero leakage).
        - Zero linear regression, zero normal distribution assumptions — 100% empirical Excel row quantiles & counts.
        - Unbiased total denominator `N = N_UP + N_DOWN` for all strike probabilities (`0..100¢`).
        """
        t_date = idx_ds.dates[target_pos]
        actual_dir = idx_ds.actual_dirs[target_pos]
        actual_open = idx_ds.num_by_col[89][target_pos]
        actual_close = idx_ds.num_by_col[90][target_pos]

        # Resolve latest settled close strictly prior to t_date (for PENDING / missing Open_Price fallback)
        cutoff_sb = bisect.bisect_left(idx_ds.settled_dates, t_date)
        latest_settled_date: Optional[str] = None
        latest_settled_close: Optional[float] = None
        search_from = (cutoff_sb - 1) if cutoff_sb > 0 else (idx_ds.num_settled - 1)
        for sb_chk in range(search_from, -1, -1):
            cl_chk = idx_ds.settled_closes[sb_chk]
            if cl_chk is not None and not math.isnan(cl_chk) and not math.isinf(cl_chk) and cl_chk > 0:
                latest_settled_close = round(float(cl_chk), 4)
                latest_settled_date = idx_ds.settled_dates[sb_chk]
                break

        row_gap = (
            max(0, target_pos - idx_ds.date_to_pos[latest_settled_date])
            if (latest_settled_date and latest_settled_date in idx_ds.date_to_pos)
            else 0
        )
        weekday_gap = self._count_weekdays_between(latest_settled_date, t_date) if idx_ds.timeframe == "daily" else row_gap
        stale_trading_days_gap = max(row_gap, weekday_gap)

        valid_live_spot: Optional[float] = None
        if live_implied_spot is not None:
            try:
                lsp = float(live_implied_spot)
                if not math.isnan(lsp) and not math.isinf(lsp) and lsp > 0:
                    valid_live_spot = round(lsp, 2)
            except (TypeError, ValueError):
                valid_live_spot = None

        has_actual_open = (
            actual_open is not None
            and not math.isnan(actual_open)
            and not math.isinf(actual_open)
            and actual_open > 0
        )

        if idx_ds.timeframe == "weekly":
            # Weekly P0 Rule:
            # Weekly Return_Pct measures Monday Week_Open_Price -> Friday 17:00 ET Close.
            # For settled weeks AND in-progress PENDING weeks (e.g. 2026-12-18 with Mon Open = 3743.7),
            # P0 MUST default to Week_Open_Price (NEVER mid-week spot!).
            # Only unstarted future PENDING weeks without Week_Open_Price fall back to live spot / latest settled close.
            if has_actual_open:
                default_base_price = round(float(actual_open), 2)
                default_base_source = "week_open"
            elif valid_live_spot is not None:
                default_base_price = valid_live_spot
                default_base_source = "kalshi_implied_spot"
            elif latest_settled_close is not None and latest_settled_close > 0:
                default_base_price = round(float(latest_settled_close), 2)
                default_base_source = "latest_settled_close"
            else:
                default_base_price = 0.0
                default_base_source = "latest_settled_close"
        else:
            # Daily P0 Rule:
            # If on an active PENDING daily target and the Excel sheet is 2+ trading days stale,
            # auto-anchor P0 to live Kalshi implied spot so 1-day Return_Pct isn't applied to a 2-day-old close.
            if has_actual_open:
                default_base_price = round(float(actual_open), 2)
                default_base_source = "actual_open"
            elif actual_dir == "PENDING" and stale_trading_days_gap >= 2 and valid_live_spot is not None:
                default_base_price = valid_live_spot
                default_base_source = "kalshi_implied_spot"
            elif latest_settled_close is not None and latest_settled_close > 0:
                default_base_price = round(float(latest_settled_close), 2)
                default_base_source = "latest_settled_close"
            else:
                default_base_price = 0.0
                default_base_source = "latest_settled_close"

        use_override = False
        if custom_base_price is not None:
            try:
                cbp = float(custom_base_price)
                if not math.isnan(cbp) and not math.isinf(cbp) and cbp > 0:
                    use_override = True
                    base_price = round(cbp, 2)
            except (TypeError, ValueError):
                use_override = False

        if not use_override:
            base_price = default_base_price
            base_price_source = default_base_source
        else:
            base_price_source = "user_override"

        price_dec = 2 if base_price >= 50.0 else 4
        clean_mode = "dollar" if str(scaling_mode).strip().lower() == "dollar" else "pct"
        try:
            clean_step = float(strike_step) if strike_step is not None else (25.0 if idx_ds.timeframe == "weekly" else 10.0)
            if math.isnan(clean_step) or math.isinf(clean_step) or clean_step <= 0:
                clean_step = 25.0 if idx_ds.timeframe == "weekly" else 10.0
        except (TypeError, ValueError):
            clean_step = 25.0 if idx_ds.timeframe == "weekly" else 10.0
        clean_step = max(0.01, round(clean_step, 4))

        # Strictly enforce Walk-Forward Date < Target & valid settled price/return mask
        wf_strict_mask = idx_ds.walk_forward_pool_mask(t_date, include_today=False)
        safe_mask = pool_mask & wf_strict_mask & idx_ds.valid_settled_mask

        # Extract all surviving leak-free settled twin bits
        s_bits_asc: List[int] = []
        m_iter = safe_mask
        sum_chg_safe = 0.0
        while m_iter:
            lsb = m_iter & -m_iter
            sb = lsb.bit_length() - 1
            s_bits_asc.append(sb)
            sum_chg_safe += idx_ds.settled_price_changes[sb]
            m_iter ^= lsb

        total_twins = len(s_bits_asc)
        up_twins = (safe_mask & idx_ds.up_mask).bit_count()
        down_twins = total_twins - up_twins
        max_twin_date = idx_ds.settled_dates[s_bits_asc[-1]] if s_bits_asc else None

        if predicted_dir in ("UP", "DOWN"):
            eff_dir = predicted_dir
        elif up_twins > down_twins:
            eff_dir = "UP"
        elif down_twins > up_twins:
            eff_dir = "DOWN"
        else:
            eff_dir = "UP" if sum_chg_safe >= 0 else "DOWN"

        aligned_count = up_twins if eff_dir == "UP" else down_twins
        adverse_count = total_twins - aligned_count
        is_settled_day = actual_dir in ("UP", "DOWN") and actual_close is not None and actual_close > 0

        def _extract_quantile_target(
            sorted_items: List[Dict[str, Any]],
            q: float,
            move_is_down: bool,
        ) -> Optional[Dict[str, Any]]:
            m_len = len(sorted_items)
            if m_len == 0 or base_price <= 0:
                return None
            pos_f = q * (m_len - 1)
            lo_i = int(math.floor(pos_f))
            hi_i = int(math.ceil(pos_f))
            frac = pos_f - lo_i
            mag_q = sorted_items[lo_i]["mag"] + frac * (sorted_items[hi_i]["mag"] - sorted_items[lo_i]["mag"])
            raw_delta = -mag_q if move_is_down else mag_q
            raw_price = base_price + raw_delta
            raw_pct = (raw_delta / base_price * 100.0) if base_price > 0 else 0.0

            t_price = round(raw_price, price_dec)
            t_delta = round(raw_delta, price_dec)
            t_pct = round(raw_pct, 3)

            # Closest real Excel reference row inside sorted_items
            best_ref = sorted_items[0]
            best_dist = abs(best_ref["proj_close"] - raw_price)
            for cand in sorted_items[1:]:
                d_cand = abs(cand["proj_close"] - raw_price)
                if d_cand < best_dist - 1e-12 or (abs(d_cand - best_dist) <= 1e-12 and cand["date"] > best_ref["date"]):
                    best_dist = d_cand
                    best_ref = cand

            hit_val: Optional[bool] = None
            if is_settled_day and actual_close is not None:
                if move_is_down:
                    hit_val = bool(actual_close <= t_price + 1e-9)
                else:
                    hit_val = bool(actual_close >= t_price - 1e-9)

            return {
                "price": t_price,
                "delta": t_delta,
                "pct": t_pct,
                "ref_date": best_ref["date"],
                "ref_return_pct": round(best_ref["return_pct"], 3),
                "ref_price_change": round(best_ref["price_change"], 2),
                "ref_open_price": round(best_ref["open_price"], 2),
                "ref_close_price": round(best_ref["close_price"], 2),
                "hit": hit_val,
            }

        def _build_mode_payload(mode_key: str) -> Dict[str, Any]:
            aligned_items: List[Dict[str, Any]] = []
            adverse_items: List[Dict[str, Any]] = []
            all_proj_closes: List[float] = []

            for sb in s_bits_asc:
                d_str = idx_ds.settled_dates[sb]
                is_up_twin = bool((idx_ds.up_mask >> sb) & 1)
                t_dir = "UP" if is_up_twin else "DOWN"
                ret_v = idx_ds.settled_returns[sb]
                chg_v = idx_ds.settled_price_changes[sb]
                op_v = float(idx_ds.settled_opens[sb] or 0.0)
                cl_v = float(idx_ds.settled_closes[sb] or 0.0)

                if mode_key == "pct":
                    p_close = base_price * (1.0 + ret_v / 100.0)
                    p_delta = p_close - base_price
                else:
                    p_close = base_price + chg_v
                    p_delta = chg_v

                all_proj_closes.append(p_close)
                item = {
                    "date": d_str,
                    "actual_dir": t_dir,
                    "open_price": op_v,
                    "close_price": cl_v,
                    "price_change": chg_v,
                    "return_pct": ret_v,
                    "proj_close": p_close,
                    "proj_delta": p_delta,
                    "mag": 0.0,
                }
                if t_dir == eff_dir:
                    # Directional magnitude in signal direction: +delta for UP, -delta (abs drop) for DOWN
                    item["mag"] = (-p_delta) if eff_dir == "DOWN" else p_delta
                    aligned_items.append(item)
                else:
                    # Adverse move magnitude against signal direction
                    item["mag"] = (-p_delta) if eff_dir == "UP" else p_delta
                    adverse_items.append(item)

            aligned_items.sort(key=lambda x: (x["mag"], x["date"]))
            adverse_items.sort(key=lambda x: (x["mag"], x["date"]))

            effective_aligned = aligned_items
            if len(effective_aligned) == 0 and len(adverse_items) > 0 and base_price > 0:
                ref_adv = adverse_items[0]
                effective_aligned = [
                    {
                        "date": ref_adv["date"],
                        "actual_dir": ref_adv["actual_dir"],
                        "open_price": ref_adv["open_price"],
                        "close_price": ref_adv["close_price"],
                        "price_change": ref_adv["price_change"],
                        "return_pct": ref_adv["return_pct"],
                        "proj_close": base_price,
                        "proj_delta": 0.0,
                        "mag": 0.0,
                    }
                ]

            is_down_sig = eff_dir == "DOWN"
            tp1 = _extract_quantile_target(effective_aligned, 0.25, is_down_sig)
            tp2 = _extract_quantile_target(effective_aligned, 0.50, is_down_sig)
            tp3 = _extract_quantile_target(effective_aligned, 0.75, is_down_sig)
            min_twin = _extract_quantile_target(effective_aligned, 0.00, is_down_sig)
            best_twin = _extract_quantile_target(effective_aligned, 1.00, is_down_sig)

            adverse_bound: Optional[Dict[str, Any]] = None
            if len(adverse_items) > 0:
                # Adverse moves are DOWN when signal is UP, and UP when signal is DOWN
                adv_q = _extract_quantile_target(adverse_items, 0.50, move_is_down=(eff_dir == "UP"))
                if adv_q is not None:
                    adverse_bound = {
                        **adv_q,
                        "adverse_count": len(adverse_items),
                        "is_pure_fallback": False,
                        "label": "میانه همزادهای خلاف‌جهت (Adverse P50)",
                    }
            elif min_twin is not None:
                # 100% pure subset (N_adverse == 0): report smallest aligned move as conservative floor
                adverse_bound = {
                    **min_twin,
                    "adverse_count": 0,
                    "is_pure_fallback": True,
                    "label": "کف محافظه‌کارانه هم‌جهت (زیرمجموعه ۱۰۰٪ خالص)",
                }

            k_center = round(math.floor(base_price / clean_step + 0.5) * clean_step, 4) if base_price > 0 else 0.0

            def _eval_strike(k_raw: float) -> Dict[str, Any]:
                k_val = round(float(k_raw), 4)
                k_up_bound = round(k_val + clean_step, 4)
                off_usd = round(k_val - base_price, price_dec) if base_price > 0 else 0.0
                off_pct = round((k_val - base_price) / base_price * 100.0, 2) if base_price > 0 else 0.0
                n_tot = len(all_proj_closes)

                if n_tot == 0 or base_price <= 0:
                    return {
                        "strike": k_val,
                        "bracket_upper": k_up_bound,
                        "offset_from_p0": off_usd,
                        "offset_pct": off_pct,
                        "total_count": 0,
                        "above_count": 0,
                        "below_count": 0,
                        "bracket_count": 0,
                        "prob_above": 0.0,
                        "prob_below": 0.0,
                        "prob_bracket": 0.0,
                        "fair_yes_cents": 0.0,
                        "fair_no_cents": 0.0,
                        "fair_bracket_cents": 0.0,
                        "is_center": abs(k_val - k_center) < 1e-6,
                        "tags": ["P0"] if abs(k_val - k_center) < 1e-6 else [],
                        "actual_settled_above": None,
                        "actual_in_bracket": None,
                    }

                ab_cnt = sum(1 for c in all_proj_closes if c >= k_val)
                bl_cnt = n_tot - ab_cnt
                br_cnt = sum(1 for c in all_proj_closes if k_val <= c < k_up_bound)
                p_ab = round(ab_cnt / n_tot * 100.0, 2)
                p_bl = round(100.0 - p_ab, 2)
                p_br = round(br_cnt / n_tot * 100.0, 2)

                tags: List[str] = []
                if abs(k_val - k_center) < 1e-6:
                    tags.append("P0")
                half_st = clean_step * 0.5
                if tp1 and abs(k_val - tp1["price"]) <= half_st:
                    tags.append("TP1")
                if tp2 and abs(k_val - tp2["price"]) <= half_st:
                    tags.append("TP2")
                if tp3 and abs(k_val - tp3["price"]) <= half_st:
                    tags.append("TP3")
                if adverse_bound and not adverse_bound["is_pure_fallback"] and abs(k_val - adverse_bound["price"]) <= half_st:
                    tags.append("ADV")

                act_ab: Optional[bool] = None
                act_br: Optional[bool] = None
                if is_settled_day and actual_close is not None:
                    act_ab = bool(actual_close >= k_val)
                    act_br = bool(k_val <= actual_close < k_up_bound)

                return {
                    "strike": k_val,
                    "bracket_upper": k_up_bound,
                    "offset_from_p0": off_usd,
                    "offset_pct": off_pct,
                    "total_count": n_tot,
                    "above_count": ab_cnt,
                    "below_count": bl_cnt,
                    "bracket_count": br_cnt,
                    "prob_above": p_ab,
                    "prob_below": p_bl,
                    "prob_bracket": p_br,
                    "fair_yes_cents": p_ab,
                    "fair_no_cents": p_bl,
                    "fair_bracket_cents": p_br,
                    "is_center": abs(k_val - k_center) < 1e-6,
                    "tags": tags,
                    "actual_settled_above": act_ab,
                    "actual_in_bracket": act_br,
                }

            strike_ladder: List[Dict[str, Any]] = []
            custom_eval: Optional[Dict[str, Any]] = None
            if include_ladder and base_price > 0:
                offsets = range(-3, 7) if eff_dir == "UP" else range(-6, 4)
                for off in offsets:
                    k_cand = round(k_center + off * clean_step, 4)
                    if k_cand > 0:
                        strike_ladder.append(_eval_strike(k_cand))
                if custom_strike is not None:
                    try:
                        cs_f = float(custom_strike)
                        if not math.isnan(cs_f) and not math.isinf(cs_f) and cs_f > 0:
                            custom_eval = _eval_strike(cs_f)
                    except (TypeError, ValueError):
                        custom_eval = None

            return {
                "scaling_mode": mode_key,
                "k_center": k_center,
                "tp1": tp1,
                "tp2": tp2,
                "tp3": tp3,
                "min_twin": min_twin,
                "best_twin": best_twin,
                "adverse_bound": adverse_bound,
                "strike_ladder": strike_ladder,
                "custom_strike_eval": custom_eval,
            }

        if include_ladder:
            pct_payload = _build_mode_payload("pct")
            dollar_payload = _build_mode_payload("dollar")
            active_payload = dollar_payload if clean_mode == "dollar" else pct_payload
            modes_dict = {"pct": pct_payload, "dollar": dollar_payload}
        else:
            active_payload = _build_mode_payload(clean_mode)
            modes_dict = {clean_mode: active_payload}

        twins_list: List[Dict[str, Any]] = []
        if include_twins:
            for sb in reversed(s_bits_asc):
                ret_v = idx_ds.settled_returns[sb]
                chg_v = idx_ds.settled_price_changes[sb]
                p_cl_pct = round(base_price * (1.0 + ret_v / 100.0), price_dec) if base_price > 0 else 0.0
                p_cl_usd = round(base_price + chg_v, price_dec) if base_price > 0 else 0.0
                twins_list.append(
                    {
                        "date": idx_ds.settled_dates[sb],
                        "actual_dir": "UP" if ((idx_ds.up_mask >> sb) & 1) else "DOWN",
                        "open_price": round(float(idx_ds.settled_opens[sb] or 0.0), 2),
                        "close_price": round(float(idx_ds.settled_closes[sb] or 0.0), 2),
                        "price_change": round(chg_v, 2),
                        "return_pct": round(ret_v, 4),
                        "projected_close_pct": p_cl_pct,
                        "projected_close_dollar": p_cl_usd,
                    }
                )

        return {
            "timeframe": idx_ds.timeframe,
            "target_date": t_date,
            "week_start_date": idx_ds.week_start_dates[target_pos],
            "week_end_date": idx_ds.week_end_dates[target_pos],
            "trading_days_count": idx_ds.trading_days_counts[target_pos],
            "stale_trading_days_gap": stale_trading_days_gap,
            "strict_walk_forward": True,
            "max_twin_date": max_twin_date,
            "predicted_dir": eff_dir,
            "actual_dir": actual_dir,
            "actual_open_price": round(float(actual_open), 2) if (actual_open is not None and actual_open > 0) else None,
            "actual_close_price": round(float(actual_close), 2) if (actual_close is not None and actual_close > 0) else None,
            "latest_settled_date": latest_settled_date,
            "latest_settled_close": round(float(latest_settled_close), 2) if latest_settled_close else None,
            "default_base_price": default_base_price,
            "default_base_price_source": default_base_source,
            "base_price": base_price,
            "base_price_source": base_price_source,
            "scaling_mode": clean_mode,
            "strike_step": clean_step,
            "total_twins": total_twins,
            "up_twins": up_twins,
            "down_twins": down_twins,
            "aligned_count": aligned_count,
            "adverse_count": adverse_count,
            "k_center": active_payload["k_center"],
            "tp1": active_payload["tp1"],
            "tp2": active_payload["tp2"],
            "tp3": active_payload["tp3"],
            "min_twin": active_payload["min_twin"],
            "best_twin": active_payload["best_twin"],
            "adverse_bound": active_payload["adverse_bound"],
            "strike_ladder": active_payload["strike_ladder"],
            "custom_strike_eval": active_payload["custom_strike_eval"],
            "modes": modes_dict,
            "twins": twins_list,
        }

    @staticmethod
    def _annotate_kalshi_targets_consensus_sizing(
        kalshi_targets: Dict[str, Any],
        consensus_sizing: Dict[str, Any],
        simulator_market_cents: Optional[float] = None,
        max_order_usd: float = 50.0,
        bankroll_usd: float = 1000.0,
    ) -> None:
        """
        Attach `consensus_sizing` and `barbell_split` metadata onto `kalshi_targets` and its simulator
        strike ladder (without altering `fair_yes_cents`, `fair_no_cents`, or `net_edge_cents`).
        If `simulator_market_cents` (`1..99¢`) is provided, also pre-evaluates `raw_quarter_kelly_pct`,
        `adjusted_quarter_kelly_pct`, `raw_recommended_contracts`, and `recommended_contracts` on each
        simulator strike row.
        """
        from .kalshi_client import compute_recommended_contracts

        eff_mult = float(consensus_sizing.get("effective_multiplier", 1.0))
        pred_dir = str(kalshi_targets.get("predicted_dir") or "UP").upper()
        use_no_side = pred_dir == "DOWN"

        valid_mkt_c: Optional[float] = None
        if simulator_market_cents is not None:
            try:
                mc_f = float(simulator_market_cents)
                if not math.isnan(mc_f) and not math.isinf(mc_f) and 1.0 <= mc_f <= 99.0:
                    valid_mkt_c = round(mc_f, 2)
            except (TypeError, ValueError):
                valid_mkt_c = None

        def _enrich_sim_row(row: Optional[Dict[str, Any]]) -> None:
            if not isinstance(row, dict):
                return
            row["sizing_multiplier"] = eff_mult
            if valid_mkt_c is not None:
                fair_c = float(row.get("fair_no_cents" if use_no_side else "fair_yes_cents") or 0.0)
                sim_eval = compute_recommended_contracts(
                    fair_prob=fair_c / 100.0,
                    price_cents=valid_mkt_c,
                    bankroll_usd=bankroll_usd,
                    max_order_usd=max_order_usd,
                    remaining_daily_exposure_usd=max(200.0, max_order_usd * 4.0),
                    is_maker=False,
                    sizing_multiplier=eff_mult,
                )
                row["market_cents"] = valid_mkt_c
                row["fair_value_cents"] = fair_c
                row["net_edge_cents"] = sim_eval["net_edge_cents"]
                row["raw_quarter_kelly_pct"] = sim_eval["raw_quarter_kelly_pct"]
                row["adjusted_quarter_kelly_pct"] = sim_eval["adjusted_quarter_kelly_pct"]
                row["raw_recommended_contracts"] = sim_eval["raw_recommended_contracts"]
                row["recommended_contracts"] = sim_eval["recommended_contracts"]

        modes_map = kalshi_targets.get("modes") or {}
        visited_rows: set[int] = set()
        for mp in list(modes_map.values()) + [kalshi_targets]:
            if not isinstance(mp, dict):
                continue
            for r in mp.get("strike_ladder") or []:
                if id(r) not in visited_rows:
                    visited_rows.add(id(r))
                    _enrich_sim_row(r)
            cs_ev = mp.get("custom_strike_eval")
            if isinstance(cs_ev, dict) and id(cs_ev) not in visited_rows:
                visited_rows.add(id(cs_ev))
                _enrich_sim_row(cs_ev)

        kalshi_targets["consensus_sizing"] = consensus_sizing
        kalshi_targets["barbell_split"] = {
            "anchor_weight_pct": consensus_sizing["anchor_weight_pct"],
            "sniper_weight_pct": consensus_sizing["sniper_weight_pct"],
            "split_label": consensus_sizing["barbell_split_label"],
            "sizing_multiplier": eff_mult,
        }

    # ---- 1. Single-Day / Single-Week Auto Narrowing (Powers Tab 2 & Sticky Live Target Badge) ----
    def run_auto_for_target(
        self,
        profile_id: str,
        parquet_path: Path,
        conn: duckdb.DuckDBPyConnection,
        tbl: str,
        target_date: Optional[str],
        chain_steps: Sequence[Dict[str, Any]],
        min_samples: int = 5,
        max_cap: Optional[int] = None,
        include_today: bool = False,
        method_badge: str = "GOLD-WEEKLY-90+",
        order_mode: str = "priority",
        custom_base_price: Optional[float] = None,
        scaling_mode: str = "pct",
        strike_step: float = 10.0,
        custom_strike: Optional[float] = None,
        timeframe: str = "daily",
        live_implied_spot: Optional[float] = None,
        reference_chains: Optional[Sequence[Dict[str, Any]]] = None,
        ensemble_id: Optional[str] = None,
        consensus_sizing_enabled: bool = True,
        simulator_market_cents: Optional[float] = None,
        max_order_usd: float = 50.0,
        bankroll_usd: float = 1000.0,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        tf = _clean_timeframe(timeframe)
        pq_mtime = parquet_path.stat().st_mtime_ns
        idx_ds = self._get_indexed(profile_id, parquet_path, conn, tbl, timeframe=tf)
        if idx_ds.total_daily == 0:
            raise ValueError("دیتابیس خالی است.")

        t_date = idx_ds.resolve_nearest_date(target_date)
        t_pos = idx_ds.date_to_pos[t_date]

        is_ens = bool(ensemble_id and str(ensemble_id).strip() in ALL_ENSEMBLE_CHAIN_IDS)
        safe_min = max(1, int(min_samples))

        if is_ens:
            ens_spec, compiled_members, empty_slots = self._resolve_ensemble_members(
                str(ensemble_id).strip(), tf, reference_chains
            )
            # Ensembles strictly enforce leak-free Walk-Forward Date < Target / Week_End_Date < Target
            init_pool = idx_ds.walk_forward_pool_mask(t_date, include_today=False)
            ev = self._evaluate_ensemble_at_pos(
                profile_id=profile_id,
                pq_mtime=pq_mtime,
                idx_ds=idx_ds,
                target_pos=t_pos,
                initial_pool_mask=init_pool,
                ens_spec=ens_spec,
                compiled_members=compiled_members,
                empty_slots=empty_slots,
                use_cache=True,
                build_details=True,
            )
            method_badge = ens_spec["method_badge"]
            chain_col_keys: List[str] = []
        else:
            init_pool = idx_ds.walk_forward_pool_mask(t_date, include_today=include_today)
            resolved_chain = self._resolve_chain_steps(chain_steps)
            ev = self._evaluate_day_narrowing(
                idx_ds=idx_ds,
                target_pos=t_pos,
                initial_pool_mask=init_pool,
                resolved_chain=resolved_chain,
                safe_min=safe_min,
                max_cap=max_cap,
                order_mode=order_mode,
                record_trace=True,
            )
            chain_col_keys = [sp.col_key for sp, _, _ in resolved_chain]

        pool_mask = ev["pool_mask"]
        up_c, dn_c, avg_up, avg_dn, sum_chg, matched_positions = self._decode_pool_stats(idx_ds, pool_mask)
        final_n = up_c + dn_c
        pred_dir = ev["predicted_dir"]
        aligned_c = up_c if pred_dir == "UP" else dn_c
        win_rate = round(aligned_c / final_n * 100.0, 2) if final_n > 0 else 50.0

        actual_dir = idx_ds.actual_dirs[t_pos]
        if actual_dir == "PENDING":
            outcome = "PENDING"
        elif actual_dir in ("UP", "DOWN"):
            outcome = "WIN" if pred_dir == actual_dir else "LOSS"
        else:
            outcome = "UNKNOWN"

        consensus = (
            self.compute_formula_consensus(
                profile_id=profile_id,
                parquet_path=parquet_path,
                chains_for_tf=reference_chains,
                target_date=t_date,
                timeframe=tf,
            )
            if reference_chains is not None
            else None
        )
        consensus_sizing = self.build_consensus_sizing_meta(
            predicted_dir=pred_dir,
            is_ensemble=is_ens,
            ensemble_meta=ev.get("ensemble_meta") if is_ens else None,
            formula_consensus=consensus,
            consensus_sizing_enabled=consensus_sizing_enabled,
        )

        kalshi_targets = self._compute_kalshi_empirical_targets(
            idx_ds=idx_ds,
            target_pos=t_pos,
            pool_mask=pool_mask,
            predicted_dir=pred_dir,
            custom_base_price=custom_base_price,
            scaling_mode=scaling_mode,
            strike_step=strike_step,
            custom_strike=custom_strike,
            include_ladder=True,
            include_twins=True,
            live_implied_spot=live_implied_spot,
        )
        self._annotate_kalshi_targets_consensus_sizing(
            kalshi_targets=kalshi_targets,
            consensus_sizing=consensus_sizing,
            simulator_market_cents=simulator_market_cents,
            max_order_usd=max_order_usd,
            bankroll_usd=bankroll_usd,
        )
        p0_val = kalshi_targets["base_price"]
        p_dec = 2 if p0_val >= 50.0 else 4
        use_dollar = kalshi_targets["scaling_mode"] == "dollar"

        overlap_by_pos: Dict[int, Dict[str, Any]] = ev.get("overlap_by_pos") or {}
        overlap_by_date: Dict[str, Dict[str, Any]] = ev.get("overlap_by_date") or {}
        if is_ens and overlap_by_date:
            for tw_item in kalshi_targets.get("twins") or []:
                ov_meta = overlap_by_date.get(tw_item["date"])
                if ov_meta:
                    tw_item["overlap_count"] = ov_meta["overlap_count"]
                    tw_item["matched_members"] = ov_meta["matched_members"]

        row_cap = 350 if is_ens else 200
        final_rows = []
        for pos in matched_positions[:row_cap]:
            r_sum = idx_ds.format_row_summary(pos, compact=True, extra_keys=chain_col_keys)
            ret_v = r_sum["return_pct"]
            chg_v = r_sum["price_change"]
            proj_pct = round(p0_val * (1.0 + float(ret_v) / 100.0), p_dec) if (p0_val > 0 and ret_v is not None) else None
            proj_usd = round(p0_val + float(chg_v), p_dec) if (p0_val > 0 and chg_v is not None) else None
            r_sum["projected_close_pct"] = proj_pct
            r_sum["projected_close_dollar"] = proj_usd
            r_sum["projected_close"] = proj_usd if use_dollar else proj_pct
            if is_ens:
                ov_info = overlap_by_pos.get(pos)
                if ov_info:
                    r_sum["overlap_count"] = ov_info["overlap_count"]
                    r_sum["total_member_overlap_count"] = ov_info["total_member_overlap_count"]
                    r_sum["matched_members"] = ov_info["matched_members"]
            final_rows.append(r_sum)

        out_payload: Dict[str, Any] = {
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "timeframe": tf,
            "target_date": t_date,
            "include_today": False if is_ens else include_today,
            "is_ensemble": is_ens,
            "chain_id": str(ensemble_id).strip() if is_ens else None,
            "pool_mode": ev["ensemble_meta"]["pool_mode"] if is_ens else None,
            "ensemble": ev.get("ensemble_meta") if is_ens else None,
            "matched_row_orders": [idx_ds.row_orders[p] for p in matched_positions] if is_ens else None,
            "min_samples": safe_min,
            "min_rows": safe_min,
            "max_cap": max_cap,
            "order_mode": order_mode,
            "method_badge": method_badge,
            "target_row": idx_ds.format_row_summary(t_pos, compact=False),
            "predicted_dir": pred_dir,
            "tie_broken_by": ev["tie_broken_by"],
            "actual_dir": actual_dir,
            "outcome": outcome,
            "up_count": up_c,
            "down_count": dn_c,
            "final_count": final_n,
            "win_rate_pct": win_rate,
            "avg_up": avg_up,
            "avg_down": avg_dn,
            "avg_price_change": round(sum_chg / final_n, 2) if final_n > 0 else 0.0,
            "steps": ev["steps_trace"],
            "final_rows": final_rows,
            "kalshi_targets": kalshi_targets,
            "formula_consensus": consensus,
            "consensus_sizing": consensus_sizing,
        }
        return out_payload

    # ---- Helper: Compile a single Manual/Excel AutoFilter rule into a bitmask ----
    def _compile_single_manual_filter_mask(
        self,
        idx_ds: _IndexedDataset,
        sp: ColumnSpec,
        f_st: Dict[str, Any],
        t_pos: int,
    ) -> Tuple[Optional[int], Optional[Tuple[float, float]], List[str]]:
        lock_target = bool(f_st.get("lock_target", False))
        vals = [str(v).strip() for v in (f_st.get("values") or []) if str(v).strip()]
        tol = f_st.get("tolerance")
        min_v = f_st.get("min")
        max_v = f_st.get("max")

        col_m: Optional[int] = None
        clamped_range: Optional[Tuple[float, float]] = None

        if tol is not None and str(tol).strip() != "" and sp.has_numeric and sp.index in idx_ds.col_bounds:
            t_num = idx_ds.num_by_col[sp.index][t_pos]
            if t_num is not None:
                ex_min, ex_max = idx_ds.col_bounds[sp.index]
                lo = round(max(ex_min, t_num - float(tol)), 4)
                hi = round(min(ex_max, t_num + float(tol)), 4)
                col_m = idx_ds.range_bitmask(sp.index, lo, hi)
                clamped_range = (lo, hi)
        elif (min_v is not None and str(min_v).strip() != "") or (max_v is not None and str(max_v).strip() != ""):
            if sp.has_numeric and sp.index in idx_ds.col_bounds:
                ex_min, ex_max = idx_ds.col_bounds[sp.index]
                lo = max(ex_min, float(min_v)) if (min_v is not None and str(min_v).strip() != "") else ex_min
                hi = min(ex_max, float(max_v)) if (max_v is not None and str(max_v).strip() != "") else ex_max
                if lo > hi:
                    lo, hi = hi, lo
                col_m = idx_ds.range_bitmask(sp.index, lo, hi)
                clamped_range = (round(lo, 4), round(hi, 4))
        elif lock_target:
            t_val = idx_ds.str_by_col[sp.index][t_pos]
            if t_val:
                vals = [t_val]
                col_m = idx_ds.cat_masks.get(sp.index, {}).get(t_val, 0)
        elif vals:
            m_union = 0
            by_v = idx_ds.cat_masks.get(sp.index, {})
            for v_item in vals:
                m_union |= by_v.get(v_item, 0)
            col_m = m_union

        if col_m is not None and f_st.get("negate"):
            all_settled = (1 << idx_ds.num_settled) - 1
            col_m = all_settled ^ col_m

        return col_m, clamped_range, vals

    def _build_column_facet_options(
        self,
        idx_ds: _IndexedDataset,
        sp: ColumnSpec,
        context_mask: int,
        t_pos: int,
        search_q: str = "",
        max_options: int = 250,
    ) -> Dict[str, Any]:
        """
        Compute Excel AutoFilter facet options for column `sp` within `context_mask`
        (returning exact `count`, `up_count`, `down_count`, `win_rate_pct`, `dominant_dir`, `is_target` per value).
        """
        t_val = idx_ds.str_by_col[sp.index][t_pos] if sp.kind != "blank" else ""
        t_num = idx_ds.num_by_col[sp.index][t_pos] if sp.has_numeric else None
        ex_bounds = idx_ds.col_bounds.get(sp.index)
        by_val = idx_ds.cat_masks.get(sp.index, {})

        q_low = (search_q or "").strip().lower()
        opts: List[Dict[str, Any]] = []
        target_opt_count = 0
        target_opt_up = 0
        target_opt_down = 0

        for val_str, v_mask in by_val.items():
            sub_m = context_mask & v_mask
            cnt = sub_m.bit_count()
            is_tgt = val_str == t_val and t_val != ""
            if is_tgt:
                target_opt_count = cnt
                target_opt_up = (sub_m & idx_ds.up_mask).bit_count()
                target_opt_down = cnt - target_opt_up
            if q_low and q_low not in val_str.lower():
                continue
            if cnt > 0 or is_tgt:
                u_cnt = (sub_m & idx_ds.up_mask).bit_count() if cnt > 0 else 0
                d_cnt = cnt - u_cnt
                wr = round(max(u_cnt, d_cnt) / cnt * 100.0, 1) if cnt > 0 else 0.0
                dom = "UP" if u_cnt > d_cnt else ("DOWN" if d_cnt > u_cnt else "TIE")
                opts.append(
                    {
                        "value": val_str,
                        "count": cnt,
                        "up_count": u_cnt,
                        "down_count": d_cnt,
                        "win_rate_pct": wr,
                        "dominant_dir": dom,
                        "is_target": is_tgt,
                    }
                )

        total_matching_distinct = len(opts)
        opts.sort(key=lambda o: (0 if o["is_target"] else 1, -o["count"], o["value"]))
        if len(opts) > max_options:
            opts = opts[:max_options]

        short_label = (
            sp.name.replace("ELE-", "")
            if sp.col_key in CORE_3X3_COLUMNS
            else f"{sp.excel_letter}:{sp.name}"
        )
        return {
            "col_key": sp.col_key,
            "index": sp.index,
            "excel_letter": sp.excel_letter,
            "name": sp.name,
            "short_label": short_label,
            "persian_label": sp.persian_label,
            "group_id": sp.group_id,
            "group_title": sp.group_title,
            "kind": sp.kind,
            "has_numeric": sp.has_numeric,
            "is_outcome": sp.is_outcome,
            "excel_min": ex_bounds[0] if ex_bounds else None,
            "excel_max": ex_bounds[1] if ex_bounds else None,
            "target_value": t_val,
            "target_num": t_num,
            "target_count": target_opt_count,
            "target_up_count": target_opt_up,
            "target_down_count": target_opt_down,
            "total_distinct": len(by_val),
            "matching_distinct": total_matching_distinct,
            "options": opts,
        }

    # ---- 2a. Universal 94-Column Excel AutoFilter Header Popover Facet Endpoint ----
    def get_autofilter_column_facet(
        self,
        profile_id: str,
        parquet_path: Path,
        conn: duckdb.DuckDBPyConnection,
        tbl: str,
        col_key: str,
        target_date: Optional[str] = None,
        day_filter: str = "TARGET_DAY",
        include_today: bool = True,
        filters: Sequence[Dict[str, Any]] = (),
        search: str = "",
        limit: int = 250,
        timeframe: str = "daily",
    ) -> Dict[str, Any]:
        """Return full Excel AutoFilter options (with per-value UP & DOWN counts) for ANY of the 94 columns."""
        t0 = time.perf_counter()
        tf = _clean_timeframe(timeframe)
        idx_ds = self._get_indexed(profile_id, parquet_path, conn, tbl, timeframe=tf)
        if idx_ds.total_daily == 0:
            raise ValueError("دیتابیس خالی است.")

        sp_target = resolve_column(col_key)
        t_date = idx_ds.resolve_nearest_date(target_date)
        t_pos = idx_ds.date_to_pos[t_date]
        target_day_name = idx_ds.str_by_col[1][t_pos]

        base_mask = idx_ds.walk_forward_pool_mask(t_date, include_today=include_today)
        if tf == "weekly":
            if day_filter in ("5D", "4D", "3D"):
                base_mask &= idx_ds.cat_masks.get(23, {}).get(day_filter, 0)
            elif day_filter == "TARGET_DAYS_COUNT":
                t_badge = idx_ds.str_by_col[23][t_pos]
                if t_badge:
                    base_mask &= idx_ds.cat_masks.get(23, {}).get(t_badge, 0)
        else:
            if day_filter == "TARGET_DAY" and target_day_name in PERSIAN_WEEKDAY_LABELS and target_day_name != "WEEKLY":
                base_mask &= idx_ds.cat_masks.get(1, {}).get(target_day_name, 0)
            elif day_filter in PERSIAN_WEEKDAY_LABELS and day_filter != "WEEKLY":
                base_mask &= idx_ds.cat_masks.get(1, {}).get(day_filter, 0)

        # Intersect all OTHER active filters (excluding sp_target itself, just like Excel AutoFilter!)
        context_mask = base_mask
        for f_st in filters:
            if not f_st.get("enabled", True):
                continue
            try:
                sp_other = resolve_column(f_st["col_key"])
            except KeyError:
                continue
            if sp_other.index == sp_target.index:
                continue
            col_m, _, _ = self._compile_single_manual_filter_mask(idx_ds, sp_other, f_st, t_pos)
            if col_m is not None:
                context_mask &= col_m

        facet = self._build_column_facet_options(
            idx_ds=idx_ds,
            sp=sp_target,
            context_mask=context_mask,
            t_pos=t_pos,
            search_q=search,
            max_options=max(20, min(500, int(limit))),
        )
        return {
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "timeframe": tf,
            "target_date": t_date,
            "context_pool_rows": context_mask.bit_count(),
            "facet": facet,
        }

    # ---- 2b. Manual Day / Week Tab Query (Powers Tab 1: فیلتر دستی + 94-Column Excel AutoFilter) ----
    def query_manual_day(
        self,
        profile_id: str,
        parquet_path: Path,
        conn: duckdb.DuckDBPyConnection,
        tbl: str,
        target_date: Optional[str] = None,
        day_filter: str = "TARGET_DAY",  # daily: 'TARGET_DAY'|'ALL'|'MONDAY'..'FRIDAY'; weekly: 'ALL'|'5D'|'4D'|'TARGET_DAYS_COUNT'
        include_today: bool = True,
        filters: Sequence[Dict[str, Any]] = (),
        date_search: str = "",
        page: int = 1,
        page_size: int = 20,
        full_columns: bool = False,
        extra_dropdown_cols: Sequence[str] = (),
        custom_base_price: Optional[float] = None,
        scaling_mode: str = "pct",
        strike_step: float = 10.0,
        custom_strike: Optional[float] = None,
        timeframe: str = "daily",
        live_implied_spot: Optional[float] = None,
        reference_chains: Optional[Sequence[Dict[str, Any]]] = None,
        consensus_sizing_enabled: bool = True,
        simulator_market_cents: Optional[float] = None,
        max_order_usd: float = 50.0,
        bankroll_usd: float = 1000.0,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        tf = _clean_timeframe(timeframe)
        idx_ds = self._get_indexed(profile_id, parquet_path, conn, tbl, timeframe=tf)
        if idx_ds.total_daily == 0:
            raise ValueError("دیتابیس خالی است.")

        t_date = idx_ds.resolve_nearest_date(target_date)
        t_pos = idx_ds.date_to_pos[t_date]
        target_row = idx_ds.format_row_summary(t_pos, compact=False)
        target_day_name = target_row["day"]

        base_mask = idx_ds.walk_forward_pool_mask(t_date, include_today=include_today)
        wf_strict_mask = idx_ds.walk_forward_pool_mask(t_date, include_today=False)

        resolved_day_name = ""
        if tf == "weekly":
            if day_filter in ("5D", "4D", "3D"):
                resolved_day_name = day_filter
            elif day_filter == "TARGET_DAYS_COUNT":
                resolved_day_name = idx_ds.str_by_col[23][t_pos]
            if resolved_day_name:
                day_mask = idx_ds.cat_masks.get(23, {}).get(resolved_day_name, 0)
                day_pool_mask = base_mask & day_mask
                kalshi_pool_mask = wf_strict_mask & day_mask
            else:
                day_pool_mask = base_mask
                kalshi_pool_mask = wf_strict_mask
        else:
            if day_filter == "TARGET_DAY" and target_day_name in PERSIAN_WEEKDAY_LABELS and target_day_name != "WEEKLY":
                resolved_day_name = target_day_name
            elif day_filter in PERSIAN_WEEKDAY_LABELS and day_filter != "WEEKLY":
                resolved_day_name = day_filter

            if resolved_day_name:
                day_mask = idx_ds.cat_masks.get(1, {}).get(resolved_day_name, 0)
                day_pool_mask = base_mask & day_mask
                kalshi_pool_mask = wf_strict_mask & day_mask
            else:
                day_pool_mask = base_mask
                kalshi_pool_mask = wf_strict_mask

        # Pre-compile each active filter mask so we can compute true Excel contextual facets (excluding self column)
        compiled_filters: List[Tuple[ColumnSpec, int, Dict[str, Any]]] = []
        applied_filters_out: List[Dict[str, Any]] = []
        filtered_mask = day_pool_mask

        for f_st in filters:
            if not f_st.get("enabled", True):
                continue
            try:
                sp = resolve_column(f_st["col_key"])
            except KeyError:
                continue
            if sp.kind == "blank":
                continue
            col_m, clamped_range, eff_vals = self._compile_single_manual_filter_mask(idx_ds, sp, f_st, t_pos)
            if col_m is not None:
                compiled_filters.append((sp, col_m, f_st))
                filtered_mask &= col_m
                # Never allow outcome/settlement columns (CJ..CP or DAILY PRIC) to leak into Kalshi target pool
                if not sp.is_outcome:
                    kalshi_pool_mask &= col_m
                sub_u = (filtered_mask & idx_ds.up_mask).bit_count()
                sub_tot = filtered_mask.bit_count()
                applied_filters_out.append(
                    {
                        "col_key": sp.col_key,
                        "name": sp.name,
                        "persian_label": sp.persian_label,
                        "excel_letter": sp.excel_letter,
                        "clamped_range": clamped_range,
                        "values": eff_vals,
                        "tolerance": f_st.get("tolerance"),
                        "min": f_st.get("min"),
                        "max": f_st.get("max"),
                        "lock_target": bool(f_st.get("lock_target", False)),
                        "negate": bool(f_st.get("negate", False)),
                        "after_count": sub_tot,
                        "after_up": sub_u,
                        "after_down": sub_tot - sub_u,
                    }
                )

        # Build contextual dropdown metadata (with UP/DOWN per option!) for CORE_3X3_COLUMNS + extra_dropdown_cols + active filters
        dropdown_keys: List[str] = list(CORE_3X3_COLUMNS)
        if tf == "weekly":
            for wk_col in ("Is_Same_Weekday", "Ruler_Sync"):
                if wk_col not in dropdown_keys:
                    dropdown_keys.append(wk_col)
        for ek in extra_dropdown_cols:
            try:
                sp = resolve_column(ek)
                if sp.col_key not in dropdown_keys and sp.kind != "blank":
                    dropdown_keys.append(sp.col_key)
            except KeyError:
                continue
        for sp, _, _ in compiled_filters:
            if sp.col_key not in dropdown_keys and sp.kind != "blank":
                dropdown_keys.append(sp.col_key)

        dropdowns_meta: List[Dict[str, Any]] = []
        for dk in dropdown_keys:
            sp = resolve_column(dk)
            ctx_m = day_pool_mask
            for sp_o, m_o, _ in compiled_filters:
                if sp_o.index != sp.index:
                    ctx_m &= m_o
            dropdowns_meta.append(
                self._build_column_facet_options(
                    idx_ds=idx_ds,
                    sp=sp,
                    context_mask=ctx_m,
                    t_pos=t_pos,
                    max_options=80,
                )
            )

        # Optional date text search (e.g. '3/2026' or '2026-12' or '12/16/2026')
        q_date = (date_search or "").strip().lower()
        if q_date:
            date_m = 0
            m_tmp = filtered_mask | kalshi_pool_mask
            while m_tmp:
                lsb = m_tmp & -m_tmp
                sb = lsb.bit_length() - 1
                d_pos = idx_ds.settled_positions[sb]
                raw_b = idx_ds.str_by_col[2][d_pos].lower()
                iso_u = idx_ds.dates[d_pos].lower()
                if q_date in raw_b or q_date in iso_u:
                    date_m |= lsb
                m_tmp ^= lsb
            filtered_mask &= date_m
            kalshi_pool_mask &= date_m

        # Recommend Next Largest-Count Target Filter (matching GOLD-FORMULA-PRIORITY `انتخاب بعدی ★ بیشترین تکرار`)
        active_col_indices = {sp.index for sp, _, _ in compiled_filters}
        if tf == "weekly":
            active_col_indices.add(1)
            if resolved_day_name:
                active_col_indices.add(23)
        elif resolved_day_name:
            active_col_indices.add(1)
        cur_pool_cnt = filtered_mask.bit_count()
        next_recommendation: Optional[Dict[str, Any]] = None
        if cur_pool_cnt > 5:
            best_rec_cnt = -1
            # Check Group 1 elemental + GEO columns first, then all categorical/discrete predictive columns
            priority_rec_cols = [19, 15, 16, 17, 18, 10, 11, 12, 13, 5, 6, 7, 8, 37, 38, 43, 50, 52, 65, 69, 73, 87, 23, 28]
            for c_idx in priority_rec_cols:
                if c_idx in active_col_indices:
                    continue
                sp_c = BY_INDEX[c_idx]
                tv = idx_ds.str_by_col[c_idx][t_pos]
                if not tv or tv == "N/A":
                    continue
                vm = idx_ds.cat_masks.get(c_idx, {}).get(tv, 0)
                sub_m = filtered_mask & vm
                cnt = sub_m.bit_count()
                if 3 <= cnt < cur_pool_cnt and cnt > best_rec_cnt:
                    best_rec_cnt = cnt
                    u_c = (sub_m & idx_ds.up_mask).bit_count()
                    d_c = cnt - u_c
                    next_recommendation = {
                        "col_key": sp_c.col_key,
                        "excel_letter": sp_c.excel_letter,
                        "name": sp_c.name,
                        "short_label": sp_c.name.replace("ELE-", ""),
                        "persian_label": sp_c.persian_label,
                        "value": tv,
                        "count": cnt,
                        "up_count": u_c,
                        "down_count": d_c,
                        "win_rate_pct": round(max(u_c, d_c) / cnt * 100.0, 1),
                    }

        up_c, dn_c, avg_up, avg_dn, sum_chg, matched_positions = self._decode_pool_stats(idx_ds, filtered_mask)
        total_matched = len(matched_positions)

        # Compute leak-free Date < Target Kalshi empirical targets on kalshi_pool_mask
        k_up = (kalshi_pool_mask & idx_ds.up_mask).bit_count()
        k_tot = kalshi_pool_mask.bit_count()
        k_dn = k_tot - k_up
        k_pred_dir = "UP" if k_up > k_dn else ("DOWN" if k_dn > k_up else "NEUTRAL")
        kalshi_targets = self._compute_kalshi_empirical_targets(
            idx_ds=idx_ds,
            target_pos=t_pos,
            pool_mask=kalshi_pool_mask,
            predicted_dir=k_pred_dir,
            custom_base_price=custom_base_price,
            scaling_mode=scaling_mode,
            strike_step=strike_step,
            custom_strike=custom_strike,
            include_ladder=True,
            include_twins=True,
            live_implied_spot=live_implied_spot,
        )
        consensus = (
            self.compute_formula_consensus(
                profile_id=profile_id,
                parquet_path=parquet_path,
                chains_for_tf=reference_chains,
                target_date=t_date,
                timeframe=tf,
            )
            if reference_chains is not None
            else None
        )
        consensus_sizing = self.build_consensus_sizing_meta(
            predicted_dir=kalshi_targets["predicted_dir"],
            is_ensemble=False,
            ensemble_meta=None,
            formula_consensus=consensus,
            consensus_sizing_enabled=consensus_sizing_enabled,
        )
        self._annotate_kalshi_targets_consensus_sizing(
            kalshi_targets=kalshi_targets,
            consensus_sizing=consensus_sizing,
            simulator_market_cents=simulator_market_cents,
            max_order_usd=max_order_usd,
            bankroll_usd=bankroll_usd,
        )

        safe_page = max(1, int(page))
        safe_size = max(10, min(200, int(page_size)))
        start_i = (safe_page - 1) * safe_size
        page_positions = matched_positions[start_i : start_i + safe_size]

        extra_keys = [d["col_key"] for d in dropdowns_meta]
        rows_out = []
        for rank_offset, d_pos in enumerate(page_positions):
            row_dict = idx_ds.format_row_summary(d_pos, compact=not full_columns, extra_keys=extra_keys)
            row_dict["display_rank"] = start_i + rank_offset + 1
            rows_out.append(row_dict)

        if tf == "weekly":
            t_day_persian = f"هفتگی · {target_row.get('days_badge') or '5D'} ({target_row['week_start_date']} تا {target_row['week_end_date']})"
        else:
            t_day_persian = PERSIAN_WEEKDAY_LABELS.get(target_day_name, target_day_name)

        return {
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "timeframe": tf,
            "target_date": t_date,
            "target_day": target_day_name,
            "target_day_persian": t_day_persian,
            "day_filter": day_filter,
            "resolved_day_name": resolved_day_name,
            "include_today": include_today,
            "base_pool_rows": day_pool_mask.bit_count(),
            "target_row": target_row,
            "next_recommendation": next_recommendation,
            "stats": {
                "total_rows": total_matched,
                "up_count": up_c,
                "down_count": dn_c,
                "avg_up": avg_up,
                "avg_down": avg_dn,
                "sum_price_change": sum_chg,
                "avg_price_change": round(sum_chg / total_matched, 2) if total_matched > 0 else 0.0,
                "win_rate_pct": round(max(up_c, dn_c) / total_matched * 100.0, 2) if total_matched > 0 else 0.0,
                "dominant_dir": "UP" if up_c > dn_c else ("DOWN" if dn_c > up_c else "NEUTRAL"),
            },
            "dropdowns": dropdowns_meta,
            "applied_filters": applied_filters_out,
            "pagination": {
                "page": safe_page,
                "page_size": safe_size,
                "total_rows": total_matched,
                "total_pages": max(1, (total_matched + safe_size - 1) // safe_size),
                "from_row": (start_i + 1) if total_matched > 0 else 0,
                "to_row": min(total_matched, start_i + safe_size),
            },
            "rows": rows_out,
            "kalshi_targets": kalshi_targets,
            "formula_consensus": consensus,
            "consensus_sizing": consensus_sizing,
        }

    # ---- 3. Week-by-Week, Monthly Rollup & Forward Schedule (100% Day / Week Coverage) ----
    def run_weekly_schedule(
        self,
        profile_id: str,
        parquet_path: Path,
        conn: duckdb.DuckDBPyConnection,
        tbl: str,
        chain_steps: Sequence[Dict[str, Any]],
        window: str = "1m",  # '1m' | '3m' | '6m' | '1y' | '2y' | 'all'
        min_samples: int = 5,
        max_cap: Optional[int] = None,
        order_mode: str = "priority",
        include_pending_52: bool = True,
        start_date: Optional[str] = None,
        end_date: Optional[str] = None,
        scaling_mode: str = "pct",
        timeframe: str = "daily",
        ensemble_id: Optional[str] = None,
        reference_chains: Optional[Sequence[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        tf = _clean_timeframe(timeframe)
        pq_mtime = parquet_path.stat().st_mtime_ns
        idx_ds = self._get_indexed(profile_id, parquet_path, conn, tbl, timeframe=tf)
        if not idx_ds.settled_dates:
            return {"timeframe": tf, "weeks": [], "monthly_breakdown": [], "summary": {}, "query_ms": 0.0}

        last_settled_date = idx_ds.settled_dates[-1]
        last_dt = datetime.date.fromisoformat(last_settled_date)

        if start_date and start_date.strip():
            start_monday = start_date.strip()
        elif window == "all":
            # Skip first 30 rows so Walk-Forward pool (< Target) has >= 30 historical rows
            first_eval_idx = min(30, len(idx_ds.settled_dates) - 1)
            if tf == "weekly":
                start_monday = idx_ds.settled_dates[first_eval_idx]
            else:
                start_monday, _ = _iso_week_monday(idx_ds.settled_dates[first_eval_idx])
        elif tf == "weekly":
            weeks_back_map = {"1m": 5, "3m": 13, "6m": 26, "1y": 52, "2y": 104}
            w_cnt = weeks_back_map.get(window, 13)
            start_idx = max(0, len(idx_ds.settled_dates) - w_cnt)
            start_monday = idx_ds.settled_dates[start_idx]
        else:
            days_back_map = {"1m": 31, "3m": 92, "6m": 183, "1y": 365, "2y": 730}
            days_back = days_back_map.get(window, 31)
            raw_start = (last_dt - datetime.timedelta(days=days_back)).isoformat()
            start_monday, _ = _iso_week_monday(raw_start)

        end_iso = (end_date or "").strip()
        is_ens = bool(ensemble_id and str(ensemble_id).strip() in ALL_ENSEMBLE_CHAIN_IDS)
        ens_spec: Optional[Dict[str, Any]] = None
        compiled_members: List[Dict[str, Any]] = []
        empty_slots: List[str] = []
        if is_ens:
            ens_spec, compiled_members, empty_slots = self._resolve_ensemble_members(
                str(ensemble_id).strip(), tf, reference_chains
            )
            resolved_chain: List[Tuple[ColumnSpec, str, float]] = []
        else:
            resolved_chain = self._resolve_chain_steps(chain_steps)
        safe_min = max(1, int(min_samples))

        eval_positions: List[int] = []
        for pos in idx_ds.settled_positions:
            d_val = idx_ds.dates[pos]
            if d_val >= start_monday and (not end_iso or d_val <= end_iso):
                eval_positions.append(pos)
        if include_pending_52 and not end_iso:
            eval_positions.extend(idx_ds.pending_positions)

        weeks_dict: Dict[str, Dict[str, Any]] = {}
        months_dict: Dict[str, Dict[str, Any]] = {}

        settled_wins = 0
        settled_total = 0
        up_wins = 0
        up_losses = 0
        down_wins = 0
        down_losses = 0
        total_pnl = 0.0
        pending_up = 0
        pending_dn = 0

        # Leak-free Walk-Forward Historical Target Hit-Rate counters
        tp1_hits = 0
        tp2_hits = 0
        tp3_hits = 0
        win_day_tp1_hits = 0
        win_day_tp2_hits = 0
        win_day_tp3_hits = 0

        for pos in eval_positions:
            d_iso = idx_ds.dates[pos]
            init_pool = idx_ds.walk_forward_pool_mask(d_iso, include_today=False)
            if is_ens and ens_spec is not None:
                ev = self._evaluate_ensemble_at_pos(
                    profile_id=profile_id,
                    pq_mtime=pq_mtime,
                    idx_ds=idx_ds,
                    target_pos=pos,
                    initial_pool_mask=init_pool,
                    ens_spec=ens_spec,
                    compiled_members=compiled_members,
                    empty_slots=empty_slots,
                    use_cache=True,
                    build_details=False,
                )
            else:
                ev = self._evaluate_day_narrowing(
                    idx_ds=idx_ds,
                    target_pos=pos,
                    initial_pool_mask=init_pool,
                    resolved_chain=resolved_chain,
                    safe_min=safe_min,
                    max_cap=max_cap,
                    order_mode=order_mode,
                    record_trace=False,
                )

            up_c = ev["up_count"]
            dn_c = ev["down_count"]
            final_n = ev["final_count"]
            pred_dir = ev["predicted_dir"]
            aligned_c = up_c if pred_dir == "UP" else dn_c
            conf_pct = round(aligned_c / final_n * 100.0, 1) if final_n > 0 else 50.0
            act_dir = idx_ds.actual_dirs[pos]
            pchg = float(idx_ds.num_by_col[91][pos] or 0.0)
            day_pnl = 0.0

            kt = self._compute_kalshi_empirical_targets(
                idx_ds=idx_ds,
                target_pos=pos,
                pool_mask=ev["pool_mask"],
                predicted_dir=pred_dir,
                scaling_mode=scaling_mode,
                include_ladder=False,
                include_twins=False,
            )
            tp1_obj = kt["tp1"]
            tp2_obj = kt["tp2"]
            tp3_obj = kt["tp3"]
            adv_obj = kt["adverse_bound"]

            tp1_hit_flag: Optional[bool] = None
            tp2_hit_flag: Optional[bool] = None
            tp3_hit_flag: Optional[bool] = None

            if act_dir in ("UP", "DOWN"):
                is_win = pred_dir == act_dir
                outcome = "WIN" if is_win else "LOSS"
                settled_total += 1
                if is_win:
                    settled_wins += 1
                    if pred_dir == "UP":
                        up_wins += 1
                    else:
                        down_wins += 1
                else:
                    if pred_dir == "UP":
                        up_losses += 1
                    else:
                        down_losses += 1
                day_pnl = pchg if pred_dir == "UP" else -pchg
                total_pnl += day_pnl

                tp1_hit_flag = bool(tp1_obj["hit"]) if (tp1_obj and tp1_obj["hit"] is not None) else False
                tp2_hit_flag = bool(tp2_obj["hit"]) if (tp2_obj and tp2_obj["hit"] is not None) else False
                tp3_hit_flag = bool(tp3_obj["hit"]) if (tp3_obj and tp3_obj["hit"] is not None) else False

                if tp1_hit_flag:
                    tp1_hits += 1
                    if is_win:
                        win_day_tp1_hits += 1
                if tp2_hit_flag:
                    tp2_hits += 1
                    if is_win:
                        win_day_tp2_hits += 1
                if tp3_hit_flag:
                    tp3_hits += 1
                    if is_win:
                        win_day_tp3_hits += 1

                ym = d_iso[:7]
                if ym not in months_dict:
                    months_dict[ym] = {
                        "month": ym,
                        "days": 0,
                        "wins": 0,
                        "losses": 0,
                        "pnl_usd": 0.0,
                        "tp1_hits": 0,
                        "tp2_hits": 0,
                    }
                months_dict[ym]["days"] += 1
                months_dict[ym]["wins"] += 1 if is_win else 0
                months_dict[ym]["losses"] += 0 if is_win else 1
                months_dict[ym]["pnl_usd"] = round(months_dict[ym]["pnl_usd"] + day_pnl, 2)
                months_dict[ym]["tp1_hits"] += 1 if tp1_hit_flag else 0
                months_dict[ym]["tp2_hits"] += 1 if tp2_hit_flag else 0
            else:
                outcome = "PENDING"
                if pred_dir == "UP":
                    pending_up += 1
                else:
                    pending_dn += 1

            if tf == "weekly":
                mon_iso = idx_ds.week_start_dates[pos] or _iso_week_monday(d_iso)[0]
                fri_iso = idx_ds.week_end_dates[pos] or d_iso
                days_badge = idx_ds.str_by_col[23][pos] or f"{idx_ds.trading_days_counts[pos]}D"
                day_persian_lbl = f"هفته {days_badge} ({mon_iso} تا {fri_iso})"
            else:
                mon_iso, fri_iso = _iso_week_monday(d_iso)
                days_badge = ""
                day_persian_lbl = PERSIAN_WEEKDAY_LABELS.get(idx_ds.str_by_col[1][pos], idx_ds.str_by_col[1][pos])

            if mon_iso not in weeks_dict:
                weeks_dict[mon_iso] = {
                    "week_monday": mon_iso,
                    "week_friday": fri_iso,
                    "total_days": 0,
                    "settled_days": 0,
                    "pending_days": 0,
                    "dropped_days": 0,
                    "wins": 0,
                    "losses": 0,
                    "tp1_hits": 0,
                    "tp2_hits": 0,
                    "win_rate_pct": None,
                    "pnl_usd": 0.0,
                    "days": [],
                }
            wk = weeks_dict[mon_iso]
            wk["total_days"] += 1
            if outcome in ("WIN", "LOSS"):
                wk["settled_days"] += 1
                if outcome == "WIN":
                    wk["wins"] += 1
                else:
                    wk["losses"] += 1
                if tp1_hit_flag:
                    wk["tp1_hits"] += 1
                if tp2_hit_flag:
                    wk["tp2_hits"] += 1
                wk["pnl_usd"] = round(wk["pnl_usd"] + day_pnl, 2)
            else:
                wk["pending_days"] += 1

            wk["days"].append(
                {
                    "timeframe": tf,
                    "date": d_iso,
                    "date_raw": idx_ds.str_by_col[2][pos] or d_iso,
                    "week_start_date": mon_iso,
                    "week_end_date": fri_iso,
                    "trading_days_count": idx_ds.trading_days_counts[pos],
                    "days_badge": days_badge,
                    "day": idx_ds.str_by_col[1][pos],
                    "day_persian": day_persian_lbl,
                    "weekday": idx_ds.str_by_col[22][pos],
                    "price": idx_ds.num_by_col[90][pos] or idx_ds.num_by_col[89][pos],
                    "open_price": kt["actual_open_price"],
                    "close_price": kt["actual_close_price"],
                    "base_price": kt["base_price"],
                    "base_price_source": kt["base_price_source"],
                    "price_change": round(pchg, 2) if act_dir in ("UP", "DOWN") else None,
                    "actual_dir": act_dir,
                    "predicted_dir": pred_dir,
                    "tie_broken_by": ev["tie_broken_by"],
                    "outcome": outcome,
                    "pnl_usd": round(day_pnl, 2) if act_dir in ("UP", "DOWN") else None,
                    "final_count": final_n,
                    "up_count": up_c,
                    "down_count": dn_c,
                    "confidence_pct": conf_pct,
                    "applied_steps": ev["applied_steps"],
                    "skipped_steps": ev["skipped_steps"],
                    "applied_preview": " ➔ ".join(ev["applied_summary"][:5]),
                    "geo_fig": idx_ds.str_by_col[19][pos],
                    "bcd_phase": idx_ds.str_by_col[50][pos],
                    "tp1_price": tp1_obj["price"] if tp1_obj else None,
                    "tp1_pct": tp1_obj["pct"] if tp1_obj else None,
                    "tp1_delta": tp1_obj["delta"] if tp1_obj else None,
                    "tp1_hit": tp1_hit_flag,
                    "tp2_price": tp2_obj["price"] if tp2_obj else None,
                    "tp2_pct": tp2_obj["pct"] if tp2_obj else None,
                    "tp2_delta": tp2_obj["delta"] if tp2_obj else None,
                    "tp2_hit": tp2_hit_flag,
                    "tp3_price": tp3_obj["price"] if tp3_obj else None,
                    "tp3_pct": tp3_obj["pct"] if tp3_obj else None,
                    "tp3_delta": tp3_obj["delta"] if tp3_obj else None,
                    "tp3_hit": tp3_hit_flag,
                    "adverse_price": adv_obj["price"] if adv_obj else None,
                    "adverse_pct": adv_obj["pct"] if adv_obj else None,
                }
            )

        weeks_list = sorted(weeks_dict.values(), key=lambda w: w["week_monday"], reverse=True)
        settled_weeks_80_plus = 0
        settled_weeks_90_plus = 0
        settled_weeks_count = 0
        for idx_w, wk in enumerate(reversed(weeks_list), start=1):
            wk["week_number"] = idx_w
            if wk["settled_days"] > 0:
                wr = round(wk["wins"] / wk["settled_days"] * 100.0, 1)
                wk["win_rate_pct"] = wr
                settled_weeks_count += 1
                if wr >= 80.0:
                    settled_weeks_80_plus += 1
                if wr >= 90.0:
                    settled_weeks_90_plus += 1

        monthly_list = []
        for ym_key in sorted(months_dict.keys(), reverse=True):
            m_item = months_dict[ym_key]
            m_item["win_rate_pct"] = round(m_item["wins"] / m_item["days"] * 100.0, 2) if m_item["days"] > 0 else 0.0
            m_item["net_wins"] = m_item["wins"] - m_item["losses"]
            m_item["tp1_hit_pct"] = round(m_item["tp1_hits"] / m_item["days"] * 100.0, 1) if m_item["days"] > 0 else 0.0
            m_item["tp2_hit_pct"] = round(m_item["tp2_hits"] / m_item["days"] * 100.0, 1) if m_item["days"] > 0 else 0.0
            monthly_list.append(m_item)

        settled_losses = settled_total - settled_wins
        overall_tp1_pct = round(tp1_hits / settled_total * 100.0, 1) if settled_total > 0 else 0.0
        overall_tp2_pct = round(tp2_hits / settled_total * 100.0, 1) if settled_total > 0 else 0.0
        overall_tp3_pct = round(tp3_hits / settled_total * 100.0, 1) if settled_total > 0 else 0.0
        win_tp1_pct = round(win_day_tp1_hits / settled_wins * 100.0, 1) if settled_wins > 0 else 0.0
        win_tp2_pct = round(win_day_tp2_hits / settled_wins * 100.0, 1) if settled_wins > 0 else 0.0
        win_tp3_pct = round(win_day_tp3_hits / settled_wins * 100.0, 1) if settled_wins > 0 else 0.0

        return {
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "timeframe": tf,
            "window": window,
            "order_mode": order_mode,
            "scaling_mode": "dollar" if str(scaling_mode).strip().lower() == "dollar" else "pct",
            "min_samples": safe_min,
            "min_rows": safe_min,
            "coverage_pct": 100.0,
            "dropped_days": 0,
            "start_date": start_monday,
            "last_settled_date": last_settled_date,
            "summary": {
                "timeframe": tf,
                "settled_days": settled_total,
                "settled_wins": settled_wins,
                "settled_losses": settled_losses,
                "net_wins": settled_wins - settled_losses,
                "dropped_days": 0,
                "coverage_pct": 100.0,
                "overall_win_rate_pct": round(settled_wins / settled_total * 100.0, 2) if settled_total > 0 else 0.0,
                "up_signals": {
                    "wins": up_wins,
                    "losses": up_losses,
                    "total": up_wins + up_losses,
                    "win_rate_pct": round(up_wins / (up_wins + up_losses) * 100.0, 1) if (up_wins + up_losses) > 0 else 0.0,
                },
                "down_signals": {
                    "wins": down_wins,
                    "losses": down_losses,
                    "total": down_wins + down_losses,
                    "win_rate_pct": round(down_wins / (down_wins + down_losses) * 100.0, 1) if (down_wins + down_losses) > 0 else 0.0,
                },
                "total_pnl_usd": round(total_pnl, 2),
                "settled_weeks_count": settled_weeks_count,
                "weeks_80_plus": settled_weeks_80_plus,
                "weeks_90_plus": settled_weeks_90_plus,
                "pending_days": len(idx_ds.pending_positions) if (include_pending_52 and not end_iso) else 0,
                "pending_up": pending_up,
                "pending_down": pending_dn,
                "tp1_hits": tp1_hits,
                "tp2_hits": tp2_hits,
                "tp3_hits": tp3_hits,
                "overall_tp1_hit_pct": overall_tp1_pct,
                "overall_tp2_hit_pct": overall_tp2_pct,
                "overall_tp3_hit_pct": overall_tp3_pct,
                "win_day_tp1_hits": win_day_tp1_hits,
                "win_day_tp2_hits": win_day_tp2_hits,
                "win_day_tp3_hits": win_day_tp3_hits,
                "win_day_tp1_hit_pct": win_tp1_pct,
                "win_day_tp2_hit_pct": win_tp2_pct,
                "win_day_tp3_hit_pct": win_tp3_pct,
                "target_hit_rates": {
                    "settled_days": settled_total,
                    "win_days": settled_wins,
                    "tp1_hits": tp1_hits,
                    "tp2_hits": tp2_hits,
                    "tp3_hits": tp3_hits,
                    "overall_tp1_hit_pct": overall_tp1_pct,
                    "overall_tp2_hit_pct": overall_tp2_pct,
                    "overall_tp3_hit_pct": overall_tp3_pct,
                    "win_day_tp1_hits": win_day_tp1_hits,
                    "win_day_tp2_hits": win_day_tp2_hits,
                    "win_day_tp3_hits": win_day_tp3_hits,
                    "win_day_tp1_hit_pct": win_tp1_pct,
                    "win_day_tp2_hit_pct": win_tp2_pct,
                    "win_day_tp3_hit_pct": win_tp3_pct,
                },
            },
            "monthly_breakdown": monthly_list,
            "weeks": weeks_list,
        }

    # ---- 4. Walk-Forward 94-Column Priority Column Finder (`optimize_priority_columns`) ----
    def optimize_priority_columns(
        self,
        profile_id: str,
        parquet_path: Path,
        conn: duckdb.DuckDBPyConnection,
        tbl: str,
        min_samples: int = 5,
        max_steps: int = 6,
        require_day_first: bool = False,
        target_window: str = "composite",  # weekly: 'composite'|'3m_6m'|'6m'|'1y'|'2y'|'6m_1y'; daily: 'composite'|'1m_3m'|'1m'|'3m'|'1y'
        timeframe: str = "daily",
    ) -> Dict[str, Any]:
        """
        Beam-search Walk-Forward (`Date < Target` / `Week_End_Date < Target`) across all predictive
        columns of the 94-col dataset across all 4 true horizons:
          - Weekly: 3m (13W), 6m (26W), 1y (52W), 2y (104W)
          - Daily:  1m (~22D), 3m (~65D), 6m (~130D), 1y (~260D)
        Computes exact leak-free TP1 Hit %, Avg Twin Confidence %, Lead Column Family, and Anti-Overfit ranking.
        """
        t0 = time.perf_counter()
        tf = _clean_timeframe(timeframe)
        idx_ds = self._get_indexed(profile_id, parquet_path, conn, tbl, timeframe=tf)
        if idx_ds.num_settled < 50:
            raise ValueError("تعداد ردیف‌های تسویه‌شده برای بهینه‌سازی Walk-Forward کافی نیست.")

        non_pred_set = NON_PREDICTIVE_INDICES_WEEKLY if tf == "weekly" else NON_PREDICTIVE_INDICES

        if tf == "weekly":
            win_keys = ("3m", "6m", "1y", "2y")
            win_labels = (
                "برد ۳ ماه (۱۳ هفته)",
                "برد ۶ ماه (۲۶ هفته)",
                "برد ۱ سال (۵۲ هفته)",
                "برد ۲ سال (۱۰۴ هفته)",
            )
            start_w1 = max(1, idx_ds.num_settled - 13)
            start_w2 = max(1, idx_ds.num_settled - 26)
            start_w3 = max(1, idx_ds.num_settled - 52)
            start_w4 = max(1, idx_ds.num_settled - 104)
        else:
            win_keys = ("1m", "3m", "6m", "1y")
            win_labels = (
                "برد ۱ ماه (~۲۲ روز)",
                "برد ۳ ماه (~۶۵ روز)",
                "برد ۶ ماه (~۱۳۰ روز)",
                "برد ۱ سال (~۲۶۰ روز)",
            )
            last_dt = datetime.date.fromisoformat(idx_ds.settled_dates[-1])
            d_1m, _ = _iso_week_monday((last_dt - datetime.timedelta(days=31)).isoformat())
            d_3m, _ = _iso_week_monday((last_dt - datetime.timedelta(days=92)).isoformat())
            d_6m, _ = _iso_week_monday((last_dt - datetime.timedelta(days=183)).isoformat())
            d_1y, _ = _iso_week_monday((last_dt - datetime.timedelta(days=365)).isoformat())
            start_w1 = max(1, bisect.bisect_left(idx_ds.settled_dates, d_1m))
            start_w2 = max(1, bisect.bisect_left(idx_ds.settled_dates, d_3m))
            start_w3 = max(1, bisect.bisect_left(idx_ds.settled_dates, d_6m))
            start_w4 = max(1, bisect.bisect_left(idx_ds.settled_dates, d_1y))

        eval_s_bits = list(range(start_w4, idx_ds.num_settled))
        n_eval = len(eval_s_bits)
        off_w1 = bisect.bisect_left(eval_s_bits, start_w1)
        off_w2 = bisect.bisect_left(eval_s_bits, start_w2)
        off_w3 = bisect.bisect_left(eval_s_bits, start_w3)

        # Group w1 entries by calendar month (weekly) or ISO week Monday (daily) for consistency bonus
        group_offsets_w1: List[List[int]] = []
        grp_map: Dict[str, List[int]] = {}
        for k_idx in range(off_w1, n_eval):
            sb = eval_s_bits[k_idx]
            g_key = idx_ds.settled_dates[sb][:7] if tf == "weekly" else _iso_week_monday(idx_ds.settled_dates[sb])[0]
            grp_map.setdefault(g_key, []).append(k_idx)
        group_offsets_w1 = [v for v in grp_map.values() if v]
        total_groups_w1 = max(1, len(group_offsets_w1))

        discrete_span_cap = 45 if tf == "weekly" else 30

        # Precompute candidate (col_key, mode, tol, label, family_key, dense_t_masks)
        candidates: List[Tuple[str, str, float, str, str, List[int]]] = []
        col_spec_by_key: Dict[str, ColumnSpec] = {c.col_key: c for c in COLUMNS_94}

        for c in COLUMNS_94:
            if c.index in non_pred_set or c.kind == "blank":
                continue
            fam_key, _ = get_column_family_info(c)
            if not c.has_numeric:
                by_v = idx_ds.cat_masks.get(c.index, {})
                c_strs = idx_ds.str_by_col[c.index]
                t_masks = [by_v.get(c_strs[idx_ds.settled_positions[sb]], 0) for sb in eval_s_bits]
                candidates.append((c.col_key, "exact", 0.0, f"{c.name} (دقیق)", fam_key, t_masks))
            else:
                bounds = idx_ds.col_bounds.get(c.index)
                if not bounds:
                    continue
                mn, mx = bounds
                span = mx - mn if mx > mn else 1.0
                c_nums = idx_ds.num_by_col[c.index]
                if c.kind == "discrete_numeric" and span <= discrete_span_cap:
                    by_v = idx_ds.cat_masks.get(c.index, {})
                    c_strs = idx_ds.str_by_col[c.index]
                    t_masks_exact = [by_v.get(c_strs[idx_ds.settled_positions[sb]], 0) for sb in eval_s_bits]
                    candidates.append((c.col_key, "exact", 0.0, f"{c.name} (دقیق)", fam_key, t_masks_exact))
                    tols = [1.0, 2.0]
                else:
                    tols = [round(span * f, 4) for f in (0.04, 0.08, 0.14)]
                for tol in tols:
                    t_masks_r: List[int] = []
                    for sb in eval_s_bits:
                        nv = c_nums[idx_ds.settled_positions[sb]]
                        if nv is None:
                            t_masks_r.append(0)
                        else:
                            lo = round(max(mn, nv - tol), 4)
                            hi = round(min(mx, nv + tol), 4)
                            t_masks_r.append(idx_ds.range_bitmask(c.index, lo, hi))
                    tol_lbl = "دقیق" if tol == 0 else f"±{tol:g}"
                    candidates.append((c.col_key, "range", tol, f"{c.name} ({tol_lbl})", fam_key, t_masks_r))

        safe_min = max(1, int(min_samples))
        safe_depth = max(2, min(8, int(max_steps)))
        actual_is_up_eval = [((idx_ds.up_mask >> sb) & 1) for sb in eval_s_bits]
        pchg_eval = [idx_ds.settled_price_changes[sb] for sb in eval_s_bits]
        up_mask_global = idx_ds.up_mask

        def _lead_col_and_family(ch_idxs: Sequence[int]) -> Tuple[str, str]:
            if not ch_idxs:
                return "", ""
            first_ci = ch_idxs[0]
            if candidates[first_ci][0] == "DAY" and len(ch_idxs) >= 2:
                first_ci = ch_idxs[1]
            return candidates[first_ci][0], candidates[first_ci][4]

        def _extend_and_score(
            prev_pools: List[int],
            prev_skipped: List[Tuple[int, ...]],
            ci: int,
        ) -> Tuple[float, float, float, float, float, float, float, List[int], List[Tuple[int, ...]]]:
            c_tmasks = candidates[ci][5]
            new_pools: List[int] = [0] * n_eval
            new_skipped: List[Tuple[int, ...]] = prev_skipped.copy()

            w1 = w2 = w3 = w4 = 0
            pnl_w3 = 0.0
            conf_sum_w3 = 0.0
            hits_eval = [0] * n_eval

            for k_i in range(n_eval):
                p_cur = prev_pools[k_i]
                sk_cur = prev_skipped[k_i]
                tm = c_tmasks[k_i]
                if tm:
                    nxt = p_cur & tm
                    if nxt.bit_count() >= safe_min:
                        p_cur = nxt
                    else:
                        sk_cur = sk_cur + (tm,)
                        new_skipped[k_i] = sk_cur
                new_pools[k_i] = p_cur

                tot_c = p_cur.bit_count()
                up_c = (p_cur & up_mask_global).bit_count()
                dn_c = tot_c - up_c
                if up_c > dn_c:
                    pred = 1
                elif dn_c > up_c:
                    pred = 0
                else:
                    pred = -1
                    for sm in sk_cur:
                        sub_m = p_cur & sm
                        sn = sub_m.bit_count()
                        if sn >= 1:
                            su = (sub_m & up_mask_global).bit_count()
                            sd = sn - su
                            if su != sd:
                                pred = 1 if su > sd else 0
                                break
                    if pred == -1:
                        msb = p_cur.bit_length() - 1
                        pred = ((up_mask_global >> msb) & 1) if msb >= 0 else 1

                ok = 1 if pred == actual_is_up_eval[k_i] else 0
                hits_eval[k_i] = ok
                w4 += ok
                if k_i >= off_w3:
                    w3 += ok
                    chg = pchg_eval[k_i]
                    pnl_w3 += chg if pred == 1 else -chg
                    conf_sum_w3 += (max(up_c, dn_c) / tot_c * 100.0) if tot_c > 0 else 50.0
                    if k_i >= off_w2:
                        w2 += ok
                        if k_i >= off_w1:
                            w1 += ok

            n1 = max(1, n_eval - off_w1)
            n2 = max(1, n_eval - off_w2)
            n3 = max(1, n_eval - off_w3)
            n4 = max(1, n_eval)

            a1 = w1 / n1 * 100.0
            a2 = w2 / n2 * 100.0
            a3 = w3 / n3 * 100.0
            a4 = w4 / n4 * 100.0
            avg_conf = conf_sum_w3 / n3

            w80 = w90 = 0
            for g_offs in group_offsets_w1:
                g_wr = sum(hits_eval[o] for o in g_offs) / len(g_offs) * 100.0
                if g_wr >= 80.0:
                    w80 += 1
                if g_wr >= 90.0:
                    w90 += 1
            wk_bonus = (w80 / total_groups_w1) * 5.0 + (w90 / total_groups_w1) * 4.0
            conf_bonus = (avg_conf - 50.0) * 0.04

            if tf == "weekly":
                if target_window == "6m":
                    blend = a2 * 0.65 + a3 * 0.22 + a4 * 0.13 + conf_bonus
                elif target_window == "1y":
                    blend = a3 * 0.62 + a2 * 0.20 + a4 * 0.18 + conf_bonus
                elif target_window == "2y":
                    blend = a4 * 0.62 + a3 * 0.23 + a2 * 0.15 + conf_bonus
                elif target_window == "6m_1y":
                    blend = a2 * 0.44 + a3 * 0.42 + a4 * 0.14 + conf_bonus
                else:
                    # Anti-overfit 4-window composite ('composite' / '3m_6m')
                    blend = a1 * 0.26 + a2 * 0.34 + a3 * 0.26 + a4 * 0.14 + wk_bonus * 0.35 + conf_bonus
            else:
                if target_window == "1m":
                    blend = a1 * 0.72 + a2 * 0.18 + a3 * 0.10 + wk_bonus
                elif target_window == "3m":
                    blend = a2 * 0.58 + a1 * 0.22 + a3 * 0.12 + a4 * 0.08 + wk_bonus * 0.5
                elif target_window == "1y":
                    blend = a4 * 0.55 + a3 * 0.25 + a2 * 0.12 + a1 * 0.08 + conf_bonus
                else:
                    blend = a1 * 0.46 + a2 * 0.28 + a3 * 0.16 + a4 * 0.10 + wk_bonus + conf_bonus

            return blend, a1, a2, a3, a4, pnl_w3, avg_conf, new_pools, new_skipped

        init_pools = [(1 << sb) - 1 for sb in eval_s_bits]
        init_skipped: List[Tuple[int, ...]] = [() for _ in range(n_eval)]
        initial_chain: List[int] = []
        if require_day_first and tf == "daily":
            day_ci = next((i for i, c in enumerate(candidates) if c[0] == "DAY"), None)
            if day_ci is not None:
                initial_chain = [day_ci]
                _, _, _, _, _, _, _, init_pools, init_skipped = _extend_and_score(
                    init_pools, init_skipped, day_ci
                )

        # Beam entries: (chain_c_idxs, score, pools, skipped)
        beam: List[Tuple[List[int], float, List[int], List[Tuple[int, ...]]]] = [
            (initial_chain, 0.0, init_pools, init_skipped)
        ]
        harvested: List[Tuple[float, float, float, float, float, float, float, List[int]]] = []

        start_d = len(initial_chain) + 1
        for _depth in range(start_d, safe_depth + 1):
            nxt_all: List[
                Tuple[
                    float,
                    float,
                    float,
                    float,
                    float,
                    float,
                    float,
                    List[int],
                    List[int],
                    List[Tuple[int, ...]],
                ]
            ] = []
            for ch, _, b_pools, b_skipped in beam:
                used_cols = {candidates[ci][0] for ci in ch}
                if tf == "daily" and ("DAY" in used_cols or "Weekday" in used_cols or "Day_Ruler" in used_cols):
                    used_cols |= {"DAY", "Weekday", "Day_Ruler"}
                for ci in range(len(candidates)):
                    if candidates[ci][0] in used_cols:
                        continue
                    c_ch = ch + [ci]
                    sc, a1, a2, a3, a4, pnl3, aconf, n_pools, n_skipped = _extend_and_score(
                        b_pools, b_skipped, ci
                    )
                    nxt_all.append((sc, a1, a2, a3, a4, pnl3, aconf, c_ch, n_pools, n_skipped))
            if not nxt_all:
                break

            nxt_all.sort(key=lambda x: (-x[0], -x[2], -x[3], -x[4], -x[5], -x[6]))

            # Harvest top overall + top 1 per distinct lead family at every depth >= 2
            if _depth >= 2:
                harvested.extend((x[0], x[1], x[2], x[3], x[4], x[5], x[6], x[7]) for x in nxt_all[:4])
                seen_fam_d: set[str] = set()
                for x in nxt_all:
                    _, f_key = _lead_col_and_family(x[7])
                    if f_key and f_key not in seen_fam_d:
                        seen_fam_d.add(f_key)
                        harvested.append((x[0], x[1], x[2], x[3], x[4], x[5], x[6], x[7]))
                        if len(seen_fam_d) >= 6:
                            break

            # Build next beam with family diversity (top 5 overall + up to 5 distinct lead families/columns)
            next_beam: List[Tuple[List[int], float, List[int], List[Tuple[int, ...]]]] = []
            seen_beam_sigs: set[Tuple[int, ...]] = set()
            fam_counts: Dict[str, int] = {}
            for x in nxt_all[:5]:
                sig_b = tuple(x[7])
                seen_beam_sigs.add(sig_b)
                _, f_key = _lead_col_and_family(x[7])
                fam_counts[f_key] = fam_counts.get(f_key, 0) + 1
                next_beam.append((x[7], x[0], x[8], x[9]))

            for x in nxt_all:
                if len(next_beam) >= 10:
                    break
                sig_b = tuple(x[7])
                if sig_b in seen_beam_sigs:
                    continue
                _, f_key = _lead_col_and_family(x[7])
                if fam_counts.get(f_key, 0) < 1:
                    seen_beam_sigs.add(sig_b)
                    fam_counts[f_key] = fam_counts.get(f_key, 0) + 1
                    next_beam.append((x[7], x[0], x[8], x[9]))

            beam = next_beam

        harvested.sort(key=lambda x: (-x[0], -x[2], -x[3], -x[4], -x[5], -x[6], len(x[7])))

        # Deduplicate and select up to 22 diverse finalists for exact 4-window + TP1 Hit% verification
        finalists: List[List[int]] = []
        seen_sets: set[Tuple[Tuple[str, str, float], ...]] = set()
        fam_final_cnt: Dict[str, int] = {}
        # Pass 1: top 12 overall
        for item in harvested:
            ch = item[7]
            sig = tuple((candidates[ci][0], candidates[ci][1], candidates[ci][2]) for ci in ch)
            if sig in seen_sets:
                continue
            seen_sets.add(sig)
            _, fk = _lead_col_and_family(ch)
            fam_final_cnt[fk] = fam_final_cnt.get(fk, 0) + 1
            finalists.append(ch)
            if len(finalists) >= 12:
                break
        # Pass 2: ensure every discovered lead family has up to 2 representatives
        for item in harvested:
            if len(finalists) >= 22:
                break
            ch = item[7]
            sig = tuple((candidates[ci][0], candidates[ci][1], candidates[ci][2]) for ci in ch)
            if sig in seen_sets:
                continue
            _, fk = _lead_col_and_family(ch)
            if fam_final_cnt.get(fk, 0) < 2:
                seen_sets.add(sig)
                fam_final_cnt[fk] = fam_final_cnt.get(fk, 0) + 1
                finalists.append(ch)

        def _exact_verify_4windows(steps_out: List[Dict[str, Any]]) -> Dict[str, Any]:
            resolved_ch = self._resolve_chain_steps(steps_out)
            # Single Walk-Forward pass over eval_s_bits (strict Date < Target, identical to run_weekly_schedule)
            per_k: List[Tuple[int, float, int, float, str]] = []
            for sb in eval_s_bits:
                pos = idx_ds.settled_positions[sb]
                init_p = (1 << sb) - 1
                ev = self._evaluate_day_narrowing(
                    idx_ds=idx_ds,
                    target_pos=pos,
                    initial_pool_mask=init_p,
                    resolved_chain=resolved_ch,
                    safe_min=safe_min,
                    record_trace=False,
                )
                up_c = ev["up_count"]
                dn_c = ev["down_count"]
                fin_n = ev["final_count"]
                p_dir = ev["predicted_dir"]
                conf = (max(up_c, dn_c) / fin_n * 100.0) if fin_n > 0 else 50.0
                act_dir = idx_ds.actual_dirs[pos]
                is_win = 1 if p_dir == act_dir else 0
                pchg = float(idx_ds.num_by_col[91][pos] or 0.0)
                d_pnl = pchg if p_dir == "UP" else -pchg

                kt = self._compute_kalshi_empirical_targets(
                    idx_ds=idx_ds,
                    target_pos=pos,
                    pool_mask=ev["pool_mask"],
                    predicted_dir=p_dir,
                    scaling_mode="pct",
                    include_ladder=False,
                    include_twins=False,
                )
                tp1_obj = kt["tp1"]
                tp1_hit = 1 if (tp1_obj and tp1_obj["hit"]) else 0
                wk_key = (
                    (idx_ds.week_start_dates[pos] or _iso_week_monday(idx_ds.dates[pos])[0])
                    if tf == "weekly"
                    else _iso_week_monday(idx_ds.dates[pos])[0]
                )
                per_k.append((is_win, d_pnl, tp1_hit, conf, wk_key))

            def _agg_slice(start_off: int) -> Dict[str, Any]:
                sub = per_k[start_off:]
                cnt = len(sub)
                if cnt == 0:
                    return {
                        "wins": 0,
                        "days": 0,
                        "win_rate_pct": 0.0,
                        "pnl_usd": 0.0,
                        "tp1_hits": 0,
                        "tp1_hit_pct": 0.0,
                        "win_day_tp1_hit_pct": 0.0,
                        "avg_confidence_pct": 50.0,
                        "weeks_80_plus": 0,
                        "weeks_90_plus": 0,
                        "total_weeks": 0,
                    }
                wins = sum(x[0] for x in sub)
                pnl = round(sum(x[1] for x in sub), 2)
                tp1_h = sum(x[2] for x in sub)
                win_tp1_h = sum(x[2] for x in sub if x[0] == 1)
                avg_c = round(sum(x[3] for x in sub) / cnt, 1)

                by_wk: Dict[str, List[int]] = {}
                for x in sub:
                    by_wk.setdefault(x[4], []).append(x[0])
                w80 = w90 = 0
                for arr in by_wk.values():
                    wr_w = round(sum(arr) / len(arr) * 100.0, 1)
                    if wr_w >= 80.0:
                        w80 += 1
                    if wr_w >= 90.0:
                        w90 += 1

                return {
                    "wins": wins,
                    "days": cnt,
                    "win_rate_pct": round(wins / cnt * 100.0, 2),
                    "pnl_usd": pnl,
                    "tp1_hits": tp1_h,
                    "tp1_hit_pct": round(tp1_h / cnt * 100.0, 1),
                    "win_day_tp1_hit_pct": round(win_tp1_h / wins * 100.0, 1) if wins > 0 else 0.0,
                    "avg_confidence_pct": avg_c,
                    "weeks_80_plus": w80,
                    "weeks_90_plus": w90,
                    "total_weeks": len(by_wk),
                }

            return {
                "w1": _agg_slice(off_w1),
                "w2": _agg_slice(off_w2),
                "w3": _agg_slice(off_w3),
                "w4": _agg_slice(0),
            }

        verified_candidates: List[Dict[str, Any]] = []
        for ch in finalists:
            steps_out = [
                {
                    "col_key": candidates[ci][0],
                    "mode": candidates[ci][1],
                    "tolerance": candidates[ci][2],
                    "label": candidates[ci][3],
                    "enabled": True,
                }
                for ci in ch
            ]
            lead_ck, _ = _lead_col_and_family(ch)
            lead_spec = col_spec_by_key.get(lead_ck) or col_spec_by_key[steps_out[0]["col_key"]]
            fam_key, fam_lbl = get_column_family_info(lead_spec)

            m4 = _exact_verify_4windows(steps_out)
            s1, s2, s3, s4 = m4["w1"], m4["w2"], m4["w3"], m4["w4"]

            cand_obj: Dict[str, Any] = {
                "rank": 0,
                "timeframe": tf,
                "order_mode": "priority",
                "min_samples": safe_min,
                "min_rows": safe_min,
                "steps_count": len(steps_out),
                "lead_col_key": lead_spec.col_key,
                "lead_col_name": lead_spec.name,
                "lead_excel_letter": lead_spec.excel_letter,
                "lead_family_key": fam_key,
                "lead_family_label": fam_lbl,
                # Unified 4-window metrics (exact Date < Target / Week_End_Date < Target)
                "w1_key": win_keys[0],
                "w2_key": win_keys[1],
                "w3_key": win_keys[2],
                "w4_key": win_keys[3],
                "w1_label": win_labels[0],
                "w2_label": win_labels[1],
                "w3_label": win_labels[2],
                "w4_label": win_labels[3],
                "w1_win_rate": s1["win_rate_pct"],
                "w1_wins": s1["wins"],
                "w1_days": s1["days"],
                "w1_pnl_usd": s1["pnl_usd"],
                "w2_win_rate": s2["win_rate_pct"],
                "w2_wins": s2["wins"],
                "w2_days": s2["days"],
                "w2_pnl_usd": s2["pnl_usd"],
                "w3_win_rate": s3["win_rate_pct"],
                "w3_wins": s3["wins"],
                "w3_days": s3["days"],
                "w3_pnl_usd": s3["pnl_usd"],
                "w4_win_rate": s4["win_rate_pct"],
                "w4_wins": s4["wins"],
                "w4_days": s4["days"],
                "w4_pnl_usd": s4["pnl_usd"],
                # Explicit weekly aliases (13W / 26W / 52W / 104W)
                "win_rate_3m_13w": s1["win_rate_pct"] if tf == "weekly" else s2["win_rate_pct"],
                "wins_3m_13w": s1["wins"] if tf == "weekly" else s2["wins"],
                "days_3m_13w": s1["days"] if tf == "weekly" else s2["days"],
                "win_rate_6m": s2["win_rate_pct"] if tf == "weekly" else s3["win_rate_pct"],
                "wins_6m": s2["wins"] if tf == "weekly" else s3["wins"],
                "days_6m": s2["days"] if tf == "weekly" else s3["days"],
                "pnl_6m_usd": s2["pnl_usd"] if tf == "weekly" else s3["pnl_usd"],
                "win_rate_1y": s3["win_rate_pct"] if tf == "weekly" else s4["win_rate_pct"],
                "wins_1y": s3["wins"] if tf == "weekly" else s4["wins"],
                "days_1y": s3["days"] if tf == "weekly" else s4["days"],
                "pnl_1y_usd": s3["pnl_usd"] if tf == "weekly" else s4["pnl_usd"],
                "win_rate_2y": s4["win_rate_pct"] if tf == "weekly" else None,
                "wins_2y": s4["wins"] if tf == "weekly" else None,
                "days_2y": s4["days"] if tf == "weekly" else None,
                "pnl_2y_usd": s4["pnl_usd"] if tf == "weekly" else None,
                # Kalshi TP1 Hit % & Twin Purity (Avg Confidence %)
                "tp1_hit_pct": s3["tp1_hit_pct"],
                "tp1_hits": s3["tp1_hits"],
                "tp1_hit_pct_6m": s2["tp1_hit_pct"],
                "win_day_tp1_hit_pct": s3["win_day_tp1_hit_pct"],
                "avg_confidence_pct": s3["avg_confidence_pct"],
                "avg_confidence_6m_pct": s2["avg_confidence_pct"],
                # Backwards-compatible short/medium fields
                "short_window_key": win_keys[0],
                "long_window_key": win_keys[1],
                "short_window_label": win_labels[0],
                "long_window_label": win_labels[1],
                "win_rate_1m": s1["win_rate_pct"],
                "wins_1m": s1["wins"],
                "days_1m": s1["days"],
                "weeks_80_plus_1m": s1["weeks_80_plus"],
                "weeks_90_plus_1m": s1["weeks_90_plus"],
                "total_weeks_1m": s1["total_weeks"],
                "pnl_1m_usd": s1["pnl_usd"],
                "win_rate_3m": s2["win_rate_pct"],
                "wins_3m": s2["wins"],
                "days_3m": s2["days"],
                "pnl_3m_usd": s2["pnl_usd"],
                "coverage_pct": 100.0,
                "chain_title": " ← ".join(s["label"] for s in steps_out),
                "steps": steps_out,
            }
            verified_candidates.append(cand_obj)

        if tf == "weekly":
            verified_candidates.sort(key=lambda c_item: weekly_candidate_sort_key(c_item, target_window))
        else:
            def _daily_sort_key(c_item: Dict[str, Any]) -> Tuple[Any, ...]:
                r1, r2, r3, r4 = (
                    c_item["w1_win_rate"],
                    c_item["w2_win_rate"],
                    c_item["w3_win_rate"],
                    c_item["w4_win_rate"],
                )
                if target_window == "1m":
                    prim = round(r1, 4)
                elif target_window == "3m":
                    prim = round(r2, 4)
                elif target_window == "1y":
                    prim = round(r4, 4)
                else:
                    prim = round(r1 * 0.50 + r2 * 0.30 + r3 * 0.12 + r4 * 0.08, 4)
                return (
                    -prim,
                    -round(r1, 4),
                    -round(r2, 4),
                    -round(r3, 4),
                    -round(r4, 4),
                    -round(c_item["tp1_hit_pct"], 4),
                    -round(c_item["w4_pnl_usd"], 2),
                    -round(c_item["avg_confidence_pct"], 4),
                    c_item["steps_count"],
                )

            verified_candidates.sort(key=_daily_sort_key)

        top_chains_out = verified_candidates[:14]
        for r_idx, item in enumerate(top_chains_out, start=1):
            item["rank"] = r_idx

        return {
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "timeframe": tf,
            "target_window": target_window,
            "window_keys": list(win_keys),
            "window_labels": list(win_labels),
            "short_window_key": win_keys[0],
            "long_window_key": win_keys[1],
            "short_window_label": win_labels[0],
            "long_window_label": win_labels[1],
            "evaluated_candidates": len(candidates),
            "min_samples": safe_min,
            "min_rows": safe_min,
            "max_steps": safe_depth,
            "require_day_first": bool(require_day_first and tf == "daily"),
            "chains": top_chains_out,
        }

