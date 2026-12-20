"""100% Database-Driven DuckDB + Parquet Query, Funnel, Anti-Overfitting KPI, Scanner & Radar Engine."""
from __future__ import annotations

import datetime
import io
import re
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import duckdb
import openpyxl
from openpyxl.styles import Alignment, Font, PatternFill

from .schema import BY_INDEX, COLUMNS_94, KEY_GRID_COLUMNS, ColumnSpec, resolve_column


def _natural_sort_key(val: str) -> Tuple[int, Any]:
    """Sort values like '0 FIRE', '2 FIRE', '10 FIRE' or '0000'..'1111' or '-2'..'15' naturally."""
    s = val.strip()
    if re.match(r"^[01]{4}$", s):
        return (0, s)
    m = re.match(r"^(-?\d+(?:\.\d+)?)\s*(.*)$", s)
    if m:
        return (1, (float(m.group(1)), m.group(2)))
    return (2, s)


def _format_stats_dict(
    up_count: int,
    down_count: int,
    pending_count: int,
    total_matched: int,
    avg_chg: Optional[float],
    sum_chg: Optional[float],
    avg_ret: Optional[float],
    sum_ret: Optional[float],
) -> Dict[str, Any]:
    up = int(up_count or 0)
    dn = int(down_count or 0)
    pend = int(pending_count or 0)
    tot = int(total_matched or 0)
    settled = up + dn
    if settled > 0:
        up_pct = round(up / settled * 100.0, 2)
        dn_pct = round(dn / settled * 100.0, 2)
        win_rate = round(max(up, dn) / settled * 100.0, 2)
        if up > dn:
            dom = "UP"
        elif dn > up:
            dom = "DOWN"
        else:
            dom = "NEUTRAL"
    else:
        up_pct = 0.0
        dn_pct = 0.0
        win_rate = 0.0
        dom = "NEUTRAL"

    raw_avg_chg = round(float(avg_chg), 3) if avg_chg is not None else 0.0
    raw_sum_chg = round(float(sum_chg), 3) if sum_chg is not None else 0.0
    raw_avg_ret = round(float(avg_ret), 4) if avg_ret is not None else 0.0
    raw_sum_ret = round(float(sum_ret), 4) if sum_ret is not None else 0.0

    # Directional profit if trading dominant_dir
    sign_mult = -1.0 if dom == "DOWN" else (1.0 if dom == "UP" else 0.0)
    return {
        "total_rows": tot,
        "settled_count": settled,
        "up_count": up,
        "down_count": dn,
        "pending_count": pend,
        "up_pct": up_pct,
        "down_pct": dn_pct,
        "win_rate_pct": win_rate,
        "dominant_dir": dom,
        "avg_price_change": raw_avg_chg,
        "sum_price_change": raw_sum_chg,
        "avg_return_pct": raw_avg_ret,
        "sum_return_pct": raw_sum_ret,
        "directional_avg_usd": round(raw_avg_chg * sign_mult, 3) if dom in ("UP", "DOWN") else 0.0,
        "directional_sum_usd": round(raw_sum_chg * sign_mult, 3) if dom in ("UP", "DOWN") else 0.0,
    }


def _date_minus_days(iso_date: str, days: int) -> str:
    try:
        dt = datetime.date.fromisoformat(iso_date)
        return (dt - datetime.timedelta(days=days)).isoformat()
    except ValueError:
        return "1900-01-01"


class DuckDBEngine:
    """Thread-safe in-memory DuckDB query engine backed by persistent Parquet files."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._conn = duckdb.connect(database=":memory:")
        self._loaded_mtimes: Dict[str, int] = {}
        self._audit_cache: Dict[str, Dict[str, Any]] = {}
        self._col_dist_cache: Dict[Tuple[str, bool], Dict[int, Dict[str, Any]]] = {}
        self._target_row_cache: Dict[Tuple[str, str, bool], Optional[Dict[str, Any]]] = {}

    def _table_name(self, profile_id: str) -> str:
        safe = re.sub(r"[^a-zA-Z0-9_]", "_", profile_id.strip().lower())
        return f"dataset_{safe}"

    def ensure_loaded(self, profile_id: str, parquet_path: Path, force: bool = False) -> str:
        if not parquet_path.exists():
            raise FileNotFoundError(f"فایل دیتابیس Parquet برای پروفایل '{profile_id}' یافت نشد: {parquet_path}")
        mtime = parquet_path.stat().st_mtime_ns
        tbl = self._table_name(profile_id)
        with self._lock:
            if force or self._loaded_mtimes.get(profile_id) != mtime:
                escaped_path = str(parquet_path).replace("'", "''")
                self._conn.execute(
                    f"CREATE OR REPLACE TABLE {tbl} AS SELECT * FROM read_parquet('{escaped_path}')"
                )
                self._loaded_mtimes[profile_id] = mtime
                self._audit_cache.pop(profile_id, None)
                for k in list(self._col_dist_cache.keys()):
                    if k[0] == profile_id:
                        self._col_dist_cache.pop(k, None)
                for k in list(self._target_row_cache.keys()):
                    if k[0] == profile_id:
                        self._target_row_cache.pop(k, None)
        return tbl

    def invalidate(self, profile_id: str) -> None:
        with self._lock:
            self._loaded_mtimes.pop(profile_id, None)
            self._audit_cache.pop(profile_id, None)
            for k in list(self._col_dist_cache.keys()):
                if k[0] == profile_id:
                    self._col_dist_cache.pop(k, None)
            for k in list(self._target_row_cache.keys()):
                if k[0] == profile_id:
                    self._target_row_cache.pop(k, None)

    def get_dataset_audit(self, profile_id: str, parquet_path: Path) -> Dict[str, Any]:
        t0 = time.perf_counter()
        tbl = self.ensure_loaded(profile_id, parquet_path)
        with self._lock:
            if profile_id in self._audit_cache:
                cached = dict(self._audit_cache[profile_id])
                cached["query_ms"] = round((time.perf_counter() - t0) * 1000.0, 2)
                return cached

            row = self._conn.execute(
                f"""
                SELECT
                    COUNT(*) AS total_rows,
                    COUNT(*) FILTER (WHERE is_daily) AS daily_rows,
                    COUNT(*) FILTER (WHERE NOT is_daily) AS weekly_monthly_rows,
                    COUNT(*) FILTER (WHERE is_daily AND actual_dir_norm IN ('UP', 'DOWN')) AS settled_rows,
                    COUNT(*) FILTER (WHERE is_daily AND actual_dir_norm = 'UP') AS up_rows,
                    COUNT(*) FILTER (WHERE is_daily AND actual_dir_norm = 'DOWN') AS down_rows,
                    COUNT(*) FILTER (WHERE is_daily AND actual_dir_norm = 'PENDING') AS pending_rows,
                    MIN(norm_date) FILTER (WHERE is_daily AND norm_date <> '') AS min_date,
                    MAX(norm_date) FILTER (WHERE is_daily AND norm_date <> '') AS max_date,
                    MAX(norm_date) FILTER (WHERE is_daily AND actual_dir_norm IN ('UP', 'DOWN') AND norm_date <> '') AS last_settled_date,
                    MIN(norm_date) FILTER (WHERE is_daily AND actual_dir_norm = 'PENDING' AND norm_date <> '') AS first_pending_date,
                    COUNT(*) FILTER (WHERE is_weekly) AS weekly_rows,
                    COUNT(*) FILTER (WHERE is_weekly AND actual_dir_norm IN ('UP', 'DOWN')) AS weekly_settled_rows,
                    COUNT(*) FILTER (WHERE is_weekly AND actual_dir_norm = 'UP') AS weekly_up_rows,
                    COUNT(*) FILTER (WHERE is_weekly AND actual_dir_norm = 'DOWN') AS weekly_down_rows,
                    COUNT(*) FILTER (WHERE is_weekly AND actual_dir_norm = 'PENDING') AS weekly_pending_rows,
                    MIN(norm_date) FILTER (WHERE is_weekly AND norm_date <> '') AS weekly_min_date,
                    MAX(norm_date) FILTER (WHERE is_weekly AND norm_date <> '') AS weekly_max_date,
                    MAX(norm_date) FILTER (WHERE is_weekly AND actual_dir_norm IN ('UP', 'DOWN') AND norm_date <> '') AS weekly_last_settled_date,
                    MIN(norm_date) FILTER (WHERE is_weekly AND actual_dir_norm = 'PENDING' AND norm_date <> '') AS weekly_first_pending_date
                FROM {tbl}
                """
            ).fetchone()

            dates_rows = self._conn.execute(
                f"""
                SELECT norm_date, actual_dir_norm, s22
                FROM {tbl}
                WHERE is_daily AND norm_date <> ''
                ORDER BY norm_date ASC
                """
            ).fetchall()

            weekly_dates_rows = self._conn.execute(
                f"""
                SELECT norm_date, actual_dir_norm, week_start_date, week_end_date, trading_days_count, s23
                FROM {tbl}
                WHERE is_weekly AND norm_date <> ''
                ORDER BY norm_date ASC
                """
            ).fetchall()

            audit = {
                "profile_id": profile_id,
                "columns_count": 94,
                "total_rows": int(row[0] or 0),
                "daily_rows": int(row[1] or 0),
                "weekly_monthly_rows": int(row[2] or 0),
                "settled_rows": int(row[3] or 0),
                "up_rows": int(row[4] or 0),
                "down_rows": int(row[5] or 0),
                "pending_rows": int(row[6] or 0),
                "min_date": row[7] or "",
                "max_date": row[8] or "",
                "last_settled_date": row[9] or "",
                "first_pending_date": row[10] or "",
                "weekly_rows": int(row[11] or 0),
                "weekly_settled_rows": int(row[12] or 0),
                "weekly_up_rows": int(row[13] or 0),
                "weekly_down_rows": int(row[14] or 0),
                "weekly_pending_rows": int(row[15] or 0),
                "weekly_min_date": row[16] or "",
                "weekly_max_date": row[17] or "",
                "weekly_last_settled_date": row[18] or "",
                "weekly_first_pending_date": row[19] or "",
                "dates": [
                    {"date": r[0], "actual_dir": r[1] or "", "weekday": r[2] or ""}
                    for r in dates_rows
                ],
                "weekly_dates": [
                    {
                        "date": r[0],
                        "actual_dir": r[1] or "",
                        "weekday": "WEEKLY",
                        "week_start_date": r[2] or "",
                        "week_end_date": r[3] or r[0],
                        "trading_days_count": int(r[4] or 0),
                        "days_badge": r[5] or "",
                    }
                    for r in weekly_dates_rows
                ],
                "parquet_size_kb": round(parquet_path.stat().st_size / 1024.0, 1),
                "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }
            self._audit_cache[profile_id] = audit
            return dict(audit)

    # ---- Filter compilation ----
    @staticmethod
    def compile_single_filter(step: Dict[str, Any]) -> Tuple[Optional[str], List[Any], ColumnSpec]:
        """Compile a single filter step into a parameterized DuckDB SQL predicate."""
        spec = resolve_column(step.get("col_key") or step.get("column") or step.get("excel_letter"))
        if not step.get("enabled", True):
            return None, [], spec

        negate = bool(step.get("negate", False))
        clauses: List[str] = []
        params: List[Any] = []

        values = step.get("values")
        if isinstance(values, list) and len(values) > 0:
            str_vals = [str(v) for v in values]
            has_blank_token = "(BLANK)" in str_vals or "" in str_vals
            non_blank = [v.strip() for v in str_vals if v not in ("(BLANK)", "")]
            sub_parts: List[str] = []
            if non_blank:
                placeholders = ", ".join(["?"] * len(non_blank))
                sub_parts.append(f"{spec.str_col} IN ({placeholders})")
                params.extend(non_blank)
            if has_blank_token:
                sub_parts.append(f"{spec.str_col} = ''")
            if sub_parts:
                clauses.append("(" + " OR ".join(sub_parts) + ")")

        min_val = step.get("min")
        max_val = step.get("max")
        has_min = min_val is not None and str(min_val).strip() != ""
        has_max = max_val is not None and str(max_val).strip() != ""
        if (has_min or has_max) and spec.has_numeric:
            rng_parts = [f"{spec.num_col} IS NOT NULL"]
            if has_min:
                rng_parts.append(f"{spec.num_col} >= ?")
                params.append(float(min_val))
            if has_max:
                rng_parts.append(f"{spec.num_col} <= ?")
                params.append(float(max_val))
            clauses.append("(" + " AND ".join(rng_parts) + ")")
        elif (has_min or has_max) and spec.kind == "date":
            rng_parts = ["norm_date <> ''"]
            if has_min:
                rng_parts.append("norm_date >= ?")
                params.append(str(min_val).strip())
            if has_max:
                rng_parts.append("norm_date <= ?")
                params.append(str(max_val).strip())
            clauses.append("(" + " AND ".join(rng_parts) + ")")

        if not clauses:
            return None, [], spec

        combined = " AND ".join(clauses)
        if negate:
            combined = f"NOT ({combined})"
        return f"({combined})", params, spec

    @classmethod
    def describe_filter_step(cls, step: Dict[str, Any], spec: ColumnSpec) -> str:
        neg = "NOT " if step.get("negate") else ""
        vals = step.get("values") or []
        min_v = step.get("min")
        max_v = step.get("max")
        parts: List[str] = []
        if vals:
            joined = " | ".join(str(v) for v in vals[:4])
            if len(vals) > 4:
                joined += f" (+{len(vals) - 4})"
            parts.append(f"= {joined}")
        has_min = min_v is not None and str(min_v).strip() != ""
        has_max = max_v is not None and str(max_v).strip() != ""
        if has_min and has_max:
            parts.append(f"[{min_v} .. {max_v}]")
        elif has_min:
            parts.append(f">= {min_v}")
        elif has_max:
            parts.append(f"<= {max_v}")
        expr = " ".join(parts) if parts else "بدون شرط"
        return f"{neg}{spec.excel_letter}:{spec.name} {expr}"

    # ---- Workbench Column Metadata & Target Row ----
    def get_target_row_dict(
        self,
        profile_id: str,
        parquet_path: Path,
        target_date: Optional[str],
        daily_only: bool = True,
        weekly_only: bool = False,
    ) -> Optional[Dict[str, Any]]:
        tbl = self.ensure_loaded(profile_id, parquet_path)
        audit = self.get_dataset_audit(profile_id, parquet_path)
        default_dt = (
            (audit.get("weekly_last_settled_date") or audit.get("weekly_max_date"))
            if weekly_only
            else (audit["last_settled_date"] or audit["max_date"])
        )
        t_date = (target_date or "").strip() or default_dt
        if not t_date:
            return None

        cache_k = (profile_id, t_date, bool(daily_only) and not weekly_only, bool(weekly_only))
        with self._lock:
            if cache_k in self._target_row_cache:
                return self._target_row_cache[cache_k]

            str_select = ", ".join(c.str_col for c in COLUMNS_94)
            if weekly_only:
                slice_clause = "AND is_weekly"
                order_clause = "ORDER BY is_weekly DESC, row_order ASC"
            elif daily_only:
                slice_clause = "AND is_daily"
                order_clause = "ORDER BY is_daily DESC, row_order ASC"
            else:
                slice_clause = ""
                order_clause = "ORDER BY is_daily DESC, row_order ASC"

            row = self._conn.execute(
                f"""
                SELECT row_order, norm_date, is_daily, actual_dir_norm, n89, n90, n91, n92, {str_select}
                FROM {tbl}
                WHERE norm_date = ? {slice_clause}
                {order_clause}
                LIMIT 1
                """,
                [t_date],
            ).fetchone()
            if row is None and (daily_only or weekly_only):
                row = self._conn.execute(
                    f"""
                    SELECT row_order, norm_date, is_daily, actual_dir_norm, n89, n90, n91, n92, {str_select}
                    FROM {tbl}
                    WHERE norm_date = ?
                    ORDER BY row_order ASC
                    LIMIT 1
                    """,
                    [t_date],
                ).fetchone()

            if row is None:
                self._target_row_cache[cache_k] = None
                return None

            values_by_key: Dict[str, str] = {}
            values_by_letter: Dict[str, str] = {}
            for idx_0, spec in enumerate(COLUMNS_94):
                cell_str = row[8 + idx_0] if row[8 + idx_0] is not None else ""
                values_by_key[spec.col_key] = cell_str
                values_by_letter[spec.excel_letter] = cell_str

            res_dict = {
                "row_order": int(row[0]),
                "date": row[1],
                "is_daily": bool(row[2]),
                "actual_dir": row[3] or "",
                "open_price": row[4],
                "close_price": row[5],
                "price_change": row[6],
                "return_pct": row[7],
                "values": values_by_key,
                "by_letter": values_by_letter,
            }
            self._target_row_cache[cache_k] = res_dict
            return res_dict

    def get_columns_workbench(
        self,
        profile_id: str,
        parquet_path: Path,
        target_date: Optional[str] = None,
        daily_only: bool = True,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        tbl = self.ensure_loaded(profile_id, parquet_path)
        cache_key = (profile_id, daily_only)

        with self._lock:
            if cache_key not in self._col_dist_cache:
                where_base = "WHERE is_daily" if daily_only else ""
                dist_map: Dict[int, Dict[str, Any]] = {}

                # Batch min/max for all numeric columns in a single SQL query!
                num_specs = [c for c in COLUMNS_94 if c.has_numeric]
                agg_exprs = []
                for c in num_specs:
                    agg_exprs.append(f"MIN({c.num_col})")
                    agg_exprs.append(f"MAX({c.num_col})")
                mm_row = self._conn.execute(
                    f"SELECT {', '.join(agg_exprs)} FROM {tbl} {where_base}"
                ).fetchone()

                mm_lookup: Dict[int, Tuple[Optional[float], Optional[float]]] = {}
                for i, c in enumerate(num_specs):
                    mn = mm_row[2 * i]
                    mx = mm_row[2 * i + 1]
                    mm_lookup[c.index] = (
                        round(float(mn), 4) if mn is not None else None,
                        round(float(mx), 4) if mx is not None else None,
                    )

                for c in COLUMNS_94:
                    info: Dict[str, Any] = {
                        "min_val": mm_lookup.get(c.index, (None, None))[0],
                        "max_val": mm_lookup.get(c.index, (None, None))[1],
                        "options": [],
                        "unique_count": 0,
                    }
                    if c.kind in ("categorical", "discrete_numeric"):
                        v_rows = self._conn.execute(
                            f"""
                            SELECT TRIM({c.str_col}) AS v, COUNT(*) AS cnt
                            FROM {tbl}
                            {where_base}
                            GROUP BY 1
                            """
                        ).fetchall()
                        non_empty = [(r[0], int(r[1])) for r in v_rows if r[0] != ""]
                        blank_cnt = sum(int(r[1]) for r in v_rows if r[0] == "")
                        non_empty.sort(key=lambda pair: _natural_sort_key(pair[0]))
                        opts = [{"value": val, "count": cnt} for val, cnt in non_empty]
                        if blank_cnt > 0:
                            opts.append({"value": "(BLANK)", "count": blank_cnt})
                        info["options"] = opts
                        info["unique_count"] = len(non_empty)
                    dist_map[c.index] = info

                self._col_dist_cache[cache_key] = dist_map

            dist_map = self._col_dist_cache[cache_key]

        target_row = self.get_target_row_dict(profile_id, parquet_path, target_date, daily_only=daily_only)
        target_vals = target_row["values"] if target_row else {}

        columns_payload = []
        for c in COLUMNS_94:
            d = c.to_dict()
            d.update(dist_map[c.index])
            t_str = target_vals.get(c.col_key, "")
            d["target_value"] = t_str
            columns_payload.append(d)

        return {
            "target_row": target_row,
            "key_grid_columns": KEY_GRID_COLUMNS,
            "columns": columns_payload,
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    # ---- Core Filter Query: Funnel + 4 Anti-Overfitting KPIs + Target Verdict + Paginated Grid ----
    def query_workbench(
        self,
        profile_id: str,
        parquet_path: Path,
        filters: Sequence[Dict[str, Any]],
        target_date: Optional[str] = None,
        walk_forward: bool = False,
        daily_only: bool = True,
        include_pending_in_grid: bool = True,
        page: int = 1,
        page_size: int = 50,
        sort_by: str = "Date",
        sort_dir: str = "DESC",
        search_text: str = "",
        full_columns: bool = False,
        weekly_only: bool = False,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        tbl = self.ensure_loaded(profile_id, parquet_path)
        audit = self.get_dataset_audit(profile_id, parquet_path)

        default_settled = audit.get("weekly_last_settled_date") if weekly_only else audit["last_settled_date"]
        default_max = audit.get("weekly_max_date") if weekly_only else audit["max_date"]
        t_date = (target_date or "").strip() or default_settled or default_max
        max_settled = default_settled or t_date

        base_clauses: List[str] = ["1=1"]
        base_params: List[Any] = []
        if weekly_only:
            base_clauses.append("is_weekly")
        elif daily_only:
            base_clauses.append("is_daily")

        # Statistical evaluation pool respects walk_forward (< Target Date)
        stat_pool_clauses = list(base_clauses)
        stat_pool_params = list(base_params)
        if walk_forward and t_date:
            stat_pool_clauses.append("(norm_date <> '' AND norm_date < ?)")
            stat_pool_params.append(t_date)

        # Compile each priority filter step
        compiled_steps: List[Dict[str, Any]] = []
        active_predicates: List[str] = []
        active_params: List[Any] = []
        active_col_keys: set[str] = set()

        for idx, raw_step in enumerate(filters, start=1):
            sql_pred, step_params, spec = self.compile_single_filter(raw_step)
            enabled = bool(raw_step.get("enabled", True))
            active_col_keys.add(spec.col_key)
            step_meta = {
                "step_index": idx,
                "id": raw_step.get("id") or f"step-{idx}",
                "col_key": spec.col_key,
                "excel_letter": spec.excel_letter,
                "name": spec.name,
                "persian_label": spec.persian_label,
                "enabled": enabled,
                "negate": bool(raw_step.get("negate", False)),
                "values": raw_step.get("values") or [],
                "min": raw_step.get("min"),
                "max": raw_step.get("max"),
                "label": self.describe_filter_step(raw_step, spec),
                "sql_pred": sql_pred,
                "sql_params": step_params,
            }
            compiled_steps.append(step_meta)
            if enabled and sql_pred:
                active_predicates.append(sql_pred)
                active_params.extend(step_params)

        # 1. Compute Step-by-Step Priority Narrowing Funnel in ONE single DuckDB query!
        funnel_selects: List[str] = [
            "COUNT(*) FILTER (WHERE actual_dir_norm = 'UP')",
            "COUNT(*) FILTER (WHERE actual_dir_norm = 'DOWN')",
            "COUNT(*) FILTER (WHERE actual_dir_norm = 'PENDING')",
            "COUNT(*)",
            "AVG(n91) FILTER (WHERE actual_dir_norm IN ('UP', 'DOWN'))",
            "SUM(n91) FILTER (WHERE actual_dir_norm IN ('UP', 'DOWN'))",
            "AVG(n92) FILTER (WHERE actual_dir_norm IN ('UP', 'DOWN'))",
            "SUM(n92) FILTER (WHERE actual_dir_norm IN ('UP', 'DOWN'))",
        ]
        funnel_params: List[Any] = []
        cum_preds: List[str] = []
        cum_params: List[Any] = []

        for st in compiled_steps:
            if st["enabled"] and st["sql_pred"]:
                cum_preds.append(st["sql_pred"])
                cum_params.extend(st["sql_params"])
            cond = " AND ".join(cum_preds) if cum_preds else "TRUE"
            funnel_selects.extend(
                [
                    f"COUNT(*) FILTER (WHERE ({cond}) AND actual_dir_norm = 'UP')",
                    f"COUNT(*) FILTER (WHERE ({cond}) AND actual_dir_norm = 'DOWN')",
                    f"COUNT(*) FILTER (WHERE ({cond}) AND actual_dir_norm = 'PENDING')",
                    f"COUNT(*) FILTER (WHERE ({cond}))",
                    f"AVG(n91) FILTER (WHERE ({cond}) AND actual_dir_norm IN ('UP', 'DOWN'))",
                    f"SUM(n91) FILTER (WHERE ({cond}) AND actual_dir_norm IN ('UP', 'DOWN'))",
                    f"AVG(n92) FILTER (WHERE ({cond}) AND actual_dir_norm IN ('UP', 'DOWN'))",
                    f"SUM(n92) FILTER (WHERE ({cond}) AND actual_dir_norm IN ('UP', 'DOWN'))",
                ]
            )
            for _ in range(8):
                funnel_params.extend(cum_params)

        stat_where_sql = " AND ".join(stat_pool_clauses)
        t_sql0 = time.perf_counter()
        with self._lock:
            f_row = self._conn.execute(
                f"SELECT {', '.join(funnel_selects)} FROM {tbl} WHERE {stat_where_sql}",
                funnel_params + stat_pool_params,
            ).fetchone()

        baseline_stats = _format_stats_dict(*f_row[0:8])
        funnel_steps_out: List[Dict[str, Any]] = []
        prev_settled = baseline_stats["settled_count"]

        for i, st in enumerate(compiled_steps):
            offset = (i + 1) * 8
            st_stats = _format_stats_dict(*f_row[offset : offset + 8])
            retention_pct = (
                round(st_stats["settled_count"] / prev_settled * 100.0, 1)
                if prev_settled > 0
                else 0.0
            )
            prev_settled = st_stats["settled_count"]
            funnel_steps_out.append(
                {
                    "step_index": st["step_index"],
                    "id": st["id"],
                    "col_key": st["col_key"],
                    "excel_letter": st["excel_letter"],
                    "name": st["name"],
                    "persian_label": st["persian_label"],
                    "enabled": st["enabled"],
                    "negate": st["negate"],
                    "values": st["values"],
                    "min": st["min"],
                    "max": st["max"],
                    "label": st["label"],
                    "retention_pct": retention_pct,
                    "stats": st_stats,
                }
            )

        # 2. Compute the 4 Anti-Overfitting KPI Cards (Full History, 365d, 90d, 45d + 30d) in ONE query!
        if walk_forward and t_date:
            anchor = t_date
            op_upper = "<"
        else:
            anchor = max_settled
            op_upper = "<="

        d_365 = _date_minus_days(anchor, 365)
        d_90 = _date_minus_days(anchor, 90)
        d_45 = _date_minus_days(anchor, 45)
        d_30 = _date_minus_days(anchor, 30)

        full_filter_clauses = stat_pool_clauses + active_predicates
        full_filter_params = stat_pool_params + active_params
        full_where_sql = " AND ".join(full_filter_clauses)

        def _win_aggs(date_pred: str) -> str:
            return f"""
                COUNT(*) FILTER (WHERE {date_pred} AND actual_dir_norm = 'UP'),
                COUNT(*) FILTER (WHERE {date_pred} AND actual_dir_norm = 'DOWN'),
                COUNT(*) FILTER (WHERE {date_pred} AND actual_dir_norm = 'PENDING'),
                COUNT(*) FILTER (WHERE {date_pred}),
                AVG(n91) FILTER (WHERE {date_pred} AND actual_dir_norm IN ('UP', 'DOWN')),
                SUM(n91) FILTER (WHERE {date_pred} AND actual_dir_norm IN ('UP', 'DOWN')),
                AVG(n92) FILTER (WHERE {date_pred} AND actual_dir_norm IN ('UP', 'DOWN')),
                SUM(n92) FILTER (WHERE {date_pred} AND actual_dir_norm IN ('UP', 'DOWN'))
            """

        kpi_sql = f"""
            SELECT
                {_win_aggs("TRUE")},
                {_win_aggs(f"(norm_date >= '{d_365}' AND norm_date {op_upper} '{anchor}')")},
                {_win_aggs(f"(norm_date >= '{d_90}' AND norm_date {op_upper} '{anchor}')")},
                {_win_aggs(f"(norm_date >= '{d_45}' AND norm_date {op_upper} '{anchor}')")},
                {_win_aggs(f"(norm_date >= '{d_30}' AND norm_date {op_upper} '{anchor}')")}
            FROM {tbl}
            WHERE {full_where_sql}
        """
        with self._lock:
            k_row = self._conn.execute(kpi_sql, full_filter_params).fetchone()
        filter_sql_ms = round((time.perf_counter() - t_sql0) * 1000.0, 2)

        kpi_full = _format_stats_dict(*k_row[0:8])
        kpi_365 = _format_stats_dict(*k_row[8:16])
        kpi_90 = _format_stats_dict(*k_row[16:24])
        kpi_45 = _format_stats_dict(*k_row[24:32])
        kpi_30 = _format_stats_dict(*k_row[32:40])

        # Also count matching PENDING rows across the full dataset
        pend_where_clauses = base_clauses + ["actual_dir_norm = 'PENDING'"] + active_predicates
        pend_where_params = base_params + active_params
        with self._lock:
            pending_matched_rows = self._conn.execute(
                f"""
                SELECT norm_date, s22, s19, s50, s39, s43, s87
                FROM {tbl}
                WHERE {' AND '.join(pend_where_clauses)}
                ORDER BY norm_date ASC
                """,
                pend_where_params,
            ).fetchall()

        kpi_full["upcoming_pending_matches"] = len(pending_matched_rows)

        # 3. Target Date Audit & Real Outcome Status (WIN / LOSS / PENDING)
        target_row = self.get_target_row_dict(
            profile_id, parquet_path, t_date, daily_only=daily_only, weekly_only=weekly_only
        )
        target_matches_filter = False
        if target_row:
            if not active_predicates:
                target_matches_filter = True
            else:
                t_check_clauses = ["row_order = ?"] + active_predicates
                t_check_params: List[Any] = [target_row["row_order"]] + active_params
                with self._lock:
                    chk = self._conn.execute(
                        f"SELECT COUNT(*) FROM {tbl} WHERE {' AND '.join(t_check_clauses)}",
                        t_check_params,
                    ).fetchone()
                target_matches_filter = bool(chk and chk[0] > 0)

        predicted_dir = kpi_full["dominant_dir"]
        t_actual_dir = target_row["actual_dir"] if target_row else ""
        if t_actual_dir == "PENDING":
            verdict = "PENDING"
        elif t_actual_dir in ("UP", "DOWN"):
            if predicted_dir in ("UP", "DOWN"):
                verdict = "WIN" if predicted_dir == t_actual_dir else "LOSS"
            else:
                verdict = "NEUTRAL"
        else:
            verdict = "UNKNOWN"

        target_audit = {
            "target_date": t_date,
            "exists": target_row is not None,
            "matches_active_filter": target_matches_filter,
            "actual_dir": t_actual_dir,
            "predicted_dir": predicted_dir,
            "verdict": verdict,
            "open_price": target_row["open_price"] if target_row else None,
            "close_price": target_row["close_price"] if target_row else None,
            "price_change": target_row["price_change"] if target_row else None,
            "return_pct": target_row["return_pct"] if target_row else None,
            "summary_badges": {
                "Weekday": target_row["values"].get("Weekday", "") if target_row else "",
                "GEO-FIG": target_row["values"].get("GEO-FIG", "") if target_row else "",
                "BCD_Phase": target_row["values"].get("BCD_Phase", "") if target_row else "",
                "Elem_Pair": target_row["values"].get("Elem_Pair", "") if target_row else "",
                "Polarity_Lock": target_row["values"].get("Polarity_Lock", "") if target_row else "",
                "Astro_Power_Tier": target_row["values"].get("Astro_Power_Tier", "") if target_row else "",
            },
        }

        # 4. Filtered Rows Grid (Paginated, Sortable, Searchable)
        grid_clauses = list(base_clauses) + list(active_predicates)
        grid_params = list(base_params) + list(active_params)
        if walk_forward and t_date:
            if include_pending_in_grid:
                grid_clauses.append("(norm_date < ? OR actual_dir_norm = 'PENDING' OR norm_date = ?)")
                grid_params.extend([t_date, t_date])
            else:
                grid_clauses.append("norm_date < ?")
                grid_params.append(t_date)
        elif not include_pending_in_grid:
            grid_clauses.append("actual_dir_norm <> 'PENDING'")

        q_search = (search_text or "").strip()
        if q_search:
            like_pat = f"%{q_search}%"
            grid_clauses.append(
                "(norm_date ILIKE ? OR s01 ILIKE ? OR s19 ILIKE ? OR s39 ILIKE ? OR s50 ILIKE ? OR s93 ILIKE ?)"
            )
            grid_params.extend([like_pat] * 6)

        grid_where = " AND ".join(grid_clauses)

        try:
            sort_spec = resolve_column(sort_by)
            if sort_spec.index == 21:
                order_expr = "norm_date"
            elif sort_spec.has_numeric:
                order_expr = sort_spec.num_col
            else:
                order_expr = sort_spec.str_col
        except KeyError:
            order_expr = "norm_date"
        dir_sql = "ASC" if str(sort_dir).upper() == "ASC" else "DESC"

        safe_page = max(1, int(page))
        safe_size = max(10, min(500, int(page_size)))
        offset = (safe_page - 1) * safe_size

        if full_columns:
            projected_specs = COLUMNS_94
        else:
            wanted_keys = set(KEY_GRID_COLUMNS) | active_col_keys
            projected_specs = [c for c in COLUMNS_94 if c.col_key in wanted_keys]

        str_cols_sql = ", ".join(c.str_col for c in projected_specs)
        with self._lock:
            total_grid_rows = int(
                self._conn.execute(
                    f"SELECT COUNT(*) FROM {tbl} WHERE {grid_where}",
                    grid_params,
                ).fetchone()[0]
                or 0
            )
            raw_grid = self._conn.execute(
                f"""
                SELECT row_order, norm_date, actual_dir_norm, {str_cols_sql}
                FROM {tbl}
                WHERE {grid_where}
                ORDER BY {order_expr} {dir_sql} NULLS LAST, row_order {dir_sql}
                LIMIT ? OFFSET ?
                """,
                grid_params + [safe_size, offset],
            ).fetchall()

        rows_out = []
        for r in raw_grid:
            cells = {
                spec.col_key: (r[3 + idx_0] if r[3 + idx_0] is not None else "")
                for idx_0, spec in enumerate(projected_specs)
            }
            rows_out.append(
                {
                    "row_order": int(r[0]),
                    "norm_date": r[1] or "",
                    "actual_dir": r[2] or "",
                    "cells": cells,
                }
            )

        return {
            "filter_sql_ms": filter_sql_ms,
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "walk_forward": walk_forward,
            "daily_only": daily_only,
            "anchor_date": anchor,
            "baseline": baseline_stats,
            "funnel": funnel_steps_out,
            "kpis": {
                "full_history": {
                    "title": "کل تاریخچه (< Target Date)" if walk_forward else "کل تاریخچه (2012–2026)",
                    "window_label": f"< {t_date}" if walk_forward else f"{audit['min_date']} → {max_settled}",
                    **kpi_full,
                },
                "last_365d": {
                    "title": "۳۶۵ روز اخیر",
                    "window_label": f"{d_365} → {anchor}",
                    **kpi_365,
                },
                "last_90d": {
                    "title": "۹۰ روز اخیر",
                    "window_label": f"{d_90} → {anchor}",
                    **kpi_90,
                },
                "last_45d": {
                    "title": "۴۵ / ۳۰ روز اخیر",
                    "window_label": f"45d: {d_45} · 30d: {d_30}",
                    **kpi_45,
                    "sub_30d": kpi_30,
                },
            },
            "target_audit": target_audit,
            "upcoming_pending_matches": [
                {
                    "date": pr[0],
                    "weekday": pr[1],
                    "geo_fig": pr[2],
                    "bcd_phase": pr[3],
                    "elem_pair": pr[4],
                    "polarity_lock": pr[5],
                    "astro_power_tier": pr[6],
                }
                for pr in pending_matched_rows
            ],
            "grid": {
                "page": safe_page,
                "page_size": safe_size,
                "total_rows": total_grid_rows,
                "total_pages": max(1, (total_grid_rows + safe_size - 1) // safe_size),
                "rows": rows_out,
            },
        }

    # ---- Auto-Rule Scanner 80%+ for Target Date ----
    def scan_target_rules(
        self,
        profile_id: str,
        parquet_path: Path,
        target_date: Optional[str] = None,
        min_win_rate: float = 80.0,
        min_samples: int = 15,
        max_combo_size: int = 3,
        walk_forward: bool = False,
        daily_only: bool = True,
        direction_filter: str = "ALL",
        limit: int = 60,
    ) -> Dict[str, Any]:
        """
        Exhaustively scan 2-column and 3-column combinations matching Target Date's exact values
        using DuckDB feature projection + bitwise intersection. Zero astrology math: 100% DB counts.
        """
        t0 = time.perf_counter()
        tbl = self.ensure_loaded(profile_id, parquet_path)
        audit = self.get_dataset_audit(profile_id, parquet_path)
        t_date = (target_date or "").strip() or audit["last_settled_date"] or audit["max_date"]
        target_row = self.get_target_row_dict(profile_id, parquet_path, t_date, daily_only=daily_only)
        if not target_row:
            return {
                "target_date": t_date,
                "rules": [],
                "candidate_features_count": 0,
                "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        # Collect eligible non-empty features of target_date
        candidates: List[Tuple[ColumnSpec, str]] = []
        for spec in COLUMNS_94:
            if not spec.scanner_eligible:
                continue
            t_val = (target_row["values"].get(spec.col_key) or "").strip()
            if not t_val or t_val.upper() in ("N/A", "NA"):
                continue
            candidates.append((spec, t_val))

        if len(candidates) < 2:
            return {
                "target_date": t_date,
                "rules": [],
                "candidate_features_count": len(candidates),
                "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

        # Single DuckDB query projecting boolean match flags + norm_date + actual_dir_norm + n91
        bool_exprs = [f"(TRIM({spec.str_col}) = ?)" for spec, _ in candidates]
        params: List[Any] = [val for _, val in candidates]

        where_parts = ["1=1"]
        if daily_only:
            where_parts.append("is_daily")

        with self._lock:
            proj_rows = self._conn.execute(
                f"""
                SELECT norm_date, actual_dir_norm, COALESCE(n91, 0.0), {', '.join(bool_exprs)}
                FROM {tbl}
                WHERE {' AND '.join(where_parts)}
                """,
                params,
            ).fetchall()

        anchor = t_date if (walk_forward and t_date) else (audit["last_settled_date"] or t_date)
        d_365 = _date_minus_days(anchor, 365)
        d_90 = _date_minus_days(anchor, 90)

        # Build bitmasks over settled rows (respecting walk_forward) and pending rows
        num_cands = len(candidates)
        mask_up = [0] * num_cands
        mask_dn = [0] * num_cands
        mask_365_up = [0] * num_cands
        mask_365_dn = [0] * num_cands
        mask_90_up = [0] * num_cands
        mask_90_dn = [0] * num_cands
        mask_pend = [0] * num_cands

        settled_changes: List[float] = []
        settled_idx = 0
        pend_idx = 0

        for r in proj_rows:
            nd, adir, pchg = r[0], r[1], float(r[2])
            if adir == "PENDING":
                bit_p = 1 << pend_idx
                for c_i in range(num_cands):
                    if r[3 + c_i]:
                        mask_pend[c_i] |= bit_p
                pend_idx += 1
            elif adir in ("UP", "DOWN"):
                if walk_forward and t_date and not (nd and nd < t_date):
                    continue
                bit_s = 1 << settled_idx
                is_up = adir == "UP"
                in_365 = bool(nd and nd >= d_365 and (nd < anchor if walk_forward else nd <= anchor))
                in_90 = bool(nd and nd >= d_90 and (nd < anchor if walk_forward else nd <= anchor))
                for c_i in range(num_cands):
                    if r[3 + c_i]:
                        if is_up:
                            mask_up[c_i] |= bit_s
                            if in_365:
                                mask_365_up[c_i] |= bit_s
                            if in_90:
                                mask_90_up[c_i] |= bit_s
                        else:
                            mask_dn[c_i] |= bit_s
                            if in_365:
                                mask_365_dn[c_i] |= bit_s
                            if in_90:
                                mask_90_dn[c_i] |= bit_s
                settled_changes.append(pchg)
                settled_idx += 1

        # Prune features that individually have fewer than min_samples total settled matches
        active_indices = [
            i for i in range(num_cands) if (mask_up[i].bit_count() + mask_dn[i].bit_count()) >= min_samples
        ]

        dir_want = (direction_filter or "ALL").upper()
        raw_hits: List[Tuple[float, int, str, int, int, int, int, int, int, int, Tuple[int, ...], int]] = []

        def _record_if_valid(combo_idxs: Tuple[int, ...], u_m: int, d_m: int) -> None:
            up_c = u_m.bit_count()
            dn_c = d_m.bit_count()
            n_c = up_c + dn_c
            if n_c < min_samples:
                return
            wr = max(up_c, dn_c) / n_c * 100.0
            if wr < min_win_rate:
                return
            dom = "UP" if up_c >= dn_c else "DOWN"
            if dir_want in ("UP", "DOWN") and dom != dir_want:
                return

            p_m = mask_pend[combo_idxs[0]]
            u365 = mask_365_up[combo_idxs[0]]
            d365 = mask_365_dn[combo_idxs[0]]
            u90 = mask_90_up[combo_idxs[0]]
            d90 = mask_90_dn[combo_idxs[0]]
            for ci in combo_idxs[1:]:
                p_m &= mask_pend[ci]
                u365 &= mask_365_up[ci]
                d365 &= mask_365_dn[ci]
                u90 &= mask_90_up[ci]
                d90 &= mask_90_dn[ci]

            raw_hits.append(
                (
                    wr,
                    n_c,
                    dom,
                    up_c,
                    dn_c,
                    u365.bit_count(),
                    d365.bit_count(),
                    u90.bit_count(),
                    d90.bit_count(),
                    p_m.bit_count(),
                    combo_idxs,
                    u_m | d_m,
                )
            )

        n_act = len(active_indices)
        for a_pos in range(n_act):
            i1 = active_indices[a_pos]
            cg1 = candidates[i1][0].collinear_group
            u1, d1 = mask_up[i1], mask_dn[i1]
            for b_pos in range(a_pos + 1, n_act):
                i2 = active_indices[b_pos]
                cg2 = candidates[i2][0].collinear_group
                if cg1 and cg1 == cg2:
                    continue
                u12 = u1 & mask_up[i2]
                d12 = d1 & mask_dn[i2]
                if (u12.bit_count() + d12.bit_count()) < min_samples:
                    continue
                _record_if_valid((i1, i2), u12, d12)

                if max_combo_size >= 3:
                    for c_pos in range(b_pos + 1, n_act):
                        i3 = active_indices[c_pos]
                        cg3 = candidates[i3][0].collinear_group
                        if cg3 and (cg3 == cg1 or cg3 == cg2):
                            continue
                        u123 = u12 & mask_up[i3]
                        d123 = d12 & mask_dn[i3]
                        if (u123.bit_count() + d123.bit_count()) < min_samples:
                            continue
                        _record_if_valid((i1, i2, i3), u123, d123)

        # Sort by Win Rate DESC, Settled N DESC, 2-col preferred over 3-col on exact ties
        raw_hits.sort(key=lambda h: (-round(h[0], 4), -h[1], len(h[10])))

        # Deduplicate supersets that have identical N and Win Rate to a simpler 2-col subset
        selected_rules: List[Dict[str, Any]] = []
        seen_signatures: List[Tuple[int, int]] = []  # (combined_mask, combo_len)

        for hit in raw_hits:
            wr, n_c, dom, up_c, dn_c, u365_c, d365_c, u90_c, d90_c, pend_c, idxs, comb_mask = hit
            if any(prev_mask == comb_mask and prev_len < len(idxs) for prev_mask, prev_len in seen_signatures):
                continue
            seen_signatures.append((comb_mask, len(idxs)))

            # Compute exact average Price_Change over matched bits
            total_chg = 0.0
            m_tmp = comb_mask
            while m_tmp:
                lsb = m_tmp & -m_tmp
                bit_pos = lsb.bit_length() - 1
                total_chg += settled_changes[bit_pos]
                m_tmp ^= lsb
            avg_chg = round(total_chg / n_c, 3) if n_c > 0 else 0.0

            n365 = u365_c + d365_c
            wr365 = round((u365_c if dom == "UP" else d365_c) / n365 * 100.0, 1) if n365 > 0 else None
            n90 = u90_c + d90_c
            wr90 = round((u90_c if dom == "UP" else d90_c) / n90 * 100.0, 1) if n90 > 0 else None

            conds = []
            for ci in idxs:
                sp, val = candidates[ci]
                conds.append(
                    {
                        "col_key": sp.col_key,
                        "excel_letter": sp.excel_letter,
                        "name": sp.name,
                        "persian_label": sp.persian_label,
                        "mode": "categorical",
                        "values": [val],
                        "negate": False,
                        "enabled": True,
                    }
                )

            selected_rules.append(
                {
                    "rank": len(selected_rules) + 1,
                    "combo_size": len(idxs),
                    "dominant_dir": dom,
                    "win_rate_pct": round(wr, 2),
                    "settled_count": n_c,
                    "up_count": up_c,
                    "down_count": dn_c,
                    "avg_price_change": avg_chg,
                    "directional_avg_usd": round(-avg_chg if dom == "DOWN" else avg_chg, 3),
                    "n_365d": n365,
                    "win_rate_365d": wr365,
                    "n_90d": n90,
                    "win_rate_90d": wr90,
                    "pending_hits": pend_c,
                    "title": " + ".join(f"{c['excel_letter']}:{c['name']}={c['values'][0]}" for c in conds),
                    "filters": conds,
                }
            )
            if len(selected_rules) >= limit:
                break

        return {
            "target_date": t_date,
            "walk_forward": walk_forward,
            "min_win_rate": min_win_rate,
            "min_samples": min_samples,
            "max_combo_size": max_combo_size,
            "candidate_features_count": len(candidates),
            "total_matching_rules": len(raw_hits),
            "rules": selected_rules,
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
        }

    # ---- Priority Formula Bank Live Stats & 52-Day Forward Radar ----
    def evaluate_formulas_and_radar(
        self,
        profile_id: str,
        parquet_path: Path,
        formulas: Sequence[Dict[str, Any]],
        walk_forward: bool = False,
        target_date: Optional[str] = None,
        daily_only: bool = True,
    ) -> Dict[str, Any]:
        t0 = time.perf_counter()
        tbl = self.ensure_loaded(profile_id, parquet_path)
        audit = self.get_dataset_audit(profile_id, parquet_path)
        t_date = (target_date or "").strip() or audit["last_settled_date"] or audit["max_date"]
        anchor = t_date if (walk_forward and t_date) else (audit["last_settled_date"] or t_date)
        op_upper = "<" if (walk_forward and t_date) else "<="
        d_365 = _date_minus_days(anchor, 365)
        d_90 = _date_minus_days(anchor, 90)

        # Fetch all PENDING rows once
        pend_base = "actual_dir_norm = 'PENDING'" + (" AND is_daily" if daily_only else "")
        with self._lock:
            pending_rows = self._conn.execute(
                f"""
                SELECT row_order, norm_date, s01, s22, s19, s50, s39, s43, s87, s28
                FROM {tbl}
                WHERE {pend_base}
                ORDER BY norm_date ASC, row_order ASC
                """
            ).fetchall()

        pending_by_row_order: Dict[int, Dict[str, Any]] = {}
        radar_days: List[Dict[str, Any]] = []
        for pr in pending_rows:
            day_obj = {
                "row_order": int(pr[0]),
                "date": pr[1] or "",
                "day": pr[2] or "",
                "weekday": pr[3] or "",
                "geo_fig": pr[4] or "",
                "bcd_phase": pr[5] or "",
                "elem_pair": pr[6] or "",
                "polarity_lock": pr[7] or "",
                "astro_power_tier": pr[8] or "",
                "ruler_sync": pr[9] or "",
                "triggered_formulas": [],
                "primary_signal": None,
                "consensus_dir": "NO_SIGNAL",
            }
            pending_by_row_order[int(pr[0])] = day_obj
            radar_days.append(day_obj)

        enriched_formulas: List[Dict[str, Any]] = []
        for f_item in formulas:
            f_copy = dict(f_item)
            preds: List[str] = []
            params: List[Any] = []
            labels: List[str] = []
            for st in f_item.get("filters") or []:
                try:
                    sql_p, prms, spec = self.compile_single_filter(st)
                    labels.append(self.describe_filter_step(st, spec))
                    if sql_p:
                        preds.append(sql_p)
                        params.extend(prms)
                except KeyError:
                    continue

            f_copy["filter_labels"] = labels
            if not preds:
                f_copy["stats"] = _format_stats_dict(0, 0, 0, 0, None, None, None, None)
                f_copy["pending_dates"] = []
                enriched_formulas.append(f_copy)
                continue

            hist_clauses = ["1=1"]
            hist_params: List[Any] = []
            if daily_only:
                hist_clauses.append("is_daily")
            if walk_forward and t_date:
                hist_clauses.append("(norm_date <> '' AND norm_date < ?)")
                hist_params.append(t_date)
            hist_clauses.extend(preds)
            hist_params.extend(params)

            with self._lock:
                s_row = self._conn.execute(
                    f"""
                    SELECT
                        COUNT(*) FILTER (WHERE actual_dir_norm = 'UP'),
                        COUNT(*) FILTER (WHERE actual_dir_norm = 'DOWN'),
                        COUNT(*) FILTER (WHERE actual_dir_norm = 'PENDING'),
                        COUNT(*),
                        AVG(n91) FILTER (WHERE actual_dir_norm IN ('UP', 'DOWN')),
                        SUM(n91) FILTER (WHERE actual_dir_norm IN ('UP', 'DOWN')),
                        AVG(n92) FILTER (WHERE actual_dir_norm IN ('UP', 'DOWN')),
                        SUM(n92) FILTER (WHERE actual_dir_norm IN ('UP', 'DOWN')),
                        COUNT(*) FILTER (WHERE norm_date >= '{d_365}' AND norm_date {op_upper} '{anchor}' AND actual_dir_norm = 'UP'),
                        COUNT(*) FILTER (WHERE norm_date >= '{d_365}' AND norm_date {op_upper} '{anchor}' AND actual_dir_norm = 'DOWN'),
                        COUNT(*) FILTER (WHERE norm_date >= '{d_90}' AND norm_date {op_upper} '{anchor}' AND actual_dir_norm = 'UP'),
                        COUNT(*) FILTER (WHERE norm_date >= '{d_90}' AND norm_date {op_upper} '{anchor}' AND actual_dir_norm = 'DOWN')
                    FROM {tbl}
                    WHERE {' AND '.join(hist_clauses)}
                    """,
                    hist_params,
                ).fetchone()

                p_matches = self._conn.execute(
                    f"""
                    SELECT row_order, norm_date
                    FROM {tbl}
                    WHERE {pend_base} AND {' AND '.join(preds)}
                    ORDER BY norm_date ASC
                    """,
                    params,
                ).fetchall()

            stats = _format_stats_dict(*s_row[0:8])
            u365, d365 = int(s_row[8] or 0), int(s_row[9] or 0)
            u90, d90 = int(s_row[10] or 0), int(s_row[11] or 0)
            dom = stats["dominant_dir"]
            stats["n_365d"] = u365 + d365
            stats["win_rate_365d"] = (
                round((u365 if dom == "UP" else d365) / (u365 + d365) * 100.0, 1)
                if (u365 + d365) > 0 and dom in ("UP", "DOWN")
                else None
            )
            stats["n_90d"] = u90 + d90
            stats["win_rate_90d"] = (
                round((u90 if dom == "UP" else d90) / (u90 + d90) * 100.0, 1)
                if (u90 + d90) > 0 and dom in ("UP", "DOWN")
                else None
            )

            matched_dates = [pm[1] for pm in p_matches]
            stats["pending_count"] = len(matched_dates)
            f_copy["stats"] = stats
            f_copy["pending_dates"] = matched_dates
            enriched_formulas.append(f_copy)

            # Register trigger on each matched PENDING radar day if formula is enabled
            if f_copy.get("enabled", True):
                sig_dir = dom if dom in ("UP", "DOWN") else (f_copy.get("expected_dir") or "NEUTRAL")
                for ro, _ in p_matches:
                    day_entry = pending_by_row_order.get(int(ro))
                    if day_entry is not None:
                        trig = {
                            "formula_id": f_copy["id"],
                            "priority": f_copy["priority"],
                            "name": f_copy["name"],
                            "predicted_dir": sig_dir,
                            "win_rate_pct": stats["win_rate_pct"],
                            "settled_count": stats["settled_count"],
                            "avg_price_change": stats["avg_price_change"],
                            "filters": f_copy.get("filters") or [],
                        }
                        day_entry["triggered_formulas"].append(trig)

        active_signal_days = 0
        up_signal_days = 0
        down_signal_days = 0
        for d_obj in radar_days:
            trigs = d_obj["triggered_formulas"]
            if trigs:
                trigs.sort(key=lambda x: int(x["priority"]))
                d_obj["primary_signal"] = trigs[0]
                dirs = {t["predicted_dir"] for t in trigs if t["predicted_dir"] in ("UP", "DOWN")}
                if len(dirs) == 1:
                    d_obj["consensus_dir"] = trigs[0]["predicted_dir"]
                elif len(dirs) > 1:
                    d_obj["consensus_dir"] = f"PRIORITY_{trigs[0]['predicted_dir']}_MIXED"
                else:
                    d_obj["consensus_dir"] = trigs[0]["predicted_dir"]
                active_signal_days += 1
                if trigs[0]["predicted_dir"] == "UP":
                    up_signal_days += 1
                elif trigs[0]["predicted_dir"] == "DOWN":
                    down_signal_days += 1

        return {
            "query_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            "formulas": enriched_formulas,
            "radar_summary": {
                "total_pending_days": len(radar_days),
                "active_signal_days": active_signal_days,
                "up_signal_days": up_signal_days,
                "down_signal_days": down_signal_days,
                "unmatched_days": len(radar_days) - active_signal_days,
                "date_from": radar_days[0]["date"] if radar_days else "",
                "date_to": radar_days[-1]["date"] if radar_days else "",
            },
            "radar_days": radar_days,
        }

    # ---- 4-Sheet Excel (.xlsx) Export (Including Kalshi_Targets_Strikes) ----
    def export_filtered_xlsx(
        self,
        profile: Dict[str, Any],
        parquet_path: Path,
        filters: Sequence[Dict[str, Any]],
        formulas: Sequence[Dict[str, Any]],
        target_date: Optional[str] = None,
        walk_forward: bool = False,
        daily_only: bool = True,
        kalshi_targets: Optional[Dict[str, Any]] = None,
        weekly_only: bool = False,
        override_row_orders: Optional[List[int]] = None,
    ) -> bytes:
        wb_res = self.query_workbench(
            profile_id=profile["id"],
            parquet_path=parquet_path,
            filters=filters,
            target_date=target_date,
            walk_forward=walk_forward,
            daily_only=daily_only and not weekly_only,
            weekly_only=weekly_only,
            include_pending_in_grid=True,
            page=1,
            page_size=500,
        )
        radar_res = self.evaluate_formulas_and_radar(
            profile_id=profile["id"],
            parquet_path=parquet_path,
            formulas=formulas,
            walk_forward=walk_forward,
            target_date=target_date,
            daily_only=daily_only and not weekly_only,
        )

        # Fetch ALL matching rows (not capped to 1 page) for Sheet 2
        tbl = self.ensure_loaded(profile["id"], parquet_path)
        str_cols_sql = ", ".join(c.str_col for c in COLUMNS_94)
        if override_row_orders is not None:
            if len(override_row_orders) == 0:
                all_matched_rows = []
            else:
                safe_orders = ", ".join(str(int(ro)) for ro in override_row_orders)
                with self._lock:
                    all_matched_rows = self._conn.execute(
                        f"""
                        SELECT {str_cols_sql}
                        FROM {tbl}
                        WHERE row_order IN ({safe_orders})
                        ORDER BY norm_date DESC, row_order DESC
                        """
                    ).fetchall()
        else:
            clauses = ["1=1"]
            params: List[Any] = []
            if weekly_only:
                clauses.append("is_weekly")
            elif daily_only:
                clauses.append("is_daily")
            if walk_forward and wb_res["target_audit"]["target_date"]:
                td = wb_res["target_audit"]["target_date"]
                clauses.append("(norm_date < ? OR actual_dir_norm = 'PENDING' OR norm_date = ?)")
                params.extend([td, td])
            for st in filters:
                sql_p, prms, _ = self.compile_single_filter(st)
                if sql_p:
                    clauses.append(sql_p)
                    params.extend(prms)

            with self._lock:
                all_matched_rows = self._conn.execute(
                    f"""
                    SELECT {str_cols_sql}
                    FROM {tbl}
                    WHERE {' AND '.join(clauses)}
                    ORDER BY norm_date DESC, row_order DESC
                    """,
                    params,
                ).fetchall()

        wb = openpyxl.Workbook()
        header_fill = PatternFill(start_color="1E293B", end_color="1E293B", fill_type="solid")
        gold_fill = PatternFill(start_color="FEF3C7", end_color="FEF3C7", fill_type="solid")
        green_fill = PatternFill(start_color="DCFCE7", end_color="DCFCE7", fill_type="solid")
        header_font = Font(bold=True, color="F8FAFC")
        bold_font = Font(bold=True)

        # Sheet 1: Summary_And_Funnel
        ws1 = wb.active
        ws1.title = "Summary_And_Funnel"
        ws1.append(["GOLD-FILTER-PRIORITY — گزارش تحلیلی فیلتر دیتابیس ۹۴ ستونی"])
        ws1["A1"].font = Font(bold=True, size=13)
        ws1.append(["پروفایل داده", profile.get("name", ""), "تب شیت", profile.get("sheet_tab", "")])
        ws1.append(
            [
                "تاریخ هدف",
                wb_res["target_audit"]["target_date"],
                "حالت Walk-Forward",
                "فعال (< Target Date)" if walk_forward else "کل تاریخچه",
                "نتیجه روز هدف",
                wb_res["target_audit"]["verdict"],
            ]
        )
        ws1.append([])
        ws1.append(["بازه زمانی KPI", "تعداد تسویه (N)", "تعداد UP", "تعداد DOWN", "جهت غالب", "نرخ برد (Win Rate %)", "میانگین Price_Change ($)", "مجموع Price_Change ($)"])
        for cell in ws1[ws1.max_row]:
            cell.fill = header_fill
            cell.font = header_font

        for key in ("full_history", "last_365d", "last_90d", "last_45d"):
            k = wb_res["kpis"][key]
            ws1.append(
                [
                    f"{k['title']} ({k['window_label']})",
                    k["settled_count"],
                    k["up_count"],
                    k["down_count"],
                    k["dominant_dir"],
                    k["win_rate_pct"],
                    k["avg_price_change"],
                    k["sum_price_change"],
                ]
            )

        ws1.append([])
        ws1.append(["پله قیف اولویت", "شرط فیلتر", "وضعیت", "تعداد تسویه (N)", "UP", "DOWN", "PENDING", "جهت غالب", "Win Rate (%)", "میانگین تغییر قیمت ($)"])
        for cell in ws1[ws1.max_row]:
            cell.fill = header_fill
            cell.font = header_font

        b_st = wb_res["baseline"]
        ws1.append(["Step 0 (Baseline)", "بدون فیلتر (پایه)", "ON", b_st["settled_count"], b_st["up_count"], b_st["down_count"], b_st["pending_count"], b_st["dominant_dir"], b_st["win_rate_pct"], b_st["avg_price_change"]])
        for f_step in wb_res["funnel"]:
            s_st = f_step["stats"]
            ws1.append(
                [
                    f"Step {f_step['step_index']}",
                    f_step["label"],
                    "ON" if f_step["enabled"] else "OFF",
                    s_st["settled_count"],
                    s_st["up_count"],
                    s_st["down_count"],
                    s_st["pending_count"],
                    s_st["dominant_dir"],
                    s_st["win_rate_pct"],
                    s_st["avg_price_change"],
                ]
            )

        # Sheet 2: Filtered_Rows_94Cols
        ws2 = wb.create_sheet(title="Filtered_Rows_94Cols")
        ws2.append([f"{c.excel_letter} · {c.name}" if c.name.startswith("BLANK_") else c.name for c in COLUMNS_94])
        for cell in ws2[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")
        ws2.freeze_panes = "A2"

        for r_tuple in all_matched_rows:
            row_idx = ws2.max_row + 1
            for col_i, val_str in enumerate(r_tuple, start=1):
                c_cell = ws2.cell(row=row_idx, column=col_i)
                s_val = str(val_str) if val_str is not None else ""
                c_cell.value = s_val
                # Force explicit text format '@' so '0100' and '+-+' / '---' never get mangled by Excel
                c_cell.number_format = "@"

        # Sheet 3: Pending_52Days_Radar
        ws3 = wb.create_sheet(title="Pending_52Days_Radar")
        ws3.append(
            [
                "Date",
                "Weekday",
                "GEO-FIG",
                "BCD_Phase",
                "Elem_Pair",
                "Polarity_Lock",
                "Astro_Power_Tier",
                "Primary_Priority_Formula",
                "Predicted_Dir",
                "Historical_Win_Rate_%",
                "Historical_N",
                "All_Triggered_Formulas",
            ]
        )
        for cell in ws3[1]:
            cell.fill = header_fill
            cell.font = header_font
        ws3.freeze_panes = "A2"

        for rd in radar_res["radar_days"]:
            prim = rd["primary_signal"]
            r_idx = ws3.max_row + 1
            vals_3 = [
                rd["date"],
                rd["weekday"],
                rd["geo_fig"],
                rd["bcd_phase"],
                rd["elem_pair"],
                rd["polarity_lock"],
                rd["astro_power_tier"],
                f"#{prim['priority']} {prim['name']}" if prim else "—",
                prim["predicted_dir"] if prim else "PENDING",
                prim["win_rate_pct"] if prim else "",
                prim["settled_count"] if prim else "",
                " | ".join(f"#{t['priority']}({t['predicted_dir']} {t['win_rate_pct']}%)" for t in rd["triggered_formulas"]),
            ]
            for ci, v in enumerate(vals_3, start=1):
                cell = ws3.cell(row=r_idx, column=ci)
                cell.value = str(v) if isinstance(v, str) else v
                if ci in (3, 4):
                    cell.number_format = "@"
                if prim:
                    cell.fill = gold_fill
                    if ci in (8, 9):
                        cell.font = bold_font

        # Sheet 4: Kalshi_Targets_Strikes
        ws4 = wb.create_sheet(title="Kalshi_Targets_Strikes")
        ws4.append(["Kalshi 17:00 ET Settlement 3-Tier Barbell Targets & Empirical Strike Fair-Value Ladder"])
        ws4["A1"].font = Font(bold=True, size=13)
        if kalshi_targets:
            ws4.append(
                [
                    "Target_Date",
                    kalshi_targets.get("target_date", ""),
                    "Signal_Dir",
                    kalshi_targets.get("predicted_dir", ""),
                    "Base_Open_Price_P0",
                    kalshi_targets.get("base_price"),
                    "Base_Price_Source",
                    kalshi_targets.get("base_price_source", ""),
                ]
            )
            ws4.append(
                [
                    "Scaling_Mode",
                    kalshi_targets.get("scaling_mode", "pct"),
                    "Strike_Step_USD",
                    kalshi_targets.get("strike_step", 10.0),
                    "Total_LeakFree_Twins_N",
                    kalshi_targets.get("total_twins", 0),
                    "Aligned_vs_Adverse",
                    f"{kalshi_targets.get('aligned_count', 0)} / {kalshi_targets.get('adverse_count', 0)}",
                ]
            )
            ws4.append([])
            ws4.append(
                [
                    "Barbell_Level",
                    "Target_Price_USD",
                    "Expected_Move_Pct",
                    "Expected_Move_USD",
                    "Excel_Ref_Date",
                    "Excel_Ref_Return_Pct",
                    "Excel_Ref_Price_Change",
                    "Actual_1700_Hit",
                ]
            )
            for cell in ws4[ws4.max_row]:
                cell.fill = header_fill
                cell.font = header_font

            level_defs = [
                ("TP1 · Conservative Anchor (P25)", kalshi_targets.get("tp1")),
                ("TP2 · Median 17:00 Settlement (P50)", kalshi_targets.get("tp2")),
                ("TP3 · Sniper Stretch (P75)", kalshi_targets.get("tp3")),
                ("Best_Twin (Max Aligned)", kalshi_targets.get("best_twin")),
                ("Min_Twin (Min Aligned)", kalshi_targets.get("min_twin")),
                ("Adverse_Bound (Risk P50)", kalshi_targets.get("adverse_bound")),
            ]
            for lbl, obj in level_defs:
                if not obj:
                    ws4.append([lbl, "", "", "", "", "", "", "N/A"])
                    continue
                hit_str = "PENDING" if obj.get("hit") is None else ("HIT" if obj.get("hit") else "MISS")
                ws4.append(
                    [
                        lbl,
                        obj.get("price"),
                        obj.get("pct"),
                        obj.get("delta"),
                        obj.get("ref_date", ""),
                        obj.get("ref_return_pct"),
                        obj.get("ref_price_change"),
                        hit_str,
                    ]
                )
                if "TP2" in lbl:
                    for cell in ws4[ws4.max_row]:
                        cell.fill = gold_fill
                        cell.font = bold_font

            ws4.append([])
            ws4.append(
                [
                    "Strike_K_USD",
                    "Offset_From_P0_USD",
                    "Offset_Pct",
                    "Twins_Above_Count",
                    "Total_Twins_N",
                    "Fair_YES_Above_K_Cents",
                    "Twins_Below_Count",
                    "Fair_NO_Below_K_Cents",
                    "Bracket_Range",
                    "Bracket_Count",
                    "Fair_Bracket_Cents",
                    "Tags",
                ]
            )
            for cell in ws4[ws4.max_row]:
                cell.fill = header_fill
                cell.font = header_font

            for st_row in kalshi_targets.get("strike_ladder") or []:
                ws4.append(
                    [
                        st_row.get("strike"),
                        st_row.get("offset_from_p0"),
                        st_row.get("offset_pct"),
                        st_row.get("above_count"),
                        st_row.get("total_count"),
                        st_row.get("fair_yes_cents"),
                        st_row.get("below_count"),
                        st_row.get("fair_no_cents"),
                        f"[{st_row.get('strike')}, {st_row.get('bracket_upper')})",
                        st_row.get("bracket_count"),
                        st_row.get("fair_bracket_cents"),
                        ", ".join(st_row.get("tags") or []),
                    ]
                )
                if "TP2" in (st_row.get("tags") or []):
                    for cell in ws4[ws4.max_row]:
                        cell.fill = green_fill

        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()
