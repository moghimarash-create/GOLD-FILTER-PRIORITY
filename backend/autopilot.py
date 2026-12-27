"""
100% Autonomous Background AutoPilot Scheduler & Daily Position Report Journal for GOLD-FILTER-PRIORITY.

Zero External Coupling · Strict Walk-Forward (`Date < Target` / `Week_End_Date < Target`) ·
Atomic Persistent Storage on `/app/data` (`autopilot_config.json` & `daily_position_reports.json`).
"""
from __future__ import annotations

import asyncio
import datetime
import io
import json
import math
import os
import re
import tempfile
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .engine import DuckDBEngine
from .kalshi_client import (
    DEFAULT_MAX_ASK_CENTS,
    DEFAULT_MAX_SPREAD_CENTS,
    DEFAULT_MIN_ASK_CENTS,
    DEFAULT_MIN_EV_PER_DOLLAR,
    DEFAULT_MIN_NET_EDGE_CENTS,
    DUAL_P1_FALLBACK_MAX_ASK_CENTS,
    DUAL_P1_FALLBACK_MIN_ASK_CENTS,
    DUAL_P2_CANCEL_AFTER_ET,
    DUAL_PULLBACK_BADGE_FA,
    DUAL_PULLBACK_STRATEGY_ID,
    STRATEGY4_BADGE_FA,
    STRATEGY4_ID,
    KalshiTradingManager,
    compute_fee_adjusted_edge_and_kelly,
    compute_kalshi_maker_fee_dollars,
    compute_kalshi_taker_fee_dollars,
    compute_live_p0_board_metrics,
    compute_strategy4_exit_plan,
    evaluate_strike_on_twins,
    extract_ny_settlement_date_and_time,
    is_forbidden_foreign_client_order_id,
    is_gold_series_ticker,
)
from .price_sync import AUTO_PRICE_SYNC_SLOTS_ET, GoldPriceSyncManager
from .smart_narrowing import SmartNarrowingEngine
from .storage import StorageManager

NY_TZ = ZoneInfo("America/New_York")
LOCKED_TONIGHT_TARGET_DATE = "2026-12-22"

CONSENSUS_LEVEL_RANK: Dict[str, int] = {
    "ANY": 0,
    "CONTRARIAN": 0,
    "CAUTIOUS": 1,
    "STRONG": 2,
    "FULL": 3,
}

STATUS_LABELS_FA: Dict[str, str] = {
    "OPEN": "پوزیشن باز (در جریان)",
    "FREEROLL_RUNNER": "اصل سرمایه بازگشته · Runner آزاد تا تسویه ۱۷:۰۰",
    "TP_HIT": "نقدشده با حد سود (Auto-TP ✓)",
    "SETTLED_WIN": "تسویه‌شده ۱۷:۰۰ · برنده ✓",
    "SETTLED_LOSS": "تسویه‌شده ۱۷:۰۰ · بازنده ✕",
    "WAITING_FOR_WINDOW": "در انتظار شروع پنجره ورود روز هدف (ET)",
    "WAITING_FOR_EDGE": "در حال رصد مظنه ATM و پولبک...",
    "WAITING_PULLBACK_ANTI_CHASE": "مسدود ضدتعقیب (Anti-Chase) · منتظر پولبک ≤ ۶۳¢",
    "MARKET_DATA_UNAVAILABLE": "دیتای مظنه زنده کالشی موقتاً در دسترس نیست",
    "SKIPPED_LOW_CONSENSUS": "ردشده (توافق کمتر از حد نصاب)",
    "SKIPPED_NO_EDGE": "ردشده (عدم استرایک معتبر ATM تا پایان پنجره)",
    "SKIPPED_ANTI_CHASE": "ردشده (قفل ضدتعقیب Anti-Chase · عدم پولبک تا ۱۵:۴۵)",
    "T2_SKIPPED_ANTI_CHASE": "قسط دوم ردشده (قفل ضدتعقیب Anti-Chase تا ۱۵:۴۵)",
}

TERMINAL_LOCKED_STATUSES = {
    "OPEN",
    "FREEROLL_RUNNER",
    "TP_HIT",
    "SETTLED_WIN",
    "SETTLED_LOSS",
    "SKIPPED_LOW_CONSENSUS",
    "SKIPPED_NO_EDGE",
    "SKIPPED_ANTI_CHASE",
    "T2_SKIPPED_ANTI_CHASE",
}

CLOSED_POSITION_STATUSES = {"TP_HIT", "SETTLED_WIN", "SETTLED_LOSS"}
EXECUTED_POSITION_STATUSES = {"OPEN", "FREEROLL_RUNNER", "TP_HIT", "SETTLED_WIN", "SETTLED_LOSS"}
SKIPPED_POSITION_STATUSES = {
    "SKIPPED_LOW_CONSENSUS",
    "SKIPPED_NO_EDGE",
    "SKIPPED_ANTI_CHASE",
    "T2_SKIPPED_ANTI_CHASE",
}
WAITING_POSITION_STATUSES = {"WAITING_FOR_EDGE", "WAITING_PULLBACK_ANTI_CHASE"}

DEFAULT_ATR_14D_USD = 38.0
MIN_ATR_14D_USD = 18.0
MAX_ATR_14D_USD = 120.0
MIN_TWO_TRANCHE_BUDGET_USD = 18.0

# Phase 2.5 Native Kalshi P0-Implied-Cent Timing Gate Thresholds
P0_GIFT_BOOST_MIN_CENTS = 18.0
P0_GIFT_BOOST_MAX_CENTS = 38.0
P0_LONDON_PULLBACK_MAX_CENTS = 53.0
P0_COMEX_DIRECT_MAX_CENTS = 60.0
P0_ANTI_CHASE_LOCK_CENTS = 68.0
P0_ANTI_CHASE_UNLOCK_CENTS = 63.0

DEFAULT_AUTOPILOT_CONFIG: Dict[str, Any] = {
    "enabled": False,
    "execution_mode": "DRY_RUN",
    "daily_enabled": True,
    "weekly_enabled": True,
    "daily_chain_id": "ens_ref3_aligned",
    "weekly_chain_id": "weekly_ens_ref3_aligned",
    "entry_window_start_et": "20:00",
    "entry_window_cutoff_et": "15:45",
    "poll_interval_sec": 60,
    "min_consensus_level": "CAUTIOUS",
    "min_net_edge_cents": DEFAULT_MIN_NET_EDGE_CENTS,
    "min_ev_per_dollar": DEFAULT_MIN_EV_PER_DOLLAR,
    "min_ask_cents": DEFAULT_MIN_ASK_CENTS,
    "max_ask_cents": DEFAULT_MAX_ASK_CENTS,
    "max_spread_cents": DEFAULT_MAX_SPREAD_CENTS,
    "max_budget_usd": 50.0,
    "weekly_max_budget_usd": 100.0,
    "consensus_sizing_enabled": True,
    "maker_first_enabled": True,
    "auto_tp_enabled": False,
    "runner_tp_cents": None,
    "auto_sync_sheets": True,
    "auto_price_sync_enabled": True,
    "anchor_two_tranche_enabled": True,
    "tranche1_weight": 0.60,
    "anti_chase_max_atr": 0.60,
    "gift_boost_atr": 0.25,
    "phase2_anchor_migrated": True,
    "dual_pullback_v1_migrated": True,
    "weekly_100_autopilot_migrated": True,
}

_HHMM_RE = re.compile(r"^([01]\d|2[0-3]):([0-5]\d)$")


def _format_leg2_pullback_status_label(lg: Dict[str, Any]) -> str:
    """Format live Leg 2 resting pullback order status (`RESTING @ 45¢ تا 11:30 ET` / `FILLED در پولبک` / `CANCELED 11:30`)."""
    ord_st = str(lg.get("order_status") or "").strip().upper()
    leg_st = str(lg.get("leg_status") or "").strip().upper()
    price_c = int(round(float(lg.get("entry_price_cents") or 45)))
    cancel_et = str(lg.get("cancel_after_et") or DUAL_P2_CANCEL_AFTER_ET).strip() or DUAL_P2_CANCEL_AFTER_ET
    req_cnt = int(lg.get("requested_contracts") or lg.get("raw_contracts") or lg.get("contracts") or 0)
    fill_cnt = int(lg.get("filled_contracts") if lg.get("filled_contracts") is not None else (0 if leg_st == "RESTING" else req_cnt))

    if ord_st == "CANCELED" or leg_st == "CANCELED":
        return f"CANCELED {cancel_et}"
    if ord_st == "PARTIAL" or leg_st == "PARTIAL":
        return f"PARTIAL ({fill_cnt}/{req_cnt}) · RESTING @ {price_c}¢ تا {cancel_et} ET"
    if ord_st == "RESTING" or leg_st == "RESTING":
        return f"RESTING @ {price_c}¢ تا {cancel_et} ET"
    if fill_cnt > 0:
        return f"FILLED در پولبک ({fill_cnt}× @ {price_c}¢)"
    return "FILLED در پولبک"


def _clean_num(val: Any, default: float = 0.0, digits: int = 2) -> float:
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return default
        return round(f, digits)
    except (TypeError, ValueError):
        return default


def _clean_opt_num(val: Any, digits: int = 2) -> Optional[float]:
    if val is None:
        return None
    try:
        f = float(val)
        if math.isnan(f) or math.isinf(f):
            return None
        return round(f, digits)
    except (TypeError, ValueError):
        return None


def _parse_hhmm_minutes(val: str, field_label: str) -> Tuple[str, int]:
    s = str(val or "").strip()
    m = _HHMM_RE.match(s)
    if not m:
        raise ValueError(f"فرمت ساعت '{field_label}' باید به شکل HH:MM (۰۰:۰۰ تا ۲۳:۵۹) باشد.")
    hh, mm = int(m.group(1)), int(m.group(2))
    return f"{hh:02d}:{mm:02d}", hh * 60 + mm


def _is_ny_clock_in_window(
    ny_dt: datetime.datetime,
    start_mins: int,
    cutoff_mins: int,
) -> bool:
    """
    Return True when `ny_dt` falls inside the configured ET entry window:
    - Same-day (`start_mins < cutoff_mins`): Mon–Fri and `start_mins <= now_mins <= cutoff_mins`.
    - Overnight `T-1 -> T` (`start_mins > cutoff_mins`, `start >= 18:00`):
      evening `T-1` leg (`now_mins >= start_mins` on Sun–Thu) or daytime `T` leg (`now_mins <= cutoff_mins` on Mon–Fri).
    """
    now_mins = ny_dt.hour * 60 + ny_dt.minute
    wd = ny_dt.weekday()
    if start_mins < cutoff_mins:
        return (wd < 5) and (start_mins <= now_mins <= cutoff_mins)
    if start_mins > cutoff_mins:
        is_t_minus_1_evening = (wd in (6, 0, 1, 2, 3)) and (now_mins >= start_mins)
        is_t_daytime = (0 <= wd <= 4) and (now_mins <= cutoff_mins)
        return is_t_minus_1_evening or is_t_daytime
    return False


def _format_et_str(dt_utc: datetime.datetime) -> str:
    ny = dt_utc.astimezone(NY_TZ)
    tz_abbr = ny.tzname() or "ET"
    return f"{ny.strftime('%Y-%m-%d %H:%M:%S')} {tz_abbr}"


def _atomic_write_json(target_path: Path, data: Any) -> None:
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
            json.dump(data, tf, ensure_ascii=False, indent=2)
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


class AutoPilotScheduler:
    """
    Zero-Click Background AutoPilot Scheduler & Unified Daily/Weekly Position Journal.
    """

    def __init__(
        self,
        storage: StorageManager,
        engine: DuckDBEngine,
        smart_engine: SmartNarrowingEngine,
        kalshi_manager: KalshiTradingManager,
        sync_profile_fn: Optional[Callable[[str], Dict[str, Any]]] = None,
        price_sync_manager: Optional[GoldPriceSyncManager] = None,
    ) -> None:
        self.storage = storage
        self.engine = engine
        self.smart_engine = smart_engine
        self.kalshi_manager = kalshi_manager
        self.sync_profile_fn = sync_profile_fn
        self.price_sync_manager = price_sync_manager

        self.data_dir = storage.data_dir
        self.config_file = self.data_dir / "autopilot_config.json"
        self.reports_file = self.data_dir / "daily_position_reports.json"
        self.anchors_file = self.data_dir / "daily_anchors.json"

        self._file_lock = threading.RLock()
        self._cycle_thread_lock = threading.RLock()
        self._cycle_async_lock = asyncio.Lock()

        self._bg_task: Optional[asyncio.Task] = None
        self._stop_event: Optional[asyncio.Event] = None
        self._scheduler_running: bool = False

        # Runtime telemetry
        self._last_check_utc: Optional[str] = None
        self._last_check_et: Optional[str] = None
        self._last_cycle_summary: Optional[Dict[str, Any]] = None
        self._last_auto_sync_et_date: Optional[str] = None
        self._executed_price_sync_slots: set[Tuple[str, str]] = set()
        self._last_auto_price_sync_attempt_utc: Optional[datetime.datetime] = None
        self._last_phase2_telemetry: Optional[Dict[str, Any]] = None
        self._recent_events: List[Dict[str, Any]] = []

        # Ensure safe default files exist atomically & perform one-time non-destructive migrations
        self._ensure_initialized()

    def _ensure_initialized(self) -> None:
        with self._file_lock:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            if not self.config_file.exists():
                _atomic_write_json(self.config_file, dict(DEFAULT_AUTOPILOT_CONFIG))
            else:
                try:
                    with open(self.config_file, "r", encoding="utf-8") as f:
                        existing_cfg = json.load(f)
                    if isinstance(existing_cfg, dict):
                        migrated = dict(existing_cfg)
                        cfg_dirty = False
                        if not migrated.get("phase2_anchor_migrated"):
                            old_start = str(migrated.get("entry_window_start_et") or "").strip()
                            if old_start == "08:35":
                                migrated["entry_window_start_et"] = "20:00"
                            migrated["anchor_two_tranche_enabled"] = True
                            migrated.setdefault("tranche1_weight", 0.60)
                            migrated.setdefault("anti_chase_max_atr", 0.60)
                            migrated.setdefault("gift_boost_atr", 0.25)
                            migrated["phase2_anchor_migrated"] = True
                            cfg_dirty = True
                        if not migrated.get("dual_pullback_v1_migrated"):
                            migrated["auto_tp_enabled"] = False
                            migrated["dual_pullback_v1_migrated"] = True
                            cfg_dirty = True
                        if not migrated.get("weekly_100_autopilot_migrated"):
                            migrated["weekly_enabled"] = True
                            migrated["weekly_max_budget_usd"] = 100.0
                            migrated.setdefault("weekly_chain_id", "weekly_ens_ref3_aligned")
                            migrated["auto_price_sync_enabled"] = True
                            migrated["weekly_100_autopilot_migrated"] = True
                            cfg_dirty = True
                        if cfg_dirty:
                            _atomic_write_json(self.config_file, migrated)
                except Exception:
                    pass
            if not self.reports_file.exists():
                _atomic_write_json(self.reports_file, [])
            if not self.anchors_file.exists():
                _atomic_write_json(self.anchors_file, {})

    def _push_event(
        self,
        level: str,
        message: str,
        now_utc: Optional[datetime.datetime] = None,
        timeframe: Optional[str] = None,
        target_date: Optional[str] = None,
        event_ticker: Optional[str] = None,
    ) -> None:
        dt = now_utc or datetime.datetime.now(datetime.timezone.utc)
        entry = {
            "timestamp_utc": dt.isoformat(),
            "timestamp_et": _format_et_str(dt),
            "level": level,
            "timeframe": timeframe,
            "target_date": target_date,
            "event_ticker": event_ticker,
            "message": message,
        }
        with self._file_lock:
            self._recent_events.insert(0, entry)
            if len(self._recent_events) > 60:
                self._recent_events = self._recent_events[:60]

    # ---- Atomic Config Load / Validate / Save ----
    def get_config(self) -> Dict[str, Any]:
        with self._file_lock:
            raw: Dict[str, Any] = {}
            if self.config_file.exists():
                try:
                    with open(self.config_file, "r", encoding="utf-8") as f:
                        loaded = json.load(f)
                    if isinstance(loaded, dict):
                        raw = loaded
                except Exception:
                    raw = {}
            merged = {**DEFAULT_AUTOPILOT_CONFIG, **raw}
            return self._normalize_config_dict(merged, enforce_live_key_check=False)

    def _normalize_config_dict(
        self,
        candidate: Dict[str, Any],
        enforce_live_key_check: bool = True,
    ) -> Dict[str, Any]:
        mode_raw = str(candidate.get("execution_mode") or "DRY_RUN").strip().upper().replace("-", "_")
        if mode_raw not in ("DRY_RUN", "LIVE"):
            raise ValueError("حالت اجرای اتوپایلوت باید 'DRY_RUN' یا 'LIVE' باشد.")

        if enforce_live_key_check and mode_raw == "LIVE":
            k_status = self.kalshi_manager.get_public_status()
            if not k_status.get("connected"):
                raise ValueError(
                    "برای فعال‌سازی حالت واقعی (LIVE) در اتوپایلوت، ابتدا باید کلید معتبر Kalshi API را در تنظیمات حساب متصل کنید."
                )

        start_hm, start_mins = _parse_hhmm_minutes(
            str(candidate.get("entry_window_start_et") or "20:00"),
            "شروع پنجره ورود (ET)",
        )
        cutoff_hm, cutoff_mins = _parse_hhmm_minutes(
            str(candidate.get("entry_window_cutoff_et") or "15:45"),
            "پایان پنجره ورود (ET)",
        )
        if start_mins == cutoff_mins:
            raise ValueError(
                f"ساعت شروع پنجره ورود ({start_hm} ET) و پایان پنجره ({cutoff_hm} ET) نمی‌توانند یکسان باشند."
            )
        if start_mins > cutoff_mins and start_mins < 18 * 60:
            raise ValueError(
                f"برای پنجره شبِ قبل (T-1 → T) ساعت شروع ({start_hm} ET) باید از ۱۸:۰۰ ET به بعد باشد؛ "
                f"برای پنجره همان روز ساعت شروع باید قبل از پایان ({cutoff_hm} ET) باشد."
            )

        min_cons = str(candidate.get("min_consensus_level") or "CAUTIOUS").strip().upper()
        if min_cons not in CONSENSUS_LEVEL_RANK or min_cons == "CONTRARIAN":
            raise ValueError(
                "سطح حداقل توافق معتبر نیست (گزینه‌های مجاز: ANY، CAUTIOUS، STRONG، FULL)."
            )

        try:
            poll_sec = int(candidate.get("poll_interval_sec") or 60)
        except (TypeError, ValueError):
            raise ValueError("بازه بررسی اتوپایلوت (ثانیه) باید عدد صحیح معتبر باشد.")
        if poll_sec < 5 or poll_sec > 3600:
            raise ValueError("بازه بررسی اتوپایلوت باید بین ۵ تا ۳۶۰۰ ثانیه باشد.")

        try:
            min_edge = float(
                candidate.get("min_net_edge_cents")
                if candidate.get("min_net_edge_cents") is not None
                else DEFAULT_MIN_NET_EDGE_CENTS
            )
        except (TypeError, ValueError):
            raise ValueError("حداقل برتری خالص (Min Net Edge ¢) باید عدد معتبر باشد.")
        if math.isnan(min_edge) or math.isinf(min_edge) or min_edge < 0.0 or min_edge > 95.0:
            raise ValueError("حداقل برتری خالص (Min Net Edge ¢) باید بین ۰ تا ۹۵ سنت باشد.")

        try:
            min_ev = float(
                candidate.get("min_ev_per_dollar")
                if candidate.get("min_ev_per_dollar") is not None
                else DEFAULT_MIN_EV_PER_DOLLAR
            )
        except (TypeError, ValueError):
            raise ValueError("حداقل بازده مورد انتظار به ازای دلار (Min EV/$) باید عدد معتبر باشد.")
        if math.isnan(min_ev) or math.isinf(min_ev) or min_ev < 0.0 or min_ev > 10.0:
            raise ValueError("حداقل بازده مورد انتظار به ازای دلار (Min EV/$) باید بین ۰.۰۰ تا ۱۰.۰۰ باشد.")

        try:
            min_ask_c = int(
                candidate.get("min_ask_cents")
                if candidate.get("min_ask_cents") is not None
                else DEFAULT_MIN_ASK_CENTS
            )
            max_ask_c = int(
                candidate.get("max_ask_cents")
                if candidate.get("max_ask_cents") is not None
                else DEFAULT_MAX_ASK_CENTS
            )
            max_spread_c = int(
                candidate.get("max_spread_cents")
                if candidate.get("max_spread_cents") is not None
                else DEFAULT_MAX_SPREAD_CENTS
            )
        except (TypeError, ValueError):
            raise ValueError("محدوده قیمت خرید و اسپرد باید عدد صحیح سنتی باشند.")
        if not (1 <= min_ask_c <= max_ask_c <= 98):
            raise ValueError("بازه قیمت ورود (Ask Clamp) باید بین ۱ تا ۹۸ سنت و min_ask <= max_ask باشد.")
        if not (1 <= max_spread_c <= 50):
            raise ValueError("حداکثر اسپرد مجاز باید بین ۱ تا ۵۰ سنت باشد.")

        raw_runner_tp = candidate.get("runner_tp_cents")
        runner_tp_val: Optional[int] = None
        if raw_runner_tp is not None and str(raw_runner_tp).strip() != "":
            try:
                rtp = int(raw_runner_tp)
            except (TypeError, ValueError):
                raise ValueError("حد سود اختیاری پله سوم (Runner TP) باید عدد صحیح بین ۹۰ تا ۹۸ سنت باشد.")
            if rtp > 0:
                if not (90 <= rtp <= 98):
                    raise ValueError("حد سود اختیاری پله سوم (Runner TP) باید بین ۹۰ تا ۹۸ سنت باشد.")
                runner_tp_val = rtp

        try:
            max_budget = float(
                candidate.get("max_budget_usd")
                if candidate.get("max_budget_usd") is not None
                else 50.0
            )
        except (TypeError, ValueError):
            raise ValueError("سقف بودجه دلاری سبد روزانه باید عدد معتبر باشد.")
        if math.isnan(max_budget) or math.isinf(max_budget) or max_budget < 1.0 or max_budget > 100000.0:
            raise ValueError("سقف بودجه دلاری سبد روزانه باید حداقل ۱ دلار باشد.")

        try:
            weekly_max_budget = float(
                candidate.get("weekly_max_budget_usd")
                if candidate.get("weekly_max_budget_usd") is not None
                else 100.0
            )
        except (TypeError, ValueError):
            raise ValueError("سقف بودجه دلاری سبد هفتگی (KXGOLDW) باید عدد معتبر باشد.")
        if (
            math.isnan(weekly_max_budget)
            or math.isinf(weekly_max_budget)
            or weekly_max_budget < 1.0
            or weekly_max_budget > 100000.0
        ):
            raise ValueError("سقف بودجه دلاری سبد هفتگی (KXGOLDW) باید حداقل ۱ دلار باشد.")

        try:
            t1_weight = float(
                candidate.get("tranche1_weight")
                if candidate.get("tranche1_weight") is not None
                else 0.60
            )
        except (TypeError, ValueError):
            raise ValueError("وزن قسط اول (tranche1_weight) باید عدد بین ۰.۱۰ تا ۰.۹۰ باشد.")
        if math.isnan(t1_weight) or math.isinf(t1_weight) or not (0.10 <= t1_weight <= 0.90):
            raise ValueError("وزن قسط اول (tranche1_weight) باید بین ۰.۱۰ تا ۰.۹۰ باشد.")

        try:
            anti_chase_atr = float(
                candidate.get("anti_chase_max_atr")
                if candidate.get("anti_chase_max_atr") is not None
                else 0.60
            )
        except (TypeError, ValueError):
            raise ValueError("آستانه ضدتعقیب (anti_chase_max_atr) باید عدد معتبر باشد.")
        if math.isnan(anti_chase_atr) or math.isinf(anti_chase_atr) or not (0.10 <= anti_chase_atr <= 5.0):
            raise ValueError("آستانه ضدتعقیب (anti_chase_max_atr) باید بین ۰.۱۰ تا ۵.۰۰ ATR باشد.")

        try:
            gift_atr = float(
                candidate.get("gift_boost_atr")
                if candidate.get("gift_boost_atr") is not None
                else 0.25
            )
        except (TypeError, ValueError):
            raise ValueError("آستانه جهش هدیه (gift_boost_atr) باید عدد معتبر باشد.")
        if math.isnan(gift_atr) or math.isinf(gift_atr) or not (0.05 <= gift_atr <= 3.0):
            raise ValueError("آستانه جهش هدیه (gift_boost_atr) باید بین ۰.۰۵ تا ۳.۰۰ ATR باشد.")

        daily_cid = str(candidate.get("daily_chain_id") or "ens_ref3_aligned").strip() or "ens_ref3_aligned"
        weekly_cid = (
            str(candidate.get("weekly_chain_id") or "weekly_ens_ref3_aligned").strip()
            or "weekly_ens_ref3_aligned"
        )
        cs_flag = bool(
            candidate["consensus_sizing_enabled"]
            if candidate.get("consensus_sizing_enabled") is not None
            else candidate.get("smart_sizing_enabled", True)
        )

        return {
            "enabled": bool(candidate.get("enabled", False)),
            "execution_mode": mode_raw,
            "daily_enabled": bool(candidate.get("daily_enabled", True)),
            "weekly_enabled": bool(candidate.get("weekly_enabled", True)),
            "daily_chain_id": daily_cid,
            "weekly_chain_id": weekly_cid,
            "entry_window_start_et": start_hm,
            "entry_window_cutoff_et": cutoff_hm,
            "poll_interval_sec": poll_sec,
            "min_consensus_level": min_cons,
            "min_net_edge_cents": round(min_edge, 2),
            "min_ev_per_dollar": round(min_ev, 4),
            "min_ask_cents": min_ask_c,
            "max_ask_cents": max_ask_c,
            "max_spread_cents": max_spread_c,
            "max_budget_usd": round(max_budget, 2),
            "weekly_max_budget_usd": round(weekly_max_budget, 2),
            "consensus_sizing_enabled": cs_flag,
            "maker_first_enabled": bool(candidate.get("maker_first_enabled", True)),
            "auto_tp_enabled": bool(candidate.get("auto_tp_enabled", False)),
            "runner_tp_cents": runner_tp_val,
            "auto_sync_sheets": bool(candidate.get("auto_sync_sheets", True)),
            "auto_price_sync_enabled": bool(candidate.get("auto_price_sync_enabled", True)),
            "anchor_two_tranche_enabled": bool(candidate.get("anchor_two_tranche_enabled", True)),
            "tranche1_weight": round(t1_weight, 4),
            "anti_chase_max_atr": round(anti_chase_atr, 4),
            "gift_boost_atr": round(gift_atr, 4),
            "phase2_anchor_migrated": bool(candidate.get("phase2_anchor_migrated", True)),
            "dual_pullback_v1_migrated": bool(candidate.get("dual_pullback_v1_migrated", True)),
            "weekly_100_autopilot_migrated": bool(candidate.get("weekly_100_autopilot_migrated", True)),
        }

    def save_config(self, updates: Dict[str, Any]) -> Dict[str, Any]:
        with self._file_lock:
            current = self.get_config()
            patch = dict(updates)
            if "smart_sizing_enabled" in patch and patch.get("consensus_sizing_enabled") is None:
                patch["consensus_sizing_enabled"] = patch["smart_sizing_enabled"]
            merged = {
                **current,
                **{k: v for k, v in patch.items() if v is not None or k == "runner_tp_cents"},
                "phase2_anchor_migrated": True,
                "dual_pullback_v1_migrated": True,
                "weekly_100_autopilot_migrated": True,
            }
            validated = self._normalize_config_dict(merged, enforce_live_key_check=True)
            _atomic_write_json(self.config_file, validated)
            state_txt = (
                f"روشن ({validated['execution_mode']})"
                if validated["enabled"]
                else "خاموش"
            )
            _, s_m = _parse_hhmm_minutes(validated["entry_window_start_et"], "start")
            _, c_m = _parse_hhmm_minutes(validated["entry_window_cutoff_et"], "cutoff")
            win_lbl = (
                f"{validated['entry_window_start_et']} (T-1) تا {validated['entry_window_cutoff_et']} (T) ET"
                if s_m > c_m
                else f"{validated['entry_window_start_et']} تا {validated['entry_window_cutoff_et']} ET"
            )
            self._push_event(
                "INFO",
                f"تنظیمات اتوپایلوت ذخیره شد · وضعیت: {state_txt} · پنجره ورود: {win_lbl}.",
            )
            return validated

    # ---- Atomic Reports Journal & Daily Anchors (`daily_anchors.json`) Load / Save ----
    def _load_reports(self) -> List[Dict[str, Any]]:
        with self._file_lock:
            if not self.reports_file.exists():
                return []
            try:
                with open(self.reports_file, "r", encoding="utf-8") as f:
                    items = json.load(f)
                return items if isinstance(items, list) else []
            except Exception:
                return []

    def _save_reports(self, items: List[Dict[str, Any]]) -> None:
        with self._file_lock:
            _atomic_write_json(self.reports_file, items)

    def _load_anchors(self) -> Dict[str, Dict[str, Any]]:
        with self._file_lock:
            if not self.anchors_file.exists():
                return {}
            try:
                with open(self.anchors_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                return data if isinstance(data, dict) else {}
            except Exception:
                return {}

    def _save_anchors(self, anchors: Dict[str, Dict[str, Any]]) -> None:
        with self._file_lock:
            _atomic_write_json(self.anchors_file, anchors)

    def compute_atr_14d(
        self,
        profile_id: str,
        pq_path: Path,
        target_date: Optional[str] = None,
    ) -> float:
        """
        Compute 14-day Gold ATR (`atr_14d`) as the mean of `abs(daily_price_change)` across
        the last 14 settled daily rows strictly before `target_date` from the local Parquet dataset.
        Clamped strictly to `[18.0, 120.0]` USD with safe default `38.0` USD (never divides by zero).
        """
        try:
            idx = self.smart_engine._get_indexed(profile_id, pq_path, timeframe="daily")
            chg_col = idx.num_by_col.get(91, [None] * idx.total_daily)
            valid_abs_changes: List[float] = []
            clean_target = (target_date or "").strip()

            for s_bit, pos in enumerate(idx.settled_positions):
                d_str = idx.settled_dates[s_bit]
                if clean_target and d_str >= clean_target:
                    continue
                raw_chg = chg_col[pos]
                if raw_chg is None:
                    op_v = idx.settled_opens[s_bit]
                    cl_v = idx.settled_closes[s_bit]
                    if op_v is not None and cl_v is not None:
                        raw_chg = float(cl_v) - float(op_v)
                if raw_chg is None:
                    continue
                f_chg = float(raw_chg)
                if math.isnan(f_chg) or math.isinf(f_chg):
                    continue
                valid_abs_changes.append(abs(f_chg))

            tail_14 = valid_abs_changes[-14:]
            if not tail_14:
                return DEFAULT_ATR_14D_USD
            raw_mean = sum(tail_14) / float(len(tail_14))
            if math.isnan(raw_mean) or math.isinf(raw_mean) or raw_mean <= 0.0:
                return DEFAULT_ATR_14D_USD
            return round(max(MIN_ATR_14D_USD, min(MAX_ATR_14D_USD, raw_mean)), 2)
        except Exception:
            return DEFAULT_ATR_14D_USD

    compute_live_p0_board_metrics = staticmethod(compute_live_p0_board_metrics)

    def _resolve_or_lock_daily_anchor_p0(
        self,
        *,
        target_date: str,
        event_ticker: str,
        series_ticker: str,
        dt_now: datetime.datetime,
        live_markets: Optional[List[Dict[str, Any]]] = None,
        live_implied_spot: Optional[float] = None,
        predicted_dir: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Phase 2 / 2.5 Daily Anchor `$P_0$` + `anchor_ticker` Lock (`/app/data/daily_anchors.json`):
          - Once `T-1 18:05 ET` passes for `target_date`, captures the gold reference price /
            50¢ strike crossing (`anchor_price_p0`) AND nearest directional `T`-strike
            (`anchor_ticker`, `anchor_strike_val`, `anchor_initial_ask_cents`) once in
            `/app/data/daily_anchors.json` and reuses that fixed `$P_0$` on all subsequent ticks.
          - If a legacy/existing anchor record lacks `anchor_ticker`, automatically binds the nearest
            `T`-strike to `anchor_price_p0` without altering `anchor_price_p0`.
          - On mid-session / mid-day boot (`> T-1 18:30 ET`) when no prior `$P_0$` exists for `target_date`,
            first queries `T-1 18:00 ET` session opening price with a strict 3-second timeout, and on
            unavailability falls back without crashing to current implied ATM with label `FALLBACK_LIVE_ATM`.
        """
        clean_date = (target_date or "").strip()
        if not clean_date:
            return None

        def _extract_anchor_strike_binding(ref_p0_val: float) -> Dict[str, Any]:
            if not live_markets or ref_p0_val <= 0:
                return {}
            m_info = compute_live_p0_board_metrics(
                live_markets,
                predicted_dir=predicted_dir or "UP",
                anchor_price_p0=ref_p0_val,
            )
            out_bind: Dict[str, Any] = {}
            if m_info.get("anchor_ticker"):
                out_bind["anchor_ticker"] = m_info["anchor_ticker"]
            if m_info.get("anchor_strike_val") is not None:
                out_bind["anchor_strike_val"] = m_info["anchor_strike_val"]
            if predicted_dir and m_info.get("anchor_dir_ask_cents") is not None:
                out_bind["anchor_initial_ask_cents"] = m_info["anchor_dir_ask_cents"]
            elif m_info.get("anchor_dir_ask_cents") is not None:
                out_bind.setdefault("anchor_initial_ask_cents", m_info["anchor_dir_ask_cents"])
            return out_bind

        with self._file_lock:
            anchors = self._load_anchors()
            existing = anchors.get(clean_date)
            if isinstance(existing, dict):
                ex_p0 = _clean_opt_num(existing.get("anchor_price_p0"), 2)
                if ex_p0 is not None and ex_p0 > 0:
                    need_tkr = not existing.get("anchor_ticker")
                    need_ask = existing.get("anchor_initial_ask_cents") is None and bool(predicted_dir)
                    if (need_tkr or need_ask) and live_markets:
                        bind_patch = _extract_anchor_strike_binding(ex_p0)
                        updated = False
                        if need_tkr and bind_patch.get("anchor_ticker"):
                            existing["anchor_ticker"] = bind_patch["anchor_ticker"]
                            existing["anchor_strike_val"] = bind_patch.get("anchor_strike_val")
                            updated = True
                        if existing.get("anchor_initial_ask_cents") is None and bind_patch.get("anchor_initial_ask_cents") is not None:
                            existing["anchor_initial_ask_cents"] = bind_patch["anchor_initial_ask_cents"]
                            updated = True
                        if updated:
                            anchors[clean_date] = existing
                            self._save_anchors(anchors)
                    return existing

        spot_est = _clean_opt_num(live_implied_spot, 2)
        if (spot_est is None or spot_est <= 0) and live_markets:
            tradable = [m for m in live_markets if m.get("is_tradable", True)]
            spot_est = _clean_opt_num(
                self.kalshi_manager._estimate_implied_spot_from_markets(tradable or live_markets),
                2,
            )

        try:
            t_date_obj = datetime.date.fromisoformat(clean_date)
        except ValueError:
            return None

        t_minus_1 = t_date_obj - datetime.timedelta(days=1)
        anchor_1805_et = datetime.datetime(
            t_minus_1.year, t_minus_1.month, t_minus_1.day, 18, 5, 0, tzinfo=NY_TZ
        )
        early_live_1830_et = datetime.datetime(
            t_minus_1.year, t_minus_1.month, t_minus_1.day, 18, 30, 0, tzinfo=NY_TZ
        )
        now_et_dt = dt_now.astimezone(NY_TZ)

        # Before T-1 18:05 ET: do not lock daily_anchors.json yet
        if now_et_dt < anchor_1805_et:
            if spot_est is not None and spot_est > 0:
                preview_bind = _extract_anchor_strike_binding(spot_est)
                return {
                    "target_date": clean_date,
                    "event_ticker": event_ticker,
                    "series_ticker": series_ticker,
                    "anchor_price_p0": spot_est,
                    "anchor_ticker": preview_bind.get("anchor_ticker"),
                    "anchor_strike_val": preview_bind.get("anchor_strike_val"),
                    "anchor_initial_ask_cents": preview_bind.get("anchor_initial_ask_cents"),
                    "anchor_source": "PRE_1805_PREVIEW",
                    "locked": False,
                    "captured_at_utc": dt_now.isoformat(),
                    "captured_at_et": _format_et_str(dt_now),
                }
            return None

        chosen_p0: Optional[float] = None
        chosen_source = "LIVE_1805_ATM"

        if now_et_dt <= early_live_1830_et:
            if spot_est is not None and spot_est > 0:
                chosen_p0 = spot_est
                chosen_source = "LIVE_1805_ATM"
        else:
            # Mid-session / mid-day boot with no prior P0: try 3-second T-1 18:00 ET open recovery first
            recovered = self.kalshi_manager.fetch_event_session_open_implied_spot(
                series_ticker=series_ticker,
                event_ticker=event_ticker,
                target_date=clean_date,
                markets=live_markets,
                timeout_sec=3.0,
            )
            rec_clean = _clean_opt_num(recovered, 2)
            if rec_clean is not None and rec_clean > 0:
                chosen_p0 = rec_clean
                chosen_source = "T1_1800_SESSION_OPEN"
            elif spot_est is not None and spot_est > 0:
                chosen_p0 = spot_est
                chosen_source = "FALLBACK_LIVE_ATM"

        if chosen_p0 is None or chosen_p0 <= 0:
            return None

        p0_rounded = round(float(chosen_p0), 2)
        strike_bind = _extract_anchor_strike_binding(p0_rounded)
        entry: Dict[str, Any] = {
            "target_date": clean_date,
            "event_ticker": event_ticker,
            "series_ticker": series_ticker,
            "anchor_price_p0": p0_rounded,
            "anchor_ticker": strike_bind.get("anchor_ticker"),
            "anchor_strike_val": strike_bind.get("anchor_strike_val"),
            "anchor_initial_ask_cents": strike_bind.get("anchor_initial_ask_cents"),
            "anchor_source": chosen_source,
            "locked": True,
            "captured_at_utc": dt_now.isoformat(),
            "captured_at_et": _format_et_str(dt_now),
        }
        with self._file_lock:
            anchors_latest = self._load_anchors()
            already = anchors_latest.get(clean_date)
            if isinstance(already, dict) and (_clean_opt_num(already.get("anchor_price_p0"), 2) or 0) > 0:
                return already
            anchors_latest[clean_date] = entry
            self._save_anchors(anchors_latest)

        tkr_note = f" · استرایک لنگر: {entry['anchor_ticker']}" if entry.get("anchor_ticker") else ""
        self._push_event(
            "INFO",
            f"لنگر مرجع روزانه P₀ برای {clean_date} ({event_ticker}) روی ${entry['anchor_price_p0']:,.2f}"
            f"{tkr_note} [{chosen_source}] در daily_anchors.json قفل شد.",
            now_utc=dt_now,
            timeframe="daily",
            target_date=clean_date,
            event_ticker=event_ticker,
        )
        return entry

    # ---- Background FastAPI Lifespan Loop ----
    async def start_background_loop(self) -> None:
        if self._bg_task is not None and not self._bg_task.done():
            return
        self._stop_event = asyncio.Event()
        self._scheduler_running = True
        self._bg_task = asyncio.create_task(self._background_loop(), name="gold-fp-autopilot-loop")

    async def stop_background_loop(self) -> None:
        self._scheduler_running = False
        if self._stop_event is not None:
            self._stop_event.set()
        if self._bg_task is not None:
            self._bg_task.cancel()
            try:
                await self._bg_task
            except (asyncio.CancelledError, Exception):
                pass
            self._bg_task = None

    def _maybe_run_auto_price_sync(
        self,
        *,
        dt_now: datetime.datetime,
        cfg: Dict[str, Any],
        trigger_source: str,
    ) -> Optional[Dict[str, Any]]:
        """
        Automatically settle `GC=F` `17:00 America/New_York` candles:
          1) At scheduled post-close slots `17:05`, `17:20`, and `18:00 ET` (once per slot per ET date), and
          2) Before AutoPilot order evaluation / reconciliation whenever unsettled past candles (`<= settled_cutoff`)
             exist on `/app/data/datasets/gold.parquet` (throttled to 10 minutes between automatic retries).
        Never touches astronomical, Decan, 4-digit `GEO-FIG`, or `77/70/147` Gematria columns.
        """
        if self.price_sync_manager is None or not bool(cfg.get("auto_price_sync_enabled", True)):
            return None

        from .price_sync import fetch_gcf_1700_ny_session_closes

        if (
            os.environ.get("PYTEST_CURRENT_TEST")
            and getattr(self.price_sync_manager, "_fetch_closes_fn", None) is fetch_gcf_1700_ny_session_closes
        ):
            return None

        try:
            prof, _ = self._resolve_active_profile_and_parquet()
            prof_id = str(prof["id"])
        except Exception:
            prof_id = "gold"

        now_et = dt_now.astimezone(NY_TZ)
        today_et = now_et.strftime("%Y-%m-%d")
        now_mins = now_et.hour * 60 + now_et.minute

        matched_slot_label: Optional[str] = None
        for sh, sm, slbl in AUTO_PRICE_SYNC_SLOTS_ET:
            slot_mins = sh * 60 + sm
            if slot_mins <= now_mins <= slot_mins + 14 and (today_et, slbl) not in self._executed_price_sync_slots:
                matched_slot_label = slbl
                break

        ps_status = self.price_sync_manager.get_status(profile_id=prof_id, now_utc=dt_now)
        needs_catchup = bool(ps_status.get("needs_sync"))

        if matched_slot_label is None and not needs_catchup:
            return None

        if matched_slot_label is None and self._last_auto_price_sync_attempt_utc is not None:
            elapsed_sec = abs((dt_now - self._last_auto_price_sync_attempt_utc).total_seconds())
            if elapsed_sec < 600.0 and trigger_source != "STARTUP_AUTO_SYNC":
                return None

        if matched_slot_label is not None:
            self._executed_price_sync_slots.add((today_et, matched_slot_label))
        self._last_auto_price_sync_attempt_utc = dt_now

        trig_lbl = (
            f"AUTO_SLOT_{matched_slot_label}_ET"
            if matched_slot_label is not None
            else f"AUTO_PRE_EVAL_{trigger_source}"
        )
        try:
            res = self.price_sync_manager.sync_pending_prices(
                profile_id=prof_id,
                now_utc=dt_now,
                trigger_source=trig_lbl,
                force_network=(matched_slot_label is not None),
            )
            if res.get("updated"):
                self._push_event(
                    "SUCCESS",
                    f"آپدیت خودکار قیمت طلا (GC=F · ۱۷:۰۰ NY) [{trig_lbl}]: {res.get('message')}",
                    now_utc=dt_now,
                )
            return res
        except Exception as exc:
            self._push_event(
                "WARN",
                f"آپدیت خودکار قیمت طلا ({trig_lbl}) موقتاً خطا داد (ادامه با آخرین دیتاست معتبر): {exc}",
                now_utc=dt_now,
            )
            return {"ok": False, "error": str(exc), "trigger": trig_lbl}

    async def _background_loop(self) -> None:
        # Short initial delay so container healthcheck responds immediately on boot
        if self._stop_event is None:
            return
        try:
            await asyncio.wait_for(self._stop_event.wait(), timeout=2.0)
            return
        except asyncio.TimeoutError:
            pass

        # Settle any pending past 17:00 NY Gold candles immediately on server boot before first AutoPilot cycle
        if self.price_sync_manager is not None and not os.environ.get("PYTEST_CURRENT_TEST"):
            try:
                cfg_boot = self.get_config()
                if cfg_boot.get("auto_price_sync_enabled", True):
                    await asyncio.to_thread(
                        self._maybe_run_auto_price_sync,
                        dt_now=datetime.datetime.now(datetime.timezone.utc),
                        cfg=cfg_boot,
                        trigger_source="STARTUP_AUTO_SYNC",
                    )
            except Exception as exc:
                self._push_event("WARN", f"خطا در تسویه اولیه قیمت هنگام استارت سرور: {exc}")

        while self._scheduler_running and self._stop_event is not None and not self._stop_event.is_set():
            try:
                await self.run_once_async(ignore_time_window=False, trigger_source="SCHEDULER")
            except Exception as exc:
                self._push_event("ERROR", f"خطا در تیک پس‌زمینه اتوپایلوت: {exc}")

            cfg = self.get_config()
            wait_sec = max(5.0, float(cfg.get("poll_interval_sec") or 60))
            try:
                await asyncio.wait_for(self._stop_event.wait(), timeout=wait_sec)
                break
            except asyncio.TimeoutError:
                continue

    async def run_once(
        self,
        force_window: bool = False,
        *,
        ignore_time_window: Optional[bool] = None,
        reset_day_lock: bool = False,
        now_utc: Optional[datetime.datetime] = None,
        trigger_source: str = "RUN_NOW",
    ) -> Dict[str, Any]:
        eff_ignore = bool(force_window) if ignore_time_window is None else bool(ignore_time_window)
        return await self.run_once_async(
            ignore_time_window=eff_ignore,
            reset_day_lock=reset_day_lock,
            now_utc=now_utc,
            trigger_source=trigger_source,
        )

    async def run_once_async(
        self,
        *,
        ignore_time_window: bool = False,
        reset_day_lock: bool = False,
        now_utc: Optional[datetime.datetime] = None,
        trigger_source: str = "SCHEDULER",
    ) -> Dict[str, Any]:
        async with self._cycle_async_lock:
            return await asyncio.to_thread(
                self.run_once_sync,
                ignore_time_window=ignore_time_window,
                reset_day_lock=reset_day_lock,
                now_utc=now_utc,
                trigger_source=trigger_source,
            )

    async def reconcile_open_positions_async(
        self,
        now_utc: Optional[datetime.datetime] = None,
    ) -> Dict[str, Any]:
        async with self._cycle_async_lock:
            return await asyncio.to_thread(self.reconcile_open_positions, now_utc=now_utc)

    # ---- Helpers for Dataset & Chain Resolution ----
    def _resolve_active_profile_and_parquet(self) -> Tuple[Dict[str, Any], Path]:
        prof = self.storage.get_profile(None)
        pq_path = self.storage.parquet_path(prof["id"])
        if not pq_path.exists():
            raise FileNotFoundError(f"فایل Parquet برای پروفایل '{prof['id']}' یافت نشد.")
        return prof, pq_path

    def _build_combined_settled_closes_map(self, profile_id: str, pq_path: Path) -> Dict[str, float]:
        settled_map: Dict[str, float] = {}
        try:
            settled_map.update(self.smart_engine.get_settled_closes_map(profile_id, pq_path))
        except Exception:
            pass
        try:
            w_idx = self.smart_engine._get_indexed(profile_id, pq_path, timeframe="weekly")
            for sb, d_str in enumerate(w_idx.settled_dates):
                cl_v = w_idx.settled_closes[sb]
                if d_str and cl_v is not None and cl_v > 0:
                    settled_map.setdefault(d_str, round(float(cl_v), 2))
        except Exception:
            pass
        return settled_map

    def _resolve_chain_for_autopilot(
        self,
        *,
        profile_id: str,
        pq_path: Path,
        timeframe: str,
        configured_chain_id: str,
        target_date: str,
    ) -> Tuple[Dict[str, Any], Optional[str], Dict[str, Any], Optional[Dict[str, Any]]]:
        chains_state = self.storage.load_chains_state(timeframe=timeframe)
        leaderboard_top1_meta: Optional[Dict[str, Any]] = None

        req_cid = configured_chain_id
        if configured_chain_id == "auto_top1_ensemble":
            lb = self.smart_engine.compute_ensemble_leaderboard(
                profile_id=profile_id,
                parquet_path=pq_path,
                chains_for_tf=chains_state["chains"],
                timeframe=timeframe,
                target_date=target_date,
                include_self=False,
            )
            ensembles = lb.get("ensembles") or []
            if ensembles:
                top1 = ensembles[0]
                req_cid = str(top1["chain_id"])
                leaderboard_top1_meta = {
                    "selected_chain_id": req_cid,
                    "selected_name": top1.get("name"),
                    "composite_score": top1.get("composite_score"),
                    "w3_win_rate": top1.get("w3_win_rate"),
                    "tp1_hit_pct": top1.get("tp1_hit_pct"),
                }
            else:
                req_cid = "weekly_ens_ref3_aligned" if timeframe == "weekly" else "ens_ref3_aligned"

        found = next((c for c in chains_state["all_chains"] if c["id"] == req_cid), None)
        target_ch = found or chains_state["active_chain"]
        ens_id = str(target_ch["id"]) if target_ch.get("is_ensemble") else None
        return target_ch, ens_id, chains_state, leaderboard_top1_meta

    def _extract_member_votes_snapshot(self, auto_res: Dict[str, Any]) -> List[Dict[str, Any]]:
        members: List[Dict[str, Any]] = []
        if auto_res.get("is_ensemble") and isinstance(auto_res.get("ensemble"), dict):
            for m in auto_res["ensemble"].get("members") or []:
                m_min = StorageManager._resolve_min_rows_value(m, timeframe=str(auto_res.get("timeframe") or "daily"))
                members.append(
                    {
                        "chain_id": m.get("chain_id"),
                        "short_label": m.get("short_label"),
                        "name": m.get("name"),
                        "min_samples": m_min,
                        "min_rows": m_min,
                        "predicted_dir": m.get("predicted_dir"),
                        "confidence_pct": _clean_num(m.get("confidence_pct"), 0.0, 2),
                        "up_count": int(m.get("up_count") or 0),
                        "down_count": int(m.get("down_count") or 0),
                        "final_count": int(m.get("final_count") or 0),
                        "is_aligned": bool(m.get("is_aligned", True)),
                        "pool_status": m.get("pool_status") or "INCLUDED",
                    }
                )
        elif isinstance(auto_res.get("formula_consensus"), dict):
            pred = auto_res.get("predicted_dir")
            for f in auto_res["formula_consensus"].get("formulas") or []:
                is_al = f.get("predicted_dir") == pred
                f_min = StorageManager._resolve_min_rows_value(f, timeframe=str(auto_res.get("timeframe") or "daily"))
                members.append(
                    {
                        "chain_id": f.get("chain_id"),
                        "short_label": f.get("short_label"),
                        "name": f.get("name"),
                        "min_samples": f_min,
                        "min_rows": f_min,
                        "predicted_dir": f.get("predicted_dir"),
                        "confidence_pct": _clean_num(f.get("confidence_pct"), 0.0, 2),
                        "up_count": int(f.get("up_count") or 0),
                        "down_count": int(f.get("down_count") or 0),
                        "final_count": int(f.get("final_count") or 0),
                        "is_aligned": is_al,
                        "pool_status": "REFERENCE_ALIGNED" if is_al else "REFERENCE_OPPOSING",
                    }
                )
        return members

    @staticmethod
    def _compact_target_level(lvl: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if not isinstance(lvl, dict) or lvl.get("price") is None:
            return None
        out = {
            "price": _clean_num(lvl.get("price"), 0.0, 2),
            "delta": _clean_num(lvl.get("delta"), 0.0, 2),
            "pct": _clean_num(lvl.get("pct"), 0.0, 3),
            "ref_date": lvl.get("ref_date"),
        }
        if "adverse_count" in lvl:
            out["adverse_count"] = int(lvl.get("adverse_count") or 0)
            out["is_pure_fallback"] = bool(lvl.get("is_pure_fallback", False))
        return out

    # ---- Step A: Reconcile & Settle Open Positions (Runs on Every Tick & Manual Reconcile) ----
    def reconcile_open_positions(
        self,
        now_utc: Optional[datetime.datetime] = None,
    ) -> Dict[str, Any]:
        with self._cycle_thread_lock:
            dt_now = now_utc or datetime.datetime.now(datetime.timezone.utc)
            now_iso = dt_now.isoformat()
            now_et_dt = dt_now.astimezone(NY_TZ)
            now_et_str = _format_et_str(dt_now)

            settled_map: Dict[str, float] = {}
            prefixes = ["KXGOLDD", "KXGOLDW"]
            try:
                prof, pq_path = self._resolve_active_profile_and_parquet()
                settled_map = self._build_combined_settled_closes_map(prof["id"], pq_path)
                prefixes = [
                    str(prof.get("kalshi_daily_series") or "KXGOLDD"),
                    str(prof.get("kalshi_weekly_series") or "KXGOLDW"),
                ]
            except Exception:
                pass

            # Reconcile paper trades file against settled Excel / Kalshi outcomes first
            try:
                self.kalshi_manager.reconcile_paper_trades_settlement(settled_close_by_date=settled_map)
            except Exception:
                pass

            reports = self._load_reports()
            if not reports:
                return {"checked_open_reports": 0, "updated_reports": 0, "closed_now": 0}

            live_resting_ids: Optional[set[str]] = None
            live_resting_orders_cache: Optional[List[Dict[str, Any]]] = None
            live_positions_by_ticker: Dict[str, Dict[str, Any]] = {}

            checked_open = 0
            updated_cnt = 0
            closed_now_cnt = 0
            paper_trades = self.kalshi_manager._load_paper_trades()
            paper_by_id = {str(t.get("order_id")): t for t in paper_trades if t.get("order_id")}
            paper_changed = False

            for rep in reports:
                if rep.get("status") not in ("OPEN", "FREEROLL_RUNNER"):
                    continue
                legs = rep.get("legs") or []
                if not legs:
                    continue
                checked_open += 1
                rep_changed = False
                exec_mode = str(rep.get("execution_mode") or "DRY_RUN").upper()
                t_date = str(rep.get("target_date") or "")
                rep_ev_sd, _ = extract_ny_settlement_date_and_time(
                    {}, event_ticker=str(rep.get("event_ticker") or "")
                )

                if exec_mode == "LIVE" and live_resting_ids is None:
                    try:
                        pf = self.kalshi_manager.fetch_portfolio_blotter(
                            settled_close_by_date=settled_map,
                            gold_series_prefixes=prefixes,
                        )
                        if pf.get("connected") and not pf.get("live_error"):
                            live_resting_orders_cache = list(pf.get("resting_orders") or [])
                            live_resting_ids = {
                                str(o.get("order_id")) for o in live_resting_orders_cache if o.get("order_id")
                            }
                            live_positions_by_ticker = {
                                str(p.get("ticker")): p for p in (pf.get("positions") or []) if p.get("ticker")
                            }
                        else:
                            live_resting_ids = set()
                            live_resting_orders_cache = []
                    except Exception:
                        live_resting_ids = set()
                        live_resting_orders_cache = []

                def _resolve_eff_cancel_date_obj() -> Optional[datetime.date]:
                    d_cands: List[datetime.date] = []
                    for ds in (t_date, rep_ev_sd):
                        if ds:
                            try:
                                d_cands.append(datetime.date.fromisoformat(str(ds).strip()))
                            except ValueError:
                                pass
                    return min(d_cands) if d_cands else None

                def _is_before_leg_cancel_cutoff(cancel_et_val: str) -> bool:
                    eff_d = _resolve_eff_cancel_date_obj()
                    if not cancel_et_val or eff_d is None:
                        return False
                    try:
                        _, exp_m = _parse_hhmm_minutes(cancel_et_val, "cancel_after_et")
                        c_dt = datetime.datetime(
                            eff_d.year,
                            eff_d.month,
                            eff_d.day,
                            exp_m // 60,
                            exp_m % 60,
                            0,
                            tzinfo=NY_TZ,
                        )
                        return now_et_dt < c_dt
                    except Exception:
                        return False

                def _try_adopt_live_replacement_pullback_order(
                    lg_item: Dict[str, Any],
                    side_str: str,
                    cancel_et_val: str,
                    force_fresh: bool = False,
                ) -> bool:
                    nonlocal live_resting_orders_cache
                    rep_ev_tkr = str(rep.get("event_ticker") or "").strip().upper()
                    if not rep_ev_tkr and legs:
                        t0 = str(legs[0].get("ticker") or "").strip()
                        if "-" in t0:
                            rep_ev_tkr = t0.rsplit("-", 1)[0].upper()
                    if not rep_ev_tkr:
                        return False

                    old_oid = str(lg_item.get("order_id") or "").strip()
                    old_tkr = str(lg_item.get("ticker") or "").strip()
                    excl_oids: set[str] = {old_oid} if old_oid else set()
                    excl_tkrs: set[str] = set()
                    leg1_strike_ref: Optional[float] = None

                    for other_lg in legs:
                        if other_lg is lg_item:
                            continue
                        for ok_k in ("order_id", "maker_order_id", "taker_order_id"):
                            ov = str(other_lg.get(ok_k) or "").strip()
                            if ov:
                                excl_oids.add(ov)
                        ot = str(other_lg.get("ticker") or "").strip().upper()
                        if ot:
                            excl_tkrs.add(ot)
                        if leg1_strike_ref is None and other_lg.get("floor_strike") is not None:
                            leg1_strike_ref = _clean_opt_num(other_lg.get("floor_strike"), 2)
                        elif leg1_strike_ref is None and ot:
                            m_ot = re.search(r"-T(\d+(?:\.\d+)?)$", ot)
                            if m_ot:
                                leg1_strike_ref = round(float(m_ot.group(1)), 2)

                    cands = self.kalshi_manager.find_live_resting_buy_orders_for_event(
                        event_ticker=rep_ev_tkr,
                        side=side_str,
                        exclude_order_ids=excl_oids,
                        exclude_tickers=excl_tkrs,
                        preloaded_resting_orders=(None if force_fresh else live_resting_orders_cache),
                    )
                    if not cands:
                        return False

                    is_yes_side = side_str == "YES"

                    def _repl_sort_key(co: Dict[str, Any]) -> Tuple[int, float, int]:
                        ck = co.get("strike_val")
                        rem_v = int(co.get("remaining_count") or 0)
                        if leg1_strike_ref is not None and ck is not None:
                            is_safer = (ck < leg1_strike_ref - 1e-9) if is_yes_side else (ck > leg1_strike_ref + 1e-9)
                            return (0 if is_safer else 1, round(abs(ck - leg1_strike_ref), 4), -rem_v)
                        return (0, 0.0, -rem_v)

                    cands.sort(key=_repl_sort_key)
                    chosen = cands[0]

                    new_oid = str(chosen["order_id"]).strip()
                    new_tkr = str(chosen["ticker"]).strip()
                    new_rem = max(1, int(chosen.get("remaining_count") or 0))
                    new_fill = max(0, int(chosen.get("fill_count") or 0))
                    new_total = max(new_rem + new_fill, int(chosen.get("initial_count") or 0))
                    new_lim_c = max(1, min(99, int(round(float(chosen["price_cents"])))))

                    new_st_type = "greater"
                    new_fl_val: Optional[float] = chosen.get("strike_val")
                    new_cp_val: Optional[float] = None
                    new_st_disp = f"> ${new_fl_val:,.2f}" if new_fl_val is not None else new_tkr
                    new_bid: Optional[float] = None
                    try:
                        m_r = self.kalshi_manager._cached_public_get(
                            cache_key=f"mkt_single:{new_tkr}",
                            endpoint_path=f"/markets/{new_tkr}",
                            force_refresh=True,
                        )
                        m_o = m_r.get("market") if isinstance(m_r.get("market"), dict) else m_r
                        if isinstance(m_o, dict) and m_o:
                            s_p = new_tkr.split("-", 1)[0] if "-" in new_tkr else ""
                            nm_new = self.kalshi_manager._normalize_market_dict(m_o, series_ticker=s_p)
                            new_st_type = str(nm_new.get("strike_type") or "greater")
                            if nm_new.get("floor_strike") is not None:
                                new_fl_val = _clean_opt_num(nm_new.get("floor_strike"), 2)
                            new_cp_val = _clean_opt_num(nm_new.get("cap_strike"), 2)
                            if nm_new.get("strike_display"):
                                new_st_disp = str(nm_new["strike_display"])
                            new_bid = (
                                nm_new.get("yes_bid_cents") if is_yes_side else nm_new.get("no_bid_cents")
                            )
                    except Exception:
                        pass

                    p_d_new = round(new_lim_c / 100.0, 4)
                    f_fill_new = round(compute_kalshi_maker_fee_dollars(new_fill, p_d_new), 2) if new_fill > 0 else 0.0
                    c_fill_new = round(new_fill * p_d_new + f_fill_new, 2) if new_fill > 0 else 0.0
                    c_rem_new = round(
                        new_rem * p_d_new + compute_kalshi_maker_fee_dollars(new_rem, p_d_new),
                        2,
                    )
                    new_ord_st = "PARTIAL" if new_fill > 0 else "RESTING"
                    new_leg_st = "PARTIAL" if new_fill > 0 else "RESTING"
                    disp_cnt_new = new_fill if new_fill > 0 else new_total
                    eff_exp_et = cancel_et_val or DUAL_P2_CANCEL_AFTER_ET
                    w_pct = int(lg_item.get("weight_pct") or 40)

                    lg_item["order_id"] = new_oid
                    lg_item["ticker"] = new_tkr
                    lg_item["strike_type"] = new_st_type
                    lg_item["floor_strike"] = new_fl_val
                    lg_item["cap_strike"] = new_cp_val
                    lg_item["strike_display"] = new_st_disp
                    lg_item["raw_contracts"] = new_total
                    lg_item["requested_contracts"] = new_total
                    lg_item["contracts"] = disp_cnt_new
                    lg_item["filled_contracts"] = new_fill
                    lg_item["maker_filled_contracts"] = new_fill
                    lg_item["taker_filled_contracts"] = 0
                    lg_item["remaining_contracts"] = new_rem
                    lg_item["canceled_contracts"] = 0
                    lg_item["runner_contracts"] = disp_cnt_new
                    lg_item["entry_price_cents"] = new_lim_c
                    lg_item["fee_dollars"] = f_fill_new
                    lg_item["total_cost_usd"] = c_fill_new
                    lg_item["committed_cost_usd"] = c_rem_new
                    lg_item["max_payout_usd"] = round(float(disp_cnt_new), 2)
                    lg_item["auto_tp_cents"] = None
                    lg_item["tp_sell_contracts"] = 0
                    lg_item["freeroll_sell_count"] = 0
                    lg_item["hold_to_settlement"] = True
                    lg_item["cancel_after_et"] = eff_exp_et
                    lg_item["payout_usd"] = None
                    lg_item["realized_pnl_usd"] = None
                    lg_item["unrealized_pnl_usd"] = (
                        round(new_fill * (float(new_bid) / 100.0) - c_fill_new, 2)
                        if (new_fill > 0 and new_bid is not None)
                        else 0.0
                    )
                    if new_bid is not None:
                        lg_item["current_bid_cents"] = _clean_num(new_bid, 0.0, 2)
                    lg_item["exited_at"] = None
                    lg_item["order_status"] = new_ord_st
                    lg_item["leg_status"] = new_leg_st
                    lg_item["role_label"] = (
                        f"پله ۲ · لیمیت پولبک امن ({w_pct}% · Limit {new_lim_c}¢ · انقضا {eff_exp_et} ET · بدون TP)"
                    )
                    lg_item["bucket_label"] = f"Pullback Limit {new_lim_c}¢ ({new_tkr})"
                    lg_item["order_status_label"] = _format_leg2_pullback_status_label(lg_item)

                    rep["tranche_stage"] = "CYCLE_COMPLETE"
                    rep["is_locked_final"] = True
                    rep.setdefault("decision_log", []).append(
                        f"[{now_et_str}] همگام‌سازی خودکار سفارش جابه‌جاشده پله ۲ پیش از {eff_exp_et} ET: "
                        f"سفارش لغوشده قبلی ({old_tkr} · {old_oid}) با سفارش استراحت‌کننده فعال کالشی "
                        f"({new_total}× Buy {side_str} {new_tkr} @ {new_lim_c}¢ · {new_oid}) جایگزین شد "
                        f"(انقضای خودکار {eff_exp_et} ET فعال)."
                    )
                    return True

                for lg in legs:
                    l_status = str(lg.get("leg_status") or "OPEN").upper()
                    if l_status in ("TP_HIT", "SETTLED_WIN", "SETTLED_LOSS"):
                        continue

                    tkr = str(lg.get("ticker") or "").strip()
                    side = str(lg.get("side") or "YES").upper()
                    is_pullback_leg = bool(
                        lg.get("cancel_after_et") or str(lg.get("role") or "").lower() == "pullback_limit"
                    )
                    if l_status == "CANCELED":
                        cancel_et_pre = str(lg.get("cancel_after_et") or DUAL_P2_CANCEL_AFTER_ET).strip()
                        pre_settled = bool(t_date and t_date in settled_map and settled_map[t_date] > 0)
                        if (
                            exec_mode == "LIVE"
                            and is_pullback_leg
                            and int(lg.get("filled_contracts") or 0) == 0
                            and not pre_settled
                            and _is_before_leg_cancel_cutoff(cancel_et_pre)
                        ):
                            if _try_adopt_live_replacement_pullback_order(
                                lg,
                                side_str=side,
                                cancel_et_val=cancel_et_pre,
                                force_fresh=False,
                            ):
                                rep_changed = True
                        continue

                    ord_status = str(
                        lg.get("order_status")
                        or ("RESTING" if l_status == "RESTING" else ("PARTIAL" if l_status == "PARTIAL" else "FILLED"))
                    ).upper()

                    norm_mkt: Optional[Dict[str, Any]] = None
                    cur_bid: Optional[float] = None
                    cur_ask: Optional[float] = None
                    mkt_result = ""
                    mkt_exp_val: Optional[float] = None
                    mkt_is_tradable = True

                    if tkr:
                        try:
                            m_raw = self.kalshi_manager._cached_public_get(
                                cache_key=f"mkt_single:{tkr}",
                                endpoint_path=f"/markets/{tkr}",
                                force_refresh=True,
                            )
                            m_obj = m_raw.get("market") if isinstance(m_raw.get("market"), dict) else m_raw
                            if isinstance(m_obj, dict) and m_obj:
                                s_pref = tkr.split("-", 1)[0] if "-" in tkr else ""
                                norm_mkt = self.kalshi_manager._normalize_market_dict(m_obj, series_ticker=s_pref)
                                cur_bid = (
                                    norm_mkt.get("yes_bid_cents")
                                    if side == "YES"
                                    else norm_mkt.get("no_bid_cents")
                                )
                                cur_ask = (
                                    norm_mkt.get("yes_ask_cents")
                                    if side == "YES"
                                    else norm_mkt.get("no_ask_cents")
                                )
                                mkt_result = str(norm_mkt.get("result") or "").strip().lower()
                                mkt_is_tradable = bool(norm_mkt.get("is_tradable", True))
                                raw_exp = norm_mkt.get("expiration_value")
                                if raw_exp is not None and str(raw_exp).strip() != "":
                                    m_num = re.search(r"[-+]?\d+(?:\.\d+)?", str(raw_exp).replace(",", ""))
                                    if m_num:
                                        mkt_exp_val = _clean_opt_num(m_num.group(0), 2)
                        except Exception:
                            pass

                        if (cur_bid is None or (is_pullback_leg and cur_ask is None)) and mkt_is_tradable and mkt_result not in ("yes", "no"):
                            try:
                                ob = self.kalshi_manager.fetch_orderbook(tkr, force_refresh=True)
                                if cur_bid is None:
                                    cur_bid = (
                                        ob.get("best_yes_bid_cents")
                                        if side == "YES"
                                        else ob.get("best_no_bid_cents")
                                    )
                                if cur_ask is None:
                                    cur_ask = (
                                        ob.get("best_yes_ask_cents")
                                        if side == "YES"
                                        else ob.get("best_no_ask_cents")
                                    )
                            except Exception:
                                pass

                    if cur_bid is not None:
                        cur_bid = _clean_num(cur_bid, 0.0, 2)
                        if lg.get("current_bid_cents") != cur_bid:
                            lg["current_bid_cents"] = cur_bid
                            rep_changed = True

                    # 0) DUAL_ATM_PULLBACK_V1 Leg 2: Resting / Partial Sync + 11:30 ET Auto-Expiry (Zero Auto-TP, $0.00 Unfilled Cost)
                    if is_pullback_leg and (l_status in ("RESTING", "PARTIAL") or ord_status in ("RESTING", "PARTIAL")):
                        oid = str(lg.get("order_id") or "").strip()
                        req_cnt = max(
                            1,
                            int(
                                lg.get("requested_contracts")
                                or lg.get("raw_contracts")
                                or lg.get("contracts")
                                or 1
                            ),
                        )
                        prev_filled = max(
                            0,
                            int(
                                lg["filled_contracts"]
                                if lg.get("filled_contracts") is not None
                                else (0 if l_status == "RESTING" else int(lg.get("contracts") or 0))
                            ),
                        )
                        limit_p = max(1, int(round(float(lg.get("entry_price_cents") or 45))))
                        p2_d = round(limit_p / 100.0, 4)
                        cancel_et_str = str(lg.get("cancel_after_et") or DUAL_P2_CANCEL_AFTER_ET).strip()
                        is_past_cancel_after = False
                        eff_cancel_d = _resolve_eff_cancel_date_obj()
                        if cancel_et_str and eff_cancel_d is not None:
                            try:
                                _, exp_mins = _parse_hhmm_minutes(cancel_et_str, "cancel_after_et")
                                cancel_dt = datetime.datetime(
                                    eff_cancel_d.year,
                                    eff_cancel_d.month,
                                    eff_cancel_d.day,
                                    exp_mins // 60,
                                    exp_mins % 60,
                                    0,
                                    tzinfo=NY_TZ,
                                )
                                is_past_cancel_after = now_et_dt >= cancel_dt
                            except Exception:
                                is_past_cancel_after = False

                        eff_settled_px = (
                            settled_map.get(t_date)
                            if (t_date and t_date in settled_map and settled_map[t_date] > 0)
                            else (
                                settled_map.get(rep_ev_sd)
                                if (rep_ev_sd and rep_ev_sd in settled_map and settled_map[rep_ev_sd] > 0)
                                else None
                            )
                        )
                        market_settled_now = (mkt_result in ("yes", "no")) or (eff_settled_px is not None)

                        # 0.A) Sync LIVE order status from Kalshi or check DRY-RUN pullback fill before 11:30 ET
                        if exec_mode == "LIVE" and oid and not oid.startswith("paper-") and is_gold_series_ticker(tkr):
                            try:
                                st_live = self.kalshi_manager.fetch_order_status(oid, market_ticker=tkr)
                                live_fill = min(req_cnt, max(prev_filled, int(st_live.get("fill_count") or 0)))
                                live_rem = max(0, int(st_live.get("remaining_count") or 0))
                                st_low = str(st_live.get("status") or "").lower()
                                if (
                                    live_fill != prev_filled
                                    or st_low in ("executed", "canceled", "cancelled")
                                    or (live_rem == 0 and st_low != "")
                                ):
                                    prev_filled = live_fill
                                    if (
                                        st_low == "executed"
                                        or live_fill >= req_cnt
                                        or (live_fill > 0 and live_rem == 0 and st_low not in ("resting", "open"))
                                    ):
                                        f_mkr = round(compute_kalshi_maker_fee_dollars(live_fill, p2_d), 2)
                                        c_mkr = round(live_fill * p2_d + f_mkr, 2)
                                        lg["requested_contracts"] = req_cnt
                                        lg["filled_contracts"] = live_fill
                                        lg["maker_filled_contracts"] = live_fill
                                        lg["remaining_contracts"] = 0
                                        lg["canceled_contracts"] = max(0, req_cnt - live_fill)
                                        lg["contracts"] = live_fill
                                        lg["runner_contracts"] = live_fill
                                        lg["fee_dollars"] = f_mkr
                                        lg["total_cost_usd"] = c_mkr
                                        lg["committed_cost_usd"] = 0.0
                                        lg["max_payout_usd"] = round(float(live_fill), 2)
                                        lg["auto_tp_cents"] = None
                                        lg["tp_sell_contracts"] = 0
                                        lg["hold_to_settlement"] = True
                                        lg["order_status"] = "FILLED"
                                        lg["leg_status"] = "OPEN"
                                        lg["order_status_label"] = _format_leg2_pullback_status_label(lg)
                                        l_status = "OPEN"
                                        ord_status = "FILLED"
                                        rep.setdefault("decision_log", []).append(
                                            f"[{now_et_str}] سفارش لیمیت پولبک پله ۲ ({tkr}) در کالشی پر شد "
                                            f"({live_fill}× @ {limit_p}¢ · هزینه ${c_mkr:.2f} · بدون TP تا تسویه ۱۷:۰۰)."
                                        )
                                        rep_changed = True
                                    elif live_fill == 0 and (
                                        st_low in ("canceled", "cancelled") or (live_rem == 0 and st_low != "")
                                    ):
                                        if not is_past_cancel_after and not market_settled_now:
                                            if _try_adopt_live_replacement_pullback_order(
                                                lg,
                                                side_str=side,
                                                cancel_et_val=cancel_et_str,
                                                force_fresh=True,
                                            ):
                                                rep_changed = True
                                                continue
                                        lg["requested_contracts"] = req_cnt
                                        lg["filled_contracts"] = 0
                                        lg["remaining_contracts"] = 0
                                        lg["canceled_contracts"] = req_cnt
                                        lg["contracts"] = 0
                                        lg["runner_contracts"] = 0
                                        lg["fee_dollars"] = 0.0
                                        lg["total_cost_usd"] = 0.0
                                        lg["committed_cost_usd"] = 0.0
                                        lg["max_payout_usd"] = 0.0
                                        lg["payout_usd"] = 0.0
                                        lg["realized_pnl_usd"] = 0.0
                                        lg["unrealized_pnl_usd"] = 0.0
                                        lg["order_status"] = "CANCELED"
                                        lg["leg_status"] = "CANCELED"
                                        lg["order_status_label"] = _format_leg2_pullback_status_label(lg)
                                        lg["exited_at"] = now_iso
                                        rep_changed = True
                                        continue
                                    elif live_fill > 0 and live_rem > 0:
                                        f_mkr = round(compute_kalshi_maker_fee_dollars(live_fill, p2_d), 2)
                                        c_mkr = round(live_fill * p2_d + f_mkr, 2)
                                        rem_c = round(
                                            live_rem * p2_d + compute_kalshi_maker_fee_dollars(live_rem, p2_d),
                                            2,
                                        )
                                        lg["requested_contracts"] = req_cnt
                                        lg["filled_contracts"] = live_fill
                                        lg["maker_filled_contracts"] = live_fill
                                        lg["remaining_contracts"] = live_rem
                                        lg["contracts"] = live_fill
                                        lg["runner_contracts"] = live_fill
                                        lg["fee_dollars"] = f_mkr
                                        lg["total_cost_usd"] = c_mkr
                                        lg["committed_cost_usd"] = rem_c
                                        lg["max_payout_usd"] = round(float(live_fill), 2)
                                        lg["order_status"] = "PARTIAL"
                                        lg["leg_status"] = "PARTIAL"
                                        lg["order_status_label"] = _format_leg2_pullback_status_label(lg)
                                        l_status = "PARTIAL"
                                        ord_status = "PARTIAL"
                                        rep_changed = True
                            except Exception:
                                pass
                        elif exec_mode == "DRY_RUN" and not market_settled_now and not is_past_cancel_after:
                            if cur_ask is not None and float(cur_ask) <= float(limit_p) + 1e-9:
                                f_mkr = round(compute_kalshi_maker_fee_dollars(req_cnt, p2_d), 2)
                                c_mkr = round(req_cnt * p2_d + f_mkr, 2)
                                lg["requested_contracts"] = req_cnt
                                lg["filled_contracts"] = req_cnt
                                lg["maker_filled_contracts"] = req_cnt
                                lg["remaining_contracts"] = 0
                                lg["canceled_contracts"] = 0
                                lg["contracts"] = req_cnt
                                lg["runner_contracts"] = req_cnt
                                lg["fee_dollars"] = f_mkr
                                lg["total_cost_usd"] = c_mkr
                                lg["committed_cost_usd"] = 0.0
                                lg["max_payout_usd"] = round(float(req_cnt), 2)
                                lg["auto_tp_cents"] = None
                                lg["tp_sell_contracts"] = 0
                                lg["hold_to_settlement"] = True
                                lg["order_status"] = "FILLED"
                                lg["leg_status"] = "OPEN"
                                lg["order_status_label"] = _format_leg2_pullback_status_label(lg)
                                l_status = "OPEN"
                                ord_status = "FILLED"
                                if oid in paper_by_id:
                                    pt = paper_by_id[oid]
                                    pt["status"] = "open"
                                    pt["order_status"] = "FILLED"
                                    pt["filled_count"] = req_cnt
                                    pt["remaining_count"] = 0
                                    pt["fee_dollars"] = f_mkr
                                    pt["total_cost_usd"] = c_mkr
                                    pt["committed_cost_usd"] = 0.0
                                    paper_changed = True
                                rep.setdefault("decision_log", []).append(
                                    f"[{now_et_str}] سفارش لیمیت پولبک پله ۲ ({tkr}) در پولبک بازار "
                                    f"({float(cur_ask):.0f}¢ ≤ {limit_p}¢) پر شد ({req_cnt}× · هزینه ${c_mkr:.2f} · بدون TP)."
                                )
                                rep_changed = True

                        # 0.B) 11:30 ET Auto-Expiry (or Market Settled While Still RESTING/PARTIAL)
                        if (
                            (l_status in ("RESTING", "PARTIAL") or ord_status in ("RESTING", "PARTIAL"))
                            and (is_past_cancel_after or market_settled_now)
                            and is_gold_series_ticker(tkr)
                        ):
                            c_info = self.kalshi_manager.safe_cancel_order_and_read_fills(
                                oid,
                                market_ticker=tkr,
                                previous_filled=prev_filled,
                            )
                            if c_info["cancel_ok"] or market_settled_now:
                                final_k = min(req_cnt, max(0, int(c_info["final_filled_count"])))
                                unfilled_k = max(0, req_cnt - final_k)
                                exp_lbl = cancel_et_str or DUAL_P2_CANCEL_AFTER_ET

                                if oid in paper_by_id:
                                    pt = paper_by_id[oid]
                                    if final_k == 0:
                                        pt["status"] = "canceled"
                                        pt["outcome"] = "CANCELED"
                                        pt["order_status"] = "CANCELED"
                                        pt["filled_count"] = 0
                                        pt["remaining_count"] = 0
                                        pt["fee_dollars"] = 0.0
                                        pt["total_cost_usd"] = 0.0
                                        pt["committed_cost_usd"] = 0.0
                                        pt["payout_usd"] = 0.0
                                        pt["pnl_usd"] = 0.0
                                    else:
                                        f_mkr = round(compute_kalshi_maker_fee_dollars(final_k, p2_d), 2)
                                        c_mkr = round(final_k * p2_d + f_mkr, 2)
                                        pt["status"] = "open"
                                        pt["order_status"] = "FILLED"
                                        pt["count"] = final_k
                                        pt["filled_count"] = final_k
                                        pt["remaining_count"] = 0
                                        pt["fee_dollars"] = f_mkr
                                        pt["total_cost_usd"] = c_mkr
                                        pt["committed_cost_usd"] = 0.0
                                    paper_changed = True

                                if final_k == 0:
                                    lg["requested_contracts"] = req_cnt
                                    lg["filled_contracts"] = 0
                                    lg["remaining_contracts"] = 0
                                    lg["canceled_contracts"] = req_cnt
                                    lg["contracts"] = 0
                                    lg["runner_contracts"] = 0
                                    lg["fee_dollars"] = 0.0
                                    lg["total_cost_usd"] = 0.0
                                    lg["committed_cost_usd"] = 0.0
                                    lg["max_payout_usd"] = 0.0
                                    lg["payout_usd"] = 0.0
                                    lg["realized_pnl_usd"] = 0.0
                                    lg["unrealized_pnl_usd"] = 0.0
                                    lg["order_status"] = "CANCELED"
                                    lg["leg_status"] = "CANCELED"
                                    lg["order_status_label"] = _format_leg2_pullback_status_label(lg)
                                    lg["exited_at"] = now_iso
                                    rep.setdefault("decision_log", []).append(
                                        f"[{now_et_str}] انقضای خودکار ساعت {exp_lbl} ET پله ۲ ({tkr}): "
                                        f"سفارش لیمیت {limit_p}¢ پر نشد و لغو گردید "
                                        "(۰ قرارداد پرشده · هزینه و زیان بخش لغوشده: $0.00)."
                                    )
                                    rep_changed = True
                                    continue
                                else:
                                    f_mkr = round(compute_kalshi_maker_fee_dollars(final_k, p2_d), 2)
                                    c_mkr = round(final_k * p2_d + f_mkr, 2)
                                    lg["requested_contracts"] = req_cnt
                                    lg["filled_contracts"] = final_k
                                    lg["maker_filled_contracts"] = final_k
                                    lg["remaining_contracts"] = 0
                                    lg["canceled_contracts"] = unfilled_k
                                    lg["contracts"] = final_k
                                    lg["runner_contracts"] = final_k
                                    lg["fee_dollars"] = f_mkr
                                    lg["total_cost_usd"] = c_mkr
                                    lg["committed_cost_usd"] = 0.0
                                    lg["max_payout_usd"] = round(float(final_k), 2)
                                    lg["auto_tp_cents"] = None
                                    lg["tp_sell_contracts"] = 0
                                    lg["hold_to_settlement"] = True
                                    lg["order_status"] = "FILLED"
                                    lg["leg_status"] = "OPEN"
                                    lg["order_status_label"] = _format_leg2_pullback_status_label(lg)
                                    l_status = "OPEN"
                                    ord_status = "FILLED"
                                    rep.setdefault("decision_log", []).append(
                                        f"[{now_et_str}] انقضای ساعت {exp_lbl} ET پله ۲ ({tkr}): "
                                        f"{final_k} قرارداد پرشده تایید شد (${c_mkr:.2f}) و "
                                        f"{unfilled_k} قرارداد پرنشده با هزینه $0.00 لغو گردید."
                                    )
                                    rep_changed = True

                        # If still RESTING with 0 fills before 11:30 ET: keep cost/fee/PnL strictly at $0.00!
                        cur_filled_after_sync = int(
                            lg["filled_contracts"]
                            if lg.get("filled_contracts") is not None
                            else (0 if l_status == "RESTING" else int(lg.get("contracts") or 0))
                        )
                        if cur_filled_after_sync == 0:
                            if (
                                lg.get("unrealized_pnl_usd") != 0.0
                                or lg.get("total_cost_usd") != 0.0
                                or lg.get("fee_dollars") != 0.0
                            ):
                                lg["unrealized_pnl_usd"] = 0.0
                                lg["total_cost_usd"] = 0.0
                                lg["fee_dollars"] = 0.0
                                rep_changed = True
                            new_lbl = _format_leg2_pullback_status_label(lg)
                            if lg.get("order_status_label") != new_lbl:
                                lg["order_status_label"] = new_lbl
                                rep_changed = True
                            continue

                    cnt = (
                        int(lg["filled_contracts"])
                        if lg.get("filled_contracts") is not None
                        else max(1, int(lg.get("contracts") or 1))
                    )
                    if cnt <= 0:
                        continue
                    cost_usd = _clean_num(lg.get("total_cost_usd"), 0.0, 2)
                    tp_cents = lg.get("auto_tp_cents")
                    raw_tp_sell = lg.get("tp_sell_contracts")
                    if raw_tp_sell is not None:
                        tp_sell_cnt = min(cnt, max(0, int(raw_tp_sell)))
                    else:
                        tp_sell_cnt = cnt if tp_cents is not None else 0
                    runner_cnt = max(0, cnt - tp_sell_cnt)
                    freeroll_already_hit = bool(lg.get("freeroll_tp_filled", False))

                    # 1) Check Legacy Auto-TP / Free-Roll Hit (only for legacy records with `auto_tp_cents` set)
                    tp_triggered = False
                    if (
                        not freeroll_already_hit
                        and tp_sell_cnt >= 1
                        and tp_cents is not None
                        and int(tp_cents) > int(lg.get("entry_price_cents") or 0)
                    ):
                        tp_int = int(tp_cents)
                        if exec_mode == "DRY_RUN":
                            if mkt_result not in ("yes", "no") and cur_bid is not None and cur_bid >= float(tp_int):
                                tp_triggered = True
                        elif exec_mode == "LIVE":
                            tp_oid = str(lg.get("auto_tp_order_id") or "")
                            live_pos = live_positions_by_ticker.get(tkr)
                            live_rem_qty = abs(int(round(float(live_pos.get("contracts") or 0)))) if live_pos else 0
                            pos_matches_after_tp = (tkr not in live_positions_by_ticker) or (live_rem_qty <= runner_cnt)
                            if tp_oid and live_resting_ids is not None:
                                if tp_oid not in live_resting_ids and mkt_result not in ("yes", "no"):
                                    order_confirmed: Optional[bool] = None
                                    try:
                                        ord_st = self.kalshi_manager.fetch_order_status(tp_oid, market_ticker=tkr)
                                        st_str = str(ord_st.get("status") or "").lower()
                                        f_cnt = int(ord_st.get("fill_count") or 0)
                                        if f_cnt >= tp_sell_cnt or st_str == "executed":
                                            order_confirmed = True
                                        elif st_str in ("canceled", "cancelled") and f_cnt == 0:
                                            order_confirmed = False
                                    except Exception:
                                        order_confirmed = None
                                    if order_confirmed is True or (order_confirmed is None and pos_matches_after_tp):
                                        tp_triggered = True
                            elif mkt_result not in ("yes", "no") and cur_bid is not None and cur_bid >= float(tp_int):
                                if pos_matches_after_tp and live_resting_ids is not None:
                                    tp_triggered = True

                        if tp_triggered:
                            exit_p_dollars = round(tp_int / 100.0, 4)
                            if runner_cnt == 0:
                                # Full-leg Auto-TP exit
                                exit_fee = compute_kalshi_maker_fee_dollars(cnt, exit_p_dollars)
                                gross_payout = round(cnt * exit_p_dollars, 2)
                                net_payout = round(gross_payout - exit_fee, 2)
                                realized_pnl = round(net_payout - cost_usd, 2)

                                lg["leg_status"] = "TP_HIT"
                                lg["exit_price_cents"] = float(tp_int)
                                lg["exit_fee_usd"] = round(exit_fee, 2)
                                lg["payout_usd"] = net_payout
                                lg["realized_pnl_usd"] = realized_pnl
                                lg["unrealized_pnl_usd"] = 0.0
                                lg["exited_at"] = now_iso
                                rep.setdefault("decision_log", []).append(
                                    f"[{now_et_str}] حد سود خودکار (Auto-TP) پایه {tkr} در قیمت {tp_int}¢ کامل نقد شد "
                                    f"({cnt} قرارداد · سود خالص پایه: ${realized_pnl:+.2f})."
                                )
                                rep_changed = True

                                p_oid = str(lg.get("order_id") or "")
                                if exec_mode == "DRY_RUN" and p_oid in paper_by_id:
                                    pt = paper_by_id[p_oid]
                                    if pt.get("status") in ("open", "resting"):
                                        pt["status"] = "settled"
                                        pt["outcome"] = "WIN" if realized_pnl >= 0 else "LOSS"
                                        pt["payout_usd"] = net_payout
                                        pt["pnl_usd"] = realized_pnl
                                        pt["settled_source"] = f"auto_tp_hit:{tp_int}c"
                                        pt["settled_at"] = now_iso
                                        paper_changed = True
                                continue
                            else:
                                # Partial Free-Roll TP hit: recover basket principal & keep `runner_cnt` free to 17:00 ET
                                partial_fee = compute_kalshi_maker_fee_dollars(tp_sell_cnt, exit_p_dollars)
                                partial_net_payout = round(round(tp_sell_cnt * exit_p_dollars, 2) - partial_fee, 2)
                                sold_cost_share = round(cost_usd * (tp_sell_cnt / cnt), 2)

                                lg["freeroll_tp_filled"] = True
                                lg["freeroll_tp_payout_usd"] = partial_net_payout
                                lg["freeroll_tp_fee_usd"] = round(partial_fee, 2)
                                lg["exit_price_cents"] = float(tp_int)
                                lg["exit_fee_usd"] = round(partial_fee, 2)
                                lg["realized_pnl_usd"] = round(partial_net_payout - sold_cost_share, 2)
                                lg["leg_status"] = "FREEROLL_RUNNER"
                                freeroll_already_hit = True
                                rep.setdefault("decision_log", []).append(
                                    f"[{now_et_str}] خروج Free-Roll پله ۱ ({tkr}) در {tp_int}¢ انجام شد: "
                                    f"{tp_sell_cnt} قرارداد نقد شد (${partial_net_payout:.2f} بازگشت سرمایه) و "
                                    f"{runner_cnt} قرارداد Runner بدون ریسک تا تسویه ۱۷:۰۰ نگهداری می‌شود."
                                )
                                rep_changed = True

                    # 2) Check 17:00 ET Settlement (strictly on filled contracts `cnt`, $0.00 exit fee)
                    won_yes: Optional[bool] = None
                    settle_gold_price: Optional[float] = mkt_exp_val

                    resolved_map_px = (
                        settled_map.get(t_date)
                        if (t_date and t_date in settled_map and settled_map[t_date] > 0)
                        else (
                            settled_map.get(rep_ev_sd)
                            if (rep_ev_sd and rep_ev_sd in settled_map and settled_map[rep_ev_sd] > 0)
                            else None
                        )
                    )
                    if mkt_result in ("yes", "no"):
                        won_yes = mkt_result == "yes"
                        if settle_gold_price is None and resolved_map_px is not None:
                            settle_gold_price = resolved_map_px
                    elif resolved_map_px is not None:
                        settle_gold_price = round(float(resolved_map_px), 2)
                        st_type = str(lg.get("strike_type") or "greater").lower()
                        fl = lg.get("floor_strike")
                        cp = lg.get("cap_strike")
                        if fl is not None or cp is not None:
                            yw, _, _, _ = evaluate_strike_on_twins(
                                strike_type=st_type,
                                floor_strike=float(fl) if fl is not None else None,
                                cap_strike=float(cp) if cp is not None else None,
                                projected_closes=[settle_gold_price],
                            )
                            won_yes = bool(yw == 1)

                    if won_yes is not None:
                        user_won = (won_yes and side == "YES") or ((not won_yes) and side == "NO")
                        if freeroll_already_hit and runner_cnt > 0:
                            locked_payout = _clean_num(lg.get("freeroll_tp_payout_usd"), 0.0, 2)
                            locked_fee = _clean_num(lg.get("freeroll_tp_fee_usd"), 0.0, 2)
                            runner_payout = round(float(runner_cnt) if user_won else 0.0, 2)
                            payout = round(locked_payout + runner_payout, 2)
                            realized_pnl = round(payout - cost_usd, 2)
                            lg["leg_status"] = "SETTLED_WIN" if (user_won or realized_pnl >= 0) else "SETTLED_LOSS"
                            lg["exit_price_cents"] = 100.0 if user_won else float(lg.get("exit_price_cents") or 0.0)
                            lg["exit_fee_usd"] = locked_fee
                        else:
                            payout = round(float(cnt) if user_won else 0.0, 2)
                            realized_pnl = round(payout - cost_usd, 2)
                            lg["leg_status"] = "SETTLED_WIN" if user_won else "SETTLED_LOSS"
                            lg["exit_price_cents"] = 100.0 if user_won else 0.0
                            lg["exit_fee_usd"] = 0.0

                        lg["contracts"] = cnt
                        lg["payout_usd"] = payout
                        lg["realized_pnl_usd"] = realized_pnl
                        lg["unrealized_pnl_usd"] = 0.0
                        lg["settlement_gold_price"] = settle_gold_price
                        lg["exited_at"] = now_iso
                        if is_pullback_leg:
                            lg["order_status"] = "FILLED"
                            lg["order_status_label"] = _format_leg2_pullback_status_label(lg)
                        gold_px_txt = f" (تسویه طلا: ${settle_gold_price:,.2f})" if settle_gold_price else ""
                        rep.setdefault("decision_log", []).append(
                            f"[{now_et_str}] تسویه نهایی ۱۷:۰۰ پایه {tkr} ({cnt} قرارداد پرشده · کارمزد خروج $0.00){gold_px_txt}: "
                            f"{'برنده ✓' if user_won else 'بازنده ✕'} (PnL پایه: ${realized_pnl:+.2f})."
                        )
                        rep_changed = True

                        p_oid = str(lg.get("order_id") or "")
                        if exec_mode == "DRY_RUN" and p_oid in paper_by_id:
                            pt = paper_by_id[p_oid]
                            if pt.get("status") in ("open", "resting"):
                                pt["status"] = "settled"
                                pt["outcome"] = "WIN" if realized_pnl >= 0 else "LOSS"
                                pt["payout_usd"] = payout
                                pt["pnl_usd"] = realized_pnl
                                pt["settled_source"] = (
                                    f"kalshi_finalized:{settle_gold_price or mkt_result}"
                                    if mkt_result in ("yes", "no")
                                    else f"excel_close:{settle_gold_price}"
                                )
                                pt["settled_at"] = now_iso
                                paper_changed = True
                        continue

                    # 3) Still OPEN / PARTIAL / FREEROLL_RUNNER -> update mark-to-market unrealized_pnl_usd on FILLED contracts only
                    if cur_bid is not None:
                        if freeroll_already_hit and runner_cnt > 0:
                            sold_cost_share = round(cost_usd * (tp_sell_cnt / cnt), 2)
                            rem_cost_share = round(cost_usd - sold_cost_share, 2)
                            mark_val = round(runner_cnt * (cur_bid / 100.0), 2)
                            unrl = round(mark_val - rem_cost_share, 2)
                        else:
                            mark_val = round(cnt * (cur_bid / 100.0), 2)
                            unrl = round(mark_val - cost_usd, 2)
                    else:
                        unrl = _clean_num(lg.get("unrealized_pnl_usd"), 0.0, 2)
                    if lg.get("unrealized_pnl_usd") != unrl:
                        lg["unrealized_pnl_usd"] = unrl
                        rep_changed = True

                # Recompute parent report aggregates
                was_closed = self._recompute_report_aggregates(rep, dt_now)
                if was_closed:
                    closed_now_cnt += 1
                    rep_changed = True
                    self._push_event(
                        "INFO",
                        f"پوزیشن {rep.get('event_ticker')} ({rep.get('target_date')}) بسته شد: "
                        f"{rep.get('status_label_fa')} · PnL=${_clean_num(rep.get('realized_pnl_usd')):+,.2f} "
                        f"({_clean_num(rep.get('roi_pct')):+.1f}%).",
                        now_utc=dt_now,
                        timeframe=rep.get("timeframe"),
                        target_date=rep.get("target_date"),
                        event_ticker=rep.get("event_ticker"),
                    )

                if rep_changed:
                    rep["updated_at_utc"] = now_iso
                    rep["updated_at_et"] = now_et_str
                    updated_cnt += 1

            if paper_changed:
                self.kalshi_manager._save_paper_trades(paper_trades)
            if updated_cnt > 0:
                self._save_reports(reports)

            return {
                "checked_open_reports": checked_open,
                "updated_reports": updated_cnt,
                "closed_now": closed_now_cnt,
            }

    @staticmethod
    def _recompute_report_aggregates(rep: Dict[str, Any], dt_now: datetime.datetime) -> bool:
        legs = rep.get("legs") or []
        if not legs:
            return False

        def _leg_filled_contracts(lg_item: Dict[str, Any]) -> int:
            if lg_item.get("filled_contracts") is not None:
                return max(0, int(lg_item.get("filled_contracts") or 0))
            if str(lg_item.get("leg_status") or "").upper() == "CANCELED":
                return 0
            return max(0, int(lg_item.get("contracts") or 0))

        total_contracts = sum(_leg_filled_contracts(lg) for lg in legs)
        resting_contracts = sum(
            max(0, int(lg.get("remaining_contracts") or 0))
            for lg in legs
            if str(lg.get("leg_status") or "").upper() in ("RESTING", "PARTIAL")
        )
        committed_resting_cost = round(
            sum(
                _clean_num(lg.get("committed_cost_usd"), 0.0, 2)
                for lg in legs
                if str(lg.get("leg_status") or "").upper() in ("RESTING", "PARTIAL")
            ),
            2,
        )
        total_cost = round(sum(_clean_num(lg.get("total_cost_usd"), 0.0, 2) for lg in legs), 2)
        total_fee = round(
            sum(
                _clean_num(lg.get("fee_dollars"), 0.0, 2) + _clean_num(lg.get("exit_fee_usd"), 0.0, 2)
                for lg in legs
            ),
            2,
        )
        open_legs = [
            lg
            for lg in legs
            if str(lg.get("leg_status") or "OPEN").upper() in ("OPEN", "RESTING", "PARTIAL", "FREEROLL_RUNNER")
        ]
        closed_legs = [
            lg
            for lg in legs
            if str(lg.get("leg_status") or "").upper() in ("TP_HIT", "SETTLED_WIN", "SETTLED_LOSS")
        ]

        locked_proceeds_on_open = sum(
            _clean_num(lg.get("freeroll_tp_payout_usd"), 0.0, 2)
            for lg in open_legs
            if lg.get("freeroll_tp_filled")
        )
        raw_open_cost = sum(_clean_num(lg.get("total_cost_usd"), 0.0, 2) for lg in open_legs)
        open_exp = round(max(0.0, raw_open_cost - locked_proceeds_on_open), 2)
        unrealized = round(sum(_clean_num(lg.get("unrealized_pnl_usd"), 0.0, 2) for lg in open_legs), 2)
        partial_realized_open = sum(
            _clean_num(lg.get("realized_pnl_usd"), 0.0, 2)
            for lg in open_legs
            if lg.get("freeroll_tp_filled") and lg.get("realized_pnl_usd") is not None
        )
        realized_sum = round(
            sum(_clean_num(lg.get("realized_pnl_usd"), 0.0, 2) for lg in closed_legs) + partial_realized_open,
            2,
        )

        rep["total_contracts"] = total_contracts
        rep["resting_contracts"] = resting_contracts
        rep["committed_resting_cost_usd"] = committed_resting_cost
        rep["total_cost_usd"] = total_cost
        rep["total_fee_usd"] = total_fee
        rep["open_exposure_usd"] = open_exp
        rep["unrealized_pnl_usd"] = unrealized

        settle_prices = [
            lg.get("settlement_gold_price")
            for lg in legs
            if lg.get("settlement_gold_price") is not None
        ]
        if settle_prices:
            rep["settlement_gold_price"] = _clean_opt_num(settle_prices[-1], 2)

        prev_status = str(rep.get("status") or "OPEN")
        if len(open_legs) == 0 and len(closed_legs) > 0:
            rep["realized_pnl_usd"] = realized_sum
            rep["net_pnl_usd"] = realized_sum
            rep["roi_pct"] = round((realized_sum / total_cost) * 100.0, 2) if total_cost > 0 else 0.0
            all_tp = all(str(lg.get("leg_status")).upper() == "TP_HIT" for lg in closed_legs)
            any_tp = any(
                str(lg.get("leg_status")).upper() == "TP_HIT" or bool(lg.get("freeroll_tp_filled"))
                for lg in closed_legs
            )
            if all_tp:
                new_status = "TP_HIT"
                reason_fa = "نقدشده کامل توسط حد سود هوشمند (Auto-TP ✓)"
            elif realized_sum >= 0:
                new_status = "SETTLED_WIN"
                reason_fa = (
                    "تسویه برنده ساعت ۱۷:۰۰ (به همراه بازگشت اصل سرمایه با خروج Free-Roll ✓)"
                    if any_tp
                    else "تسویه برنده قرارداد در ساعت ۱۷:۰۰ نیویورک ✓"
                )
            else:
                new_status = "SETTLED_LOSS"
                reason_fa = "تسویه بازنده قرارداد در ساعت ۱۷:۰۰ نیویورک"

            rep["status"] = new_status
            rep["status_label_fa"] = STATUS_LABELS_FA[new_status]
            rep["exit_reason_fa"] = reason_fa
            rep["is_locked_final"] = True
            if not rep.get("closed_at_utc"):
                rep["closed_at_utc"] = dt_now.isoformat()
                rep["closed_at_et"] = _format_et_str(dt_now)
            return prev_status in ("OPEN", "FREEROLL_RUNNER")
        else:
            has_any_realized = bool(closed_legs) or any(lg.get("freeroll_tp_filled") for lg in open_legs)
            rep["realized_pnl_usd"] = realized_sum if has_any_realized else None
            net_now = round(realized_sum + unrealized, 2)
            rep["net_pnl_usd"] = net_now
            rep["roi_pct"] = round((net_now / total_cost) * 100.0, 2) if total_cost > 0 else 0.0
            if any(bool(lg.get("freeroll_tp_filled")) for lg in legs):
                rep["status"] = "FREEROLL_RUNNER"
                rep["status_label_fa"] = STATUS_LABELS_FA["FREEROLL_RUNNER"]
                rep["exit_reason_fa"] = "اصل سرمایه با Free-Roll نقد شد · Runner آزاد تا تسویه ۱۷:۰۰"
            return False

    # ---- Step B: Discover Active Open Kalshi Event & Matched PENDING Dataset Target ----
    def _compute_target_entry_window_et(
        self,
        *,
        timeframe: str,
        target_date: str,
        cfg: Dict[str, Any],
        settlement_date: Optional[str] = None,
        prof: Optional[Dict[str, Any]] = None,
        pq_path: Optional[Path] = None,
    ) -> Tuple[datetime.datetime, datetime.datetime]:
        """
        Build full timezone-aware `America/New_York` entry window datetimes `(start_dt, cutoff_dt)`
        anchored strictly on `target_date` for DAILY contracts (and `[week_start_date, settlement_date]`
        for WEEKLY contracts) so T-1 evening sessions never evaluate as past T's 15:45 ET cutoff.
        """
        _, start_mins = _parse_hhmm_minutes(cfg["entry_window_start_et"], "start")
        _, cutoff_mins = _parse_hhmm_minutes(cfg["entry_window_cutoff_et"], "cutoff")
        sh, sm = divmod(start_mins, 60)
        ch, cm = divmod(cutoff_mins, 60)

        tf = "weekly" if str(timeframe or "daily").strip().lower() == "weekly" else "daily"
        t_date = datetime.date.fromisoformat(str(target_date).strip())

        if tf == "weekly":
            start_d = t_date - datetime.timedelta(days=t_date.weekday())
            end_d = t_date
            if settlement_date:
                try:
                    end_d = datetime.date.fromisoformat(str(settlement_date).strip())
                except ValueError:
                    end_d = t_date
            if prof is not None and pq_path is not None:
                try:
                    audit = self.engine.get_dataset_audit(prof["id"], pq_path)
                    wk_row = next(
                        (
                            w
                            for w in (audit.get("weekly_dates") or [])
                            if str(w.get("date") or "") == str(target_date).strip()
                        ),
                        None,
                    )
                    if wk_row:
                        ws_raw = str(wk_row.get("week_start_date") or "").strip()
                        we_raw = str(wk_row.get("week_end_date") or "").strip()
                        if ws_raw:
                            start_d = datetime.date.fromisoformat(ws_raw)
                        if not settlement_date and we_raw:
                            end_d = datetime.date.fromisoformat(we_raw)
                except Exception:
                    pass
            if start_d > end_d:
                start_d = end_d
        else:
            start_d = t_date
            end_d = t_date

        eff_start_d = (
            start_d - datetime.timedelta(days=1)
            if start_mins > cutoff_mins
            else start_d
        )
        target_window_start_dt = datetime.datetime(
            eff_start_d.year, eff_start_d.month, eff_start_d.day, sh, sm, 0, tzinfo=NY_TZ
        )
        target_window_cutoff_dt = datetime.datetime(
            end_d.year, end_d.month, end_d.day, ch, cm, 0, tzinfo=NY_TZ
        )
        return target_window_start_dt, target_window_cutoff_dt

    def _discover_open_event_and_pending_target(
        self,
        *,
        prof: Dict[str, Any],
        pq_path: Path,
        timeframe: str,
        now_utc: datetime.datetime,
    ) -> Tuple[Optional[Dict[str, Any]], Optional[str], Optional[str]]:
        """
        Find the live open Kalshi event for `timeframe` (`KXGOLDD` for daily, `KXGOLDW` for weekly)
        and match it strictly to an unsettled `PENDING` row in the Parquet dataset.
        Uses the shared `kalshi_manager` public cache (with automatic last-good board fallback on HTTP 429).
        Never runs on settled events or mismatched dates.
        Returns `(open_event_dict, matched_pending_target_date, skip_note)`.
        """
        tf = "weekly" if timeframe == "weekly" else "daily"
        d_series = str(prof.get("kalshi_daily_series") or "KXGOLDD").strip().upper()
        w_series = str(prof.get("kalshi_weekly_series") or "KXGOLDW").strip().upper()
        audit = self.engine.get_dataset_audit(prof["id"], pq_path)

        series_to_check = [w_series] if tf == "weekly" else [d_series, w_series]
        open_events_by_tkr: Dict[str, Dict[str, Any]] = {}
        fetch_errors: List[str] = []

        for s_tkr in series_to_check:
            if not s_tkr:
                continue
            try:
                res = self.kalshi_manager._cached_public_get(
                    cache_key=f"mkts_open:{s_tkr}",
                    endpoint_path="/markets",
                    params={"series_ticker": s_tkr, "status": "open", "limit": 200},
                    force_refresh=False,
                )
            except Exception as exc:
                fetch_errors.append(f"{s_tkr}: {exc}")
                continue

            for raw_m in res.get("markets") or []:
                nm = self.kalshi_manager._normalize_market_dict(raw_m, series_ticker=s_tkr)
                if not nm.get("is_tradable"):
                    continue
                ev_tkr = nm.get("event_ticker") or ""
                if not ev_tkr:
                    continue
                if ev_tkr not in open_events_by_tkr:
                    open_events_by_tkr[ev_tkr] = {
                        "event_ticker": ev_tkr,
                        "series_ticker": s_tkr,
                        "settlement_date": nm.get("settlement_date"),
                        "settlement_time_et": nm.get("settlement_time_et"),
                        "markets": [],
                    }
                open_events_by_tkr[ev_tkr]["markets"].append(nm)

            # Enrich settlement_date from /events payload (authoritative for holiday early-settlement weeks)
            try:
                ev_res = self.kalshi_manager._cached_public_get(
                    cache_key=f"events:{s_tkr}",
                    endpoint_path="/events",
                    params={"series_ticker": s_tkr, "limit": 25},
                    force_refresh=False,
                )
                for ev in ev_res.get("events") or []:
                    ev_tkr = str(ev.get("event_ticker") or "")
                    if ev_tkr in open_events_by_tkr:
                        ny_d, ny_t = extract_ny_settlement_date_and_time(ev, event_ticker=ev_tkr)
                        if ny_d:
                            open_events_by_tkr[ev_tkr]["settlement_date"] = ny_d
                        if ny_t:
                            open_events_by_tkr[ev_tkr]["settlement_time_et"] = ny_t
            except Exception:
                pass

        if not open_events_by_tkr:
            if fetch_errors:
                return (
                    None,
                    None,
                    f"MARKET_DATA_UNAVAILABLE: خطای موقت در دریافت تابلوی کالشی ({' | '.join(fetch_errors)})",
                )
            return None, None, f"هیچ رویداد باز فعالی در کالشی برای افق {tf.upper()} یافت نشد."

        candidates = sorted(
            open_events_by_tkr.values(),
            key=lambda e: (e.get("settlement_date") or "9999-99-99", e["event_ticker"]),
        )

        if tf == "daily":
            pending_daily_dates = {
                str(d["date"])
                for d in (audit.get("dates") or [])
                if str(d.get("actual_dir") or "").upper() == "PENDING"
            }
            # Prefer KXGOLDD exact PENDING match first, then Friday final-24h KXGOLDW
            ordered_daily = sorted(
                candidates,
                key=lambda e: (
                    0 if e["series_ticker"] == d_series else 1,
                    e.get("settlement_date") or "9999-99-99",
                ),
            )
            for ev in ordered_daily:
                sd = str(ev.get("settlement_date") or "")
                if not sd or sd not in pending_daily_dates:
                    continue
                if ev["series_ticker"] == w_series:
                    ok_24h, _ = KalshiTradingManager.is_weekly_contract_allowed_in_daily_mode(
                        sd, sd, now_utc=now_utc
                    )
                    if not ok_24h:
                        continue
                return ev, sd, None
            return (
                None,
                None,
                "رویداد باز روزانه منطبق با تاریخ PENDING دیتاست (یا در پنجره ۲۴ساعته مجاز) یافت نشد.",
            )

        # WEEKLY mode: match open KXGOLDW settlement_date to PENDING weekly row (`week_start_date <= sd <= week_end_date`)
        pending_weeks = [
            w
            for w in (audit.get("weekly_dates") or [])
            if str(w.get("actual_dir") or "").upper() == "PENDING"
        ]
        for ev in candidates:
            if ev["series_ticker"] != w_series:
                continue
            sd = str(ev.get("settlement_date") or "")
            if not sd:
                continue
            exact_w = next((w for w in pending_weeks if str(w.get("date")) == sd), None)
            if exact_w:
                return ev, str(exact_w["date"]), None
            range_w = next(
                (
                    w
                    for w in pending_weeks
                    if str(w.get("week_start_date") or "") <= sd <= str(w.get("week_end_date") or "")
                ),
                None,
            )
            if range_w:
                return ev, str(range_w["date"]), None

        return None, None, "رویداد باز هفتگی KXGOLDW منطبق با هفته PENDING دیتاست یافت نشد."

    # ---- Full Synchronous Cycle (`run_once_sync`) ----
    def run_once_sync(
        self,
        *,
        ignore_time_window: bool = False,
        reset_day_lock: bool = False,
        now_utc: Optional[datetime.datetime] = None,
        trigger_source: str = "SCHEDULER",
    ) -> Dict[str, Any]:
        with self._cycle_thread_lock:
            dt_now = now_utc or datetime.datetime.now(datetime.timezone.utc)
            now_iso = dt_now.isoformat()
            now_et_dt = dt_now.astimezone(NY_TZ)
            now_et_str = _format_et_str(dt_now)
            now_mins = now_et_dt.hour * 60 + now_et_dt.minute
            today_et_date = now_et_dt.strftime("%Y-%m-%d")

            cfg = self.get_config()
            _, start_mins = _parse_hhmm_minutes(cfg["entry_window_start_et"], "start")
            _, cutoff_mins = _parse_hhmm_minutes(cfg["entry_window_cutoff_et"], "cutoff")
            clock_in_window = _is_ny_clock_in_window(now_et_dt, start_mins, cutoff_mins)

            # Step 0: Automatic post-17:00 NY (`17:05 / 17:20 / 18:00 ET`) & pre-AutoPilot Gold `GC=F` candle settlement
            price_sync_summary = self._maybe_run_auto_price_sync(
                dt_now=dt_now,
                cfg=cfg,
                trigger_source=trigger_source,
            )

            # Step A: Always monitor, mark-to-market, Auto-TP & settle open positions
            reconcile_summary = self.reconcile_open_positions(now_utc=dt_now)

            # Finalize any WAITING_FOR_EDGE records whose target_date entry_window_cutoff_dt has truly passed
            self._finalize_expired_waiting_reports(dt_now, cfg=cfg)

            is_manual_run_now = trigger_source == "RUN_NOW"
            should_evaluate_entries = bool(cfg["enabled"]) or is_manual_run_now

            timeframe_outcomes: Dict[str, Any] = {}

            if not should_evaluate_entries:
                summary = {
                    "timestamp_utc": now_iso,
                    "timestamp_et": now_et_str,
                    "trigger_source": trigger_source,
                    "in_entry_window": clock_in_window,
                    "price_sync": price_sync_summary,
                    "reconcile": reconcile_summary,
                    "entry_evaluated": False,
                    "reason": "اتوپایلوت خاموش است (فقط پایش و تسویه پوزیشن‌های باز انجام شد).",
                    "timeframes": timeframe_outcomes,
                }
                self._last_check_utc = now_iso
                self._last_check_et = now_et_str
                self._last_cycle_summary = summary
                return summary

            prof, pq_path = self._resolve_active_profile_and_parquet()

            # Optional once-per-ET-day Read-Only Google Sheet sync (only during trading window or manual Run Now)
            if (
                cfg["auto_sync_sheets"]
                and self.sync_profile_fn is not None
                and (ignore_time_window or clock_in_window)
                and self._last_auto_sync_et_date != today_et_date
            ):
                self._last_auto_sync_et_date = today_et_date
                try:
                    sync_res = self.sync_profile_fn(prof["id"])
                    if sync_res.get("synced"):
                        self._push_event(
                            "INFO",
                            f"همگام‌سازی خودکار Read-Only شیت اکسل برای روز {today_et_date} انجام شد.",
                            now_utc=dt_now,
                        )
                except Exception as exc:
                    self._push_event(
                        "WARN",
                        f"همگام‌سازی خودکار شیت رد شد (ادامه با آخرین Parquet معتبر): {exc}",
                        now_utc=dt_now,
                    )

            active_timeframes: List[str] = []
            if cfg["daily_enabled"]:
                active_timeframes.append("daily")
            if cfg["weekly_enabled"]:
                active_timeframes.append("weekly")

            any_in_target_window = False
            any_entry_evaluated = False

            for tf in active_timeframes:
                try:
                    tf_res = self._evaluate_timeframe_entry(
                        prof=prof,
                        pq_path=pq_path,
                        timeframe=tf,
                        cfg=cfg,
                        dt_now=dt_now,
                        ignore_time_window=ignore_time_window,
                        reset_day_lock=reset_day_lock,
                        trigger_source=trigger_source,
                    )
                    timeframe_outcomes[tf] = tf_res
                    act = str(tf_res.get("action") or "")
                    if tf_res.get("in_target_window"):
                        any_in_target_window = True
                    if act not in ("WAITING_FOR_WINDOW", "PAST_ENTRY_CUTOFF"):
                        any_entry_evaluated = True
                except Exception as exc:
                    err_msg = f"خطا در بررسی افق {tf.upper()}: {exc}"
                    timeframe_outcomes[tf] = {"action": "ERROR", "message": err_msg}
                    self._push_event("ERROR", err_msg, now_utc=dt_now, timeframe=tf)

            summary: Dict[str, Any] = {
                "timestamp_utc": now_iso,
                "timestamp_et": now_et_str,
                "trigger_source": trigger_source,
                "in_entry_window": any_in_target_window if active_timeframes else clock_in_window,
                "ignore_time_window": ignore_time_window,
                "price_sync": price_sync_summary,
                "reconcile": reconcile_summary,
                "entry_evaluated": any_entry_evaluated,
                "timeframes": timeframe_outcomes,
            }
            if not any_entry_evaluated and timeframe_outcomes:
                first_msg = next(
                    (str(v.get("message")) for v in timeframe_outcomes.values() if v.get("message")),
                    None,
                )
                if first_msg:
                    summary["reason"] = first_msg

            self._last_check_utc = now_iso
            self._last_check_et = now_et_str
            self._last_cycle_summary = summary
            return summary

    def _finalize_expired_waiting_reports(
        self,
        dt_now: datetime.datetime,
        cfg: Optional[Dict[str, Any]] = None,
    ) -> None:
        reports = self._load_reports()
        has_candidates = any(
            r.get("status") in WAITING_POSITION_STATUSES
            or (r.get("source") == "AUTOPILOT" and r.get("tranche_stage") == "TRANCHE_1_OPEN")
            for r in reports
        )
        if not has_candidates:
            return

        now_iso = dt_now.isoformat()
        now_et_dt = dt_now.astimezone(NY_TZ)
        now_et_str = _format_et_str(dt_now)
        eff_cfg = cfg or self.get_config()

        prof: Optional[Dict[str, Any]] = None
        pq_path: Optional[Path] = None
        try:
            prof, pq_path = self._resolve_active_profile_and_parquet()
        except Exception:
            pass

        reports_by_id = {str(r.get("report_id") or ""): r for r in reports if r.get("report_id")}
        changed = False

        for rep in reports:
            rep_status = str(rep.get("status") or "")
            is_waiting = rep_status in WAITING_POSITION_STATUSES
            is_open_t1 = (
                rep.get("source") == "AUTOPILOT"
                and rep.get("tranche_stage") == "TRANCHE_1_OPEN"
                and not is_waiting
            )
            if not (is_waiting or is_open_t1):
                continue

            rep_tdate = str(rep.get("target_date") or "").strip()
            if not rep_tdate:
                continue
            rep_tf = str(rep.get("timeframe") or "daily").strip().lower()
            ev_sd, _ = extract_ny_settlement_date_and_time(
                {}, event_ticker=str(rep.get("event_ticker") or "")
            )
            try:
                _, target_cutoff_dt = self._compute_target_entry_window_et(
                    timeframe=rep_tf,
                    target_date=rep_tdate,
                    cfg=eff_cfg,
                    settlement_date=ev_sd,
                    prof=prof,
                    pq_path=pq_path,
                )
            except Exception:
                continue

            # Strictly finalize ONLY when NY timestamp has truly passed target_date's cutoff datetime
            if now_et_dt <= target_cutoff_dt:
                continue

            cutoff_lbl = _format_et_str(target_cutoff_dt)
            if is_waiting:
                is_t2_rec = (
                    int(rep.get("tranche_number") or 1) == 2
                    or str(rep.get("idempotency_key") or "").endswith(":T2")
                    or bool(rep.get("parent_report_id"))
                )
                if rep_status == "WAITING_PULLBACK_ANTI_CHASE":
                    final_st = "T2_SKIPPED_ANTI_CHASE" if is_t2_rec else "SKIPPED_ANTI_CHASE"
                    unlock_hint = (
                        f"احتمال ضمنی لنگر به ≤ {P0_ANTI_CHASE_UNLOCK_CENTS:.0f}¢"
                        if rep.get("volatility_source") == "KALSHI_LIVE_LADDER"
                        else "قیمت به ≤ ۰.۴۵ ATR"
                    )
                    reason_txt = (
                        f"پایان پنجره ورود روز هدف {rep_tdate} ({cutoff_lbl}) بدون پولبک {unlock_hint} "
                        f"پس از فعال‌شدن قفل ضدتعقیب (Anti-Chase) ➔ {final_st}."
                    )
                else:
                    final_st = "SKIPPED_NO_EDGE"
                    reason_txt = (
                        f"زمان پنجره ورود روز هدف {rep_tdate} ({cutoff_lbl}) به پایان رسید "
                        "و هیچ استرایکی به حد نصاب برتری خالص (Min Net Edge) نرسید."
                    )

                rep["status"] = final_st
                rep["status_label_fa"] = STATUS_LABELS_FA[final_st]
                rep["is_locked_final"] = True
                rep["tranche_stage"] = "CYCLE_COMPLETE"
                rep["exit_reason_fa"] = reason_txt
                rep["updated_at_utc"] = now_iso
                rep["updated_at_et"] = now_et_str
                rep["closed_at_utc"] = now_iso
                rep["closed_at_et"] = now_et_str
                rep.setdefault("decision_log", []).append(f"[{now_et_str}] {reason_txt}")

                parent_id = str(rep.get("parent_report_id") or "")
                if parent_id and parent_id in reports_by_id:
                    p_rep = reports_by_id[parent_id]
                    p_rep["tranche_stage"] = "CYCLE_COMPLETE"
                    p_rep["t2_status"] = final_st
                    p_rep["linked_t2_report_id"] = rep.get("report_id")
                    p_rep["updated_at_utc"] = now_iso
                    p_rep["updated_at_et"] = now_et_str

                changed = True
                self._push_event(
                    "INFO",
                    f"پایان پنجره ورود {rep_tdate} برای {rep.get('event_ticker')} ➔ {final_st} ثبت شد.",
                    now_utc=dt_now,
                    timeframe=rep.get("timeframe"),
                    target_date=rep.get("target_date"),
                    event_ticker=rep.get("event_ticker"),
                )
            elif is_open_t1:
                rep["tranche_stage"] = "CYCLE_COMPLETE"
                if not rep.get("t2_status"):
                    rep["t2_status"] = (
                        "T2_SKIPPED_ANTI_CHASE"
                        if rep.get("t2_anti_chase_triggered")
                        else "T2_WINDOW_EXPIRED"
                    )
                rep["updated_at_utc"] = now_iso
                rep["updated_at_et"] = now_et_str
                rep.setdefault("decision_log", []).append(
                    f"[{now_et_str}] پایان پنجره ورود روز هدف ({cutoff_lbl}) بدون شلیک قسط دوم — چرخه ورود روی قسط اول بسته شد (CYCLE_COMPLETE)."
                )
                changed = True

        if changed:
            self._save_reports(reports)

    def _evaluate_timeframe_entry(
        self,
        *,
        prof: Dict[str, Any],
        pq_path: Path,
        timeframe: str,
        cfg: Dict[str, Any],
        dt_now: datetime.datetime,
        ignore_time_window: bool,
        reset_day_lock: bool,
        trigger_source: str,
    ) -> Dict[str, Any]:
        now_iso = dt_now.isoformat()
        now_et_dt = dt_now.astimezone(NY_TZ)
        now_et_str = _format_et_str(dt_now)
        _, start_mins = _parse_hhmm_minutes(cfg["entry_window_start_et"], "start")
        _, cutoff_mins = _parse_hhmm_minutes(cfg["entry_window_cutoff_et"], "cutoff")

        exec_mode = str(cfg["execution_mode"]).upper()
        kalshi_mode = "live" if exec_mode == "LIVE" else "dry_run"

        if exec_mode == "LIVE" and not self.kalshi_manager.get_public_status().get("connected"):
            msg = "حالت LIVE انتخاب شده اما کلید Kalshi API متصل نیست؛ اجرای سفارش متوقف شد."
            self._push_event("ERROR", msg, now_utc=dt_now, timeframe=timeframe)
            return {"action": "BLOCKED_NO_LIVE_KEY", "message": msg}

        open_ev, target_date, skip_note = self._discover_open_event_and_pending_target(
            prof=prof,
            pq_path=pq_path,
            timeframe=timeframe,
            now_utc=dt_now,
        )
        if not open_ev or not target_date:
            if skip_note and skip_note.startswith("MARKET_DATA_UNAVAILABLE:"):
                clean_err = skip_note.split("MARKET_DATA_UNAVAILABLE:", 1)[1].strip()
                self._push_event("WARN", clean_err, now_utc=dt_now, timeframe=timeframe)
                return {
                    "action": "MARKET_DATA_UNAVAILABLE",
                    "status": "MARKET_DATA_UNAVAILABLE",
                    "active_ask_count": 0,
                    "message": clean_err,
                }
            return {"action": "NO_MATCHED_OPEN_EVENT", "message": skip_note or "رویداد باز منطبق یافت نشد."}

        event_ticker = str(open_ev["event_ticker"])
        series_ticker = str(open_ev["series_ticker"])
        ev_settlement_date = str(open_ev.get("settlement_date") or "").strip() or None
        idem_key = f"{timeframe}:{target_date}:{event_ticker}:{exec_mode}"
        t2_idem_key = f"{idem_key}:T2"
        two_tranche_cfg_on = (timeframe == "daily") and bool(cfg.get("anchor_two_tranche_enabled", True))

        # Phase 2 / 2.5 Section 1: Compute 14d Gold ATR (Tier-3 fallback) & lock daily P0 + anchor_ticker at/after T-1 18:05 ET
        atr_14d = (
            self.compute_atr_14d(prof["id"], pq_path, target_date=target_date)
            if timeframe == "daily"
            else DEFAULT_ATR_14D_USD
        )
        anchor_meta: Optional[Dict[str, Any]] = None
        if timeframe == "daily":
            anchor_meta = self._resolve_or_lock_daily_anchor_p0(
                target_date=target_date,
                event_ticker=event_ticker,
                series_ticker=series_ticker,
                dt_now=dt_now,
                live_markets=open_ev.get("markets"),
            )

        target_window_start_dt, target_window_cutoff_dt = self._compute_target_entry_window_et(
            timeframe=timeframe,
            target_date=target_date,
            cfg=cfg,
            settlement_date=ev_settlement_date,
            prof=prof,
            pq_path=pq_path,
        )
        is_before_window = now_et_dt < target_window_start_dt
        is_past_cutoff = now_et_dt > target_window_cutoff_dt
        is_weekly_off_hours = (
            timeframe == "weekly"
            and not is_before_window
            and not is_past_cutoff
            and not _is_ny_clock_in_window(now_et_dt, start_mins, cutoff_mins)
        )
        in_target_window = (not is_before_window) and (not is_past_cutoff) and (not is_weekly_off_hours)

        reports = self._load_reports()

        # Critical 2026-12-22 Lock: ANY existing non-deleted record for `2026-12-22` (even if `tranche_stage == "TRANCHE_1_OPEN"`
        # from the previous strategy or manual entry) MUST be recognized as `CYCLE_COMPLETE` locked so zero duplicate orders fire tonight!
        tonight_22_locked: Optional[Dict[str, Any]] = None
        if not reset_day_lock and str(target_date).strip() == LOCKED_TONIGHT_TARGET_DATE:
            tonight_22_locked = next(
                (
                    r
                    for r in reports
                    if not r.get("deleted")
                    and str(r.get("target_date") or "").strip() == LOCKED_TONIGHT_TARGET_DATE
                    and str(r.get("timeframe") or "daily").strip().lower() == timeframe
                    and ":reset-" not in str(r.get("idempotency_key") or "")
                    and (
                        r.get("is_locked_final")
                        or r.get("status") in TERMINAL_LOCKED_STATUSES
                        or bool(r.get("legs"))
                        or str(r.get("tranche_stage") or "").strip().upper() == "TRANCHE_1_OPEN"
                        or r.get("strategy_id") != DUAL_PULLBACK_STRATEGY_ID
                    )
                ),
                None,
            )

        primary_locked = next(
            (
                r
                for r in reports
                if r.get("idempotency_key") == idem_key
                and r.get("source") == "AUTOPILOT"
                and (
                    r.get("is_locked_final")
                    or r.get("status") in TERMINAL_LOCKED_STATUSES
                    or str(r.get("tranche_stage") or "").strip().upper() == "TRANCHE_1_OPEN"
                )
            ),
            None,
        )
        t2_locked = next(
            (
                r
                for r in reports
                if r.get("idempotency_key") == t2_idem_key
                and r.get("source") == "AUTOPILOT"
                and (r.get("is_locked_final") or r.get("status") in TERMINAL_LOCKED_STATUSES)
            ),
            None,
        )

        if reset_day_lock and (primary_locked is not None or t2_locked is not None or tonight_22_locked is not None):
            rst_token = uuid.uuid4().hex[:6]
            for r_item in reports:
                if r_item.get("idempotency_key") in (idem_key, t2_idem_key) or (
                    str(r_item.get("target_date") or "").strip() == LOCKED_TONIGHT_TARGET_DATE
                    and str(r_item.get("timeframe") or "daily").strip().lower() == timeframe
                ):
                    r_item["idempotency_key"] = f"{r_item.get('idempotency_key') or idem_key}:reset-{rst_token}"
            self._save_reports(reports)
            primary_locked = None
            t2_locked = None
            tonight_22_locked = None

        existing_locked_ref = tonight_22_locked or t2_locked or primary_locked
        if existing_locked_ref is not None:
            return {
                "action": "IDEMPOTENT_SKIP",
                "in_target_window": in_target_window,
                "idempotency_key": idem_key,
                "tranche_stage": "CYCLE_COMPLETE",
                "existing_report_id": existing_locked_ref.get("report_id"),
                "existing_status": existing_locked_ref.get("status"),
                "target_date": target_date,
                "event_ticker": event_ticker,
                "anchor_price_p0": (anchor_meta or {}).get("anchor_price_p0"),
                "anchor_ticker": (anchor_meta or {}).get("anchor_ticker"),
                "atr_14d": atr_14d if timeframe == "daily" else None,
                "message": (
                    f"قفل ضدتکرار چرخه کامل فعال است ({idem_key} · CYCLE_COMPLETE) — وضعیت ثبت‌شده قبلی: "
                    f"{existing_locked_ref.get('status_label_fa') or existing_locked_ref.get('status')}."
                ),
            }
        cycle_state = "NO_POSITION"

        if not ignore_time_window:
            if is_before_window or is_weekly_off_hours:
                pre_p0_metrics: Dict[str, Any] = {}
                if timeframe == "daily" and anchor_meta:
                    pre_dir = "UP"
                    try:
                        pre_ch, pre_ens, pre_chs, _ = self._resolve_chain_for_autopilot(
                            profile_id=prof["id"],
                            pq_path=pq_path,
                            timeframe=timeframe,
                            configured_chain_id=cfg["daily_chain_id"],
                            target_date=target_date,
                        )
                        pre_fb = next(
                            (c for c in pre_chs["chains"] if c.get("locked_builtin") and not c.get("is_ensemble")),
                            pre_ch,
                        )
                        pre_steps = (
                            pre_fb["steps"]
                            if (pre_ch.get("is_empty") and not pre_ch.get("steps"))
                            else pre_ch["steps"]
                        )
                        pre_ar = self.smart_engine.run_auto_for_target(
                            profile_id=prof["id"],
                            parquet_path=pq_path,
                            conn=None,
                            tbl="",
                            target_date=target_date,
                            chain_steps=pre_steps,
                            min_samples=StorageManager._resolve_min_rows_value(pre_ch, timeframe="daily"),
                            max_cap=pre_ch.get("max_cap"),
                            include_today=False,
                            order_mode=str(pre_ch.get("order_mode") or "priority"),
                            timeframe="daily",
                            reference_chains=pre_chs["chains"],
                            ensemble_id=pre_ens,
                            consensus_sizing_enabled=bool(cfg["consensus_sizing_enabled"]),
                        )
                        pre_dir = str(pre_ar.get("predicted_dir") or "UP").upper()
                    except Exception:
                        pre_dir = "UP"

                    anchor_meta = (
                        self._resolve_or_lock_daily_anchor_p0(
                            target_date=target_date,
                            event_ticker=event_ticker,
                            series_ticker=series_ticker,
                            dt_now=dt_now,
                            live_markets=open_ev.get("markets"),
                            predicted_dir=pre_dir,
                        )
                        or anchor_meta
                    )
                    pre_p0_metrics = compute_live_p0_board_metrics(
                        open_ev.get("markets"),
                        predicted_dir=pre_dir,
                        anchor_price_p0=anchor_meta.get("anchor_price_p0"),
                        existing_anchor_ticker=anchor_meta.get("anchor_ticker"),
                        fallback_atr_14d=atr_14d,
                    )
                    pre_spot = (
                        _clean_opt_num(
                            self.kalshi_manager._estimate_implied_spot_from_markets(open_ev.get("markets") or []),
                            2,
                        )
                        or anchor_meta.get("anchor_price_p0")
                    )
                    self._last_phase2_telemetry = {
                        "target_date": target_date,
                        "event_ticker": event_ticker,
                        "anchor_price_p0": anchor_meta.get("anchor_price_p0"),
                        "anchor_ticker": pre_p0_metrics.get("anchor_ticker") or anchor_meta.get("anchor_ticker"),
                        "anchor_strike_val": pre_p0_metrics.get("anchor_strike_val") or anchor_meta.get("anchor_strike_val"),
                        "anchor_source": anchor_meta.get("anchor_source"),
                        "spot_price_now": pre_spot,
                        "p0_implied_cents": pre_p0_metrics.get("p0_implied_cents"),
                        "live_implied_move_usd": pre_p0_metrics.get("live_implied_move_usd"),
                        "volatility_source": pre_p0_metrics.get("volatility_source"),
                        "liquid_strikes_count": pre_p0_metrics.get("liquid_strikes_count"),
                        "atr_14d": atr_14d,
                        "favorable_move_atr": 0.0,
                        "predicted_dir": pre_dir,
                        "tranche_stage": cycle_state,
                        "anti_chase_active": False,
                        "updated_at_et": now_et_str,
                    }
                wait_win_msg = (
                    f"در انتظار شروع پنجره ورود روز هدف {target_date} برای {event_ticker} "
                    f"(اکنون: {now_et_str} · شروع پنجره: {_format_et_str(target_window_start_dt)})."
                )
                return {
                    "action": "WAITING_FOR_WINDOW",
                    "status": "WAITING_FOR_WINDOW",
                    "in_target_window": False,
                    "tranche_stage": cycle_state,
                    "target_date": target_date,
                    "event_ticker": event_ticker,
                    "anchor_price_p0": (anchor_meta or {}).get("anchor_price_p0"),
                    "anchor_ticker": pre_p0_metrics.get("anchor_ticker") or (anchor_meta or {}).get("anchor_ticker"),
                    "anchor_source": (anchor_meta or {}).get("anchor_source"),
                    "p0_implied_cents": pre_p0_metrics.get("p0_implied_cents"),
                    "live_implied_move_usd": pre_p0_metrics.get("live_implied_move_usd"),
                    "volatility_source": pre_p0_metrics.get("volatility_source"),
                    "atr_14d": atr_14d if timeframe == "daily" else None,
                    "window_start_et": _format_et_str(target_window_start_dt),
                    "window_cutoff_et": _format_et_str(target_window_cutoff_dt),
                    "message": wait_win_msg,
                }
            if is_past_cutoff:
                past_msg = (
                    f"پنجره ورود روز هدف {target_date} برای {event_ticker} به پایان رسیده است "
                    f"(پایان پنجره: {_format_et_str(target_window_cutoff_dt)})."
                )
                return {
                    "action": "PAST_ENTRY_CUTOFF",
                    "status": "PAST_ENTRY_CUTOFF",
                    "in_target_window": False,
                    "tranche_stage": cycle_state,
                    "target_date": target_date,
                    "event_ticker": event_ticker,
                    "window_cutoff_et": _format_et_str(target_window_cutoff_dt),
                    "message": past_msg,
                }

        # Resolve configured formula (or auto_top1_ensemble)
        conf_chain_id = cfg["weekly_chain_id"] if timeframe == "weekly" else cfg["daily_chain_id"]
        target_chain, ens_id, chains_state, top1_meta = self._resolve_chain_for_autopilot(
            profile_id=prof["id"],
            pq_path=pq_path,
            timeframe=timeframe,
            configured_chain_id=conf_chain_id,
            target_date=target_date,
        )
        fallback_builtin = next(
            (c for c in chains_state["chains"] if c.get("locked_builtin") and not c.get("is_ensemble")),
            target_chain,
        )
        steps = (
            fallback_builtin["steps"]
            if (target_chain.get("is_empty") and not target_chain.get("steps"))
            else target_chain["steps"]
        )
        min_s = StorageManager._resolve_min_rows_value(target_chain, timeframe=timeframe)
        max_c = target_chain.get("max_cap")
        ord_m = str(target_chain.get("order_mode") or "priority")
        cs_enabled = bool(cfg["consensus_sizing_enabled"])

        locked_daily_p0 = (
            _clean_opt_num((anchor_meta or {}).get("anchor_price_p0"), 2)
            if timeframe == "daily"
            else None
        )

        # Run strict Walk-Forward (`include_today=False` -> `Date < Target` / `Week_End_Date < Target`)
        auto_res = self.smart_engine.run_auto_for_target(
            profile_id=prof["id"],
            parquet_path=pq_path,
            conn=None,
            tbl="",
            target_date=target_date,
            chain_steps=steps,
            min_samples=min_s,
            max_cap=max_c,
            include_today=False,
            order_mode=ord_m,
            custom_base_price=locked_daily_p0 if (locked_daily_p0 and locked_daily_p0 > 0) else None,
            timeframe=timeframe,
            live_implied_spot=locked_daily_p0 if (locked_daily_p0 and locked_daily_p0 > 0) else None,
            reference_chains=chains_state["chains"],
            ensemble_id=ens_id,
            consensus_sizing_enabled=cs_enabled,
        )

        kalshi_targets = auto_res["kalshi_targets"]
        if timeframe == "daily" and locked_daily_p0 and locked_daily_p0 > 0:
            kalshi_targets["base_price_source"] = "kalshi_implied_spot"
        consensus_sizing = auto_res["consensus_sizing"]
        predicted_dir = str(auto_res["predicted_dir"]).upper()
        recommended_side = "NO" if predicted_dir == "DOWN" else "YES"
        member_votes = self._extract_member_votes_snapshot(auto_res)

        def _recompute_targets(live_spot: float) -> Dict[str, Any]:
            r_upd = self.smart_engine.run_auto_for_target(
                profile_id=prof["id"],
                parquet_path=pq_path,
                conn=None,
                tbl="",
                target_date=target_date,
                chain_steps=steps,
                min_samples=min_s,
                max_cap=max_c,
                include_today=False,
                order_mode=ord_m,
                custom_base_price=live_spot if timeframe == "daily" else None,
                timeframe=timeframe,
                live_implied_spot=live_spot,
                reference_chains=chains_state["chains"],
                ensemble_id=ens_id,
                consensus_sizing_enabled=cs_enabled,
            )["kalshi_targets"]
            if timeframe == "daily":
                r_upd["base_price_source"] = "kalshi_implied_spot"
            return r_upd

        live_bal: Optional[float] = None
        if exec_mode == "LIVE":
            try:
                live_bal = self.kalshi_manager.fetch_live_balance()["balance_dollars"]
            except Exception:
                live_bal = None

        min_edge_c = float(cfg["min_net_edge_cents"])
        min_ev_d = float(cfg.get("min_ev_per_dollar", DEFAULT_MIN_EV_PER_DOLLAR))
        min_ask_c = int(cfg.get("min_ask_cents", DEFAULT_MIN_ASK_CENTS))
        max_ask_c = int(cfg.get("max_ask_cents", DEFAULT_MAX_ASK_CENTS))
        max_spread_c = int(cfg.get("max_spread_cents", DEFAULT_MAX_SPREAD_CENTS))
        runner_tp_c = cfg.get("runner_tp_cents")
        k_st = self.kalshi_manager.get_public_status()
        configured_tf_budget = (
            float(cfg.get("weekly_max_budget_usd", 100.0))
            if timeframe == "weekly"
            else float(cfg["max_budget_usd"])
        )
        eff_max_budget = round(min(configured_tf_budget, float(k_st["max_order_usd"])), 2)

        has_fixed_daily_p0 = bool(timeframe == "daily" and locked_daily_p0 and locked_daily_p0 > 0)

        # Use the exact shared Kalshi board engine & cache (`force_refresh=False` + HTTP 429 cache fallback)
        board = self.kalshi_manager.fetch_and_match_markets(
            target_date=target_date,
            kalshi_targets=kalshi_targets,
            daily_series=str(prof.get("kalshi_daily_series") or "KXGOLDD"),
            weekly_series=str(prof.get("kalshi_weekly_series") or "KXGOLDW"),
            selected_event_ticker=event_ticker,
            execution_mode=kalshi_mode,
            live_balance_usd=live_bal,
            force_refresh=False,
            timeframe=timeframe,
            recompute_targets_fn=None if has_fixed_daily_p0 else _recompute_targets,
            now_utc=dt_now,
            consensus_sizing=consensus_sizing,
            consensus_sizing_enabled=cs_enabled,
            max_order_usd_override=eff_max_budget,
            min_net_edge_cents=min_edge_c,
            min_ev_per_dollar=min_ev_d,
            min_ask_cents=min_ask_c,
            max_ask_cents=max_ask_c,
            max_spread_cents=max_spread_c,
            runner_tp_cents=runner_tp_c,
            anchor_daily_pending_to_spot=not has_fixed_daily_p0,
        )
        if board.get("updated_kalshi_targets"):
            kalshi_targets = board["updated_kalshi_targets"]

        # Lock/resolve daily anchor P0 & backfill nearest `anchor_ticker` from full board markets
        if timeframe == "daily":
            had_prior_p0 = bool(anchor_meta and _clean_opt_num(anchor_meta.get("anchor_price_p0"), 2))
            anchor_meta = (
                self._resolve_or_lock_daily_anchor_p0(
                    target_date=target_date,
                    event_ticker=event_ticker,
                    series_ticker=series_ticker,
                    dt_now=dt_now,
                    live_markets=board.get("markets"),
                    live_implied_spot=_clean_opt_num(board.get("implied_spot_price"), 2),
                    predicted_dir=predicted_dir,
                )
                or anchor_meta
            )
            newly_locked_p0 = _clean_opt_num((anchor_meta or {}).get("anchor_price_p0"), 2)
            if (
                not had_prior_p0
                and newly_locked_p0
                and newly_locked_p0 > 0
                and abs(newly_locked_p0 - float(kalshi_targets.get("base_price") or 0.0)) > 0.05
            ):
                kalshi_targets = _recompute_targets(newly_locked_p0)
                board = self.kalshi_manager.fetch_and_match_markets(
                    target_date=target_date,
                    kalshi_targets=kalshi_targets,
                    daily_series=str(prof.get("kalshi_daily_series") or "KXGOLDD"),
                    weekly_series=str(prof.get("kalshi_weekly_series") or "KXGOLDW"),
                    selected_event_ticker=event_ticker,
                    execution_mode=kalshi_mode,
                    live_balance_usd=live_bal,
                    force_refresh=False,
                    timeframe=timeframe,
                    recompute_targets_fn=None,
                    now_utc=dt_now,
                    consensus_sizing=consensus_sizing,
                    consensus_sizing_enabled=cs_enabled,
                    max_order_usd_override=eff_max_budget,
                    min_net_edge_cents=min_edge_c,
                    min_ev_per_dollar=min_ev_d,
                    min_ask_cents=min_ask_c,
                    max_ask_cents=max_ask_c,
                    max_spread_cents=max_spread_c,
                    runner_tp_cents=runner_tp_c,
                    anchor_daily_pending_to_spot=False,
                )

        eff_cs = board.get("consensus_sizing") or consensus_sizing

        # ---- Guard 0: HTTP 429 / Network / 0 Active Ask Quotes -> MARKET_DATA_UNAVAILABLE (NEVER lock day!) ----
        tradable_markets = [m for m in (board.get("markets") or []) if m.get("is_tradable")]
        active_ask_markets = [
            m
            for m in tradable_markets
            if m.get("signal_metrics", {}).get("valid_price")
            and (m.get("signal_metrics", {}).get("price_cents") or 0.0) > 0.0
        ]
        if board.get("market_board_status") == "offline" or len(active_ask_markets) == 0:
            err_hint = f" · {board['board_error']}" if board.get("board_error") else ""
            unavail_msg = (
                f"دیتای مظنه فعال کالشی برای {event_ticker} ({target_date}) موقتاً در دسترس نیست "
                f"(تعداد استرایک دارای مظنه Ask > 0: ۰{err_hint}) — وضعیت روز قفل نشد تا در تیک بعدی مجدداً بررسی شود."
            )
            self._push_event(
                "WARN",
                unavail_msg,
                now_utc=dt_now,
                timeframe=timeframe,
                target_date=target_date,
                event_ticker=event_ticker,
            )
            return {
                "action": "MARKET_DATA_UNAVAILABLE",
                "status": "MARKET_DATA_UNAVAILABLE",
                "in_target_window": in_target_window,
                "target_date": target_date,
                "event_ticker": event_ticker,
                "active_ask_count": 0,
                "board_error": board.get("board_error"),
                "message": unavail_msg,
            }

        # Compute Phase 2.5 Live P0 Board Metrics (`p0_implied_cents`, `anchor_ticker`, `live_implied_move_usd`)
        # alongside Tier-3 Parquet ATR (`atr_14d` & `favorable_move_atr`)
        spot_now = _clean_opt_num(board.get("implied_spot_price"), 2) or _clean_num(
            board.get("base_price") or kalshi_targets.get("base_price"), 0.0, 2
        )
        anchor_p0 = (
            _clean_opt_num((anchor_meta or {}).get("anchor_price_p0"), 2)
            or _clean_num(board.get("base_price") or kalshi_targets.get("base_price"), 0.0, 2)
            or spot_now
        )
        anchor_source = str((anchor_meta or {}).get("anchor_source") or "FALLBACK_LIVE_ATM")
        dir_sign = 1.0 if predicted_dir == "UP" else -1.0
        if timeframe == "daily" and anchor_p0 > 0 and spot_now > 0 and atr_14d > 0:
            favorable_move_atr = round(dir_sign * (spot_now - anchor_p0) / atr_14d, 4)
        else:
            favorable_move_atr = 0.0

        p0_board: Dict[str, Any] = (
            compute_live_p0_board_metrics(
                tradable_markets,
                predicted_dir=predicted_dir,
                anchor_price_p0=anchor_p0,
                existing_anchor_ticker=(anchor_meta or {}).get("anchor_ticker"),
                fallback_atr_14d=atr_14d,
            )
            if timeframe == "daily"
            else {
                "volatility_source": "PARQUET_ATR_FALLBACK",
                "p0_implied_cents": None,
                "live_implied_move_usd": atr_14d,
                "anchor_ticker": None,
                "anchor_strike_val": None,
                "liquid_strikes_count": 0,
            }
        )
        volatility_source = str(p0_board.get("volatility_source") or "PARQUET_ATR_FALLBACK")
        p0_implied_cents = _clean_opt_num(p0_board.get("p0_implied_cents"), 2) if timeframe == "daily" else None
        live_implied_move_usd = (
            _clean_num(p0_board.get("live_implied_move_usd"), atr_14d, 2)
            if timeframe == "daily"
            else atr_14d
        )
        anchor_ticker = (
            (p0_board.get("anchor_ticker") or (anchor_meta or {}).get("anchor_ticker"))
            if timeframe == "daily"
            else None
        )
        anchor_strike_val = (
            _clean_opt_num(p0_board.get("anchor_strike_val") or (anchor_meta or {}).get("anchor_strike_val"), 2)
            if timeframe == "daily"
            else None
        )
        liquid_strikes_count = int(p0_board.get("liquid_strikes_count") or 0)
        use_live_p0_cents = bool(
            timeframe == "daily"
            and volatility_source == "KALSHI_LIVE_LADDER"
            and p0_implied_cents is not None
        )

        active_idem_key = t2_idem_key if cycle_state == "TRANCHE_1_OPEN" else idem_key
        waiting_existing = next(
            (
                r
                for r in reports
                if r.get("idempotency_key") == active_idem_key
                and r.get("source") == "AUTOPILOT"
                and r.get("status") in WAITING_POSITION_STATUSES
            ),
            None,
        )
        report_id = (
            str(waiting_existing["report_id"])
            if waiting_existing
            else (
                f"rep-{target_date.replace('-', '')}-t2-{uuid.uuid4().hex[:8]}"
                if cycle_state == "TRANCHE_1_OPEN"
                else f"rep-{target_date.replace('-', '')}-{uuid.uuid4().hex[:8]}"
            )
        )
        prior_logs: List[str] = list(waiting_existing.get("decision_log") or []) if waiting_existing else []

        base_report: Dict[str, Any] = {
            "report_id": report_id,
            "idempotency_key": active_idem_key,
            "parent_report_id": primary_locked.get("report_id") if (cycle_state == "TRANCHE_1_OPEN" and primary_locked) else None,
            "linked_t2_report_id": None,
            "tranche_number": 2 if cycle_state == "TRANCHE_1_OPEN" else 1,
            "tranche_code": "T2" if cycle_state == "TRANCHE_1_OPEN" else "T1_FULL",
            "tranche_label": "T2 (40%)" if cycle_state == "TRANCHE_1_OPEN" else "T1_FULL (100%)",
            "tranche_stage": "CYCLE_COMPLETE",
            "anchor_price_p0": round(float(anchor_p0), 2) if anchor_p0 else None,
            "anchor_ticker": anchor_ticker,
            "anchor_strike_val": anchor_strike_val,
            "anchor_source": anchor_source if timeframe == "daily" else None,
            "p0_implied_cents": p0_implied_cents,
            "live_implied_move_usd": live_implied_move_usd if timeframe == "daily" else None,
            "volatility_source": volatility_source if timeframe == "daily" else None,
            "liquid_strikes_count": liquid_strikes_count if timeframe == "daily" else None,
            "atr_14d": atr_14d if timeframe == "daily" else None,
            "spot_price_at_eval": round(float(spot_now), 2) if spot_now else None,
            "favorable_move_atr": favorable_move_atr if timeframe == "daily" else None,
            "anti_chase_triggered": bool(waiting_existing.get("anti_chase_triggered")) if waiting_existing else False,
            "gift_boost_triggered": False,
            "shock_guard_active": False,
            "strategy_id": DUAL_PULLBACK_STRATEGY_ID,
            "strategy_badge_fa": DUAL_PULLBACK_BADGE_FA,
            "is_locked_final": True,
            "created_at_utc": waiting_existing["created_at_utc"] if waiting_existing else now_iso,
            "created_at_et": waiting_existing["created_at_et"] if waiting_existing else now_et_str,
            "updated_at_utc": now_iso,
            "updated_at_et": now_et_str,
            "closed_at_utc": None,
            "closed_at_et": None,
            "source": "AUTOPILOT",
            "trigger_source": trigger_source,
            "execution_mode": exec_mode,
            "profile_id": prof["id"],
            "timeframe": timeframe,
            "target_date": target_date,
            "event_ticker": event_ticker,
            "series_ticker": series_ticker,
            "configured_chain_id": conf_chain_id,
            "auto_top1_meta": top1_meta,
            "chain_id": str(target_chain["id"]),
            "chain_name": str(target_chain["name"]),
            "is_ensemble": bool(auto_res.get("is_ensemble")),
            "predicted_dir": predicted_dir,
            "recommended_side": recommended_side,
            "unique_twins_count": int(auto_res.get("final_count") or 0),
            "up_twins": int(auto_res.get("up_count") or 0),
            "down_twins": int(auto_res.get("down_count") or 0),
            "confidence_pct": _clean_num(auto_res.get("win_rate_pct"), 0.0, 2),
            "base_price": _clean_num(
                anchor_p0 if timeframe == "daily" else (board.get("base_price") or kalshi_targets.get("base_price")),
                0.0,
                2,
            ),
            "base_price_source": str(
                board.get("base_price_source") or kalshi_targets.get("base_price_source") or "latest_settled_close"
            ),
            "implied_spot_price": _clean_opt_num(board.get("implied_spot_price"), 2),
            "tp1": self._compact_target_level(kalshi_targets.get("tp1")),
            "tp2": self._compact_target_level(kalshi_targets.get("tp2")),
            "tp3": self._compact_target_level(kalshi_targets.get("tp3")),
            "adverse_bound": self._compact_target_level(kalshi_targets.get("adverse_bound")),
            "consensus_sizing": eff_cs,
            "member_votes": member_votes,
            "best_candidate_snapshot": None,
            "legs": [],
            "total_contracts": 0,
            "total_cost_usd": 0.0,
            "total_fee_usd": 0.0,
            "open_exposure_usd": 0.0,
            "unrealized_pnl_usd": 0.0,
            "realized_pnl_usd": 0.0,
            "net_pnl_usd": 0.0,
            "roi_pct": 0.0,
            "settlement_gold_price": None,
            "decision_log": prior_logs,
        }

        def _update_live_phase2_telemetry(anti_chase_on: bool, stage_now: str, t2_stat: Optional[str] = None) -> None:
            if timeframe != "daily":
                return
            self._last_phase2_telemetry = {
                "target_date": target_date,
                "event_ticker": event_ticker,
                "anchor_price_p0": round(float(anchor_p0), 2) if anchor_p0 else None,
                "anchor_ticker": anchor_ticker,
                "anchor_strike_val": anchor_strike_val,
                "anchor_source": anchor_source,
                "spot_price_now": round(float(spot_now), 2) if spot_now else None,
                "p0_implied_cents": p0_implied_cents,
                "live_implied_move_usd": live_implied_move_usd,
                "volatility_source": volatility_source,
                "liquid_strikes_count": liquid_strikes_count,
                "atr_14d": atr_14d,
                "favorable_move_atr": favorable_move_atr,
                "predicted_dir": predicted_dir,
                "tranche_stage": stage_now,
                "t1_report_id": primary_locked.get("report_id") if primary_locked else None,
                "t2_status": t2_stat,
                "anti_chase_active": anti_chase_on,
                "anti_chase_max_atr": float(cfg.get("anti_chase_max_atr", 0.60)),
                "gift_boost_atr": float(cfg.get("gift_boost_atr", 0.25)),
                "p0_anti_chase_lock_cents": P0_ANTI_CHASE_LOCK_CENTS,
                "p0_anti_chase_unlock_cents": P0_ANTI_CHASE_UNLOCK_CENTS,
                "p0_gift_boost_min_cents": P0_GIFT_BOOST_MIN_CENTS,
                "p0_gift_boost_max_cents": P0_GIFT_BOOST_MAX_CENTS,
                "updated_at_et": now_et_str,
            }

        # ---- Gate 1: Minimum Consensus Level Check ----
        actual_tier = str(eff_cs.get("tier") or "FULL").upper()
        req_tier = str(cfg["min_consensus_level"]).upper()
        if CONSENSUS_LEVEL_RANK.get(actual_tier, 0) < CONSENSUS_LEVEL_RANK.get(req_tier, 1):
            reason = (
                f"سطح توافق فعلی ({actual_tier} · {eff_cs.get('vote_ratio_label')}) کمتر از حداقل توافق مجاز "
                f"تنظیم‌شده ({req_tier}) است؛ طبق قانون ایمنی هیچ سفارشی ارسال نشد."
            )
            base_report["status"] = "SKIPPED_LOW_CONSENSUS"
            base_report["status_label_fa"] = STATUS_LABELS_FA["SKIPPED_LOW_CONSENSUS"]
            base_report["exit_reason_fa"] = reason
            base_report["is_locked_final"] = True
            base_report["tranche_stage"] = "CYCLE_COMPLETE"
            base_report["closed_at_utc"] = now_iso
            base_report["closed_at_et"] = now_et_str
            base_report["decision_log"].append(f"[{now_et_str}] {reason}")
            if cycle_state == "TRANCHE_1_OPEN" and primary_locked is not None:
                primary_locked["tranche_stage"] = "CYCLE_COMPLETE"
                primary_locked["t2_status"] = "SKIPPED_LOW_CONSENSUS"
                primary_locked["linked_t2_report_id"] = report_id
            self._upsert_report(reports, base_report)
            _update_live_phase2_telemetry(False, "CYCLE_COMPLETE", "SKIPPED_LOW_CONSENSUS" if cycle_state == "TRANCHE_1_OPEN" else None)
            self._push_event(
                "WARN",
                f"رد خودکار {event_ticker} ({target_date}): {reason}",
                now_utc=dt_now,
                timeframe=timeframe,
                target_date=target_date,
                event_ticker=event_ticker,
            )
            return {
                "action": "SKIPPED_LOW_CONSENSUS",
                "in_target_window": in_target_window,
                "report_id": report_id,
                "target_date": target_date,
                "event_ticker": event_ticker,
                "message": reason,
            }

        # Snapshot best directional T-strike candidate inside [min_ask_c..max_ask_c]
        valid_priced = [
            m for m in active_ask_markets if m.get("signal_metrics", {}).get("net_edge_cents") is not None
        ]
        clamped_directional = [
            m
            for m in valid_priced
            if m.get("is_directional_threshold", True)
            and min_ask_c <= int(round(float(m["signal_metrics"].get("price_cents") or 0))) <= max_ask_c
        ]
        best_cand_snap: Optional[Dict[str, Any]] = None
        snap_pool = clamped_directional if clamped_directional else valid_priced
        if snap_pool:
            best_m = max(
                snap_pool,
                key=lambda m: (
                    float(m["signal_metrics"].get("ev_per_dollar") if m["signal_metrics"].get("ev_per_dollar") is not None else -999.0),
                    float(m["signal_metrics"]["net_edge_cents"]),
                ),
            )
            sm = best_m["signal_metrics"]
            best_cand_snap = {
                "ticker": best_m["ticker"],
                "strike_display": best_m["strike_display"],
                "side": recommended_side,
                "ask_cents": sm.get("price_cents"),
                "fair_cents": best_m["fair_no_cents"] if recommended_side == "NO" else best_m["fair_yes_cents"],
                "net_edge_cents": _clean_num(sm.get("net_edge_cents"), 0.0, 2),
                "ev_per_dollar": _clean_num(sm.get("ev_per_dollar"), 0.0, 4),
                "ev_per_dollar_pct": _clean_num(sm.get("ev_per_dollar_pct"), 0.0, 2),
                "win_twins": best_m["no_win_count"] if recommended_side == "NO" else best_m["yes_win_count"],
                "total_twins": best_m["total_twins"],
            }
        base_report["best_candidate_snapshot"] = best_cand_snap

        # ---- Phase 2.5 Section 2: Native P0-Implied-Cent Timing Gates + Tier-3 ATR Fallback ----
        sc = board.get("sizing_context") or {}
        sc_bankroll = float(sc.get("bankroll_usd") if sc.get("bankroll_usd") is not None else eff_max_budget)
        sc_rem_daily = float(
            sc.get("remaining_daily_exposure_usd")
            if sc.get("remaining_daily_exposure_usd") is not None
            else eff_max_budget
        )
        eff_mult_val = float(eff_cs.get("effective_multiplier") if eff_cs.get("effective_multiplier") is not None else 1.0)
        if not cs_enabled:
            eff_mult_val = 1.0
        eff_mult_val = max(0.0, min(1.0, eff_mult_val))

        tranche_budget_usd: Optional[float] = None
        tranche_max_spread_c = max_spread_c
        tranche_code = "T1_FULL"
        tranche_label = "T1_FULL (100%)"
        next_tranche_stage = "CYCLE_COMPLETE"
        cycle_effective_budget = round(
            min(eff_max_budget * eff_mult_val, max(0.0, min(eff_max_budget, sc_rem_daily, sc_bankroll))),
            2,
        )
        gift_boost_triggered = False
        tranche_timing_note = ""

        if two_tranche_cfg_on:
            anti_chase_max = float(cfg.get("anti_chase_max_atr", 0.60))
            anti_chase_pullback = (
                0.45
                if abs(anti_chase_max - 0.60) <= 1e-9
                else round(min(0.45, max(0.0, anti_chase_max - 0.15)), 4)
            )
            gift_boost_thr = float(cfg.get("gift_boost_atr", 0.25))
            w1 = float(cfg.get("tranche1_weight", 0.60))
            w2 = round(max(0.0, 1.0 - w1), 4)
            p0_c = float(p0_implied_cents) if p0_implied_cents is not None else 50.0

            was_anti_chase_latched = bool(
                (waiting_existing and (waiting_existing.get("anti_chase_triggered") or waiting_existing.get("status") == "WAITING_PULLBACK_ANTI_CHASE"))
                or (cycle_state == "TRANCHE_1_OPEN" and primary_locked and primary_locked.get("t2_anti_chase_triggered"))
            )
            if use_live_p0_cents:
                is_anti_chase_blocked = (p0_c > P0_ANTI_CHASE_LOCK_CENTS + 1e-9) or (
                    was_anti_chase_latched and p0_c > P0_ANTI_CHASE_UNLOCK_CENTS + 1e-9
                )
            else:
                is_anti_chase_blocked = (favorable_move_atr > anti_chase_max + 1e-9) or (
                    was_anti_chase_latched and favorable_move_atr > anti_chase_pullback + 1e-9
                )

            if is_anti_chase_blocked:
                cutoff_lbl = _format_et_str(target_window_cutoff_dt)
                tr_lbl_fa = "قسط دوم (۴۰٪)" if cycle_state == "TRANCHE_1_OPEN" else "ورود جدید"
                if is_past_cutoff and not ignore_time_window:
                    ac_status = "T2_SKIPPED_ANTI_CHASE" if cycle_state == "TRANCHE_1_OPEN" else "SKIPPED_ANTI_CHASE"
                    ac_locked = True
                    if use_live_p0_cents:
                        ac_reason = (
                            f"قفل ضدتعقیب بومی کالشی (Anti-Chase): احتمال ضمنی لنگر P₀=${anchor_p0:,.2f} به "
                            f"{p0_c:.1f}¢ رسیده (> {P0_ANTI_CHASE_UNLOCK_CENTS:.0f}¢ · دامنه نوسان زنده: ${live_implied_move_usd:.2f}) "
                            f"و تا پایان پنجره ({cutoff_lbl}) به ≤ {P0_ANTI_CHASE_UNLOCK_CENTS:.0f}¢ پولبک نزد ➔ {ac_status}."
                        )
                    else:
                        ac_reason = (
                            f"قفل ضدتعقیب (Anti-Chase Tier-3 ATR): طلا از لنگر P₀=${anchor_p0:,.2f} به ${spot_now:,.2f} جابه‌جا شده "
                            f"(favorable_move_atr={favorable_move_atr:+.2f} ATR > {anti_chase_pullback:.2f} ATR · ATR₁₄=${atr_14d:.2f}) "
                            f"و تا پایان پنجره ({cutoff_lbl}) پولبک نزد ➔ {ac_status}."
                        )
                    base_report["closed_at_utc"] = now_iso
                    base_report["closed_at_et"] = now_et_str
                    base_report["tranche_stage"] = "CYCLE_COMPLETE"
                    if cycle_state == "TRANCHE_1_OPEN" and primary_locked is not None:
                        primary_locked["tranche_stage"] = "CYCLE_COMPLETE"
                        primary_locked["t2_status"] = "T2_SKIPPED_ANTI_CHASE"
                        primary_locked["linked_t2_report_id"] = report_id
                else:
                    ac_status = "WAITING_PULLBACK_ANTI_CHASE"
                    ac_locked = False
                    base_report["tranche_stage"] = cycle_state
                    if use_live_p0_cents:
                        ac_reason = (
                            f"قفل ضدتعقیب بومی کالشی (Anti-Chase) فعال شد: احتمال ضمنی لنگر P₀=${anchor_p0:,.2f} "
                            f"برابر {p0_c:.1f}¢ است (سقف مجاز: {P0_ANTI_CHASE_LOCK_CENTS:.0f}¢ · دامنه نوسان زنده: ${live_implied_move_usd:.2f}). "
                            f"{tr_lbl_fa} مسدود شد و تا {cutoff_lbl} فقط در صورت پولبک به ≤ {P0_ANTI_CHASE_UNLOCK_CENTS:.0f}¢ اجازه ورود دارد."
                        )
                    else:
                        ac_reason = (
                            f"قفل ضدتعقیب (Anti-Chase Tier-3 ATR) فعال شد: حرکت هم‌جهت طلا از P₀=${anchor_p0:,.2f} به ${spot_now:,.2f} "
                            f"معادل {favorable_move_atr:+.2f} ATR است (سقف مجاز: {anti_chase_max:.2f} ATR · ATR₁₄=${atr_14d:.2f}). "
                            f"{tr_lbl_fa} مسدود شد و تا {cutoff_lbl} فقط در صورت پولبک به ≤ {anti_chase_pullback:.2f} ATR اجازه ورود دارد."
                        )
                    if cycle_state == "TRANCHE_1_OPEN" and primary_locked is not None:
                        primary_locked["t2_anti_chase_triggered"] = True
                        primary_locked["t2_status"] = "WAITING_PULLBACK_ANTI_CHASE"
                        primary_locked["linked_t2_report_id"] = report_id

                base_report["anti_chase_triggered"] = True
                base_report["status"] = ac_status
                base_report["status_label_fa"] = STATUS_LABELS_FA[ac_status]
                base_report["exit_reason_fa"] = ac_reason
                base_report["is_locked_final"] = ac_locked
                base_report["decision_log"].append(f"[{now_et_str}] {ac_reason}")
                self._upsert_report(reports, base_report)
                _update_live_phase2_telemetry(True, "CYCLE_COMPLETE" if ac_locked else cycle_state, ac_status if cycle_state == "TRANCHE_1_OPEN" else None)
                self._push_event(
                    "WARN",
                    f"{event_ticker} ({target_date}): {ac_reason}",
                    now_utc=dt_now,
                    timeframe=timeframe,
                    target_date=target_date,
                    event_ticker=event_ticker,
                )
                return {
                    "action": ac_status,
                    "status": ac_status,
                    "in_target_window": in_target_window,
                    "tranche_stage": "CYCLE_COMPLETE" if ac_locked else cycle_state,
                    "report_id": report_id,
                    "target_date": target_date,
                    "event_ticker": event_ticker,
                    "anchor_price_p0": anchor_p0,
                    "anchor_ticker": anchor_ticker,
                    "spot_price_now": spot_now,
                    "p0_implied_cents": p0_implied_cents,
                    "live_implied_move_usd": live_implied_move_usd,
                    "volatility_source": volatility_source,
                    "atr_14d": atr_14d,
                    "favorable_move_atr": favorable_move_atr,
                    "message": ac_reason,
                }

            if was_anti_chase_latched:
                if use_live_p0_cents:
                    pullback_msg = (
                        f"پولبک احتمال ضمنی لنگر به P₀ Implied={p0_c:.1f}¢ (≤ {P0_ANTI_CHASE_UNLOCK_CENTS:.0f}¢) "
                        f"تایید شد — قفل ضدتعقیب (Anti-Chase) باز شد."
                    )
                else:
                    pullback_msg = (
                        f"پولبک قیمت طلا به favorable_move_atr={favorable_move_atr:+.2f} ATR (≤ {anti_chase_pullback:.2f} ATR) "
                        f"تایید شد — قفل ضدتعقیب (Anti-Chase) باز شد."
                    )
                base_report["anti_chase_triggered"] = False
                base_report["decision_log"].append(f"[{now_et_str}] {pullback_msg}")
                if cycle_state == "TRANCHE_1_OPEN" and primary_locked is not None:
                    primary_locked["t2_anti_chase_triggered"] = False

            # Extreme Adverse News Shock Guard (`p0_implied_cents < 18.0¢` when NO_POSITION):
            # Never fire Gift Boost or enter blindly into an extreme `< 18¢` adverse shock against the signal!
            if use_live_p0_cents and cycle_state == "NO_POSITION" and p0_c < P0_GIFT_BOOST_MIN_CENTS - 1e-9:
                cutoff_lbl = _format_et_str(target_window_cutoff_dt)
                if is_past_cutoff and not ignore_time_window:
                    sh_status = "SKIPPED_NO_EDGE"
                    sh_locked = True
                    base_report["tranche_stage"] = "CYCLE_COMPLETE"
                    base_report["closed_at_utc"] = now_iso
                    base_report["closed_at_et"] = now_et_str
                    sh_reason = (
                        f"شوک خبری خلاف‌روند افراطی (P₀ Implied = {p0_c:.1f}¢ < {P0_GIFT_BOOST_MIN_CENTS:.0f}¢) "
                        f"تا پایان پنجره ({cutoff_lbl}) تثبیت نشد ➔ {sh_status}."
                    )
                else:
                    sh_status = "WAITING_FOR_EDGE"
                    sh_locked = False
                    base_report["tranche_stage"] = "NO_POSITION"
                    sh_reason = (
                        f"شوک خبری خلاف‌روند افراطی (P₀ Implied = {p0_c:.1f}¢ < {P0_GIFT_BOOST_MIN_CENTS:.0f}¢): "
                        f"عدم اجرای Gift Boost و انتظار تا {cutoff_lbl} برای بازگشت به بازه امن [{P0_GIFT_BOOST_MIN_CENTS:.0f}¢..{P0_ANTI_CHASE_LOCK_CENTS:.0f}¢]."
                    )
                base_report["shock_guard_active"] = True
                base_report["gift_boost_triggered"] = False
                base_report["status"] = sh_status
                base_report["status_label_fa"] = STATUS_LABELS_FA[sh_status]
                base_report["exit_reason_fa"] = sh_reason
                base_report["is_locked_final"] = sh_locked
                base_report["decision_log"].append(f"[{now_et_str}] {sh_reason}")
                self._upsert_report(reports, base_report)
                _update_live_phase2_telemetry(False, "CYCLE_COMPLETE" if sh_locked else "NO_POSITION")
                self._push_event(
                    "WARN",
                    f"{event_ticker} ({target_date}): {sh_reason}",
                    now_utc=dt_now,
                    timeframe=timeframe,
                    target_date=target_date,
                    event_ticker=event_ticker,
                )
                return {
                    "action": sh_status,
                    "status": sh_status,
                    "in_target_window": in_target_window,
                    "tranche_stage": "CYCLE_COMPLETE" if sh_locked else "NO_POSITION",
                    "gift_boost_triggered": False,
                    "shock_guard_active": True,
                    "report_id": report_id,
                    "target_date": target_date,
                    "event_ticker": event_ticker,
                    "anchor_price_p0": anchor_p0,
                    "anchor_ticker": anchor_ticker,
                    "p0_implied_cents": p0_implied_cents,
                    "live_implied_move_usd": live_implied_move_usd,
                    "volatility_source": volatility_source,
                    "atr_14d": atr_14d,
                    "favorable_move_atr": favorable_move_atr,
                    "message": sh_reason,
                }

            if use_live_p0_cents and P0_GIFT_BOOST_MIN_CENTS - 1e-9 <= p0_c <= P0_GIFT_BOOST_MAX_CENTS + 1e-9:
                gift_boost_triggered = True
            elif (not use_live_p0_cents) and favorable_move_atr <= -gift_boost_thr + 1e-9:
                gift_boost_triggered = True

        # ---- Gate 2: DUAL_ATM_PULLBACK_V1 Strike Selection & Sizing (`[42..60]¢` / `[38..64]¢` ATM + Safer Pullback Limit) ----
        signal_win_prob_q = round(
            max(0.0, min(1.0, float(auto_res.get("win_rate_pct") or 50.0) / 100.0)),
            6,
        )
        dual_plan = self.kalshi_manager._select_dual_atm_pullback_pair(
            markets=board.get("markets") or [],
            predicted_dir=predicted_dir,
            bankroll_usd=sc_bankroll,
            max_order_usd=eff_max_budget,
            remaining_daily_exposure_usd=sc_rem_daily,
            consensus_sizing=eff_cs,
            signal_win_prob=signal_win_prob_q,
            max_spread_cents=max_spread_c,
        )
        raw_plan_legs = dual_plan.get("legs") if isinstance(dual_plan.get("legs"), list) else []

        selected_plan_legs: List[Dict[str, Any]] = []
        if dual_plan.get("available") and raw_plan_legs:
            leg1_cand = next(
                (lg for lg in raw_plan_legs if lg and str(lg.get("role") or "") != "pullback_limit"),
                None,
            )
            leg2_cand = next(
                (lg for lg in raw_plan_legs if lg and str(lg.get("role") or "") == "pullback_limit"),
                None,
            )
            if (
                leg1_cand is not None
                and int(leg1_cand.get("contracts") or 0) >= 1
                and DUAL_P1_FALLBACK_MIN_ASK_CENTS
                <= int(leg1_cand.get("price_cents") or 0)
                <= DUAL_P1_FALLBACK_MAX_ASK_CENTS
            ):
                # Honor custom elevated `min_net_edge_cents` only when user/test raises it above default 2.0¢
                custom_edge_gate_blocked = (
                    min_edge_c > DEFAULT_MIN_NET_EDGE_CENTS + 1e-9
                    and float(leg1_cand.get("net_edge_cents") or 0.0) < min_edge_c - 1e-9
                )
                if not custom_edge_gate_blocked:
                    selected_plan_legs.append(leg1_cand)
                    if leg2_cand is not None and int(leg2_cand.get("contracts") or 0) >= 1:
                        selected_plan_legs.append(leg2_cand)

        split_lbl = str(dual_plan.get("split_label") or "60/40")
        tranche_code = "DUAL_V1"
        tranche_label = f"DUAL ({split_lbl})"
        next_tranche_stage = "CYCLE_COMPLETE"
        base_report["tranche_number"] = 1
        base_report["tranche_code"] = tranche_code
        base_report["tranche_label"] = tranche_label
        base_report["tranche_stage"] = next_tranche_stage
        base_report["cycle_effective_budget_usd"] = cycle_effective_budget
        base_report["tranche_budget_usd"] = float(dual_plan.get("recommended_budget_usd") or cycle_effective_budget)
        base_report["gift_boost_triggered"] = gift_boost_triggered
        base_report["signal_win_prob_q"] = signal_win_prob_q
        base_report["w1"] = dual_plan.get("w1")
        base_report["w2"] = dual_plan.get("w2")

        def _record_no_qualifying_edge(extra_note: str = "") -> Dict[str, Any]:
            best_edge_txt = (
                f"{best_cand_snap['ticker']} ({best_cand_snap.get('ask_cents')}¢ · Net Edge {best_cand_snap['net_edge_cents']:+.2f}¢)"
                if best_cand_snap
                else "بدون مظنه Ask معتبر در بازه مجاز"
            )
            cutoff_et_lbl = _format_et_str(target_window_cutoff_dt)
            plan_reason = str(dual_plan.get("reason") or "").strip()
            note_sfx = f" · {extra_note}" if extra_note else (f" · {plan_reason}" if plan_reason else "")
            if is_past_cutoff and not ignore_time_window:
                status_no_edge = "SKIPPED_NO_EDGE"
                locked_flag = True
                base_report["tranche_stage"] = "CYCLE_COMPLETE"
                reason = (
                    f"پایان پنجره ورود ({cutoff_et_lbl}) بدون یافتن استرایک آستانه‌ای T-strike در بازه ATM "
                    f"[{DUAL_P1_FALLBACK_MIN_ASK_CENTS}¢..{DUAL_P1_FALLBACK_MAX_ASK_CENTS}¢] با اسپرد ≤ {max_spread_c}¢ "
                    f"(بهترین گزینه فعلی: {best_edge_txt}){note_sfx}."
                )
                base_report["closed_at_utc"] = now_iso
                base_report["closed_at_et"] = now_et_str
            else:
                status_no_edge = "WAITING_FOR_EDGE"
                locked_flag = False
                base_report["tranche_stage"] = "NO_POSITION"
                reason = (
                    f"در حال رصد تابلوی زنده تا پایان پنجره ورود ({cutoff_et_lbl}) در بازه ATM "
                    f"[{DUAL_P1_FALLBACK_MIN_ASK_CENTS}¢..{DUAL_P1_FALLBACK_MAX_ASK_CENTS}¢] با اسپرد ≤ {max_spread_c}¢ "
                    f"(بهترین گزینه فعلی: {best_edge_txt}){note_sfx}."
                )

            base_report["status"] = status_no_edge
            base_report["status_label_fa"] = STATUS_LABELS_FA[status_no_edge]
            base_report["exit_reason_fa"] = reason
            base_report["is_locked_final"] = locked_flag
            base_report["decision_log"].append(f"[{now_et_str}] {reason}")
            self._upsert_report(reports, base_report)
            _update_live_phase2_telemetry(False, "CYCLE_COMPLETE" if locked_flag else "NO_POSITION")
            self._push_event(
                "INFO",
                f"{event_ticker} ({target_date}): {reason}",
                now_utc=dt_now,
                timeframe=timeframe,
                target_date=target_date,
                event_ticker=event_ticker,
            )
            return {
                "action": status_no_edge,
                "in_target_window": in_target_window,
                "tranche_stage": "CYCLE_COMPLETE" if locked_flag else "NO_POSITION",
                "report_id": report_id,
                "target_date": target_date,
                "event_ticker": event_ticker,
                "anchor_price_p0": anchor_p0 if timeframe == "daily" else None,
                "anchor_ticker": anchor_ticker,
                "p0_implied_cents": p0_implied_cents,
                "live_implied_move_usd": live_implied_move_usd if timeframe == "daily" else None,
                "volatility_source": volatility_source if timeframe == "daily" else None,
                "atr_14d": atr_14d if timeframe == "daily" else None,
                "favorable_move_atr": favorable_move_atr if timeframe == "daily" else None,
                "message": reason,
            }

        if not selected_plan_legs:
            return _record_no_qualifying_edge()

        # ---- Step B.7: Execute DUAL_ATM_PULLBACK_V1 Basket (Leg 1 ATM Immediate + Leg 2 Resting Pullback Limit, Zero Auto-TP) ----
        mkt_by_tkr = {m["ticker"]: m for m in tradable_markets}
        order_legs_payload: List[Dict[str, Any]] = []
        for lg in selected_plan_legs:
            tkr = str(lg["ticker"])
            side = str(lg["side"]).upper()
            live_m = mkt_by_tkr.get(tkr) or {}
            bid_val = lg.get("bid_cents")
            if bid_val is None:
                bid_val = live_m.get("yes_bid_cents") if side == "YES" else live_m.get("no_bid_cents")
            cur_ask_val = lg.get("current_ask_cents")
            if cur_ask_val is None:
                cur_ask_val = live_m.get("yes_ask_cents") if side == "YES" else live_m.get("no_ask_cents")
            order_legs_payload.append(
                {
                    "role": lg["role"],
                    "ticker": tkr,
                    "side": side,
                    "count": int(lg["contracts"]),
                    "price_cents": int(lg["price_cents"]),
                    "bid_cents": bid_val,
                    "current_ask_cents": cur_ask_val,
                    "target_limit_cents": lg.get("target_limit_cents"),
                    "cancel_after_et": lg.get("cancel_after_et"),
                    "time_in_force": "good_till_canceled",
                    "strike_type": lg.get("strike_type"),
                    "floor_strike": lg.get("floor_strike"),
                    "cap_strike": lg.get("cap_strike"),
                    "fair_cents": lg.get("fair_cents"),
                    "total_twins": lg.get("total_twins"),
                    "win_twins": lg.get("win_twins"),
                }
            )

        exec_cap_usd = round(
            min(
                float(dual_plan.get("recommended_budget_usd") or cycle_effective_budget),
                eff_max_budget,
            ),
            2,
        )
        exec_resp = self.kalshi_manager.execute_dual_atm_pullback_basket(
            mode=kalshi_mode,
            legs=order_legs_payload,
            confirm_live=(exec_mode == "LIVE"),
            target_date=target_date,
            predicted_dir=predicted_dir,
            idem_seed=idem_key,
            maker_first_enabled=bool(cfg.get("maker_first_enabled", True)),
            maker_wait_sec=5.0,
            max_budget_cap_usd=exec_cap_usd,
        )

        plan_by_role = {str(p["role"]): p for p in selected_plan_legs}
        journal_legs: List[Dict[str, Any]] = []
        for ord_res in exec_resp["results"]:
            role_key = str(ord_res.get("role") or "atm_50")
            plan_lg = plan_by_role.get(role_key) or selected_plan_legs[0]
            tkr = str(plan_lg["ticker"])
            side = str(plan_lg["side"]).upper()
            live_m = mkt_by_tkr.get(tkr) or {}
            cur_bid = live_m.get("yes_bid_cents") if side == "YES" else live_m.get("no_bid_cents")
            is_pullback = role_key == "pullback_limit"

            oid = str(ord_res.get("order_id") or "")
            ord_st = str(ord_res.get("order_status") or ("RESTING" if is_pullback else "FILLED")).upper()
            req_cnt = int(ord_res.get("requested_count") or plan_lg.get("contracts") or 0)
            filled_cnt = int(ord_res.get("filled_count") or 0)
            rem_cnt = int(ord_res.get("remaining_count") or 0)
            maker_filled = int(ord_res.get("maker_filled_count") or 0)
            taker_filled = int(ord_res.get("taker_filled_count") or 0)

            if filled_cnt + rem_cnt <= 0:
                continue

            actual_p = int(ord_res.get("entry_price_cents") or plan_lg["price_cents"])
            actual_fee = _clean_num(ord_res.get("fee_dollars"), 0.0, 2)
            actual_cost = _clean_num(ord_res.get("total_cost_usd"), 0.0, 2)
            committed_cost = _clean_num(ord_res.get("committed_cost_usd"), actual_cost, 2)
            cancel_after_et = ord_res.get("cancel_after_et") if is_pullback else None

            if is_pullback:
                if ord_st == "FILLED" or (filled_cnt > 0 and rem_cnt == 0):
                    ord_st = "FILLED"
                    l_stat = "OPEN"
                    disp_cnt = filled_cnt
                elif ord_st == "PARTIAL" or (filled_cnt > 0 and rem_cnt > 0):
                    ord_st = "PARTIAL"
                    l_stat = "PARTIAL"
                    disp_cnt = filled_cnt
                else:
                    ord_st = "RESTING"
                    l_stat = "RESTING"
                    disp_cnt = req_cnt
            else:
                if filled_cnt > 0:
                    ord_st = "PARTIAL" if rem_cnt > 0 else "FILLED"
                    l_stat = "OPEN"
                    disp_cnt = filled_cnt
                else:
                    ord_st = "RESTING"
                    l_stat = "RESTING"
                    disp_cnt = rem_cnt

            fair_c_val = _clean_num(plan_lg.get("fair_cents"), 50.0, 2)
            ev_m = compute_fee_adjusted_edge_and_kelly(
                fair_prob=fair_c_val / 100.0,
                price_cents=float(actual_p),
                contracts=max(1, disp_cnt),
                is_maker=is_pullback or (maker_filled > 0 and taker_filled == 0),
            )
            unrl_init = (
                round(filled_cnt * (float(cur_bid) / 100.0) - actual_cost, 2)
                if (filled_cnt > 0 and cur_bid is not None)
                else 0.0
            )
            leg_entry: Dict[str, Any] = {
                "role": role_key,
                "role_label": plan_lg["role_label"],
                "bucket_label": plan_lg.get("bucket_label"),
                "base_weight_pct": int(plan_lg.get("base_weight_pct") or plan_lg.get("weight_pct") or 0),
                "weight_pct": int(plan_lg.get("weight_pct") or 0),
                "order_id": oid,
                "maker_order_id": ord_res.get("maker_order_id"),
                "taker_order_id": ord_res.get("taker_order_id"),
                "auto_tp_order_id": None,
                "order_status": ord_st,
                "cancel_after_et": cancel_after_et,
                "hold_to_settlement": True,
                "ticker": tkr,
                "strike_display": plan_lg["strike_display"],
                "strike_type": plan_lg.get("strike_type") or "greater",
                "floor_strike": plan_lg.get("floor_strike"),
                "cap_strike": plan_lg.get("cap_strike"),
                "side": side,
                "raw_contracts": int(plan_lg.get("raw_contracts") or req_cnt),
                "requested_contracts": req_cnt,
                "contracts": disp_cnt,
                "filled_contracts": filled_cnt,
                "maker_filled_contracts": maker_filled,
                "taker_filled_contracts": taker_filled,
                "remaining_contracts": rem_cnt,
                "canceled_contracts": 0,
                "entry_price_cents": actual_p,
                "current_ask_cents_at_entry": plan_lg.get("current_ask_cents"),
                "fair_cents": fair_c_val,
                "win_twins": int(plan_lg.get("win_twins") or 0),
                "total_twins": int(plan_lg.get("total_twins") or 0),
                "net_edge_cents": _clean_num(
                    ev_m.get("net_edge_cents") if ev_m.get("net_edge_cents") is not None else plan_lg.get("net_edge_cents"),
                    0.0,
                    2,
                ),
                "ev_per_dollar": _clean_num(
                    ev_m.get("ev_per_dollar") if ev_m.get("ev_per_dollar") is not None else plan_lg.get("ev_per_dollar"),
                    0.0,
                    4,
                ),
                "ev_per_dollar_pct": _clean_num(
                    ev_m.get("ev_per_dollar_pct") if ev_m.get("ev_per_dollar_pct") is not None else plan_lg.get("ev_per_dollar_pct"),
                    0.0,
                    2,
                ),
                "raw_quarter_kelly_pct": _clean_num(plan_lg.get("raw_quarter_kelly_pct"), 0.0, 2),
                "adjusted_quarter_kelly_pct": _clean_num(
                    plan_lg.get("adjusted_quarter_kelly_pct") or plan_lg.get("quarter_kelly_pct"),
                    0.0,
                    2,
                ),
                "fee_dollars": actual_fee,
                "total_cost_usd": actual_cost,
                "committed_cost_usd": committed_cost,
                "max_payout_usd": round(float(disp_cnt), 2),
                "auto_tp_cents": None,
                "tp_sell_contracts": 0,
                "freeroll_sell_count": 0,
                "runner_contracts": disp_cnt,
                "exit_strategy": "HOLD_TO_SETTLEMENT",
                "freeroll_tp_filled": False,
                "current_bid_cents": _clean_opt_num(cur_bid, 2),
                "exit_price_cents": None,
                "exit_fee_usd": 0.0,
                "payout_usd": None,
                "unrealized_pnl_usd": unrl_init,
                "realized_pnl_usd": None,
                "leg_status": l_stat,
                "settlement_gold_price": None,
                "exited_at": None,
            }
            if is_pullback:
                leg_entry["order_status_label"] = _format_leg2_pullback_status_label(leg_entry)
            else:
                leg_entry["order_status_label"] = f"FILLED ({filled_cnt}× @ {actual_p}¢ · بدون TP)"
            journal_legs.append(leg_entry)

        has_filled_leg1 = any(
            lg.get("role") != "pullback_limit" and (int(lg.get("filled_contracts") or 0) > 0 or int(lg.get("remaining_contracts") or 0) > 0)
            for lg in journal_legs
        )
        if not journal_legs or not has_filled_leg1:
            return _record_no_qualifying_edge("سفارش Maker پله ۱ پر نشد و مظنه Ask خارج از بازه [38¢..64¢] رفت")

        base_report["legs"] = journal_legs
        base_report["status"] = "OPEN"
        base_report["status_label_fa"] = STATUS_LABELS_FA["OPEN"]
        base_report["is_locked_final"] = True
        base_report["tranche_stage"] = "CYCLE_COMPLETE"
        base_report["realized_pnl_usd"] = None
        self._recompute_report_aggregates(base_report, dt_now)

        legs_desc_parts: List[str] = []
        for lg in journal_legs:
            if lg.get("role") == "pullback_limit":
                legs_desc_parts.append(
                    f"پله ۲: {lg['requested_contracts']}× {lg['side']} {lg['ticker']} [{lg.get('order_status_label')}]"
                )
            else:
                legs_desc_parts.append(
                    f"پله ۱ ATM: {lg['contracts']}× {lg['side']} {lg['ticker']} @ {lg['entry_price_cents']}¢ (بدون TP تا تسویه ۱۷:۰۰)"
                )
        legs_desc = " + ".join(legs_desc_parts)
        committed_tot = round(
            base_report["total_cost_usd"] + _clean_num(base_report.get("committed_resting_cost_usd"), 0.0, 2),
            2,
        )
        entry_msg = (
            f"ورود خودکار اتوپایلوت ({exec_mode} · {DUAL_PULLBACK_STRATEGY_ID}) [{tranche_label}] "
            f"{legs_desc} · احتمال سیگنال q={signal_win_prob_q:.1%} · ضریب توافق {eff_cs.get('effective_multiplier', 1.0):.2f}x · "
            f"هزینه پرشده فوری: ${base_report['total_cost_usd']:.2f} (کل تعهد با لیمیت پولبک: ${committed_tot:.2f})."
        )
        base_report["exit_reason_fa"] = (
            "نگهداری بدون حد سود (No-TP) تا تسویه ساعت ۱۷:۰۰ نیویورک + انقضای خودکار ۱۱:۳۰ ET برای بخش پرنشده پله ۲"
        )
        base_report["decision_log"].append(f"[{now_et_str}] {entry_msg}")

        self._upsert_report(reports, base_report)
        _update_live_phase2_telemetry(False, "CYCLE_COMPLETE", None)
        self._push_event(
            "SUCCESS",
            entry_msg,
            now_utc=dt_now,
            timeframe=timeframe,
            target_date=target_date,
            event_ticker=event_ticker,
        )
        return {
            "action": "ORDER_PLACED",
            "strategy_id": DUAL_PULLBACK_STRATEGY_ID,
            "in_target_window": in_target_window,
            "report_id": report_id,
            "tranche_code": tranche_code,
            "tranche_label": tranche_label,
            "tranche_stage": "CYCLE_COMPLETE",
            "gift_boost_triggered": gift_boost_triggered,
            "anchor_price_p0": anchor_p0 if timeframe == "daily" else None,
            "anchor_ticker": anchor_ticker,
            "p0_implied_cents": p0_implied_cents,
            "live_implied_move_usd": live_implied_move_usd if timeframe == "daily" else None,
            "volatility_source": volatility_source if timeframe == "daily" else None,
            "atr_14d": atr_14d if timeframe == "daily" else None,
            "favorable_move_atr": favorable_move_atr if timeframe == "daily" else None,
            "target_date": target_date,
            "event_ticker": event_ticker,
            "legs_count": len(journal_legs),
            "total_cost_usd": base_report["total_cost_usd"],
            "committed_resting_cost_usd": base_report.get("committed_resting_cost_usd", 0.0),
            "message": entry_msg,
        }

    def _upsert_report(self, reports: List[Dict[str, Any]], record: Dict[str, Any]) -> None:
        rid = record["report_id"]
        replaced = False
        for i, item in enumerate(reports):
            if item.get("report_id") == rid:
                reports[i] = record
                replaced = True
                break
        if not replaced:
            reports.insert(0, record)
        self._save_reports(reports)

    # ---- Manual One-Click Order / Barbell Auto-Journaling (`source = "MANUAL"`) ----
    def record_manual_trade_report(
        self,
        *,
        mode: str,
        target_date: Optional[str],
        predicted_dir: Optional[str],
        legs_input: List[Dict[str, Any]],
        order_results: List[Dict[str, Any]],
        timeframe: Optional[str] = None,
        chain_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        if not legs_input or not order_results:
            return None
        with self._cycle_thread_lock:
            dt_now = datetime.datetime.now(datetime.timezone.utc)
            now_iso = dt_now.isoformat()
            now_et_str = _format_et_str(dt_now)
            exec_mode = "LIVE" if str(mode or "dry_run").strip().lower() == "live" else "DRY_RUN"

            first_tkr = str(legs_input[0].get("ticker") or "").strip().upper()
            parts = first_tkr.split("-")
            event_ticker = f"{parts[0]}-{parts[1]}" if len(parts) >= 2 else first_tkr
            series_ticker = parts[0] if parts else "KXGOLDD"

            prof, pq_path = self._resolve_active_profile_and_parquet()
            w_series = str(prof.get("kalshi_weekly_series") or "KXGOLDW").strip().upper()
            eff_tf = (
                "weekly"
                if (timeframe == "weekly" or (timeframe is None and series_ticker == w_series))
                else "daily"
            )

            chains_state = self.storage.load_chains_state(timeframe=eff_tf)
            req_cid = chain_id or chains_state["active_chain_id"]
            target_chain = next(
                (c for c in chains_state["all_chains"] if c["id"] == req_cid),
                chains_state["active_chain"],
            )
            ens_id = str(target_chain["id"]) if target_chain.get("is_ensemble") else None
            fallback_builtin = next(
                (c for c in chains_state["chains"] if c.get("locked_builtin") and not c.get("is_ensemble")),
                target_chain,
            )
            steps = (
                fallback_builtin["steps"]
                if (target_chain.get("is_empty") and not target_chain.get("steps"))
                else target_chain["steps"]
            )

            eff_date = target_date
            if not eff_date:
                ev_sd, _ = extract_ny_settlement_date_and_time({}, event_ticker=event_ticker)
                eff_date = ev_sd

            auto_res: Optional[Dict[str, Any]] = None
            try:
                auto_res = self.smart_engine.run_auto_for_target(
                    profile_id=prof["id"],
                    parquet_path=pq_path,
                    conn=None,
                    tbl="",
                    target_date=eff_date,
                    chain_steps=steps,
                    min_samples=StorageManager._resolve_min_rows_value(target_chain, timeframe=eff_tf),
                    max_cap=target_chain.get("max_cap"),
                    include_today=False,
                    order_mode=str(target_chain.get("order_mode") or "priority"),
                    timeframe=eff_tf,
                    reference_chains=chains_state["chains"],
                    ensemble_id=ens_id,
                    consensus_sizing_enabled=True,
                )
                eff_date = auto_res["target_date"]
            except Exception:
                auto_res = None

            kt = (auto_res or {}).get("kalshi_targets") or {}
            cs = (auto_res or {}).get("consensus_sizing") or {
                "tier": "FULL",
                "vote_ratio_label": "1/1",
                "raw_multiplier": 1.0,
                "effective_multiplier": 1.0,
                "barbell_split_label": "50/30/20",
                "anchor_weight_pct": 50,
                "sniper_weight_pct": 50,
                "badge_text": "ثبت دستی کاربر از پنل کالشی",
                "effective_badge_text": "ثبت دستی کاربر از پنل کالشی",
            }
            eff_pred = str(predicted_dir or (auto_res or {}).get("predicted_dir") or "UP").upper()

            role_labels_map = {
                "atm_50": "پله ۱ · ATM فوری (~۵۰¢ · بدون TP · دستی)",
                "pullback_limit": "پله ۲ · لیمیت پولبک امن (انقضا ۱۱:۳۰ ET · بدون TP · دستی)",
                "safe_anchor": "پله ۱ · Anchor ATM (دستی)",
                "accelerator": "پله ۲ · Accelerator (دستی)",
                "convex_runner": "پله ۳ · Convex Runner (دستی)",
                "sniper": "پله ۲ · اسنایپر (دستی)",
                "single": "سفارش تکی دستی",
            }
            has_dual_manual = any(
                str(lg.get("role") or "").lower() in ("atm_50", "pullback_limit")
                for lg in legs_input
            )

            journal_legs: List[Dict[str, Any]] = []
            for idx, (lg_in, ord_res) in enumerate(zip(legs_input, order_results), start=1):
                tkr = str(lg_in.get("ticker") or "")
                side = str(lg_in.get("side") or "YES").upper()
                cnt_i = int(lg_in.get("count") or 1)
                fair_c = _clean_num(lg_in.get("fair_cents"), 50.0, 2)
                role_str = str(lg_in.get("role") or ("single" if len(legs_input) == 1 else f"leg_{idx}"))
                is_pullback_man = role_str == "pullback_limit"
                cancel_et_man = (
                    str(ord_res.get("cancel_after_et") or lg_in.get("cancel_after_et") or DUAL_P2_CANCEL_AFTER_ET)
                    if is_pullback_man
                    else None
                )

                if exec_mode == "DRY_RUN":
                    rec = ord_res.get("order") or {}
                    oid = str(rec.get("order_id") or "")
                    tp_oid = None
                    actual_p = int(rec.get("price_cents") or lg_in.get("price_cents") or 50)
                    actual_fee = _clean_num(rec.get("fee_dollars"), 0.0, 2)
                    actual_cost = _clean_num(rec.get("total_cost_usd"), 0.0, 2)
                    comm_cost = _clean_num(rec.get("committed_cost_usd"), actual_cost, 2)
                    filled_c_man = int(
                        rec["filled_count"]
                        if rec.get("filled_count") is not None
                        else (0 if rec.get("status") == "resting" and is_pullback_man else cnt_i)
                    )
                    rem_c_man = int(
                        rec["remaining_count"]
                        if rec.get("remaining_count") is not None
                        else (cnt_i - filled_c_man)
                    )
                    l_stat = "RESTING" if rec.get("status") == "resting" else "OPEN"
                    ord_st_man = str(rec.get("order_status") or l_stat).upper()
                    tp_c_val = None if has_dual_manual else (
                        rec.get("auto_tp_cents")
                        if rec.get("auto_tp_cents") is not None
                        else (int(lg_in["auto_tp_cents"]) if lg_in.get("auto_tp_cents") else None)
                    )
                    tp_sell_cnt = 0 if has_dual_manual else (
                        int(rec["tp_sell_contracts"])
                        if rec.get("tp_sell_contracts") is not None
                        else (int(lg_in["tp_sell_count"]) if lg_in.get("tp_sell_count") else (cnt_i if tp_c_val else 0))
                    )
                else:
                    oid = str(ord_res.get("order_id") or "")
                    tp_resp_obj = (ord_res.get("auto_tp_order") or {}).get("response") or {}
                    tp_ord = tp_resp_obj.get("order") if isinstance(tp_resp_obj.get("order"), dict) else tp_resp_obj
                    tp_oid = str(tp_ord.get("order_id") or "") or None
                    actual_p = int(ord_res.get("entry_price_cents") or lg_in.get("price_cents") or 50)
                    filled_c_man = int(
                        ord_res["filled_count"]
                        if ord_res.get("filled_count") is not None
                        else int(ord_res.get("fill_count") or 0)
                    )
                    rem_c_man = int(
                        ord_res["remaining_count"]
                        if ord_res.get("remaining_count") is not None
                        else max(0, cnt_i - filled_c_man)
                    )
                    if ord_res.get("fee_dollars") is not None:
                        actual_fee = _clean_num(ord_res.get("fee_dollars"), 0.0, 2)
                        actual_cost = _clean_num(ord_res.get("total_cost_usd"), 0.0, 2)
                    elif is_pullback_man and filled_c_man == 0:
                        actual_fee = 0.0
                        actual_cost = 0.0
                    else:
                        actual_fee = compute_kalshi_taker_fee_dollars(cnt_i, round(actual_p / 100.0, 4))
                        actual_cost = round(cnt_i * (actual_p / 100.0) + actual_fee, 2)
                    comm_cost = _clean_num(ord_res.get("committed_cost_usd"), actual_cost, 2)
                    l_stat = "OPEN" if filled_c_man > 0 else "RESTING"
                    ord_st_man = str(ord_res.get("order_status") or ("FILLED" if filled_c_man > 0 else "RESTING")).upper()
                    tp_c_val = None if has_dual_manual else (int(lg_in["auto_tp_cents"]) if lg_in.get("auto_tp_cents") else None)
                    placed_tp_cnt = (ord_res.get("auto_tp_order") or {}).get("filled_contracts_covered")
                    if placed_tp_cnt is None:
                        placed_tp_cnt = (ord_res.get("auto_tp_order") or {}).get("sell_count")
                    tp_sell_cnt = 0 if has_dual_manual else (
                        int(placed_tp_cnt)
                        if placed_tp_cnt is not None
                        else (int(lg_in["tp_sell_count"]) if lg_in.get("tp_sell_count") else (cnt_i if tp_c_val else 0))
                    )

                ev_m = compute_fee_adjusted_edge_and_kelly(
                    fair_prob=fair_c / 100.0,
                    price_cents=float(actual_p),
                    contracts=max(1, cnt_i),
                    is_maker=is_pullback_man,
                )
                net_edge_c = _clean_num(ev_m.get("net_edge_cents"), round(fair_c - actual_p, 2), 2)
                role_lbl = role_labels_map.get(role_str, f"پله {idx} (دستی)")
                fl = lg_in.get("floor_strike")
                cp = lg_in.get("cap_strike")
                st_disp = f"> ${float(fl):,.2f}" if fl is not None else tkr
                runner_cnt = max(0, cnt_i - tp_sell_cnt)

                leg_man_obj: Dict[str, Any] = {
                    "role": role_str,
                    "role_label": role_lbl,
                    "weight_pct": round(100 / max(1, len(legs_input))),
                    "order_id": oid,
                    "auto_tp_order_id": tp_oid,
                    "order_status": ord_st_man,
                    "cancel_after_et": cancel_et_man,
                    "hold_to_settlement": tp_c_val is None,
                    "ticker": tkr,
                    "strike_display": st_disp,
                    "strike_type": str(lg_in.get("strike_type") or "greater"),
                    "floor_strike": _clean_opt_num(fl, 2),
                    "cap_strike": _clean_opt_num(cp, 2),
                    "side": side,
                    "raw_contracts": cnt_i,
                    "requested_contracts": cnt_i,
                    "contracts": cnt_i,
                    "filled_contracts": filled_c_man if has_dual_manual else None,
                    "remaining_contracts": rem_c_man if has_dual_manual else 0,
                    "canceled_contracts": 0,
                    "entry_price_cents": actual_p,
                    "fair_cents": fair_c,
                    "win_twins": int(lg_in.get("win_twins") or 0),
                    "total_twins": int(lg_in.get("total_twins") or (auto_res or {}).get("final_count") or 0),
                    "net_edge_cents": net_edge_c,
                    "ev_per_dollar": _clean_num(ev_m.get("ev_per_dollar"), 0.0, 4),
                    "ev_per_dollar_pct": _clean_num(ev_m.get("ev_per_dollar_pct"), 0.0, 2),
                    "raw_quarter_kelly_pct": 0.0,
                    "adjusted_quarter_kelly_pct": 0.0,
                    "fee_dollars": actual_fee,
                    "total_cost_usd": actual_cost,
                    "committed_cost_usd": comm_cost,
                    "max_payout_usd": round(float(cnt_i), 2),
                    "auto_tp_cents": tp_c_val,
                    "tp_sell_contracts": tp_sell_cnt,
                    "freeroll_sell_count": tp_sell_cnt if role_str == "safe_anchor" else 0,
                    "runner_contracts": runner_cnt,
                    "exit_strategy": (
                        "FREEROLL_PARTIAL_PLUS_RUNNER"
                        if (tp_c_val and 0 < tp_sell_cnt < cnt_i)
                        else ("AUTO_TP_FULL" if (tp_c_val and tp_sell_cnt >= cnt_i) else "HOLD_TO_SETTLEMENT")
                    ),
                    "freeroll_tp_filled": False,
                    "current_bid_cents": None,
                    "exit_price_cents": None,
                    "exit_fee_usd": 0.0,
                    "payout_usd": None,
                    "unrealized_pnl_usd": 0.0,
                    "realized_pnl_usd": None,
                    "leg_status": l_stat,
                    "settlement_gold_price": None,
                    "exited_at": None,
                }
                if leg_man_obj["filled_contracts"] is None:
                    del leg_man_obj["filled_contracts"]
                if is_pullback_man:
                    leg_man_obj["order_status_label"] = _format_leg2_pullback_status_label(leg_man_obj)
                journal_legs.append(leg_man_obj)

            rep_id = f"rep-man-{uuid.uuid4().hex[:10]}"
            manual_report: Dict[str, Any] = {
                "report_id": rep_id,
                "idempotency_key": f"manual:{rep_id}",
                "strategy_id": DUAL_PULLBACK_STRATEGY_ID,
                "strategy_badge_fa": DUAL_PULLBACK_BADGE_FA,
                "tranche_stage": "CYCLE_COMPLETE",
                "is_locked_final": True,
                "created_at_utc": now_iso,
                "created_at_et": now_et_str,
                "updated_at_utc": now_iso,
                "updated_at_et": now_et_str,
                "closed_at_utc": None,
                "closed_at_et": None,
                "source": "MANUAL",
                "trigger_source": "USER_CLICK",
                "execution_mode": exec_mode,
                "profile_id": prof["id"],
                "timeframe": eff_tf,
                "target_date": eff_date or dt_now.astimezone(NY_TZ).strftime("%Y-%m-%d"),
                "event_ticker": event_ticker,
                "series_ticker": series_ticker,
                "configured_chain_id": str(target_chain["id"]),
                "auto_top1_meta": None,
                "chain_id": str(target_chain["id"]),
                "chain_name": str(target_chain["name"]),
                "is_ensemble": bool((auto_res or {}).get("is_ensemble")),
                "predicted_dir": eff_pred,
                "recommended_side": "NO" if eff_pred == "DOWN" else "YES",
                "unique_twins_count": int((auto_res or {}).get("final_count") or 0),
                "up_twins": int((auto_res or {}).get("up_count") or 0),
                "down_twins": int((auto_res or {}).get("down_count") or 0),
                "confidence_pct": _clean_num((auto_res or {}).get("win_rate_pct"), 0.0, 2),
                "base_price": _clean_num(kt.get("base_price"), 0.0, 2),
                "base_price_source": str(kt.get("base_price_source") or "latest_settled_close"),
                "implied_spot_price": None,
                "tp1": self._compact_target_level(kt.get("tp1")),
                "tp2": self._compact_target_level(kt.get("tp2")),
                "tp3": self._compact_target_level(kt.get("tp3")),
                "adverse_bound": self._compact_target_level(kt.get("adverse_bound")),
                "consensus_sizing": cs,
                "member_votes": self._extract_member_votes_snapshot(auto_res) if auto_res else [],
                "best_candidate_snapshot": None,
                "legs": journal_legs,
                "status": "OPEN",
                "status_label_fa": STATUS_LABELS_FA["OPEN"],
                "exit_reason_fa": (
                    "نگهداری بدون حد سود (No-TP) تا تسویه ساعت ۱۷:۰۰ نیویورک + انقضای ۱۱:۳۰ ET پله ۲"
                    if has_dual_manual
                    else "پوزیشن ثبت‌شده دستی — نگهداری تا تسویه ۱۷:۰۰ نیویورک"
                ),
                "settlement_gold_price": None,
                "decision_log": [
                    f"[{now_et_str}] ثبت سفارش دستی توسط کاربر از پنل کالشی ({exec_mode} · {len(journal_legs)} پایه)."
                ],
            }
            self._recompute_report_aggregates(manual_report, dt_now)
            reports = self._load_reports()
            reports.insert(0, manual_report)
            self._save_reports(reports)
            return manual_report

    # ---- Status, Filtered Daily Reports + KPI Summary & Multi-Sheet XLSX Export ----
    def _build_phase2_status_telemetry(
        self,
        *,
        cfg: Dict[str, Any],
        reports: List[Dict[str, Any]],
        today_et: str,
        now_et_str: str,
    ) -> Dict[str, Any]:
        anchors = self._load_anchors()
        live_snap = dict(self._last_phase2_telemetry or {})
        active_date = str(live_snap.get("target_date") or "").strip()

        daily_ap_reports = [
            r
            for r in reports
            if r.get("source") == "AUTOPILOT" and str(r.get("timeframe") or "daily").lower() == "daily"
        ]
        if not active_date:
            cand_dates = sorted(
                {
                    str(r.get("target_date") or "")
                    for r in daily_ap_reports
                    if str(r.get("target_date") or "") >= today_et
                }
                | {k for k in anchors.keys() if k >= today_et}
            )
            if cand_dates:
                active_date = cand_dates[-1]
            elif daily_ap_reports:
                active_date = str(daily_ap_reports[0].get("target_date") or today_et)
            else:
                active_date = today_et

        anchor_entry = anchors.get(active_date) if isinstance(anchors.get(active_date), dict) else {}
        atr_val = _clean_opt_num(live_snap.get("atr_14d"), 2)
        if atr_val is None:
            try:
                prof, pq_path = self._resolve_active_profile_and_parquet()
                atr_val = self.compute_atr_14d(prof["id"], pq_path, target_date=active_date)
            except Exception:
                atr_val = DEFAULT_ATR_14D_USD

        date_reps = [r for r in daily_ap_reports if str(r.get("target_date") or "") == active_date]
        t1_rep = next(
            (
                r
                for r in date_reps
                if int(r.get("tranche_number") or 1) == 1
                and not str(r.get("idempotency_key") or "").endswith(":T2")
            ),
            None,
        )
        t2_rep = next(
            (
                r
                for r in date_reps
                if int(r.get("tranche_number") or 1) == 2
                or str(r.get("idempotency_key") or "").endswith(":T2")
            ),
            None,
        )

        leg1_status_label: Optional[str] = None
        leg2_status_label: Optional[str] = None
        leg2_order_status: Optional[str] = None
        leg2_committed_cost = 0.0

        if t1_rep is None:
            tranche_stage = "NO_POSITION"
            t1_status = "WAITING"
            t1_label = "پله ۱ · ATM (~50¢)"
            t1_cost = 0.0
            t2_status = "PENDING_ENTRY"
            t2_label = "پله ۲ · لیمیت پولبک (11:30 ET)"
            t2_cost = 0.0
        else:
            t1_status = str(t1_rep.get("status") or "OPEN")
            rep_legs = t1_rep.get("legs") or []
            p1_leg = next((l for l in rep_legs if str(l.get("role") or "") != "pullback_limit"), None)
            p2_leg = next((l for l in rep_legs if str(l.get("role") or "") == "pullback_limit"), None)

            if t1_status in WAITING_POSITION_STATUSES and active_date != LOCKED_TONIGHT_TARGET_DATE:
                tranche_stage = "NO_POSITION"
            else:
                # Under DUAL_ATM_PULLBACK_V1 (and strictly for 2026-12-22 tonight), any existing position is CYCLE_COMPLETE!
                tranche_stage = "CYCLE_COMPLETE"

            if p1_leg is not None:
                t1_label = f"پله ۱ · ATM ({p1_leg.get('entry_price_cents')}¢)"
                t1_cost = _clean_num(p1_leg.get("total_cost_usd"), _clean_num(t1_rep.get("total_cost_usd"), 0.0, 2), 2)
                leg1_status_label = str(
                    p1_leg.get("order_status_label")
                    or f"FILLED ({p1_leg.get('contracts')}× @ {p1_leg.get('entry_price_cents')}¢ · بدون TP)"
                )
            else:
                t1_label = str(t1_rep.get("tranche_label") or "پله ۱ · ATM (~50¢)")
                t1_cost = _clean_num(t1_rep.get("total_cost_usd"), 0.0, 2)

            if p2_leg is not None:
                leg2_order_status = str(p2_leg.get("order_status") or p2_leg.get("leg_status") or "RESTING").upper()
                leg2_status_label = _format_leg2_pullback_status_label(p2_leg)
                t2_label = f"پله ۲ · لیمیت پولبک ({p2_leg.get('entry_price_cents')}¢)"
                t2_status = leg2_status_label
                t2_cost = _clean_num(p2_leg.get("total_cost_usd"), 0.0, 2)
                leg2_committed_cost = _clean_num(p2_leg.get("committed_cost_usd"), 0.0, 2)
            elif t2_rep is not None:
                t2_status = str(t2_rep.get("status") or "OPEN")
                t2_label = str(t2_rep.get("tranche_label") or "T2 (40%)")
                t2_cost = _clean_num(t2_rep.get("total_cost_usd"), 0.0, 2)
            else:
                t2_label = "پله ۲ · لیمیت پولبک (11:30 ET)"
                t2_status = "LOCKED_SINGLE_CYCLE" if t1_status in EXECUTED_POSITION_STATUSES else t1_status
                t2_cost = 0.0

        anchor_p0_val = (
            _clean_opt_num((anchor_entry or {}).get("anchor_price_p0"), 2)
            or _clean_opt_num(live_snap.get("anchor_price_p0"), 2)
            or _clean_opt_num((t1_rep or {}).get("anchor_price_p0") or (t1_rep or {}).get("base_price"), 2)
        )
        anchor_tkr_val = (
            (anchor_entry or {}).get("anchor_ticker")
            or live_snap.get("anchor_ticker")
            or (t2_rep or t1_rep or {}).get("anchor_ticker")
        )
        anchor_strike_val = (
            _clean_opt_num((anchor_entry or {}).get("anchor_strike_val"), 2)
            or _clean_opt_num(live_snap.get("anchor_strike_val"), 2)
            or _clean_opt_num((t2_rep or t1_rep or {}).get("anchor_strike_val"), 2)
        )
        anchor_src_val = (
            (anchor_entry or {}).get("anchor_source")
            or live_snap.get("anchor_source")
            or (t1_rep or {}).get("anchor_source")
        )
        p0_cents_val = _clean_opt_num(
            live_snap.get("p0_implied_cents")
            if live_snap.get("target_date") == active_date and live_snap.get("p0_implied_cents") is not None
            else ((t2_rep or t1_rep or {}).get("p0_implied_cents")),
            2,
        )
        live_move_val = _clean_opt_num(
            live_snap.get("live_implied_move_usd")
            if live_snap.get("target_date") == active_date and live_snap.get("live_implied_move_usd") is not None
            else ((t2_rep or t1_rep or {}).get("live_implied_move_usd")),
            2,
        )
        vol_src_val = (
            live_snap.get("volatility_source")
            if live_snap.get("target_date") == active_date and live_snap.get("volatility_source")
            else ((t2_rep or t1_rep or {}).get("volatility_source") or "PARQUET_ATR_FALLBACK")
        )
        liq_cnt_val = (
            int(live_snap["liquid_strikes_count"])
            if live_snap.get("target_date") == active_date and live_snap.get("liquid_strikes_count") is not None
            else int((t2_rep or t1_rep or {}).get("liquid_strikes_count") or 0)
        )
        fav_atr_val = _clean_opt_num(
            live_snap.get("favorable_move_atr")
            if live_snap.get("target_date") == active_date and live_snap.get("favorable_move_atr") is not None
            else ((t2_rep or t1_rep or {}).get("favorable_move_atr")),
            4,
        )
        spot_now_val = _clean_opt_num(
            live_snap.get("spot_price_now")
            if live_snap.get("target_date") == active_date and live_snap.get("spot_price_now") is not None
            else ((t2_rep or t1_rep or {}).get("implied_spot_price")),
            2,
        )
        anti_chase_active = bool(
            (live_snap.get("target_date") == active_date and live_snap.get("anti_chase_active"))
            or any(r.get("status") == "WAITING_PULLBACK_ANTI_CHASE" for r in date_reps)
        )

        return {
            "enabled": bool(cfg.get("anchor_two_tranche_enabled", True)),
            "strategy_id": DUAL_PULLBACK_STRATEGY_ID,
            "target_date": active_date,
            "event_ticker": live_snap.get("event_ticker")
            or (anchor_entry or {}).get("event_ticker")
            or (t1_rep or {}).get("event_ticker"),
            "anchor_price_p0": anchor_p0_val,
            "anchor_ticker": anchor_tkr_val,
            "anchor_strike_val": anchor_strike_val,
            "anchor_source": anchor_src_val,
            "spot_price_now": spot_now_val,
            "p0_implied_cents": p0_cents_val,
            "live_implied_move_usd": live_move_val if live_move_val is not None else atr_val,
            "volatility_source": vol_src_val,
            "liquid_strikes_count": liq_cnt_val,
            "atr_14d": atr_val,
            "favorable_move_atr": fav_atr_val,
            "predicted_dir": live_snap.get("predicted_dir") or (t1_rep or {}).get("predicted_dir"),
            "tranche_stage": tranche_stage,
            "tranche1_weight": float(cfg.get("tranche1_weight", 0.60)),
            "tranche2_weight": round(1.0 - float(cfg.get("tranche1_weight", 0.60)), 4),
            "tranche1_label": t1_label,
            "tranche1_status": t1_status,
            "tranche1_cost_usd": t1_cost,
            "tranche2_label": t2_label,
            "tranche2_status": t2_status,
            "tranche2_cost_usd": t2_cost,
            "leg1_status_label": leg1_status_label,
            "leg2_order_status": leg2_order_status,
            "leg2_status_label": leg2_status_label,
            "leg2_committed_cost_usd": leg2_committed_cost,
            "cancel_after_et": DUAL_P2_CANCEL_AFTER_ET,
            "anti_chase_active": anti_chase_active,
            "anti_chase_max_atr": float(cfg.get("anti_chase_max_atr", 0.60)),
            "anti_chase_pullback_atr": 0.45,
            "gift_boost_atr": float(cfg.get("gift_boost_atr", 0.25)),
            "p0_anti_chase_lock_cents": P0_ANTI_CHASE_LOCK_CENTS,
            "p0_anti_chase_unlock_cents": P0_ANTI_CHASE_UNLOCK_CENTS,
            "p0_gift_boost_min_cents": P0_GIFT_BOOST_MIN_CENTS,
            "p0_gift_boost_max_cents": P0_GIFT_BOOST_MAX_CENTS,
            "updated_at_et": live_snap.get("updated_at_et") or now_et_str,
        }

    def get_status(self, now_utc: Optional[datetime.datetime] = None) -> Dict[str, Any]:
        dt_now = now_utc or datetime.datetime.now(datetime.timezone.utc)
        ny_now = dt_now.astimezone(NY_TZ)
        now_hm = ny_now.strftime("%H:%M")
        today_et = ny_now.strftime("%Y-%m-%d")
        now_et_full = _format_et_str(dt_now)

        cfg = self.get_config()
        _, start_mins = _parse_hhmm_minutes(cfg["entry_window_start_et"], "start")
        _, cutoff_mins = _parse_hhmm_minutes(cfg["entry_window_cutoff_et"], "cutoff")
        in_window = _is_ny_clock_in_window(ny_now, start_mins, cutoff_mins)

        reports = self._load_reports()
        open_positions_count = sum(1 for r in reports if r.get("status") in ("OPEN", "FREEROLL_RUNNER"))
        today_autopilot = [
            r
            for r in reports
            if r.get("source") == "AUTOPILOT"
            and (
                str(r.get("created_at_et") or "").startswith(today_et)
                or str(r.get("target_date") or "") >= today_et
            )
        ]

        if not cfg["enabled"]:
            today_cycle_state = "DISABLED"
            today_cycle_label_fa = "ربات خاموش است"
        elif any(r.get("status") == "WAITING_PULLBACK_ANTI_CHASE" for r in today_autopilot):
            today_cycle_state = "WAITING_PULLBACK_ANTI_CHASE"
            today_cycle_label_fa = "🛡️ قفل ضدتعقیب (Anti-Chase) فعال · منتظر پولبک ≤ ۶۳¢"
        elif any(r.get("status") in EXECUTED_POSITION_STATUSES for r in today_autopilot):
            today_cycle_state = "POSITION_ENTERED"
            today_cycle_label_fa = "پوزیشن دوپله‌ای دوره فعال ثبت شد ✓ (قفل چرخه)"
        elif any(r.get("status") == "WAITING_FOR_EDGE" for r in today_autopilot):
            today_cycle_state = "WAITING_FOR_EDGE"
            today_cycle_label_fa = "در حال رصد مظنه ATM و پولبک..."
        elif any(r.get("status") in SKIPPED_POSITION_STATUSES for r in today_autopilot):
            today_cycle_state = "SKIPPED_BY_GATE"
            today_cycle_label_fa = "ردشده توسط فیلتر ایمنی"
        elif in_window:
            today_cycle_state = "SCANNING_WINDOW"
            today_cycle_label_fa = "در پنجره ورود · آماده شکار"
        else:
            today_cycle_state = "WAITING_FOR_WINDOW"
            win_wait_lbl = (
                f"{cfg['entry_window_start_et']} T-1 → {cfg['entry_window_cutoff_et']} ET"
                if start_mins > cutoff_mins
                else f"{cfg['entry_window_start_et']} ET"
            )
            today_cycle_label_fa = f"در انتظار پنجره ورود ({win_wait_lbl})"

        phase2_telemetry = self._build_phase2_status_telemetry(
            cfg=cfg,
            reports=reports,
            today_et=today_et,
            now_et_str=now_et_full,
        )
        k_status = self.kalshi_manager.get_public_status()
        price_sync_st = (
            self.price_sync_manager.get_status(now_utc=dt_now)
            if self.price_sync_manager is not None
            else None
        )
        return {
            "strategy_id": DUAL_PULLBACK_STRATEGY_ID,
            "strategy_badge_fa": DUAL_PULLBACK_BADGE_FA,
            "config": cfg,
            "price_sync": price_sync_st,
            "phase2_telemetry": phase2_telemetry,
            "scheduler_running": self._scheduler_running,
            "kalshi_connected": bool(k_status.get("connected")),
            "now_utc": dt_now.isoformat(),
            "now_et": now_et_full,
            "now_et_hm": now_hm,
            "today_et_date": today_et,
            "in_entry_window": in_window,
            "last_check_utc": self._last_check_utc,
            "last_check_et": self._last_check_et,
            "today_cycle_state": today_cycle_state,
            "today_cycle_label_fa": today_cycle_label_fa,
            "open_positions_count": open_positions_count,
            "total_reports_count": len(reports),
            "last_cycle_summary": self._last_cycle_summary,
            "recent_events": list(self._recent_events[:25]),
        }

    def delete_daily_report(self, report_id: str) -> Dict[str, Any]:
        """
        Delete a `SKIPPED_*` / `T2_SKIPPED_*` / `WAITING_*` report or a `DRY_RUN` test report and release its
        anti-duplicate `idempotency_key` lock (plus linked Dry-Run paper orders).
        Executed real-money `LIVE` records remain immutable for financial audit integrity (raises ValueError).
        """
        rid = str(report_id or "").strip()
        if not rid:
            raise KeyError("شناسه رکورد گزارش الزامی است.")

        with self._cycle_thread_lock, self._file_lock:
            reports = self._load_reports()
            idx = next((i for i, r in enumerate(reports) if str(r.get("report_id") or "") == rid), None)
            if idx is None:
                raise KeyError(f"رکورد گزارش '{rid}' در دفتر گزارش روزانه یافت نشد.")

            target = reports[idx]
            status = str(target.get("status") or "").strip().upper()
            exec_mode = str(target.get("execution_mode") or "DRY_RUN").strip().upper()

            is_skipped_or_waiting = (
                status.startswith("SKIPPED_")
                or status.startswith("T2_SKIPPED_")
                or status.startswith("WAITING_")
                or status == "MARKET_DATA_UNAVAILABLE"
            )
            is_dry_run = exec_mode == "DRY_RUN"

            if not (is_skipped_or_waiting or is_dry_run):
                raise ValueError(
                    "رکوردهای اجراشده در حالت واقعی (LIVE) برای حفظ حسابرسی مالی غیرقابل حذف هستند."
                )

            removed_paper_cnt = 0
            if is_dry_run:
                paper_oids = {
                    str(lg.get("order_id") or "")
                    for lg in (target.get("legs") or [])
                    if str(lg.get("order_id") or "").startswith("paper-")
                }
                if paper_oids:
                    paper_trades = self.kalshi_manager._load_paper_trades()
                    kept_trades = [
                        t for t in paper_trades if str(t.get("order_id") or "") not in paper_oids
                    ]
                    removed_paper_cnt = len(paper_trades) - len(kept_trades)
                    if removed_paper_cnt > 0:
                        self.kalshi_manager._save_paper_trades(kept_trades)

            parent_id = str(target.get("parent_report_id") or "")
            reports.pop(idx)
            if parent_id:
                for p_item in reports:
                    if str(p_item.get("report_id") or "") == parent_id:
                        if str(p_item.get("linked_t2_report_id") or "") == rid:
                            p_item["linked_t2_report_id"] = None
                        p_item["t2_status"] = None
                        p_item["t2_anti_chase_triggered"] = False
                        if p_item.get("tranche_code") == "T1":
                            p_item["tranche_stage"] = "TRANCHE_1_OPEN"
                        break

            self._save_reports(reports)

            self._push_event(
                "INFO",
                f"رکورد گزارش {rid} ({target.get('event_ticker')} · {target.get('target_date')} · "
                f"{exec_mode}/{status}) حذف شد و قفل ضدتکرار آزاد گردید.",
                timeframe=target.get("timeframe"),
                target_date=target.get("target_date"),
                event_ticker=target.get("event_ticker"),
            )

            return {
                "deleted_report_id": rid,
                "released_idempotency_key": target.get("idempotency_key"),
                "timeframe": target.get("timeframe"),
                "target_date": target.get("target_date"),
                "event_ticker": target.get("event_ticker"),
                "execution_mode": exec_mode,
                "previous_status": status,
                "removed_paper_orders_count": removed_paper_cnt,
            }

    def query_daily_reports(
        self,
        *,
        timeframe: str = "all",
        mode: str = "all",
        status: str = "all",
        source: str = "all",
        limit: int = 200,
    ) -> Dict[str, Any]:
        all_reports = self._load_reports()
        tf_f = str(timeframe or "all").strip().lower()
        mode_f = str(mode or "all").strip().upper().replace("-", "_")
        stat_f = str(status or "all").strip().upper()
        src_f = str(source or "all").strip().upper()

        filtered: List[Dict[str, Any]] = []
        for r in all_reports:
            if tf_f in ("daily", "weekly") and str(r.get("timeframe") or "").lower() != tf_f:
                continue
            if mode_f in ("DRY_RUN", "LIVE") and str(r.get("execution_mode") or "").upper() != mode_f:
                continue
            if src_f in ("AUTOPILOT", "MANUAL") and str(r.get("source") or "").upper() != src_f:
                continue
            r_st = str(r.get("status") or "").upper()
            if stat_f not in ("ALL", ""):
                if stat_f == "OPEN":
                    if r_st not in ("OPEN", "FREEROLL_RUNNER", *WAITING_POSITION_STATUSES):
                        continue
                elif stat_f == "SETTLED":
                    if r_st not in CLOSED_POSITION_STATUSES:
                        continue
                elif stat_f == "SKIPPED":
                    if r_st not in SKIPPED_POSITION_STATUSES:
                        continue
                elif r_st != stat_f:
                    continue
            filtered.append(r)

        kpi_summary = self._compute_kpi_summary(filtered)
        safe_lim = max(1, min(1000, int(limit or 200)))
        return {
            "strategy_id": DUAL_PULLBACK_STRATEGY_ID,
            "strategy_badge_fa": DUAL_PULLBACK_BADGE_FA,
            "total_matching": len(filtered),
            "kpi_summary": kpi_summary,
            "reports": filtered[:safe_lim],
        }

    @staticmethod
    def _compute_kpi_summary(items: List[Dict[str, Any]]) -> Dict[str, Any]:
        total_cnt = len(items)
        open_cnt = 0
        waiting_cnt = 0
        tp_hit_cnt = 0
        settled_win_cnt = 0
        settled_loss_cnt = 0
        skipped_cnt = 0

        win_cnt = 0
        loss_cnt = 0
        total_fees = 0.0
        total_invested = 0.0
        open_exposure = 0.0
        unrealized_pnl = 0.0
        realized_pnl = 0.0

        for r in items:
            st = str(r.get("status") or "").upper()
            total_fees += _clean_num(r.get("total_fee_usd"), 0.0, 2)
            total_invested += _clean_num(r.get("total_cost_usd"), 0.0, 2)
            open_exposure += _clean_num(r.get("open_exposure_usd"), 0.0, 2)
            unrealized_pnl += _clean_num(r.get("unrealized_pnl_usd"), 0.0, 2)

            if r.get("realized_pnl_usd") is not None and st in EXECUTED_POSITION_STATUSES:
                realized_pnl += _clean_num(r.get("realized_pnl_usd"), 0.0, 2)

            if st in ("OPEN", "FREEROLL_RUNNER"):
                open_cnt += 1
            elif st in WAITING_POSITION_STATUSES:
                waiting_cnt += 1
            elif st == "TP_HIT":
                tp_hit_cnt += 1
                if _clean_num(r.get("realized_pnl_usd"), 0.0, 2) >= 0:
                    win_cnt += 1
                else:
                    loss_cnt += 1
            elif st == "SETTLED_WIN":
                settled_win_cnt += 1
                win_cnt += 1
            elif st == "SETTLED_LOSS":
                settled_loss_cnt += 1
                loss_cnt += 1
            elif st in SKIPPED_POSITION_STATUSES:
                skipped_cnt += 1

        closed_cnt = win_cnt + loss_cnt
        win_rate = round((win_cnt / closed_cnt) * 100.0, 2) if closed_cnt > 0 else 0.0
        executed_cnt = open_cnt + tp_hit_cnt + settled_win_cnt + settled_loss_cnt

        return {
            "total_reports": total_cnt,
            "executed_positions_count": executed_cnt,
            "open_count": open_cnt,
            "waiting_count": waiting_cnt,
            "tp_hit_count": tp_hit_cnt,
            "settled_count": settled_win_cnt + settled_loss_cnt,
            "settled_win_count": settled_win_cnt,
            "settled_loss_count": settled_loss_cnt,
            "skipped_count": skipped_cnt,
            "closed_count": closed_cnt,
            "win_count": win_cnt,
            "loss_count": loss_cnt,
            "win_rate_pct": win_rate,
            "total_fees_usd": round(total_fees, 2),
            "total_invested_usd": round(total_invested, 2),
            "open_exposure_usd": round(open_exposure, 2),
            "unrealized_pnl_usd": round(unrealized_pnl, 2),
            "realized_pnl_usd": round(realized_pnl, 2),
            "net_total_pnl_usd": round(realized_pnl + unrealized_pnl, 2),
        }

    def export_reports_xlsx(
        self,
        *,
        timeframe: str = "all",
        mode: str = "all",
        status: str = "all",
        source: str = "all",
    ) -> bytes:
        queried = self.query_daily_reports(
            timeframe=timeframe,
            mode=mode,
            status=status,
            source=source,
            limit=1000,
        )
        kpi = queried["kpi_summary"]
        reports = queried["reports"]

        wb = openpyxl.Workbook()
        header_fill = PatternFill(start_color="0F172A", end_color="0F172A", fill_type="solid")
        header_font = Font(color="FCD34D", bold=True, size=10)
        bold_font = Font(bold=True, size=10)
        thin_border = Border(
            left=Side(style="thin", color="CBD5E1"),
            right=Side(style="thin", color="CBD5E1"),
            top=Side(style="thin", color="CBD5E1"),
            bottom=Side(style="thin", color="CBD5E1"),
        )

        # Sheet 1: KPI_Summary
        ws_kpi = wb.active
        ws_kpi.title = "KPI_Summary"
        ws_kpi.append(["شاخص عملکرد گزارش روزانه پوزیشن‌ها (Metric)", "مقدار (Value)"])
        for cell in ws_kpi[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")

        kpi_rows = [
            ("تعداد کل رکوردهای گزارش (Total Reports)", kpi["total_reports"]),
            ("پوزیشن‌های اجراشده (Executed Positions)", kpi["executed_positions_count"]),
            ("پوزیشن‌های باز فعلی (Open Positions)", kpi["open_count"]),
            ("در انتظار Net Edge (Waiting for Edge)", kpi["waiting_count"]),
            ("نقدشده با حد سود (Auto-TP Hit)", kpi["tp_hit_count"]),
            ("تسویه‌شده برنده ۱۷:۰۰ (Settled Win)", kpi["settled_win_count"]),
            ("تسویه‌شده بازنده ۱۷:۰۰ (Settled Loss)", kpi["settled_loss_count"]),
            ("ردشده توسط گیت‌های ایمنی (Skipped)", kpi["skipped_count"]),
            ("درصد برد واقعی پوزیشن‌های بسته‌شده (Win Rate %)", kpi["win_rate_pct"]),
            ("سرمایه درگیر فعلی (Open Exposure USD)", kpi["open_exposure_usd"]),
            ("سود/زیان شناور فعلی (Unrealized PnL USD)", kpi["unrealized_pnl_usd"]),
            ("سود/زیان خالص تحقق‌یافته (Realized PnL USD)", kpi["realized_pnl_usd"]),
            ("مجموع کارمزدها (Total Kalshi Fees USD)", kpi["total_fees_usd"]),
        ]
        for label_txt, val in kpi_rows:
            ws_kpi.append([label_txt, val])
        ws_kpi.column_dimensions["A"].width = 46
        ws_kpi.column_dimensions["B"].width = 22

        # Sheet 2: Daily_Position_Reports
        ws_rep = wb.create_sheet("Daily_Position_Reports")
        rep_headers = [
            "Report_ID",
            "Target_Date",
            "Timeframe",
            "Event_Ticker",
            "Created_At_ET",
            "Source",
            "Mode",
            "Formula_Name",
            "Predicted_Dir",
            "Consensus_Tier",
            "Vote_Ratio",
            "Sizing_Multiplier",
            "Barbell_Split",
            "Unique_Twins",
            "P0_Entry_Price",
            "TP1_Price",
            "TP2_Median_Price",
            "TP3_Sniper_Price",
            "Adverse_Price",
            "Total_Contracts",
            "Total_Cost_USD",
            "Total_Fees_USD",
            "Status",
            "Status_Label_FA",
            "Unrealized_PnL_USD",
            "Realized_PnL_USD",
            "ROI_Pct",
            "Settlement_Gold_Price",
            "Exit_Reason_FA",
        ]
        ws_rep.append(rep_headers)
        for cell in ws_rep[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")

        for r in reports:
            cs = r.get("consensus_sizing") or {}
            ws_rep.append(
                [
                    r.get("report_id"),
                    r.get("target_date"),
                    str(r.get("timeframe") or "").upper(),
                    r.get("event_ticker"),
                    r.get("created_at_et"),
                    r.get("source"),
                    r.get("execution_mode"),
                    r.get("chain_name"),
                    r.get("predicted_dir"),
                    cs.get("tier"),
                    cs.get("vote_ratio_label"),
                    cs.get("effective_multiplier"),
                    cs.get("barbell_split_label"),
                    r.get("unique_twins_count"),
                    r.get("base_price"),
                    (r.get("tp1") or {}).get("price"),
                    (r.get("tp2") or {}).get("price"),
                    (r.get("tp3") or {}).get("price"),
                    (r.get("adverse_bound") or {}).get("price"),
                    r.get("total_contracts"),
                    r.get("total_cost_usd"),
                    r.get("total_fee_usd"),
                    r.get("status"),
                    r.get("status_label_fa"),
                    r.get("unrealized_pnl_usd"),
                    r.get("realized_pnl_usd"),
                    r.get("roi_pct"),
                    r.get("settlement_gold_price"),
                    r.get("exit_reason_fa"),
                ]
            )

        for col_idx in range(1, len(rep_headers) + 1):
            ws_rep.column_dimensions[get_column_letter(col_idx)].width = 19

        # Sheet 3: Position_Strike_Legs
        ws_legs = wb.create_sheet("Position_Strike_Legs")
        leg_headers = [
            "Report_ID",
            "Target_Date",
            "Timeframe",
            "Mode",
            "Source",
            "Leg_Role",
            "Weight_Pct",
            "Ticker",
            "Strike_Display",
            "Side",
            "Raw_Contracts",
            "Executed_Contracts",
            "Entry_Price_Cents",
            "Fair_Value_Cents",
            "Twins_Ratio",
            "Net_Edge_Cents",
            "EV_Per_Dollar_Pct",
            "Kalshi_Fee_USD",
            "Total_Cost_USD",
            "Auto_TP_Cents",
            "FreeRoll_TP_Contracts",
            "Runner_Contracts",
            "Exit_Strategy",
            "Current_Bid_Cents",
            "Exit_Price_Cents",
            "Leg_Status",
            "Unrealized_PnL_USD",
            "Realized_PnL_USD",
            "Order_ID",
        ]
        ws_legs.append(leg_headers)
        for cell in ws_legs[1]:
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(horizontal="center")

        for r in reports:
            for lg in r.get("legs") or []:
                c_tot = int(lg.get("contracts") or 0)
                tp_cnt_cell = (
                    int(lg["tp_sell_contracts"])
                    if lg.get("tp_sell_contracts") is not None
                    else (c_tot if lg.get("auto_tp_cents") is not None else 0)
                )
                run_cnt_cell = (
                    int(lg["runner_contracts"])
                    if lg.get("runner_contracts") is not None
                    else max(0, c_tot - tp_cnt_cell)
                )
                ws_legs.append(
                    [
                        r.get("report_id"),
                        r.get("target_date"),
                        str(r.get("timeframe") or "").upper(),
                        r.get("execution_mode"),
                        r.get("source"),
                        lg.get("role"),
                        lg.get("weight_pct"),
                        lg.get("ticker"),
                        lg.get("strike_display"),
                        lg.get("side"),
                        lg.get("raw_contracts"),
                        c_tot,
                        lg.get("entry_price_cents"),
                        lg.get("fair_cents"),
                        f"{lg.get('win_twins', 0)}/{lg.get('total_twins', 0)}",
                        lg.get("net_edge_cents"),
                        lg.get("ev_per_dollar_pct"),
                        lg.get("fee_dollars"),
                        lg.get("total_cost_usd"),
                        lg.get("auto_tp_cents"),
                        tp_cnt_cell,
                        run_cnt_cell,
                        lg.get("exit_strategy") or ("AUTO_TP_FULL" if tp_cnt_cell >= c_tot and tp_cnt_cell > 0 else "HOLD_TO_SETTLEMENT"),
                        lg.get("current_bid_cents"),
                        lg.get("exit_price_cents"),
                        lg.get("leg_status"),
                        lg.get("unrealized_pnl_usd"),
                        lg.get("realized_pnl_usd"),
                        lg.get("order_id"),
                    ]
                )

        for col_idx in range(1, len(leg_headers) + 1):
            ws_legs.column_dimensions[get_column_letter(col_idx)].width = 18

        for ws in (ws_kpi, ws_rep, ws_legs):
            for row in ws.iter_rows(min_row=2):
                for c in row:
                    c.border = thin_border
                    if ws is ws_kpi and c.column == 1:
                        c.font = bold_font

        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()
