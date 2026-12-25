"""Automatic Daily 17:00 America/New_York Gold (`GC=F`) Price Settlement Engine.

Strictly obeys all Gold dataset invariants:
  - Ticker & Session: Yahoo Finance `GC=F` (`1h` chart aggregated on `17:00 America/New_York -> 17:00 America/New_York`
    sessions, matching `ASTRO-DATA-PIPELINE` `XAUUSD` preset to `0.000` difference, including early holiday closes
    such as Dec 24 `13:00/13:45 EST`).
  - Price Continuity: `Open_Price(t) = Close_Price(t-1)` from the last settled daily row in `gold.parquet`,
    `Close_Price = round(session_close, 3)`, `Price_Change = round(Close_Price - Open_Price, 3)`,
    `DAILY PRIC (s03) = Price_Change`, `Return_Pct = round((Price_Change / Open_Price) * 100, 3)`,
    `Actual_Dir = "UP" if Price_Change >= 0 else "DOWN"`.
  - Zero Touch on Astrological / Decan / 4-digit `GEO-FIG` / `77-70-147` Gematria Columns:
    Only price columns (`s03`, `s89..s93`) on unsettled `PENDING` rows are populated; already-settled rows
    and all 88 non-price columns are preserved 100% byte-for-byte verbatim.
  - Zero-Candle Full-Market Holidays (e.g. Christmas Day Dec 25, New Year's Day Jan 1, Good Friday):
    Confirmed past/current full-closure weekdays with 0 `GC=F` bars are pruned from `PENDING` rows and their
    `WEEKLY` row is recomputed via `weekly_aggregator.enrich_rows_with_raw_sum_weekly` (e.g. `4D` week).
"""
from __future__ import annotations

import datetime
import json
import math
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Set, Tuple
from zoneinfo import ZoneInfo

import httpx
import pyarrow.parquet as pq

from .ingestion import rows_to_parquet
from .schema import COLUMNS_94, clean_numeric_value, normalize_date_str
from .weekly_aggregator import _fmt_num

NY_TZ = ZoneInfo("America/New_York")
YAHOO_GOLD_TICKER = "GC=F"
YAHOO_GOLD_ENCODED = "GC%3DF"
PRICE_DECIMALS = 3

YAHOO_CHART_HOSTS = (
    "https://query1.finance.yahoo.com",
    "https://query2.finance.yahoo.com",
)
DEFAULT_HTTP_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; GoldFilterPriorityPriceSync/1.0)",
    "Accept": "application/json",
}

# Post-17:00 America/New_York background scheduler slots (minutes from 00:00 ET)
AUTO_PRICE_SYNC_SLOTS_ET: Tuple[Tuple[int, int, str], ...] = (
    (17, 5, "17:05"),
    (17, 20, "17:20"),
    (18, 0, "18:00"),
)


def _atomic_write_json(target_path: Path, payload: Dict[str, Any]) -> None:
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_name: Optional[str] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(target_path.parent),
            prefix=f".{target_path.name}.",
            suffix=".tmp",
            delete=False,
        ) as tf:
            tmp_name = tf.name
            json.dump(payload, tf, ensure_ascii=False, indent=2)
            tf.flush()
            os.fsync(tf.fileno())
        os.replace(tmp_name, target_path)
    except Exception:
        if tmp_name and os.path.exists(tmp_name):
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
        raise


def _iso_week_key(d: datetime.date) -> Tuple[int, int]:
    iso_y, iso_w, _ = d.isocalendar()
    return (iso_y, iso_w)


def good_friday_for_year(year: int) -> datetime.date:
    """Exact Gregorian Easter Sunday minus 2 days (Good Friday, CME/COMEX full closure)."""
    a = year % 19
    b = year // 100
    c = year % 100
    d = b // 4
    e = b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i = c // 4
    k = c % 4
    l_val = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_val) // 451
    month = (h + l_val - 7 * m + 114) // 31
    day = ((h + l_val - 7 * m + 114) % 31) + 1
    easter_sunday = datetime.date(year, month, day)
    return easter_sunday - datetime.timedelta(days=2)


def is_cme_gold_full_holiday(d: datetime.date) -> bool:
    """
    Return True for weekdays when CME Globex / COMEX Gold (`GC=F`) has a full 24-hour market closure
    with zero trading bars (New Year's Day Jan 1, Good Friday, Christmas Day Dec 25).
    """
    if d.weekday() >= 5:
        return False
    if d.month == 1 and d.day == 1:
        return True
    if d.month == 12 and d.day == 25:
        return True
    if d == good_friday_for_year(d.year):
        return True
    return False


def resolve_1700_ny_settled_cutoff(
    now_utc: Optional[datetime.datetime] = None,
) -> datetime.date:
    """
    A `17:00 America/New_York` daily session `D` is eligible for final settlement once
    New York clock reaches `D 17:05 ET` (5-minute buffer after the 17:00 ET close).
    Before `17:05 ET`, the latest eligible settled session date is `D - 1 day`.
    """
    dt_utc = now_utc or datetime.datetime.now(datetime.timezone.utc)
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=datetime.timezone.utc)
    ny_now = dt_utc.astimezone(NY_TZ)
    if (ny_now.hour, ny_now.minute) >= (17, 5):
        return ny_now.date()
    return ny_now.date() - datetime.timedelta(days=1)


def _fetch_yahoo_chart_json(
    query_params: str,
    timeout_sec: float = 20.0,
    http_get_fn: Optional[Callable[[str, float], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    last_err: Optional[Exception] = None
    for host in YAHOO_CHART_HOSTS:
        url = f"{host}/v8/finance/chart/{YAHOO_GOLD_ENCODED}?{query_params}"
        try:
            if http_get_fn is not None:
                payload = http_get_fn(url, timeout_sec)
                if isinstance(payload, dict):
                    return payload
            else:
                with httpx.Client(timeout=timeout_sec, follow_redirects=True, headers=DEFAULT_HTTP_HEADERS) as client:
                    resp = client.get(url)
                    resp.raise_for_status()
                    payload = resp.json()
                    if isinstance(payload, dict):
                        return payload
        except Exception as exc:
            last_err = exc
            continue
    raise RuntimeError(f"خطا در دریافت کندل‌های Yahoo Finance ({YAHOO_GOLD_TICKER}): {last_err}")


def parse_yahoo_1h_payload_to_1700_ny_closes(
    payload: Dict[str, Any],
    price_decimals: int = PRICE_DECIMALS,
) -> Dict[datetime.date, float]:
    """
    Aggregate Yahoo Finance `1h` chart JSON into `17:00 America/New_York -> 17:00 America/New_York`
    session closes (`s_date = dt_ny.date() if dt_ny.hour < 17 else dt_ny.date() + 1 day`).
    Automatically captures both regular `17:00 ET` closes (`16:00 ET` bar) and early holiday
    session closes (such as Dec 24 `13:00/13:45 EST`).
    """
    results = ((payload or {}).get("chart") or {}).get("result") or []
    if not results:
        return {}
    res0 = results[0] or {}
    timestamps = res0.get("timestamp") or []
    quotes = ((res0.get("indicators") or {}).get("quote") or [{}])[0] or {}
    closes = quotes.get("close") or []

    by_session: Dict[datetime.date, List[Tuple[int, float]]] = {}
    for idx, ts in enumerate(timestamps):
        if ts is None or idx >= len(closes):
            continue
        c_raw = closes[idx]
        if c_raw is None:
            continue
        try:
            c_val = float(c_raw)
        except (TypeError, ValueError):
            continue
        if math.isnan(c_val) or math.isinf(c_val) or c_val <= 0.0:
            continue

        dt_ny = datetime.datetime.fromtimestamp(int(ts), tz=datetime.timezone.utc).astimezone(NY_TZ)
        s_date = dt_ny.date() if dt_ny.hour < 17 else (dt_ny.date() + datetime.timedelta(days=1))
        if s_date.weekday() >= 5:
            continue
        by_session.setdefault(s_date, []).append((int(ts), c_val))

    out: Dict[datetime.date, float] = {}
    for s_date, bars in sorted(by_session.items()):
        bars.sort(key=lambda item: item[0])
        out[s_date] = round(float(bars[-1][1]), price_decimals)
    return out


def _parse_yahoo_1d_fallback_closes(
    payload: Dict[str, Any],
    price_decimals: int = PRICE_DECIMALS,
) -> Dict[datetime.date, float]:
    results = ((payload or {}).get("chart") or {}).get("result") or []
    if not results:
        return {}
    res0 = results[0] or {}
    timestamps = res0.get("timestamp") or []
    quotes = ((res0.get("indicators") or {}).get("quote") or [{}])[0] or {}
    closes = quotes.get("close") or []

    out: Dict[datetime.date, float] = {}
    for idx, ts in enumerate(timestamps):
        if ts is None or idx >= len(closes) or closes[idx] is None:
            continue
        try:
            c_val = float(closes[idx])
        except (TypeError, ValueError):
            continue
        if math.isnan(c_val) or math.isinf(c_val) or c_val <= 0.0:
            continue
        d_ny = datetime.datetime.fromtimestamp(int(ts), tz=datetime.timezone.utc).astimezone(NY_TZ).date()
        if d_ny.weekday() < 5:
            out[d_ny] = round(c_val, price_decimals)
    return out


def fetch_gcf_1700_ny_session_closes(
    from_date: datetime.date,
    now_utc: Optional[datetime.datetime] = None,
    timeout_sec: float = 20.0,
    http_get_fn: Optional[Callable[[str, float], Dict[str, Any]]] = None,
) -> Dict[datetime.date, float]:
    """
    Fetch `GC=F` session closes from `from_date` up to `now_utc`.
    Uses `1h` bars (`17:00 America/New_York` session boundary) for the recent 60-day window,
    with `1d` chart fallback only if `from_date` is more than 58 days in the past.
    """
    dt_utc = now_utc or datetime.datetime.now(datetime.timezone.utc)
    if dt_utc.tzinfo is None:
        dt_utc = dt_utc.replace(tzinfo=datetime.timezone.utc)
    ny_today = dt_utc.astimezone(NY_TZ).date()
    age_days = max(7, (ny_today - from_date).days + 6)

    merged: Dict[datetime.date, float] = {}
    if age_days > 58:
        p1 = int(
            datetime.datetime(
                from_date.year, from_date.month, from_date.day, 0, 0, 0, tzinfo=datetime.timezone.utc
            ).timestamp()
        ) - 86400 * 3
        p2 = int(dt_utc.timestamp()) + 3600
        daily_payload = _fetch_yahoo_chart_json(
            f"interval=1d&period1={p1}&period2={p2}",
            timeout_sec=timeout_sec,
            http_get_fn=http_get_fn,
        )
        merged.update(_parse_yahoo_1d_fallback_closes(daily_payload, PRICE_DECIMALS))

    hourly_range_days = min(age_days, 60)
    hourly_payload = _fetch_yahoo_chart_json(
        f"interval=1h&range={hourly_range_days}d",
        timeout_sec=timeout_sec,
        http_get_fn=http_get_fn,
    )
    # 1h 17:00 NY sessions always take precedence over 1d fallback
    merged.update(parse_yahoo_1h_payload_to_1700_ny_closes(hourly_payload, PRICE_DECIMALS))
    return merged


def preserve_settled_prices_across_sheet_sync(
    existing_parquet_path: Path,
    sheet_raw_rows: List[List[str]],
) -> Tuple[List[List[str]], int]:
    """
    Prevent a stale Google Sheet sync (e.g. sheet stopped updating at `2026-12-17` while local
    `/app/data/datasets/gold.parquet` has settled `2026-12-18..2026-12-24` via `GC=F 17:00 NY`)
    from downgrading already-settled daily candles back to `PENDING` or re-inserting pruned
    zero-candle full-market holidays.
    """
    if not existing_parquet_path.exists() or not sheet_raw_rows or len(sheet_raw_rows) < 2:
        return sheet_raw_rows, 0

    try:
        tbl = pq.read_table(
            existing_parquet_path,
            columns=["is_daily", "norm_date", "actual_dir_norm", "s03", "s89", "s90", "s91", "s92", "s93"],
        )
    except Exception:
        return sheet_raw_rows, 0

    is_daily_col = tbl["is_daily"].to_pylist()
    nd_col = tbl["norm_date"].to_pylist()
    act_col = tbl["actual_dir_norm"].to_pylist()
    s03_col = tbl["s03"].to_pylist()
    s89_col = tbl["s89"].to_pylist()
    s90_col = tbl["s90"].to_pylist()
    s91_col = tbl["s91"].to_pylist()
    s92_col = tbl["s92"].to_pylist()
    s93_col = tbl["s93"].to_pylist()

    local_settled_by_date: Dict[str, Tuple[str, str, str, str, str, str]] = {}
    local_daily_dates: Set[str] = set()
    max_local_settled_date = ""

    for idx in range(tbl.num_rows):
        if not is_daily_col[idx]:
            continue
        nd = str(nd_col[idx] or "").strip()
        if not nd:
            continue
        local_daily_dates.add(nd)
        act = str(act_col[idx] or "").strip().upper()
        if act in ("UP", "DOWN"):
            local_settled_by_date[nd] = (
                str(s03_col[idx] or ""),
                str(s89_col[idx] or ""),
                str(s90_col[idx] or ""),
                str(s91_col[idx] or ""),
                str(s92_col[idx] or ""),
                str(s93_col[idx] or ""),
            )
            if nd > max_local_settled_date:
                max_local_settled_date = nd

    if not local_settled_by_date:
        return sheet_raw_rows, 0

    preserved_count = 0
    out_rows: List[List[str]] = [list(sheet_raw_rows[0])]
    pruned_weeks: Set[Tuple[int, int]] = set()
    staged_data_rows: List[List[str]] = []

    for raw_r in sheet_raw_rows[1:]:
        row_copy = [str(c).strip() if c is not None else "" for c in raw_r[:94]]
        if len(row_copy) < 94:
            row_copy.extend([""] * (94 - len(row_copy)))
        day_tag = row_copy[0].strip().upper()
        is_daily = day_tag not in ("WEEKLY", "MONTHLY", "")
        if is_daily:
            nd = normalize_date_str(row_copy[20], row_copy[1])
            sheet_dir = row_copy[92].strip().upper()
            if nd and sheet_dir not in ("UP", "DOWN"):
                if nd in local_settled_by_date:
                    s03_v, s89_v, s90_v, s91_v, s92_v, s93_v = local_settled_by_date[nd]
                    if s03_v and not row_copy[2].strip():
                        row_copy[2] = s03_v
                    row_copy[88] = s89_v
                    row_copy[89] = s90_v
                    row_copy[90] = s91_v
                    row_copy[91] = s92_v
                    row_copy[92] = s93_v
                    preserved_count += 1
                elif nd not in local_daily_dates:
                    try:
                        d_obj = datetime.date.fromisoformat(nd)
                        if is_cme_gold_full_holiday(d_obj) and (
                            not max_local_settled_date or nd <= max_local_settled_date or d_obj <= datetime.datetime.now(NY_TZ).date()
                        ):
                            pruned_weeks.add(_iso_week_key(d_obj))
                            continue
                    except ValueError:
                        pass
        staged_data_rows.append(row_copy)

    if pruned_weeks:
        last_wk: Optional[Tuple[int, int]] = None
        for idx, r_item in enumerate(staged_data_rows):
            tag = r_item[0].strip().upper()
            if tag not in ("WEEKLY", "MONTHLY", ""):
                nd = normalize_date_str(r_item[20], r_item[1])
                if nd:
                    last_wk = _iso_week_key(datetime.date.fromisoformat(nd))
            elif tag == "WEEKLY":
                w_nd = normalize_date_str(r_item[20], r_item[1])
                wk = _iso_week_key(datetime.date.fromisoformat(w_nd)) if w_nd else last_wk
                if wk in pruned_weeks:
                    seq_keep = r_item[19]
                    blank_w = [""] * 94
                    blank_w[0] = "WEEKLY"
                    blank_w[19] = seq_keep
                    staged_data_rows[idx] = blank_w

    out_rows.extend(staged_data_rows)
    return out_rows, preserved_count


class GoldPriceSyncManager:
    """
    Thread-safe manager that settles `PENDING` Gold candles on `/app/data/datasets/gold.parquet`
    using Yahoo Finance `GC=F` `17:00 America/New_York` session closes and persists telemetry to
    `/app/data/price_sync_status.json`.
    """

    def __init__(
        self,
        data_dir: Path,
        parquet_path_resolver: Callable[[str], Path],
        on_dataset_updated: Optional[Callable[[str, Path], None]] = None,
        fetch_closes_fn: Optional[Callable[..., Dict[datetime.date, float]]] = None,
    ) -> None:
        self.data_dir = data_dir
        self.status_file = self.data_dir / "price_sync_status.json"
        self._parquet_path_resolver = parquet_path_resolver
        self._on_dataset_updated = on_dataset_updated
        self._fetch_closes_fn = fetch_closes_fn or fetch_gcf_1700_ny_session_closes
        self._lock = threading.RLock()

    def _load_status_raw(self) -> Dict[str, Any]:
        if not self.status_file.exists():
            return {}
        try:
            with open(self.status_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except Exception:
            return {}

    def _inspect_parquet_dates(self, parquet_path: Path) -> Dict[str, Any]:
        if not parquet_path.exists():
            return {
                "settled_rows": 0,
                "pending_rows": 0,
                "last_settled_date": None,
                "last_settled_close": None,
                "first_pending_date": None,
                "weekly_settled_rows": 0,
                "last_settled_week": None,
                "first_pending_week": None,
            }
        tbl = pq.read_table(
            parquet_path,
            columns=["is_daily", "is_weekly", "norm_date", "actual_dir_norm", "s90"],
        )
        is_d = tbl["is_daily"].to_pylist()
        is_w = tbl["is_weekly"].to_pylist()
        nds = tbl["norm_date"].to_pylist()
        acts = tbl["actual_dir_norm"].to_pylist()
        closes = tbl["s90"].to_pylist()

        settled_rows = 0
        pending_rows = 0
        last_settled_date: Optional[str] = None
        last_settled_close: Optional[float] = None
        first_pending_date: Optional[str] = None

        weekly_settled_rows = 0
        last_settled_week: Optional[str] = None
        first_pending_week: Optional[str] = None

        for i in range(tbl.num_rows):
            nd = str(nds[i] or "").strip()
            act = str(acts[i] or "").strip().upper()
            if is_d[i]:
                if act in ("UP", "DOWN"):
                    settled_rows += 1
                    if nd and (last_settled_date is None or nd >= last_settled_date):
                        last_settled_date = nd
                        cv = clean_numeric_value(str(closes[i] or ""))
                        if cv is not None and cv > 0:
                            last_settled_close = round(float(cv), PRICE_DECIMALS)
                elif act == "PENDING":
                    pending_rows += 1
                    if nd and (first_pending_date is None or nd < first_pending_date):
                        first_pending_date = nd
            elif is_w[i]:
                if act in ("UP", "DOWN"):
                    weekly_settled_rows += 1
                    if nd and (last_settled_week is None or nd >= last_settled_week):
                        last_settled_week = nd
                elif act == "PENDING":
                    if nd and (first_pending_week is None or nd < first_pending_week):
                        first_pending_week = nd

        return {
            "settled_rows": settled_rows,
            "pending_rows": pending_rows,
            "last_settled_date": last_settled_date,
            "last_settled_close": last_settled_close,
            "first_pending_date": first_pending_date,
            "weekly_settled_rows": weekly_settled_rows,
            "last_settled_week": last_settled_week,
            "first_pending_week": first_pending_week,
        }

    def get_status(
        self,
        profile_id: str = "gold",
        now_utc: Optional[datetime.datetime] = None,
    ) -> Dict[str, Any]:
        with self._lock:
            saved = self._load_status_raw()
            pq_path = self._parquet_path_resolver(profile_id)
            snap = self._inspect_parquet_dates(pq_path)
            cutoff_d = resolve_1700_ny_settled_cutoff(now_utc=now_utc)
            first_pend = snap.get("first_pending_date")
            needs_sync = False
            if first_pend:
                try:
                    needs_sync = datetime.date.fromisoformat(first_pend) <= cutoff_d
                except ValueError:
                    needs_sync = False

            return {
                "enabled": True,
                "ticker": YAHOO_GOLD_TICKER,
                "session_rule": "17:00 America/New_York",
                "schedule_slots_et": [s[2] for s in AUTO_PRICE_SYNC_SLOTS_ET],
                "settled_cutoff_date": cutoff_d.isoformat(),
                "up_to_date": not needs_sync,
                "needs_sync": needs_sync,
                "settled_rows": snap["settled_rows"],
                "pending_rows": snap["pending_rows"],
                "last_settled_date": snap["last_settled_date"],
                "last_settled_close": snap["last_settled_close"],
                "first_pending_date": snap["first_pending_date"],
                "weekly_settled_rows": snap["weekly_settled_rows"],
                "last_settled_week": snap["last_settled_week"],
                "first_pending_week": snap["first_pending_week"],
                "last_sync_utc": saved.get("last_sync_utc"),
                "last_sync_et": saved.get("last_sync_et"),
                "last_success_utc": saved.get("last_success_utc"),
                "last_success_et": saved.get("last_success_et"),
                "last_trigger": saved.get("last_trigger"),
                "last_newly_settled_dates": saved.get("last_newly_settled_dates") or [],
                "last_pruned_holiday_dates": saved.get("last_pruned_holiday_dates") or [],
                "last_error": saved.get("last_error"),
            }

    def sync_pending_prices(
        self,
        profile_id: str = "gold",
        now_utc: Optional[datetime.datetime] = None,
        trigger_source: str = "MANUAL",
        force_network: bool = False,
    ) -> Dict[str, Any]:
        """
        Settle all unsettled `PENDING` daily candles `<= settled_cutoff` (17:00 America/New_York)
        on `gold.parquet` and prune confirmed zero-candle full-market holidays `<= today_ny`.
        """
        with self._lock:
            dt_now = now_utc or datetime.datetime.now(datetime.timezone.utc)
            if dt_now.tzinfo is None:
                dt_now = dt_now.replace(tzinfo=datetime.timezone.utc)
            ny_now = dt_now.astimezone(NY_TZ)
            now_iso = dt_now.isoformat()
            now_et_str = f"{ny_now.strftime('%Y-%m-%d %H:%M:%S')} {ny_now.tzname() or 'ET'}"
            ny_today = ny_now.date()
            settled_cutoff = resolve_1700_ny_settled_cutoff(now_utc=dt_now)

            pq_path = self._parquet_path_resolver(profile_id)
            if not pq_path.exists():
                raise FileNotFoundError(f"فایل دیتاست طلا یافت نشد: {pq_path}")

            snap_before = self._inspect_parquet_dates(pq_path)
            first_pend_str = snap_before.get("first_pending_date")
            saved_prev = self._load_status_raw()

            # Check whether any PENDING date is eligible for settlement (`<= settled_cutoff`)
            # or is today's full-market CME holiday (`<= ny_today`).
            has_eligible_pending = False
            first_pend_date: Optional[datetime.date] = None
            if first_pend_str:
                try:
                    first_pend_date = datetime.date.fromisoformat(first_pend_str)
                    has_eligible_pending = (first_pend_date <= settled_cutoff) or (
                        first_pend_date <= ny_today and is_cme_gold_full_holiday(first_pend_date)
                    )
                except ValueError:
                    first_pend_date = None

            if not has_eligible_pending and not force_network:
                status_payload = {
                    **saved_prev,
                    "last_sync_utc": now_iso,
                    "last_sync_et": now_et_str,
                    "last_success_utc": now_iso,
                    "last_success_et": now_et_str,
                    "last_trigger": trigger_source,
                    "last_error": None,
                }
                _atomic_write_json(self.status_file, status_payload)
                cur_status = self.get_status(profile_id=profile_id, now_utc=dt_now)
                return {
                    "ok": True,
                    "updated": False,
                    "newly_settled_count": 0,
                    "newly_settled_dates": [],
                    "newly_settled_rows": [],
                    "pruned_holiday_dates": [],
                    "settled_cutoff_date": settled_cutoff.isoformat(),
                    "message": (
                        f"تمام کندل‌های ۱۷:۰۰ نیویورک تا {snap_before.get('last_settled_date')} از قبل تسویه شده‌اند."
                    ),
                    "price_sync": cur_status,
                }

            fetch_from = first_pend_date or (settled_cutoff - datetime.timedelta(days=10))
            try:
                session_closes = self._fetch_closes_fn(fetch_from, now_utc=dt_now)
            except Exception as exc:
                err_txt = str(exc)
                err_payload = {
                    **saved_prev,
                    "last_sync_utc": now_iso,
                    "last_sync_et": now_et_str,
                    "last_trigger": trigger_source,
                    "last_error": err_txt,
                }
                _atomic_write_json(self.status_file, err_payload)
                raise

            max_candle_date: Optional[datetime.date] = max(session_closes.keys()) if session_closes else None

            # Load exact 94 string columns `s01..s94` from existing Parquet
            tbl = pq.read_table(pq_path, columns=[c.str_col for c in COLUMNS_94])
            cols_py = [tbl[c.str_col].to_pylist() for c in COLUMNS_94]
            num_rows = tbl.num_rows
            header = [c.name for c in COLUMNS_94]

            raw_data_rows: List[List[str]] = []
            for r_i in range(num_rows):
                raw_data_rows.append([str(cols_py[c_i][r_i] or "") for c_i in range(94)])

            running_close: Optional[float] = None
            newly_settled_dates: List[str] = []
            newly_settled_details: List[Dict[str, Any]] = []
            pruned_holiday_dates: List[str] = []
            pruned_holiday_weeks: Set[Tuple[int, int]] = set()
            touched_settled_weeks: Set[Tuple[int, int]] = set()

            staged_rows: List[List[str]] = []
            for row in raw_data_rows:
                day_tag = row[0].strip().upper()
                is_daily = day_tag not in ("WEEKLY", "MONTHLY", "")
                if not is_daily:
                    staged_rows.append(row)
                    continue

                nd = normalize_date_str(row[20], row[1])
                act_dir = row[92].strip().upper()

                # Rule 1: NEVER mutate any already-settled daily row (`UP` / `DOWN`)!
                if act_dir in ("UP", "DOWN"):
                    cv = clean_numeric_value(row[89])
                    if cv is not None and cv > 0:
                        running_close = round(float(cv), PRICE_DECIMALS)
                    staged_rows.append(row)
                    continue

                if not nd:
                    staged_rows.append(row)
                    continue

                try:
                    d_obj = datetime.date.fromisoformat(nd)
                except ValueError:
                    staged_rows.append(row)
                    continue

                # Rule 2: Settle `PENDING` daily candle when `d_obj <= settled_cutoff` and `GC=F` session close exists
                if d_obj <= settled_cutoff and d_obj in session_closes:
                    cl_v = round(float(session_closes[d_obj]), PRICE_DECIMALS)
                    existing_open = clean_numeric_value(row[88])
                    if running_close is not None and running_close > 0:
                        op_v = round(float(running_close), PRICE_DECIMALS)
                    elif existing_open is not None and existing_open > 0:
                        op_v = round(float(existing_open), PRICE_DECIMALS)
                    else:
                        op_v = cl_v

                    ch_v = round(cl_v - op_v, PRICE_DECIMALS)
                    ret_v = round((ch_v / op_v) * 100.0, PRICE_DECIMALS) if op_v > 0 else 0.0
                    dir_v = "UP" if ch_v >= 0.0 else "DOWN"

                    updated_row = list(row)
                    # Populate ONLY price columns (`s03` DAILY PRIC and `s89..s93` Group 7) —
                    # leaving all 88 astrological, Decan, GEO-FIG, and 77/70/147 Gematria columns 100% untouched!
                    updated_row[2] = _fmt_num(ch_v, PRICE_DECIMALS)
                    updated_row[88] = _fmt_num(op_v, PRICE_DECIMALS)
                    updated_row[89] = _fmt_num(cl_v, PRICE_DECIMALS)
                    updated_row[90] = _fmt_num(ch_v, PRICE_DECIMALS)
                    updated_row[91] = _fmt_num(ret_v, PRICE_DECIMALS)
                    updated_row[92] = dir_v

                    running_close = cl_v
                    newly_settled_dates.append(nd)
                    newly_settled_details.append(
                        {
                            "date": nd,
                            "open_price": op_v,
                            "close_price": cl_v,
                            "price_change": ch_v,
                            "return_pct": ret_v,
                            "actual_dir": dir_v,
                        }
                    )
                    touched_settled_weeks.add(_iso_week_key(d_obj))
                    staged_rows.append(updated_row)
                    continue

                # Rule 3: Zero-candle full-market holiday pruning (e.g. 2026-12-25 Christmas Day)
                is_confirmed_zero_candle_holiday = (d_obj not in session_closes) and (
                    (d_obj <= ny_today and is_cme_gold_full_holiday(d_obj))
                    or (max_candle_date is not None and d_obj < max_candle_date and d_obj <= settled_cutoff)
                )
                if is_confirmed_zero_candle_holiday:
                    pruned_holiday_dates.append(nd)
                    pruned_holiday_weeks.add(_iso_week_key(d_obj))
                    continue

                # Future or not-yet-closed trading day remains `PENDING` untouched
                staged_rows.append(row)

            dataset_changed = bool(newly_settled_dates or pruned_holiday_dates)
            ingest_meta: Optional[Dict[str, Any]] = None

            if dataset_changed:
                # Reset WEEKLY template rows ONLY for weeks where a zero-candle holiday was pruned
                # (so `enrich_rows_with_raw_sum_weekly` recomputes exact 4D raw sums & range `DATE_B`),
                # and clear stale empty/pending `w_row[2]` on newly-settled weeks so weekly `DAILY PRIC` populates.
                last_seen_wk: Optional[Tuple[int, int]] = None
                for idx, r_item in enumerate(staged_rows):
                    tag = r_item[0].strip().upper()
                    if tag not in ("WEEKLY", "MONTHLY", ""):
                        nd = normalize_date_str(r_item[20], r_item[1])
                        if nd:
                            last_seen_wk = _iso_week_key(datetime.date.fromisoformat(nd))
                    elif tag == "WEEKLY":
                        w_nd = normalize_date_str(r_item[20], r_item[1])
                        wk: Optional[Tuple[int, int]] = None
                        if w_nd:
                            try:
                                wk = _iso_week_key(datetime.date.fromisoformat(w_nd))
                            except ValueError:
                                wk = None
                        if wk is None:
                            wk = last_seen_wk
                        if wk in pruned_holiday_weeks:
                            seq_keep = r_item[19]
                            blank_w = [""] * 94
                            blank_w[0] = "WEEKLY"
                            blank_w[19] = seq_keep
                            staged_rows[idx] = blank_w
                        elif wk in touched_settled_weeks and r_item[92].strip().upper() not in ("UP", "DOWN"):
                            w_copy = list(r_item)
                            w_copy[2] = ""
                            staged_rows[idx] = w_copy

                ingest_meta = rows_to_parquet(
                    [header, *staged_rows],
                    pq_path,
                    source_label=f"auto_price_sync:{YAHOO_GOLD_TICKER}_1700_NY",
                )
                if self._on_dataset_updated is not None:
                    self._on_dataset_updated(profile_id, pq_path)

            status_payload = {
                "last_sync_utc": now_iso,
                "last_sync_et": now_et_str,
                "last_success_utc": now_iso,
                "last_success_et": now_et_str,
                "last_trigger": trigger_source,
                "last_newly_settled_dates": (
                    newly_settled_dates if dataset_changed else (saved_prev.get("last_newly_settled_dates") or [])
                ),
                "last_pruned_holiday_dates": (
                    pruned_holiday_dates if dataset_changed else (saved_prev.get("last_pruned_holiday_dates") or [])
                ),
                "last_error": None,
            }
            _atomic_write_json(self.status_file, status_payload)
            cur_status = self.get_status(profile_id=profile_id, now_utc=dt_now)

            if dataset_changed:
                parts: List[str] = []
                if newly_settled_dates:
                    parts.append(
                        f"{len(newly_settled_dates)} کندل روزانه ۱۷:۰۰ نیویورک ({newly_settled_dates[0]} تا {newly_settled_dates[-1]}) تسویه شد"
                    )
                if pruned_holiday_dates:
                    parts.append(
                        f"تعطیلی کامل بدون کندل ({', '.join(pruned_holiday_dates)}) حذف و جمع WEEKLY بازمحاسبه شد"
                    )
                msg = " · ".join(parts) + "."
            else:
                msg = (
                    f"بررسی قیمت {YAHOO_GOLD_TICKER} (۱۷:۰۰ NY) انجام شد؛ کندل جدیدی برای تسویه یافت نشد "
                    f"(آخرین تاریخ تسویه‌شده: {cur_status.get('last_settled_date')})."
                )

            return {
                "ok": True,
                "updated": dataset_changed,
                "newly_settled_count": len(newly_settled_dates),
                "newly_settled_dates": newly_settled_dates,
                "newly_settled_rows": newly_settled_details,
                "pruned_holiday_dates": pruned_holiday_dates,
                "settled_cutoff_date": settled_cutoff.isoformat(),
                "ingest_meta": ingest_meta,
                "message": msg,
                "price_sync": cur_status,
            }
