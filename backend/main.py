"""FastAPI Application for GOLD-FILTER-PRIORITY (100% Database-Driven 94-Column DuckDB/Parquet Engine)."""
from __future__ import annotations

import asyncio
import datetime
import hashlib
import hmac
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import duckdb
from fastapi import Body, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from .autopilot import AutoPilotScheduler
from .engine import DuckDBEngine
from .ingestion import (
    fetch_google_sheet_readonly,
    parse_csv_text,
    parse_xlsx_bytes,
    rows_to_parquet,
)
from .safe_json import SafeJSONResponse
from .schema import COLUMNS_94, CORE_3X3_COLUMNS, DRAWER_TITLES, GROUP_TITLES, KEY_GRID_COLUMNS
from .smart_narrowing import SmartNarrowingEngine
from .storage import StorageManager
from .kalshi_client import KalshiTradingManager
from .price_sync import (
    GoldPriceSyncManager,
    fetch_gcf_1700_ny_session_closes,
    preserve_settled_prices_across_sheet_sync,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
FRONTEND_DIST = PROJECT_ROOT / "frontend" / "dist"

AUTH_COOKIE_NAME = "gold_fp_auth"
AUTH_COOKIE_MAX_AGE = 2592000  # 30 days in seconds
_AUTH_HMAC_CONTEXT = b"gold-filter-priority:auth-cookie:v1"


def _get_app_password() -> str:
    """Dynamically read APP_PASSWORD on every request without caching or hardcoding."""
    return os.environ.get("APP_PASSWORD", "").strip()


def _derive_auth_cookie_token(app_password: str) -> str:
    """Derive deterministic HMAC-SHA256 session token from APP_PASSWORD."""
    return hmac.new(
        app_password.encode("utf-8"),
        _AUTH_HMAC_CONTEXT,
        hashlib.sha256,
    ).hexdigest()


def _is_https_request(req: Request) -> bool:
    """Detect direct HTTPS or reverse-proxy HTTPS (e.g., Railway X-Forwarded-Proto)."""
    if req.url.scheme.lower() == "https":
        return True
    forwarded_proto = req.headers.get("x-forwarded-proto", "")
    first_proto = forwarded_proto.split(",")[0].strip().lower()
    return first_proto == "https"


def _is_request_authenticated(req: Request, app_password: str) -> bool:
    """Validate gold_fp_auth HMAC cookie or Authorization: Bearer <APP_PASSWORD> header."""
    if not app_password:
        return True

    expected_token = _derive_auth_cookie_token(app_password)
    cookie_val = req.cookies.get(AUTH_COOKIE_NAME, "")
    if cookie_val and hmac.compare_digest(
        cookie_val.encode("utf-8"), expected_token.encode("utf-8")
    ):
        return True

    auth_header = req.headers.get("authorization", "")
    if len(auth_header) > 7 and auth_header[:7].lower() == "bearer ":
        bearer_val = auth_header[7:].strip()
        if bearer_val and hmac.compare_digest(
            bearer_val.encode("utf-8"), app_password.encode("utf-8")
        ):
            return True

    return False


_LOGIN_PAGE_HTML = """<!DOCTYPE html>
<html lang="fa" dir="rtl">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>ورود امن · GOLD-FILTER-PRIORITY</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 28 28'%3E%3Crect x='1' y='1' width='26' height='26' rx='6' fill='%23FEF3C7' stroke='%23D97706' stroke-width='1.5'/%3E%3Ccircle cx='14' cy='14' r='5' fill='%23D97706'/%3E%3C/svg%3E" />
  <style>
    *, *::before, *::after { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100dvh;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: 1.25rem;
      font-family: system-ui, -apple-system, "Segoe UI", Tahoma, sans-serif;
      background:
        radial-gradient(circle at 18% 15%, rgba(251, 191, 36, 0.20), transparent 42%),
        radial-gradient(circle at 85% 82%, rgba(14, 165, 233, 0.12), transparent 45%),
        linear-gradient(180deg, #FFFBEB 0%, #F8FAFC 55%, #F1F5F9 100%);
      color: #0F172A;
    }
    .card {
      width: 100%;
      max-width: 420px;
      background: #FFFFFF;
      border: 1px solid #FCD34D;
      border-radius: 18px;
      box-shadow: 0 18px 42px -14px rgba(180, 83, 9, 0.16), 0 4px 14px -4px rgba(15, 23, 42, 0.06);
      overflow: hidden;
    }
    .gold-bar {
      height: 5px;
      background: linear-gradient(90deg, #F59E0B 0%, #FBBF24 50%, #D97706 100%);
    }
    .card-body {
      padding: 1.75rem 1.6rem 1.6rem;
    }
    .brand-row {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.75rem;
      margin-bottom: 1rem;
    }
    .brand-left {
      display: flex;
      align-items: center;
      gap: 0.6rem;
      direction: ltr;
    }
    .brand-title {
      font-family: ui-monospace, SFMono-Regular, Menlo, Consolas, monospace;
      font-weight: 800;
      font-size: 0.98rem;
      letter-spacing: -0.02em;
      color: #0F172A;
    }
    .lock-pill {
      display: inline-flex;
      align-items: center;
      gap: 0.3rem;
      padding: 0.25rem 0.6rem;
      border-radius: 999px;
      background: #FEF3C7;
      border: 1px solid #F59E0B;
      color: #92400E;
      font-size: 0.72rem;
      font-weight: 700;
      white-space: nowrap;
    }
    h1 {
      margin: 0 0 0.4rem;
      font-size: 1.15rem;
      font-weight: 800;
      color: #0F172A;
    }
    .subtitle {
      margin: 0 0 1.25rem;
      font-size: 0.8rem;
      line-height: 1.65;
      color: #475569;
    }
    label {
      display: block;
      font-size: 0.78rem;
      font-weight: 700;
      color: #334155;
      margin-bottom: 0.45rem;
    }
    .pw-wrap {
      position: relative;
      display: flex;
      align-items: center;
    }
    .pw-input {
      width: 100%;
      height: 44px;
      border-radius: 10px;
      border: 1.5px solid #CBD5E1;
      background: #F8FAFC;
      padding: 0 0.85rem 0 4.6rem;
      font-size: 0.92rem;
      color: #0F172A;
      direction: ltr;
      text-align: left;
      transition: border-color 0.15s, background-color 0.15s, box-shadow 0.15s;
    }
    .pw-input:focus {
      outline: none;
      background: #FFFFFF;
      border-color: #D97706;
      box-shadow: 0 0 0 3px rgba(245, 158, 11, 0.2);
    }
    .toggle-btn {
      position: absolute;
      left: 6px;
      height: 32px;
      padding: 0 0.6rem;
      border-radius: 7px;
      border: 1px solid #E2E8F0;
      background: #FFFFFF;
      color: #475569;
      font-size: 0.72rem;
      font-weight: 700;
      cursor: pointer;
      transition: background-color 0.15s, color 0.15s;
    }
    .toggle-btn:hover {
      background: #FEF3C7;
      color: #92400E;
      border-color: #FCD34D;
    }
    .error-box {
      display: none;
      margin-top: 0.85rem;
      padding: 0.65rem 0.8rem;
      border-radius: 10px;
      background: #FFF1F2;
      border: 1px solid #FDA4AF;
      color: #9F1239;
      font-size: 0.78rem;
      font-weight: 700;
      line-height: 1.55;
    }
    .error-box.visible {
      display: block;
    }
    .submit-btn {
      margin-top: 1.1rem;
      width: 100%;
      height: 44px;
      border: 1px solid #B45309;
      border-radius: 10px;
      background: linear-gradient(135deg, #F59E0B 0%, #D97706 100%);
      color: #FFFFFF;
      font-size: 0.9rem;
      font-weight: 800;
      cursor: pointer;
      box-shadow: 0 6px 16px -4px rgba(217, 119, 6, 0.45);
      transition: filter 0.15s, transform 0.08s;
    }
    .submit-btn:hover { filter: brightness(1.04); }
    .submit-btn:active { transform: translateY(1px); }
    .submit-btn:disabled {
      opacity: 0.65;
      cursor: not-allowed;
    }
    .footer-note {
      margin-top: 1.1rem;
      padding-top: 0.85rem;
      border-top: 1px solid #F1F5F9;
      display: flex;
      align-items: center;
      justify-content: space-between;
      font-size: 0.7rem;
      color: #64748B;
    }
  </style>
</head>
<body>
  <main class="card">
    <div class="gold-bar"></div>
    <div class="card-body">
      <div class="brand-row">
        <span class="lock-pill">🔒 قفل امنیتی فعال</span>
        <div class="brand-left">
          <svg width="28" height="28" viewBox="0 0 28 28" fill="none" aria-hidden="true">
            <rect x="1" y="1" width="26" height="26" rx="6" fill="#FEF3C7" stroke="#D97706" stroke-width="1.4" />
            <path d="M5 7h18l-6.5 7.5v5.5l-5 2v-7.5L5 7z" stroke="#B45309" fill="#FDE68A" stroke-width="1.6" stroke-linejoin="round" />
            <circle cx="20.5" cy="19.5" r="2.4" fill="#0284C7" />
          </svg>
          <span class="brand-title">GOLD-FILTER-PRIORITY</span>
        </div>
      </div>

      <h1>ورود به سامانه تحلیل اولویت طلا</h1>
      <p class="subtitle">
        موتور ۹۴ ستونی فیلتر اولویت اکسل و تابلوی ارزش منصفانه استرایک ۱۷:۰۰ کالشی. برای ادامه، رمز عبور سامانه را وارد کنید.
      </p>

      <form id="gfp-login-form" autocomplete="on">
        <label for="gfp-password-input">رمز عبور برنامه</label>
        <div class="pw-wrap">
          <input
            id="gfp-password-input"
            name="password"
            type="password"
            class="pw-input"
            placeholder="••••••••••••"
            autocomplete="current-password"
            required
            autofocus
          />
          <button
            id="gfp-toggle-pw-btn"
            type="button"
            class="toggle-btn"
            aria-label="نمایش یا مخفی کردن رمز عبور"
          >نمایش</button>
        </div>

        <div id="gfp-login-error" class="error-box" role="alert"></div>

        <button id="gfp-login-submit" type="submit" class="submit-btn">
          ورود به داشبورد
        </button>
      </form>

      <div class="footer-note">
        <span>نشست امن ۳۰ روزه (HttpOnly · HMAC-SHA256)</span>
        <span dir="ltr">Zero External Coupling</span>
      </div>
    </div>
  </main>

  <script>
    (function () {
      var form = document.getElementById('gfp-login-form');
      var input = document.getElementById('gfp-password-input');
      var toggleBtn = document.getElementById('gfp-toggle-pw-btn');
      var errBox = document.getElementById('gfp-login-error');
      var submitBtn = document.getElementById('gfp-login-submit');

      toggleBtn.addEventListener('click', function () {
        var isHidden = input.type === 'password';
        input.type = isHidden ? 'text' : 'password';
        toggleBtn.textContent = isHidden ? 'مخفی' : 'نمایش';
        input.focus();
      });

      function showError(msg) {
        errBox.textContent = msg;
        errBox.classList.add('visible');
      }

      form.addEventListener('submit', async function (e) {
        e.preventDefault();
        errBox.classList.remove('visible');
        var password = input.value || '';
        if (!password) {
          showError('لطفاً رمز عبور را وارد کنید.');
          input.focus();
          return;
        }
        submitBtn.disabled = true;
        submitBtn.textContent = 'در حال بررسی رمز عبور...';
        try {
          var res = await fetch('/api/auth/login', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            credentials: 'same-origin',
            body: JSON.stringify({ password: password })
          });
          var data = null;
          try { data = await res.json(); } catch (_) {}
          if (res.ok && data && data.ok !== false) {
            window.location.replace(window.location.pathname + window.location.search);
            return;
          }
          showError((data && data.detail) || 'رمز عبور واردشده اشتباه است. لطفاً دوباره تلاش کنید.');
          input.select();
        } catch (_) {
          showError('خطا در برقراری ارتباط با سرور. لطفاً دوباره تلاش کنید.');
        } finally {
          submitBtn.disabled = false;
          submitBtn.textContent = 'ورود به داشبورد';
        }
      });
    })();
  </script>
</body>
</html>
"""


# ---- Pydantic Request Models ----
class FilterStepModel(BaseModel):
    id: Optional[str] = None
    col_key: str
    mode: str = "categorical"  # 'categorical' | 'range' | 'exact'
    values: List[str] = Field(default_factory=list)
    min: Optional[float | str] = None
    max: Optional[float | str] = None
    tolerance: Optional[float | str] = None
    lock_target: bool = False
    negate: bool = False
    enabled: bool = True


class ChainStepModel(BaseModel):
    col_key: str
    mode: str = "exact"
    tolerance: float = 0.0
    enabled: bool = True
    label: Optional[str] = None


class ChainSaveRequest(BaseModel):
    chain_id: Optional[str] = None
    active_chain_id: Optional[str] = None
    name: Optional[str] = None
    method_badge: Optional[str] = None
    order_mode: Optional[str] = None
    min_samples: Optional[int] = None
    min_rows: Optional[int] = None
    max_cap: Optional[int] = None
    steps: Optional[List[ChainStepModel]] = None
    reset_defaults: bool = False
    delete_chain_id: Optional[str] = None
    timeframe: str = "daily"


class AutoFilterFacetRequest(BaseModel):
    profile_id: Optional[str] = None
    col_key: str
    target_date: Optional[str] = None
    day_filter: str = "TARGET_DAY"
    include_today: bool = True
    filters: List[FilterStepModel] = Field(default_factory=list)
    search: str = ""
    limit: int = 250
    timeframe: str = "daily"


class ManualDayQueryRequest(BaseModel):
    profile_id: Optional[str] = None
    target_date: Optional[str] = None
    day_filter: str = "TARGET_DAY"
    include_today: bool = True
    filters: List[FilterStepModel] = Field(default_factory=list)
    date_search: str = ""
    page: int = 1
    page_size: int = 20
    full_columns: bool = False
    extra_dropdown_cols: List[str] = Field(default_factory=list)
    custom_base_price: Optional[float] = None
    scaling_mode: str = "pct"
    strike_step: float = 10.0
    custom_strike: Optional[float] = None
    timeframe: str = "daily"
    consensus_sizing_enabled: bool = True
    simulator_market_cents: Optional[float] = None


class AutoRunRequest(BaseModel):
    profile_id: Optional[str] = None
    chain_id: Optional[str] = None
    target_date: Optional[str] = None
    include_today: bool = False
    min_samples: Optional[int] = None
    min_rows: Optional[int] = None
    max_cap: Optional[int] = None
    order_mode: Optional[str] = None
    method_badge: Optional[str] = None
    steps: Optional[List[ChainStepModel]] = None
    custom_base_price: Optional[float] = None
    scaling_mode: str = "pct"
    strike_step: float = 10.0
    custom_strike: Optional[float] = None
    timeframe: str = "daily"
    consensus_sizing_enabled: bool = True
    simulator_market_cents: Optional[float] = None


class WeeklyScheduleRequest(BaseModel):
    profile_id: Optional[str] = None
    chain_id: Optional[str] = None
    window: str = "1m"
    min_samples: Optional[int] = None
    min_rows: Optional[int] = None
    max_cap: Optional[int] = None
    order_mode: Optional[str] = None
    include_pending_52: bool = True
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    steps: Optional[List[ChainStepModel]] = None
    scaling_mode: str = "pct"
    timeframe: str = "daily"


class OptimizerRequest(BaseModel):
    profile_id: Optional[str] = None
    min_samples: int = 5
    min_rows: Optional[int] = None
    max_steps: int = 6
    require_day_first: bool = False
    target_window: str = "composite"
    timeframe: str = "daily"


class WorkbenchQueryRequest(BaseModel):
    profile_id: Optional[str] = None
    chain_id: Optional[str] = None
    filters: List[FilterStepModel] = Field(default_factory=list)
    target_date: Optional[str] = None
    walk_forward: bool = False
    daily_only: bool = True
    include_pending_in_grid: bool = True
    page: int = 1
    page_size: int = 50
    sort_by: str = "Date"
    sort_dir: str = "DESC"
    search_text: str = ""
    full_columns: bool = False
    day_filter: Optional[str] = None
    custom_base_price: Optional[float] = None
    scaling_mode: str = "pct"
    strike_step: float = 10.0
    custom_strike: Optional[float] = None
    timeframe: str = "daily"
    consensus_sizing_enabled: bool = True


class ScannerRequest(BaseModel):
    profile_id: Optional[str] = None
    target_date: Optional[str] = None
    min_win_rate: float = 80.0
    min_samples: int = 15
    max_combo_size: int = 3
    walk_forward: bool = False
    daily_only: bool = True
    direction_filter: str = "ALL"
    limit: int = 60


class ProfileCreateRequest(BaseModel):
    profile_id: Optional[str] = None
    name: str
    symbol: Optional[str] = None
    spreadsheet_url: str
    sheet_tab: str
    gid: Optional[str] = None
    kalshi_daily_series: Optional[str] = None
    kalshi_weekly_series: Optional[str] = None
    auto_sync: bool = False


class ProfileActivateRequest(BaseModel):
    profile_id: str


class FormulaCreateRequest(BaseModel):
    name: str
    description: str = ""
    expected_dir: Optional[str] = None
    filters: List[FilterStepModel]


class FormulaUpdateRequest(BaseModel):
    name: Optional[str] = None
    description: Optional[str] = None
    enabled: Optional[bool] = None
    expected_dir: Optional[str] = None
    filters: Optional[List[FilterStepModel]] = None


class FormulaReorderRequest(BaseModel):
    ordered_ids: List[str]


class KalshiConfigRequest(BaseModel):
    api_key_id: Optional[str] = None
    private_key_pem: Optional[str] = None
    env: Optional[str] = None
    paper_bankroll_usd: Optional[float] = None
    max_order_usd: Optional[float] = None
    max_daily_exposure_usd: Optional[float] = None
    test_connection: bool = True


class KalshiOrderRequest(BaseModel):
    mode: str = "dry_run"  # 'dry_run' | 'live'
    ticker: str
    side: str = "YES"  # 'YES' | 'NO'
    action: str = "buy"  # 'buy' | 'sell'
    count: int = 1
    price_cents: int
    time_in_force: str = "good_till_canceled"
    confirm_live: bool = False
    auto_tp_cents: Optional[int] = None
    tp_sell_count: Optional[int] = None
    target_date: Optional[str] = None
    strike_type: Optional[str] = None
    floor_strike: Optional[float] = None
    cap_strike: Optional[float] = None
    fair_cents: Optional[float] = None
    predicted_dir: Optional[str] = None
    total_twins: Optional[int] = None
    win_twins: Optional[int] = None
    timeframe: Optional[str] = None
    chain_id: Optional[str] = None


class KalshiBarbellLegModel(BaseModel):
    role: Optional[str] = None
    ticker: str
    side: str = "YES"
    count: int
    price_cents: int
    bid_cents: Optional[float] = None
    current_ask_cents: Optional[float] = None
    target_limit_cents: Optional[int] = None
    cancel_after_et: Optional[str] = None
    time_in_force: str = "good_till_canceled"
    auto_tp_cents: Optional[int] = None
    tp_sell_count: Optional[int] = None
    strike_type: Optional[str] = None
    floor_strike: Optional[float] = None
    cap_strike: Optional[float] = None
    fair_cents: Optional[float] = None
    total_twins: Optional[int] = None
    win_twins: Optional[int] = None


class KalshiBarbellRequest(BaseModel):
    mode: str = "dry_run"
    legs: List[KalshiBarbellLegModel]
    confirm_live: bool = False
    target_date: Optional[str] = None
    predicted_dir: Optional[str] = None
    timeframe: Optional[str] = None
    chain_id: Optional[str] = None


class AutoPilotConfigRequest(BaseModel):
    enabled: Optional[bool] = None
    execution_mode: Optional[str] = None  # 'DRY_RUN' | 'LIVE'
    daily_enabled: Optional[bool] = None
    weekly_enabled: Optional[bool] = None
    daily_chain_id: Optional[str] = None
    weekly_chain_id: Optional[str] = None
    entry_window_start_et: Optional[str] = None
    entry_window_cutoff_et: Optional[str] = None
    poll_interval_sec: Optional[int] = None
    min_consensus_level: Optional[str] = None  # 'ANY' | 'CAUTIOUS' | 'STRONG' | 'FULL'
    min_net_edge_cents: Optional[float] = None
    min_ev_per_dollar: Optional[float] = None
    min_ask_cents: Optional[int] = None
    max_ask_cents: Optional[int] = None
    max_spread_cents: Optional[int] = None
    max_budget_usd: Optional[float] = None
    weekly_max_budget_usd: Optional[float] = None
    consensus_sizing_enabled: Optional[bool] = None
    smart_sizing_enabled: Optional[bool] = None
    maker_first_enabled: Optional[bool] = None
    auto_tp_enabled: Optional[bool] = None
    runner_tp_cents: Optional[int] = None
    auto_sync_sheets: Optional[bool] = None
    auto_price_sync_enabled: Optional[bool] = None
    anchor_two_tranche_enabled: Optional[bool] = None
    tranche1_weight: Optional[float] = None
    anti_chase_max_atr: Optional[float] = None
    gift_boost_atr: Optional[float] = None


class PriceSyncRequest(BaseModel):
    profile_id: Optional[str] = None
    force: bool = False


class AutoPilotRunNowRequest(BaseModel):
    ignore_time_window: bool = True
    reset_day_lock: bool = False


def create_app(data_dir: Optional[Path] = None) -> FastAPI:
    storage = StorageManager(data_dir=data_dir)
    engine = DuckDBEngine()
    smart_engine = SmartNarrowingEngine()
    kalshi_manager = KalshiTradingManager(data_dir=storage.data_dir)

    def _invalidate_caches(profile_id: str, _pq_path: Path) -> None:
        engine.invalidate(profile_id)
        smart_engine.invalidate(profile_id)

    price_sync_manager = GoldPriceSyncManager(
        data_dir=storage.data_dir,
        parquet_path_resolver=storage.parquet_path,
        on_dataset_updated=_invalidate_caches,
    )

    def _autopilot_sync_sheets(profile_id: str) -> Dict[str, Any]:
        if os.environ.get("PYTEST_CURRENT_TEST"):
            return {"synced": False, "skipped_pytest": True}
        prof = storage.get_profile(profile_id)
        raw_rows, auth_mode = fetch_google_sheet_readonly(
            spreadsheet_url_or_id=prof["spreadsheet_url"],
            sheet_tab=prof["sheet_tab"],
            gid=prof.get("gid"),
        )
        pq_path = storage.parquet_path(prof["id"])
        safe_rows, preserved_cnt = preserve_settled_prices_across_sheet_sync(pq_path, raw_rows)
        summary = rows_to_parquet(safe_rows, pq_path, source_label=f"gsheet:{auth_mode}")
        storage.update_profile_sync_meta(prof["id"], f"gsheet:{auth_mode}")
        engine.invalidate(prof["id"])
        smart_engine.invalidate(prof["id"])
        try:
            price_sync_manager.sync_pending_prices(
                profile_id=prof["id"],
                trigger_source="POST_GSHEET_SYNC",
            )
        except Exception:
            pass
        return {"synced": True, "preserved_settled_rows": preserved_cnt, "summary": summary}

    autopilot = AutoPilotScheduler(
        storage=storage,
        engine=engine,
        smart_engine=smart_engine,
        kalshi_manager=kalshi_manager,
        sync_profile_fn=_autopilot_sync_sheets,
        price_sync_manager=price_sync_manager,
    )

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        await autopilot.start_background_loop()
        try:
            yield
        finally:
            await autopilot.stop_background_loop()

    app = FastAPI(
        title="GOLD-FILTER-PRIORITY",
        version=__version__,
        description="100% Database-Driven 94-Column DuckDB/Parquet Smart Narrowing & Priority Engine (Zero External Coupling)",
        default_response_class=SafeJSONResponse,
        lifespan=lifespan,
    )
    app.state.storage = storage
    app.state.engine = engine
    app.state.smart_engine = smart_engine
    app.state.kalshi_manager = kalshi_manager
    app.state.price_sync = price_sync_manager
    app.state.autopilot = autopilot

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def app_password_auth_middleware(req: Request, call_next):
        app_password = _get_app_password()
        if not app_password:
            return await call_next(req)

        norm_path = req.url.path.rstrip("/") or "/"
        is_open_health = norm_path == "/api/health" and req.method in ("GET", "HEAD")
        is_open_auth = norm_path in ("/api/auth/login", "/api/auth/logout", "/api/auth/status")

        if is_open_health or is_open_auth:
            return await call_next(req)

        if _is_request_authenticated(req, app_password):
            resp = await call_next(req)
            if norm_path in ("/", "/index.html"):
                resp.headers["Cache-Control"] = "no-store"
            return resp

        if norm_path == "/api" or norm_path.startswith("/api/"):
            return SafeJSONResponse(
                status_code=401,
                content={
                    "ok": False,
                    "auth_locked": True,
                    "authenticated": False,
                    "detail": "دسترسی غیرمجاز — لطفاً ابتدا رمز عبور برنامه را وارد کنید.",
                },
                headers={"Cache-Control": "no-store"},
            )

        return HTMLResponse(
            content=_LOGIN_PAGE_HTML,
            status_code=200,
            headers={"Cache-Control": "no-store"},
        )

    @app.exception_handler(Exception)
    async def global_exception_handler(_req: Request, exc: Exception) -> SafeJSONResponse:
        if isinstance(exc, HTTPException):
            return SafeJSONResponse(status_code=exc.status_code, content={"ok": False, "detail": exc.detail})
        return SafeJSONResponse(
            status_code=500,
            content={"ok": False, "detail": f"خطای داخلی سرور: {str(exc)}"},
        )

    def _resolve_active_parquet(profile_id: Optional[str] = None) -> tuple[Dict[str, Any], Path]:
        try:
            prof = storage.get_profile(profile_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        pq_path = storage.parquet_path(prof["id"])
        if not pq_path.exists():
            raise HTTPException(
                status_code=404,
                detail=(
                    f"فایل Parquet برای پروفایل '{prof['name']}' هنوز ساخته نشده است. "
                    "لطفاً روی «Sync از Google Sheet» یا «آپلود اکسل (.xlsx)» کلیک کنید."
                ),
            )
        return prof, pq_path

    # ---- App Password Auth Lock Endpoints ----
    @app.get("/api/auth/status")
    def api_auth_status(req: Request) -> SafeJSONResponse:
        app_password = _get_app_password()
        return SafeJSONResponse(
            content={
                "auth_enabled": bool(app_password),
                "authenticated": _is_request_authenticated(req, app_password),
            },
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/api/auth/login")
    async def api_auth_login(req: Request) -> SafeJSONResponse:
        app_password = _get_app_password()
        if not app_password:
            return SafeJSONResponse(
                content={"ok": True, "auth_enabled": False, "authenticated": True},
                headers={"Cache-Control": "no-store"},
            )

        submitted_password = ""
        ctype = (req.headers.get("content-type") or "").lower()
        try:
            if "application/x-www-form-urlencoded" in ctype or "multipart/form-data" in ctype:
                form_data = await req.form()
                raw_pw = form_data.get("password")
                submitted_password = str(raw_pw) if raw_pw is not None else ""
            else:
                body = await req.json()
                if isinstance(body, dict) and body.get("password") is not None:
                    submitted_password = str(body.get("password"))
        except Exception:
            submitted_password = ""

        is_valid = bool(submitted_password) and hmac.compare_digest(
            submitted_password.encode("utf-8"),
            app_password.encode("utf-8"),
        )
        if not is_valid:
            return SafeJSONResponse(
                status_code=401,
                content={
                    "ok": False,
                    "authenticated": False,
                    "detail": "رمز عبور واردشده اشتباه است. لطفاً دوباره تلاش کنید.",
                },
                headers={"Cache-Control": "no-store"},
            )

        token = _derive_auth_cookie_token(app_password)
        is_https = _is_https_request(req)
        resp = SafeJSONResponse(
            content={
                "ok": True,
                "auth_enabled": True,
                "authenticated": True,
                "message": "ورود با موفقیت انجام شد.",
            },
            headers={"Cache-Control": "no-store"},
        )
        resp.set_cookie(
            key=AUTH_COOKIE_NAME,
            value=token,
            max_age=AUTH_COOKIE_MAX_AGE,
            httponly=True,
            samesite="lax",
            secure=is_https,
            path="/",
        )
        return resp

    @app.post("/api/auth/logout")
    def api_auth_logout(req: Request) -> SafeJSONResponse:
        is_https = _is_https_request(req)
        resp = SafeJSONResponse(
            content={
                "ok": True,
                "authenticated": False,
                "message": "خروج با موفقیت انجام شد.",
            },
            headers={"Cache-Control": "no-store"},
        )
        resp.delete_cookie(
            key=AUTH_COOKIE_NAME,
            path="/",
            httponly=True,
            samesite="lax",
            secure=is_https,
        )
        return resp

    # ---- Health & Schema ----
    @app.get("/api/health")
    def api_health() -> Dict[str, Any]:
        state = storage.load_profiles_state()
        active_id = state["active_profile_id"]
        pq_path = storage.parquet_path(active_id)
        audit: Optional[Dict[str, Any]] = None
        if pq_path.exists():
            full_audit = engine.get_dataset_audit(active_id, pq_path)
            audit = {k: v for k, v in full_audit.items() if k not in ("dates", "weekly_dates")}
        ap_cfg = autopilot.get_config()
        k_st = kalshi_manager.get_public_status()
        return {
            "ok": True,
            "service": "GOLD-FILTER-PRIORITY",
            "version": __version__,
            "architecture": "100% Database-Driven · Zero Coupling",
            "duckdb_version": duckdb.__version__,
            "data_dir": str(storage.data_dir),
            "active_profile_id": active_id,
            "has_service_account_env": bool(os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()),
            "dataset": audit,
            "price_sync": price_sync_manager.get_status(profile_id=active_id),
            "autopilot_summary": {
                "enabled": ap_cfg["enabled"],
                "execution_mode": ap_cfg["execution_mode"],
                "daily_enabled": ap_cfg["daily_enabled"],
                "weekly_enabled": ap_cfg["weekly_enabled"],
                "daily_budget_usd": ap_cfg["max_budget_usd"],
                "weekly_budget_usd": ap_cfg["weekly_max_budget_usd"],
                "daily_chain_id": ap_cfg["daily_chain_id"],
                "weekly_chain_id": ap_cfg["weekly_chain_id"],
                "auto_price_sync_enabled": ap_cfg["auto_price_sync_enabled"],
                "entry_window_start_et": ap_cfg["entry_window_start_et"],
                "entry_window_cutoff_et": ap_cfg["entry_window_cutoff_et"],
                "max_order_usd": k_st["max_order_usd"],
                "max_daily_exposure_usd": k_st["max_daily_exposure_usd"],
                "kalshi_connected": k_st["connected"],
            },
            "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }

    @app.get("/api/prices/status")
    def api_prices_status(profile_id: Optional[str] = Query(default=None)) -> Dict[str, Any]:
        state = storage.load_profiles_state()
        eff_id = profile_id or state["active_profile_id"]
        return {
            "ok": True,
            "profile_id": eff_id,
            "price_sync": price_sync_manager.get_status(profile_id=eff_id),
        }

    @app.post("/api/prices/sync")
    def api_prices_sync(
        payload: Optional[PriceSyncRequest] = Body(default=None),
    ) -> Dict[str, Any]:
        state = storage.load_profiles_state()
        eff_id = (payload.profile_id if payload and payload.profile_id else None) or state["active_profile_id"]
        force_net = bool(payload.force) if payload else False
        try:
            prof = storage.get_profile(eff_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        try:
            res = price_sync_manager.sync_pending_prices(
                profile_id=prof["id"],
                trigger_source="MANUAL_API",
                force_network=force_net,
            )
            pq_path = storage.parquet_path(prof["id"])
            if res.get("updated"):
                storage.update_profile_sync_meta(prof["id"], "auto_price_sync:GC=F_1700_NY")
            audit = engine.get_dataset_audit(prof["id"], pq_path) if pq_path.exists() else None
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        return {
            **res,
            "profile_id": prof["id"],
            "audit": audit,
            "profile": storage.get_profile(prof["id"]),
        }

    @app.get("/api/schema")
    def api_schema() -> Dict[str, Any]:
        return {
            "ok": True,
            "columns_count": len(COLUMNS_94),
            "groups": [{"id": gid, "title": title} for gid, title in GROUP_TITLES.items()],
            "drawers": [{"id": did, "title": title} for did, title in DRAWER_TITLES.items()],
            "key_grid_columns": KEY_GRID_COLUMNS,
            "columns": [c.to_dict() for c in COLUMNS_94],
        }

    # ---- Profiles & Sync / Upload ----
    @app.get("/api/profiles")
    def api_list_profiles() -> Dict[str, Any]:
        state = storage.load_profiles_state()
        active_id = state["active_profile_id"]
        pq_path = storage.parquet_path(active_id)
        audit = None
        if pq_path.exists():
            audit = engine.get_dataset_audit(active_id, pq_path)
        return {
            "ok": True,
            **state,
            "active_audit": audit,
            "price_sync": price_sync_manager.get_status(profile_id=active_id),
            "has_service_account_env": bool(os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()),
        }

    @app.post("/api/profiles")
    def api_upsert_profile(payload: ProfileCreateRequest) -> Dict[str, Any]:
        try:
            prof = storage.upsert_profile(
                name=payload.name,
                spreadsheet_url=payload.spreadsheet_url,
                sheet_tab=payload.sheet_tab,
                profile_id=payload.profile_id,
                symbol=payload.symbol,
                gid=payload.gid,
                kalshi_daily_series=payload.kalshi_daily_series,
                kalshi_weekly_series=payload.kalshi_weekly_series,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        sync_result = None
        sync_error = None
        if payload.auto_sync:
            try:
                raw_rows, auth_mode = fetch_google_sheet_readonly(
                    spreadsheet_url_or_id=prof["spreadsheet_url"],
                    sheet_tab=prof["sheet_tab"],
                    gid=prof.get("gid"),
                )
                pq_path = storage.parquet_path(prof["id"])
                safe_rows, _ = preserve_settled_prices_across_sheet_sync(pq_path, raw_rows)
                sync_result = rows_to_parquet(safe_rows, pq_path, source_label=f"gsheet:{auth_mode}")
                storage.update_profile_sync_meta(prof["id"], f"gsheet:{auth_mode}")
                engine.invalidate(prof["id"])
                smart_engine.invalidate(prof["id"])
            except Exception as exc:
                sync_error = str(exc)

        state = storage.load_profiles_state()
        return {
            "ok": True,
            "profile": storage.get_profile(prof["id"]),
            "sync_result": sync_result,
            "sync_error": sync_error,
            **state,
        }

    @app.post("/api/profiles/activate")
    def api_activate_profile(payload: ProfileActivateRequest) -> Dict[str, Any]:
        try:
            state = storage.set_active_profile(payload.profile_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        pq_path = storage.parquet_path(state["active_profile_id"])
        audit = engine.get_dataset_audit(state["active_profile_id"], pq_path) if pq_path.exists() else None
        return {"ok": True, **state, "active_audit": audit}

    @app.delete("/api/profiles/{profile_id}")
    def api_delete_profile(profile_id: str) -> Dict[str, Any]:
        try:
            state = storage.delete_profile(profile_id)
            engine.invalidate(profile_id)
            smart_engine.invalidate(profile_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"ok": True, **state}

    @app.post("/api/datasets/{profile_id}/sync")
    def api_sync_dataset(profile_id: str) -> Dict[str, Any]:
        try:
            prof = storage.get_profile(profile_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

        try:
            raw_rows, auth_mode = fetch_google_sheet_readonly(
                spreadsheet_url_or_id=prof["spreadsheet_url"],
                sheet_tab=prof["sheet_tab"],
                gid=prof.get("gid"),
            )
            pq_path = storage.parquet_path(prof["id"])
            safe_rows, preserved_cnt = preserve_settled_prices_across_sheet_sync(pq_path, raw_rows)
            summary = rows_to_parquet(safe_rows, pq_path, source_label=f"gsheet:{auth_mode}")
            storage.update_profile_sync_meta(prof["id"], f"gsheet:{auth_mode}")
            engine.invalidate(prof["id"])
            smart_engine.invalidate(prof["id"])
            if (
                not os.environ.get("PYTEST_CURRENT_TEST")
                or getattr(price_sync_manager, "_fetch_closes_fn", None) is not fetch_gcf_1700_ny_session_closes
            ):
                try:
                    price_sync_manager.sync_pending_prices(
                        profile_id=prof["id"],
                        trigger_source="POST_GSHEET_SYNC",
                    )
                except Exception:
                    pass
            audit = engine.get_dataset_audit(prof["id"], pq_path)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=str(exc))

        return {
            "ok": True,
            "message": f"همگام‌سازی Read-Only از تب '{prof['sheet_tab']}' با موفقیت انجام و در Parquet ذخیره شد.",
            "preserved_settled_rows": preserved_cnt,
            "summary": summary,
            "audit": audit,
            "price_sync": price_sync_manager.get_status(profile_id=prof["id"]),
            "profile": storage.get_profile(prof["id"]),
        }

    @app.post("/api/datasets/{profile_id}/upload")
    async def api_upload_dataset(
        profile_id: str,
        file: UploadFile = File(...),
        sheet_tab: Optional[str] = Form(default=None),
    ) -> Dict[str, Any]:
        try:
            prof = storage.get_profile(profile_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

        fname = (file.filename or "").lower()
        raw_bytes = await file.read()
        if not raw_bytes:
            raise HTTPException(status_code=400, detail="فایل آپلودشده خالی است.")

        try:
            if fname.endswith(".csv") or fname.endswith(".tsv"):
                text = raw_bytes.decode("utf-8-sig", errors="replace")
                raw_rows = parse_csv_text(text)
                used_sheet = file.filename or "CSV"
            elif fname.endswith(".xlsx") or fname.endswith(".xlsm"):
                preferred = (sheet_tab or "").strip() or prof.get("sheet_tab")
                raw_rows, used_sheet = parse_xlsx_bytes(raw_bytes, preferred_sheet=preferred)
            else:
                raise ValueError("فرمت فایل باید .xlsx یا .csv باشد.")

            pq_path = storage.parquet_path(prof["id"])
            summary = rows_to_parquet(raw_rows, pq_path, source_label=f"upload:{used_sheet}")
            storage.update_profile_sync_meta(prof["id"], f"upload:{used_sheet}")
            engine.invalidate(prof["id"])
            smart_engine.invalidate(prof["id"])
            audit = engine.get_dataset_audit(prof["id"], pq_path)
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"خطا در پردازش فایل آپلودشده: {exc}")

        return {
            "ok": True,
            "message": f"فایل '{file.filename}' (تب '{used_sheet}') با موفقیت به Parquet تبدیل و بارگذاری شد.",
            "summary": summary,
            "audit": audit,
            "profile": storage.get_profile(prof["id"]),
        }

    # ---- Audit & Workbench Metadata ----
    @app.get("/api/audit")
    def api_audit(profile_id: Optional[str] = Query(default=None)) -> Dict[str, Any]:
        prof, pq_path = _resolve_active_parquet(profile_id)
        audit = engine.get_dataset_audit(prof["id"], pq_path)
        return {"ok": True, "profile": prof, "audit": audit}

    @app.get("/api/workbench/columns")
    def api_workbench_columns(
        profile_id: Optional[str] = Query(default=None),
        target_date: Optional[str] = Query(default=None),
        daily_only: bool = Query(default=True),
    ) -> Dict[str, Any]:
        prof, pq_path = _resolve_active_parquet(profile_id)
        res = engine.get_columns_workbench(
            profile_id=prof["id"],
            parquet_path=pq_path,
            target_date=target_date,
            daily_only=daily_only,
        )
        return {"ok": True, "profile": prof, **res}

    # ---- Core Filter Query (Funnel + 4 KPIs + Target Verdict + Grid) ----
    @app.post("/api/workbench/query")
    def api_workbench_query(payload: WorkbenchQueryRequest) -> Dict[str, Any]:
        prof, pq_path = _resolve_active_parquet(payload.profile_id)
        try:
            res = engine.query_workbench(
                profile_id=prof["id"],
                parquet_path=pq_path,
                filters=[f.model_dump() for f in payload.filters],
                target_date=payload.target_date,
                walk_forward=payload.walk_forward,
                daily_only=payload.daily_only,
                include_pending_in_grid=payload.include_pending_in_grid,
                page=payload.page,
                page_size=payload.page_size,
                sort_by=payload.sort_by,
                sort_dir=payload.sort_dir,
                search_text=payload.search_text,
                full_columns=payload.full_columns,
            )
        except KeyError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"ok": True, "profile_id": prof["id"], **res}

    @app.get("/api/workbench/query")
    def api_workbench_query_get(q: str = Query(default="{}")) -> Dict[str, Any]:
        try:
            parsed = WorkbenchQueryRequest(**json.loads(q))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid query payload: {exc}")
        return api_workbench_query(parsed)

    # ---- Auto-Rule Scanner 80%+ ----
    @app.post("/api/scanner/scan")
    def api_scanner_scan(payload: ScannerRequest) -> Dict[str, Any]:
        prof, pq_path = _resolve_active_parquet(payload.profile_id)
        res = engine.scan_target_rules(
            profile_id=prof["id"],
            parquet_path=pq_path,
            target_date=payload.target_date,
            min_win_rate=payload.min_win_rate,
            min_samples=payload.min_samples,
            max_combo_size=payload.max_combo_size,
            walk_forward=payload.walk_forward,
            daily_only=payload.daily_only,
            direction_filter=payload.direction_filter,
            limit=payload.limit,
        )
        return {"ok": True, "profile_id": prof["id"], **res}

    @app.get("/api/scanner/scan")
    def api_scanner_scan_get(q: str = Query(default="{}")) -> Dict[str, Any]:
        try:
            parsed = ScannerRequest(**json.loads(q))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid scanner payload: {exc}")
        return api_scanner_scan(parsed)

    # ---- Priority Formula Bank & 52-Day Forward Radar ----
    @app.get("/api/formulas")
    def api_get_formulas_and_radar(
        profile_id: Optional[str] = Query(default=None),
        walk_forward: bool = Query(default=False),
        target_date: Optional[str] = Query(default=None),
        daily_only: bool = Query(default=True),
    ) -> Dict[str, Any]:
        prof, pq_path = _resolve_active_parquet(profile_id)
        formulas = storage.load_formulas()
        res = engine.evaluate_formulas_and_radar(
            profile_id=prof["id"],
            parquet_path=pq_path,
            formulas=formulas,
            walk_forward=walk_forward,
            target_date=target_date,
            daily_only=daily_only,
        )
        return {"ok": True, "profile_id": prof["id"], **res}

    @app.post("/api/formulas")
    def api_create_formula(payload: FormulaCreateRequest) -> Dict[str, Any]:
        if not payload.filters:
            raise HTTPException(status_code=400, detail="حداقل یک فیلتر فعال برای ذخیره فرمول لازم است.")
        created = storage.add_formula(
            name=payload.name,
            description=payload.description,
            expected_dir=payload.expected_dir,
            filters=[f.model_dump() for f in payload.filters],
        )
        return {"ok": True, "formula": created}

    @app.put("/api/formulas/reorder")
    def api_reorder_formulas(payload: FormulaReorderRequest) -> Dict[str, Any]:
        formulas = storage.reorder_formulas(payload.ordered_ids)
        return {"ok": True, "formulas": formulas}

    @app.post("/api/formulas/reset-defaults")
    def api_reset_default_formulas() -> Dict[str, Any]:
        formulas = storage.reset_default_formulas()
        return {"ok": True, "formulas": formulas}

    @app.put("/api/formulas/{formula_id}")
    def api_update_formula(formula_id: str, payload: FormulaUpdateRequest) -> Dict[str, Any]:
        patch = payload.model_dump(exclude_unset=True)
        if "filters" in patch and patch["filters"] is not None:
            patch["filters"] = [
                f.model_dump() if hasattr(f, "model_dump") else f for f in patch["filters"]
            ]
        try:
            updated = storage.update_formula(formula_id, patch)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        return {"ok": True, "formula": updated}

    @app.delete("/api/formulas/{formula_id}")
    def api_delete_formula(formula_id: str) -> Dict[str, Any]:
        formulas = storage.delete_formula(formula_id)
        return {"ok": True, "formulas": formulas}

    # ---- 4-Sheet Excel (.xlsx) Export (Including Kalshi_Targets_Strikes) ----
    @app.post("/api/export/xlsx")
    def api_export_xlsx(payload: WorkbenchQueryRequest) -> Response:
        prof, pq_path = _resolve_active_parquet(payload.profile_id)
        formulas = storage.load_formulas()
        dumped_filters = [f.model_dump() for f in payload.filters]
        is_weekly = str(payload.timeframe or "daily").strip().lower() == "weekly"
        eff_tf = "weekly" if is_weekly else "daily"

        chains_state = storage.load_chains_state(timeframe=eff_tf)
        req_chain = (
            next((c for c in chains_state["all_chains"] if c["id"] == payload.chain_id), None)
            if payload.chain_id
            else chains_state["active_chain"]
        )
        override_orders: Optional[List[int]] = None
        if not dumped_filters and req_chain and req_chain.get("is_ensemble"):
            auto_exp = smart_engine.run_auto_for_target(
                profile_id=prof["id"],
                parquet_path=pq_path,
                conn=None,
                tbl="",
                target_date=payload.target_date,
                chain_steps=[],
                include_today=False,
                custom_base_price=payload.custom_base_price,
                scaling_mode=payload.scaling_mode,
                strike_step=payload.strike_step,
                custom_strike=payload.custom_strike,
                timeframe=eff_tf,
                reference_chains=chains_state["chains"],
                ensemble_id=req_chain["id"],
            )
            export_kalshi = auto_exp.get("kalshi_targets")
            override_orders = auto_exp.get("matched_row_orders")
        else:
            export_kalshi = smart_engine.query_manual_day(
                profile_id=prof["id"],
                parquet_path=pq_path,
                conn=None,
                tbl="",
                target_date=payload.target_date,
                day_filter=payload.day_filter or "ALL",
                include_today=not payload.walk_forward,
                filters=dumped_filters,
                custom_base_price=payload.custom_base_price,
                scaling_mode=payload.scaling_mode,
                strike_step=payload.strike_step,
                custom_strike=payload.custom_strike,
                timeframe=eff_tf,
            ).get("kalshi_targets")

        xlsx_bytes = engine.export_filtered_xlsx(
            profile=prof,
            parquet_path=pq_path,
            filters=dumped_filters,
            formulas=formulas,
            target_date=payload.target_date,
            walk_forward=payload.walk_forward,
            daily_only=payload.daily_only and not is_weekly,
            weekly_only=is_weekly,
            kalshi_targets=export_kalshi,
            override_row_orders=override_orders,
        )
        t_str = (payload.target_date or "latest").replace("-", "")
        tf_tag = "_WEEKLY" if is_weekly else ""
        filename = f"GOLD_FILTER_PRIORITY_{prof['id'].upper()}{tf_tag}_{t_str}.xlsx"
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    @app.get("/api/export/xlsx")
    def api_export_xlsx_get(q: str = Query(default="{}")) -> Response:
        try:
            parsed = WorkbenchQueryRequest(**json.loads(q))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid export payload: {exc}")
        return api_export_xlsx(parsed)

    # ---- Smart Narrowing Priority Chains, 94-Col Excel AutoFilter, Manual Day Tab, Auto Run, Weekly Schedule & Optimizer ----
    _NO_STORE_HEADERS = {
        "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
        "Pragma": "no-cache",
        "Expires": "0",
    }

    def _no_store_json(content: Dict[str, Any]) -> SafeJSONResponse:
        return SafeJSONResponse(content=content, headers=_NO_STORE_HEADERS)

    def _build_chains_response(timeframe: str, profile_id: Optional[str] = None) -> Dict[str, Any]:
        st = storage.load_chains_state(timeframe=timeframe)
        col_defaults: Dict[str, Dict[str, Any]] = {}
        try:
            prof, pq_path = _resolve_active_parquet(profile_id)
            col_defaults = smart_engine.get_column_default_tolerances(
                profile_id=prof["id"],
                parquet_path=pq_path,
                timeframe=st["timeframe"],
            )
        except Exception:
            col_defaults = {}
        return {
            "ok": True,
            "core_3x3_columns": CORE_3X3_COLUMNS,
            "column_defaults": col_defaults,
            **st,
        }

    def _resolve_target_chain_for_run(
        chains_state: Dict[str, Any],
        requested_chain_id: Optional[str],
        explicit_steps: Optional[List[Any]],
    ) -> Tuple[Dict[str, Any], Optional[str]]:
        active_ch = chains_state["active_chain"]
        if requested_chain_id:
            found = next(
                (c for c in chains_state["all_chains"] if c["id"] == requested_chain_id),
                None,
            )
            target_ch = found or active_ch
        else:
            target_ch = active_ch

        if target_ch.get("is_ensemble") and (
            requested_chain_id == target_ch["id"] or not explicit_steps
        ):
            return target_ch, str(target_ch["id"])
        return target_ch, None

    @app.get("/api/priority-chains")
    @app.get("/api/chains")
    def api_get_priority_chains(
        timeframe: str = Query(default="daily"),
        profile_id: Optional[str] = Query(default=None),
    ) -> Response:
        return _no_store_json(_build_chains_response(timeframe=timeframe, profile_id=profile_id))

    @app.post("/api/priority-chains")
    @app.post("/api/chains")
    def api_save_priority_chain(payload: ChainSaveRequest) -> Response:
        steps_dumped = (
            [s.model_dump(exclude_unset=True) for s in payload.steps]
            if payload.steps is not None
            else None
        )
        try:
            state = storage.save_chain_or_activate(
                chain_id=payload.chain_id,
                active_chain_id=payload.active_chain_id,
                name=payload.name,
                method_badge=payload.method_badge,
                order_mode=payload.order_mode,
                min_samples=payload.min_samples,
                min_rows=payload.min_rows,
                max_cap=payload.max_cap,
                steps=steps_dumped,
                reset_defaults=payload.reset_defaults,
                delete_chain_id=payload.delete_chain_id,
                timeframe=payload.timeframe,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))

        smart_engine.invalidate_chain_caches()

        col_defaults: Dict[str, Dict[str, Any]] = {}
        try:
            prof, pq_path = _resolve_active_parquet(None)
            col_defaults = smart_engine.get_column_default_tolerances(
                profile_id=prof["id"],
                parquet_path=pq_path,
                timeframe=state["timeframe"],
            )
        except Exception:
            col_defaults = {}
        return _no_store_json({"ok": True, "column_defaults": col_defaults, **state})

    @app.put("/api/priority-chains")
    @app.put("/api/chains")
    def api_put_priority_chain_root(payload: ChainSaveRequest) -> Response:
        from .smart_narrowing import ALL_BUILTIN_CHAIN_IDS, ALL_ENSEMBLE_CHAIN_IDS

        target_slot_id = payload.chain_id or (
            payload.active_chain_id
            if any(
                v is not None
                for v in (
                    payload.steps,
                    payload.name,
                    payload.method_badge,
                    payload.min_rows,
                    payload.min_samples,
                    payload.order_mode,
                    payload.max_cap,
                )
            )
            else None
        )
        if target_slot_id and (
            target_slot_id in ALL_BUILTIN_CHAIN_IDS or target_slot_id in ALL_ENSEMBLE_CHAIN_IDS
        ):
            raise HTTPException(
                status_code=400,
                detail="فرمول‌های پایه و توافقی قفل هستند و قابل بازنویسی در PUT نمی‌باشند.",
            )
        return api_save_priority_chain(payload)

    @app.put("/api/priority-chains/{chain_id}")
    @app.put("/api/chains/{chain_id}")
    def api_put_priority_chain_by_id(
        chain_id: str,
        payload: Optional[ChainSaveRequest] = None,
    ) -> Response:
        from .smart_narrowing import ALL_BUILTIN_CHAIN_IDS, ALL_ENSEMBLE_CHAIN_IDS

        if chain_id in ALL_BUILTIN_CHAIN_IDS or chain_id in ALL_ENSEMBLE_CHAIN_IDS:
            raise HTTPException(
                status_code=400,
                detail="فرمول‌های پایه و توافقی قفل هستند و قابل بازنویسی در PUT نمی‌باشند.",
            )
        eff_payload = payload or ChainSaveRequest(chain_id=chain_id)
        eff_payload.chain_id = chain_id
        return api_save_priority_chain(eff_payload)

    @app.delete("/api/priority-chains/{chain_id}")
    @app.delete("/api/chains/{chain_id}")
    def api_delete_priority_chain_by_id(
        chain_id: str,
        timeframe: str = Query(default="daily"),
    ) -> Response:
        return api_save_priority_chain(
            ChainSaveRequest(delete_chain_id=chain_id, timeframe=timeframe)
        )

    @app.get("/api/priority-chains/consensus")
    @app.get("/api/chains/consensus")
    def api_get_formula_consensus(
        timeframe: str = Query(default="daily"),
        target_date: Optional[str] = Query(default=None),
        profile_id: Optional[str] = Query(default=None),
    ) -> Response:
        prof, pq_path = _resolve_active_parquet(profile_id)
        chains_state = storage.load_chains_state(timeframe=timeframe)
        res = smart_engine.compute_formula_consensus(
            profile_id=prof["id"],
            parquet_path=pq_path,
            chains_for_tf=chains_state["chains"],
            target_date=target_date,
            timeframe=timeframe,
        )
        return _no_store_json({"ok": True, "profile_id": prof["id"], **res})

    @app.get("/api/ensemble-leaderboard")
    def api_get_ensemble_leaderboard(
        profile_id: Optional[str] = Query(default=None),
        timeframe: str = Query(default="daily"),
        target_date: Optional[str] = Query(default=None),
        include_self: bool = Query(default=False),
    ) -> Response:
        prof, pq_path = _resolve_active_parquet(profile_id)
        chains_state = storage.load_chains_state(timeframe=timeframe)
        res = smart_engine.compute_ensemble_leaderboard(
            profile_id=prof["id"],
            parquet_path=pq_path,
            chains_for_tf=chains_state["chains"],
            timeframe=timeframe,
            target_date=target_date,
            include_self=include_self,
        )
        return _no_store_json({"ok": True, "profile_id": prof["id"], **res})

    @app.post("/api/autofilter/facet")
    def api_autofilter_facet(payload: AutoFilterFacetRequest) -> Dict[str, Any]:
        prof, pq_path = _resolve_active_parquet(payload.profile_id)
        try:
            res = smart_engine.get_autofilter_column_facet(
                profile_id=prof["id"],
                parquet_path=pq_path,
                conn=None,
                tbl="",
                col_key=payload.col_key,
                target_date=payload.target_date,
                day_filter=payload.day_filter,
                include_today=payload.include_today,
                filters=[f.model_dump() for f in payload.filters],
                search=payload.search,
                limit=payload.limit,
                timeframe=payload.timeframe,
            )
        except KeyError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"ok": True, "profile_id": prof["id"], **res}

    @app.get("/api/autofilter/facet")
    def api_autofilter_facet_get(q: str = Query(default="{}")) -> Dict[str, Any]:
        try:
            parsed = AutoFilterFacetRequest(**json.loads(q))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid autofilter facet payload: {exc}")
        return api_autofilter_facet(parsed)

    def _resolve_timeframe_budget_usd(tf: str, k_status: Optional[Dict[str, Any]] = None) -> float:
        ap_cfg = autopilot.get_config()
        k_eff = k_status or kalshi_manager.get_public_status()
        tf_base = (
            float(ap_cfg.get("weekly_max_budget_usd", 100.0))
            if str(tf or "daily").strip().lower() == "weekly"
            else float(ap_cfg["max_budget_usd"])
        )
        return round(min(tf_base, float(k_eff["max_order_usd"])), 2)

    @app.post("/api/manual/query")
    def api_manual_day_query(payload: ManualDayQueryRequest) -> Dict[str, Any]:
        prof, pq_path = _resolve_active_parquet(payload.profile_id)
        chains_state = storage.load_chains_state(timeframe=payload.timeframe)
        k_st = kalshi_manager.get_public_status()
        eff_tf_budget = _resolve_timeframe_budget_usd(payload.timeframe, k_st)
        res = smart_engine.query_manual_day(
            profile_id=prof["id"],
            parquet_path=pq_path,
            conn=None,
            tbl="",
            target_date=payload.target_date,
            day_filter=payload.day_filter,
            include_today=payload.include_today,
            filters=[f.model_dump() for f in payload.filters],
            date_search=payload.date_search,
            page=payload.page,
            page_size=payload.page_size,
            full_columns=payload.full_columns,
            extra_dropdown_cols=payload.extra_dropdown_cols,
            custom_base_price=payload.custom_base_price,
            scaling_mode=payload.scaling_mode,
            strike_step=payload.strike_step,
            custom_strike=payload.custom_strike,
            timeframe=payload.timeframe,
            reference_chains=chains_state["chains"],
            consensus_sizing_enabled=payload.consensus_sizing_enabled,
            simulator_market_cents=payload.simulator_market_cents,
            max_order_usd=eff_tf_budget,
            bankroll_usd=float(k_st["paper_available_usd"]),
        )
        return {"ok": True, "profile_id": prof["id"], **res}

    @app.get("/api/manual/query")
    def api_manual_day_query_get(q: str = Query(default="{}")) -> Dict[str, Any]:
        try:
            parsed = ManualDayQueryRequest(**json.loads(q))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid manual query payload: {exc}")
        return api_manual_day_query(parsed)

    @app.post("/api/auto/run")
    def api_auto_run(payload: AutoRunRequest) -> Dict[str, Any]:
        prof, pq_path = _resolve_active_parquet(payload.profile_id)
        chains_state = storage.load_chains_state(timeframe=payload.timeframe)
        target_chain, ens_id = _resolve_target_chain_for_run(
            chains_state, payload.chain_id, payload.steps
        )
        fallback_builtin = next(
            (c for c in chains_state["chains"] if c.get("locked_builtin") and not c.get("is_ensemble")),
            target_chain,
        )
        default_steps = (
            fallback_builtin["steps"]
            if (target_chain.get("is_empty") and not target_chain.get("steps"))
            else target_chain["steps"]
        )
        steps = [s.model_dump() for s in payload.steps] if payload.steps is not None else default_steps
        min_s = StorageManager._resolve_min_rows_value(
            target_chain,
            min_rows=payload.min_rows,
            min_samples=payload.min_samples,
            timeframe=payload.timeframe,
        )
        max_c = payload.max_cap if payload.max_cap is not None else target_chain.get("max_cap")
        ord_m = payload.order_mode or target_chain.get("order_mode", "priority")
        badge = payload.method_badge or target_chain.get("method_badge", "GOLD-WEEKLY-90+")
        k_st = kalshi_manager.get_public_status()
        eff_tf_budget = _resolve_timeframe_budget_usd(payload.timeframe, k_st)

        res = smart_engine.run_auto_for_target(
            profile_id=prof["id"],
            parquet_path=pq_path,
            conn=None,
            tbl="",
            target_date=payload.target_date,
            chain_steps=steps,
            min_samples=min_s,
            max_cap=max_c,
            include_today=payload.include_today,
            method_badge=badge,
            order_mode=ord_m,
            custom_base_price=payload.custom_base_price,
            scaling_mode=payload.scaling_mode,
            strike_step=payload.strike_step,
            custom_strike=payload.custom_strike,
            timeframe=payload.timeframe,
            reference_chains=chains_state["chains"],
            ensemble_id=ens_id,
            consensus_sizing_enabled=payload.consensus_sizing_enabled,
            simulator_market_cents=payload.simulator_market_cents,
            max_order_usd=eff_tf_budget,
            bankroll_usd=float(k_st["paper_available_usd"]),
        )
        return {"ok": True, "profile_id": prof["id"], **res}

    @app.get("/api/auto/run")
    def api_auto_run_get(q: str = Query(default="{}")) -> Dict[str, Any]:
        try:
            parsed = AutoRunRequest(**json.loads(q))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid auto run payload: {exc}")
        return api_auto_run(parsed)

    @app.post("/api/weekly/schedule")
    def api_weekly_schedule(payload: WeeklyScheduleRequest) -> Dict[str, Any]:
        prof, pq_path = _resolve_active_parquet(payload.profile_id)
        chains_state = storage.load_chains_state(timeframe=payload.timeframe)
        target_chain, ens_id = _resolve_target_chain_for_run(
            chains_state, payload.chain_id, payload.steps
        )
        fallback_builtin = next(
            (c for c in chains_state["chains"] if c.get("locked_builtin") and not c.get("is_ensemble")),
            target_chain,
        )
        default_steps = (
            fallback_builtin["steps"]
            if (target_chain.get("is_empty") and not target_chain.get("steps"))
            else target_chain["steps"]
        )
        steps = [s.model_dump() for s in payload.steps] if payload.steps is not None else default_steps
        min_s = StorageManager._resolve_min_rows_value(
            target_chain,
            min_rows=payload.min_rows,
            min_samples=payload.min_samples,
            timeframe=payload.timeframe,
        )
        max_c = payload.max_cap if payload.max_cap is not None else target_chain.get("max_cap")
        ord_m = payload.order_mode or target_chain.get("order_mode", "priority")

        res = smart_engine.run_weekly_schedule(
            profile_id=prof["id"],
            parquet_path=pq_path,
            conn=None,
            tbl="",
            chain_steps=steps,
            window=payload.window,
            min_samples=min_s,
            max_cap=max_c,
            order_mode=ord_m,
            include_pending_52=payload.include_pending_52,
            start_date=payload.start_date,
            end_date=payload.end_date,
            scaling_mode=payload.scaling_mode,
            timeframe=payload.timeframe,
            ensemble_id=ens_id,
            reference_chains=chains_state["chains"],
        )
        return {"ok": True, "profile_id": prof["id"], "chain_name": target_chain["name"], **res}

    @app.get("/api/weekly/schedule")
    def api_weekly_schedule_get(q: str = Query(default="{}")) -> Dict[str, Any]:
        try:
            parsed = WeeklyScheduleRequest(**json.loads(q))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid weekly schedule payload: {exc}")
        return api_weekly_schedule(parsed)

    @app.post("/api/optimizer/optimize")
    def api_optimizer_optimize(payload: OptimizerRequest) -> Dict[str, Any]:
        prof, pq_path = _resolve_active_parquet(payload.profile_id)
        eff_opt_min = int(payload.min_rows) if payload.min_rows is not None else int(payload.min_samples)
        res = smart_engine.optimize_priority_columns(
            profile_id=prof["id"],
            parquet_path=pq_path,
            conn=None,
            tbl="",
            min_samples=eff_opt_min,
            max_steps=payload.max_steps,
            require_day_first=payload.require_day_first,
            target_window=payload.target_window,
            timeframe=payload.timeframe,
        )
        return {"ok": True, "profile_id": prof["id"], **res}

    @app.get("/api/optimizer/optimize")
    def api_optimizer_optimize_get(q: str = Query(default="{}")) -> Dict[str, Any]:
        try:
            parsed = OptimizerRequest(**json.loads(q))
        except Exception as exc:
            raise HTTPException(status_code=400, detail=f"Invalid optimizer payload: {exc}")
        return api_optimizer_optimize(parsed)

    # ---- Level 2: Official Kalshi Trade API v2 Live Board, Auth, Portfolio & Barbell Execution ----
    @app.get("/api/kalshi/status")
    def api_kalshi_status() -> Dict[str, Any]:
        return {"ok": True, **kalshi_manager.get_public_status()}

    @app.post("/api/kalshi/config")
    def api_kalshi_save_config(payload: KalshiConfigRequest) -> Dict[str, Any]:
        try:
            res = kalshi_manager.save_config_and_test(
                api_key_id=payload.api_key_id,
                private_key_pem=payload.private_key_pem,
                env=payload.env,
                paper_bankroll_usd=payload.paper_bankroll_usd,
                max_order_usd=payload.max_order_usd,
                max_daily_exposure_usd=payload.max_daily_exposure_usd,
                test_connection=payload.test_connection,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"ok": True, **res}

    @app.delete("/api/kalshi/config")
    def api_kalshi_delete_config() -> Dict[str, Any]:
        status = kalshi_manager.delete_saved_credentials()
        return {
            "ok": True,
            "status": status,
            "message": "کلید ذخیره‌شده Kalshi API از والیوم سرور پاک شد و سیستم به حالت Dry-Run برگشت.",
        }

    @app.get("/api/kalshi/portfolio")
    def api_kalshi_portfolio(
        profile_id: Optional[str] = Query(default=None),
    ) -> Dict[str, Any]:
        settled_map: Dict[str, float] = {}
        prefixes = ["KXGOLDD", "KXGOLDW"]
        try:
            prof, pq_path = _resolve_active_parquet(profile_id)
            settled_map = smart_engine.get_settled_closes_map(prof["id"], pq_path)
            prefixes = [
                str(prof.get("kalshi_daily_series") or "KXGOLDD"),
                str(prof.get("kalshi_weekly_series") or "KXGOLDW"),
            ]
        except Exception:
            pass
        blotter = kalshi_manager.fetch_portfolio_blotter(
            settled_close_by_date=settled_map,
            gold_series_prefixes=prefixes,
        )
        return {"ok": True, **blotter}

    @app.get("/api/kalshi/markets")
    def api_kalshi_markets(
        profile_id: Optional[str] = Query(default=None),
        chain_id: Optional[str] = Query(default=None),
        target_date: Optional[str] = Query(default=None),
        event_ticker: Optional[str] = Query(default=None),
        scaling_mode: str = Query(default="pct"),
        custom_base_price: Optional[float] = Query(default=None),
        execution_mode: str = Query(default="dry_run"),
        source_mode: str = Query(default="auto"),
        timeframe: str = Query(default="daily"),
        consensus_sizing_enabled: bool = Query(default=True),
        force_refresh: bool = Query(default=False),
        q: Optional[str] = Query(default=None),
    ) -> Dict[str, Any]:
        extra: Dict[str, Any] = {}
        if q:
            try:
                extra = json.loads(q)
                if not isinstance(extra, dict):
                    extra = {}
            except Exception as exc:
                raise HTTPException(status_code=400, detail=f"Invalid kalshi markets q payload: {exc}")

        eff_profile_id = extra.get("profile_id") or profile_id
        eff_chain_id = extra.get("chain_id") or chain_id
        eff_target_date = extra.get("target_date") or target_date
        eff_event_ticker = extra.get("event_ticker") or event_ticker
        eff_scaling = str(extra.get("scaling_mode") or scaling_mode or "pct")
        eff_base_price = (
            extra.get("custom_base_price")
            if extra.get("custom_base_price") is not None
            else custom_base_price
        )
        eff_exec_mode = str(extra.get("execution_mode") or execution_mode or "dry_run")
        eff_source = str(extra.get("source_mode") or source_mode or "auto").lower()
        eff_timeframe = "weekly" if str(extra.get("timeframe") or timeframe or "daily").strip().lower() == "weekly" else "daily"
        if "consensus_sizing_enabled" in extra and extra.get("consensus_sizing_enabled") is not None:
            raw_cs_flag = extra.get("consensus_sizing_enabled")
            if isinstance(raw_cs_flag, str):
                eff_cs_enabled = raw_cs_flag.strip().lower() not in ("false", "0", "no", "off")
            else:
                eff_cs_enabled = bool(raw_cs_flag)
        else:
            eff_cs_enabled = bool(consensus_sizing_enabled)
        eff_force = bool(extra.get("force_refresh", force_refresh))

        prof, pq_path = _resolve_active_parquet(eff_profile_id)
        daily_series = str(prof.get("kalshi_daily_series") or "KXGOLDD")
        weekly_series = str(prof.get("kalshi_weekly_series") or "KXGOLDW")
        chains_state = storage.load_chains_state(timeframe=eff_timeframe)

        # Resolve leak-free Excel twins (`Date < Target`, `N = N_UP + N_DOWN`) for either Manual AutoFilter or Auto Priority Chain
        if eff_source == "manual":
            raw_filters = extra.get("filters") or []
            day_filter_val = str(extra.get("day_filter") or ("ALL" if eff_timeframe == "weekly" else "TARGET_DAY"))
            man_res = smart_engine.query_manual_day(
                profile_id=prof["id"],
                parquet_path=pq_path,
                conn=None,
                tbl="",
                target_date=eff_target_date,
                day_filter=day_filter_val,
                include_today=False,
                filters=raw_filters,
                page=1,
                page_size=5,
                custom_base_price=eff_base_price,
                scaling_mode=eff_scaling,
                timeframe=eff_timeframe,
                reference_chains=chains_state["chains"],
                consensus_sizing_enabled=eff_cs_enabled,
            )
            kalshi_targets = man_res["kalshi_targets"]
            resolved_date = man_res["target_date"]
            active_consensus_sizing = man_res["consensus_sizing"]

            def _recompute_targets(live_spot: float) -> Dict[str, Any]:
                return smart_engine.query_manual_day(
                    profile_id=prof["id"],
                    parquet_path=pq_path,
                    conn=None,
                    tbl="",
                    target_date=resolved_date,
                    day_filter=day_filter_val,
                    include_today=False,
                    filters=raw_filters,
                    page=1,
                    page_size=5,
                    custom_base_price=eff_base_price,
                    scaling_mode=eff_scaling,
                    timeframe=eff_timeframe,
                    live_implied_spot=live_spot,
                    reference_chains=chains_state["chains"],
                    consensus_sizing_enabled=eff_cs_enabled,
                )["kalshi_targets"]
        else:
            target_chain, ens_id = _resolve_target_chain_for_run(
                chains_state, eff_chain_id, extra.get("steps")
            )
            fallback_builtin = next(
                (c for c in chains_state["chains"] if c.get("locked_builtin") and not c.get("is_ensemble")),
                target_chain,
            )
            default_steps = (
                fallback_builtin["steps"]
                if (target_chain.get("is_empty") and not target_chain.get("steps"))
                else target_chain["steps"]
            )
            steps = extra.get("steps") if extra.get("steps") is not None else default_steps
            min_s = StorageManager._resolve_min_rows_value(
                target_chain,
                min_rows=extra.get("min_rows"),
                min_samples=extra.get("min_samples"),
                timeframe=eff_timeframe,
            )
            max_c = (
                extra.get("max_cap")
                if "max_cap" in extra
                else target_chain.get("max_cap")
            )
            ord_m = str(extra.get("order_mode") or target_chain.get("order_mode", "priority"))
            auto_res = smart_engine.run_auto_for_target(
                profile_id=prof["id"],
                parquet_path=pq_path,
                conn=None,
                tbl="",
                target_date=eff_target_date,
                chain_steps=steps,
                min_samples=min_s,
                max_cap=max_c,
                include_today=False,
                order_mode=ord_m,
                custom_base_price=eff_base_price,
                scaling_mode=eff_scaling,
                timeframe=eff_timeframe,
                reference_chains=chains_state["chains"],
                ensemble_id=ens_id,
                consensus_sizing_enabled=eff_cs_enabled,
            )
            kalshi_targets = auto_res["kalshi_targets"]
            resolved_date = auto_res["target_date"]
            active_consensus_sizing = auto_res["consensus_sizing"]

            def _recompute_targets(live_spot: float) -> Dict[str, Any]:
                return smart_engine.run_auto_for_target(
                    profile_id=prof["id"],
                    parquet_path=pq_path,
                    conn=None,
                    tbl="",
                    target_date=resolved_date,
                    chain_steps=steps,
                    min_samples=min_s,
                    max_cap=max_c,
                    include_today=False,
                    order_mode=ord_m,
                    custom_base_price=eff_base_price,
                    scaling_mode=eff_scaling,
                    timeframe=eff_timeframe,
                    live_implied_spot=live_spot,
                    reference_chains=chains_state["chains"],
                    ensemble_id=ens_id,
                    consensus_sizing_enabled=eff_cs_enabled,
                )["kalshi_targets"]

        live_bal: Optional[float] = None
        if eff_exec_mode.lower() == "live" and kalshi_manager.get_public_status()["connected"]:
            try:
                live_bal = kalshi_manager.fetch_live_balance()["balance_dollars"]
            except Exception:
                live_bal = None

        board = kalshi_manager.fetch_and_match_markets(
            target_date=resolved_date,
            kalshi_targets=kalshi_targets,
            daily_series=daily_series,
            weekly_series=weekly_series,
            selected_event_ticker=eff_event_ticker,
            execution_mode=eff_exec_mode,
            live_balance_usd=live_bal,
            force_refresh=eff_force,
            timeframe=eff_timeframe,
            recompute_targets_fn=_recompute_targets if eff_base_price is None else None,
            consensus_sizing=active_consensus_sizing,
            consensus_sizing_enabled=eff_cs_enabled,
            max_order_usd_override=_resolve_timeframe_budget_usd(eff_timeframe),
        )
        return {"ok": True, "profile_id": prof["id"], **board}

    @app.get("/api/kalshi/orderbook/{ticker}")
    def api_kalshi_orderbook(
        ticker: str,
        force_refresh: bool = Query(default=False),
    ) -> Dict[str, Any]:
        try:
            ob = kalshi_manager.fetch_orderbook(ticker=ticker, force_refresh=force_refresh)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"خطا در دریافت اردربوک کالشی: {exc}")
        return {"ok": True, **ob}

    @app.post("/api/kalshi/order")
    def api_kalshi_place_order(payload: KalshiOrderRequest) -> Dict[str, Any]:
        try:
            res = kalshi_manager.place_order(
                mode=payload.mode,
                ticker=payload.ticker,
                side=payload.side,
                action=payload.action,
                count=payload.count,
                price_cents=payload.price_cents,
                time_in_force=payload.time_in_force,
                confirm_live=payload.confirm_live,
                auto_tp_cents=payload.auto_tp_cents,
                tp_sell_count=payload.tp_sell_count,
                target_date=payload.target_date,
                strike_type=payload.strike_type,
                floor_strike=payload.floor_strike,
                cap_strike=payload.cap_strike,
                fair_cents=payload.fair_cents,
                predicted_dir=payload.predicted_dir,
                total_twins=payload.total_twins,
                win_twins=payload.win_twins,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

        report_id: Optional[str] = None
        if (payload.action or "buy").strip().lower() == "buy":
            try:
                man_rep = autopilot.record_manual_trade_report(
                    mode=payload.mode,
                    target_date=payload.target_date,
                    predicted_dir=payload.predicted_dir,
                    legs_input=[payload.model_dump()],
                    order_results=[res],
                    timeframe=payload.timeframe,
                    chain_id=payload.chain_id,
                )
                if man_rep:
                    report_id = str(man_rep["report_id"])
            except Exception:
                report_id = None
        return {"ok": True, "report_id": report_id, **res}

    @app.post("/api/kalshi/barbell")
    def api_kalshi_place_barbell(payload: KalshiBarbellRequest) -> Dict[str, Any]:
        legs_dumped = [lg.model_dump() for lg in payload.legs]
        try:
            res = kalshi_manager.place_barbell_orders(
                mode=payload.mode,
                legs=legs_dumped,
                confirm_live=payload.confirm_live,
                target_date=payload.target_date,
                predicted_dir=payload.predicted_dir,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))

        report_id: Optional[str] = None
        try:
            man_rep = autopilot.record_manual_trade_report(
                mode=payload.mode,
                target_date=payload.target_date,
                predicted_dir=payload.predicted_dir,
                legs_input=legs_dumped,
                order_results=res.get("results") or [],
                timeframe=payload.timeframe,
                chain_id=payload.chain_id,
            )
            if man_rep:
                report_id = str(man_rep["report_id"])
        except Exception:
            report_id = None
        return {"ok": True, "report_id": report_id, **res}

    @app.delete("/api/kalshi/order/{order_id}")
    def api_kalshi_cancel_order(
        order_id: str,
        market_ticker: Optional[str] = Query(default=None),
    ) -> Dict[str, Any]:
        try:
            res = kalshi_manager.cancel_order(order_id=order_id, market_ticker=market_ticker)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except PermissionError as exc:
            raise HTTPException(status_code=401, detail=str(exc))
        except Exception as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        return {"ok": True, **res}

    # ---- Autonomous Background AutoPilot & Daily Position Reports Endpoints ----
    @app.get("/api/autopilot/status")
    def api_autopilot_status() -> Dict[str, Any]:
        return {"ok": True, **autopilot.get_status()}

    @app.post("/api/autopilot/config")
    def api_autopilot_save_config(payload: AutoPilotConfigRequest) -> Dict[str, Any]:
        try:
            saved_cfg = autopilot.save_config(payload.model_dump(exclude_none=True))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {
            "ok": True,
            "config": saved_cfg,
            "status": autopilot.get_status(),
            "message": "تنظیمات ربات اتوپایلوت با موفقیت ذخیره شد.",
        }

    @app.post("/api/autopilot/run-now")
    async def api_autopilot_run_now(
        payload: Optional[AutoPilotRunNowRequest] = Body(default=None),
    ) -> Dict[str, Any]:
        req_obj = payload or AutoPilotRunNowRequest()
        cycle = await autopilot.run_once(
            force_window=req_obj.ignore_time_window,
            reset_day_lock=req_obj.reset_day_lock,
            trigger_source="RUN_NOW",
        )
        return {
            "ok": True,
            "cycle": cycle,
            "status": autopilot.get_status(),
        }

    @app.get("/api/reports/daily")
    def api_get_daily_reports(
        timeframe: str = Query(default="all"),
        mode: str = Query(default="all"),
        status: str = Query(default="all"),
        source: str = Query(default="all"),
        limit: int = Query(default=200, ge=1, le=1000),
    ) -> Dict[str, Any]:
        res = autopilot.query_daily_reports(
            timeframe=timeframe,
            mode=mode,
            status=status,
            source=source,
            limit=limit,
        )
        return {"ok": True, **res}

    @app.delete("/api/reports/daily/{report_id}")
    def api_delete_daily_report(report_id: str) -> Dict[str, Any]:
        try:
            del_info = autopilot.delete_daily_report(report_id)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        queried = autopilot.query_daily_reports()
        return {
            "ok": True,
            **del_info,
            "status": autopilot.get_status(),
            **queried,
            "message": (
                f"رکورد {del_info['deleted_report_id']} حذف شد و قفل ضدتکرار "
                f"({del_info['event_ticker']} · {del_info['target_date']}) آزاد گردید."
            ),
        }

    @app.post("/api/reports/reconcile")
    async def api_reconcile_daily_reports() -> Dict[str, Any]:
        rec = await autopilot.reconcile_open_positions_async()
        queried = autopilot.query_daily_reports()
        return {
            "ok": True,
            "reconcile": rec,
            **queried,
            "message": (
                f"همگام‌سازی انجام شد ({rec['checked_open_reports']} پوزیشن باز بررسی شد، "
                f"{rec['closed_now']} پوزیشن بسته/نقد شد)."
            ),
        }

    @app.get("/api/reports/export.xlsx")
    def api_export_daily_reports_xlsx(
        timeframe: str = Query(default="all"),
        mode: str = Query(default="all"),
        status: str = Query(default="all"),
        source: str = Query(default="all"),
    ) -> Response:
        xlsx_bytes = autopilot.export_reports_xlsx(
            timeframe=timeframe,
            mode=mode,
            status=status,
            source=source,
        )
        date_tag = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d")
        filename = f"GOLD_DAILY_POSITION_REPORTS_{date_tag}.xlsx"
        return Response(
            content=xlsx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            headers={"Content-Disposition": f'attachment; filename="{filename}"'},
        )

    # ---- Serve Compiled React SPA in Single-Container Production Mode ----
    if FRONTEND_DIST.exists():
        assets_dir = FRONTEND_DIST / "assets"
        if assets_dir.exists():
            app.mount("/assets", StaticFiles(directory=str(assets_dir)), name="assets")

        @app.get("/{full_path:path}", include_in_schema=False)
        async def serve_spa(full_path: str) -> Response:
            if full_path.startswith("api/"):
                raise HTTPException(status_code=404, detail="Not Found")
            candidate = (FRONTEND_DIST / full_path).resolve()
            if full_path and candidate.is_file() and str(candidate).startswith(str(FRONTEND_DIST.resolve())):
                return FileResponse(str(candidate))
            index_html = FRONTEND_DIST / "index.html"
            if index_html.exists():
                return FileResponse(str(index_html))
            return SafeJSONResponse({"ok": True, "service": "GOLD-FILTER-PRIORITY API"})

    return app


app = create_app()
