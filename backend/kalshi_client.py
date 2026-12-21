"""Official Kalshi Trade API v2 Client, Asymmetric Auth (Ed25519 / RSA-PSS),
Empirical Twin Strike Matcher, Fee/Net-Edge/Quarter-Kelly & Barbell Execution Engine.

100% Zero External Coupling: connects ONLY to official Kalshi Trade API v2 endpoints.
100% Empirical Database Math: zero linear regression, zero Gaussian/normal distribution assumptions.
Strict Private-Key Redaction: private_key_pem is NEVER logged or returned in any response dict.
"""
from __future__ import annotations

import base64
import datetime
import json
import math
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse
from zoneinfo import ZoneInfo

import httpx
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa

NY_TZ = ZoneInfo("America/New_York")

PROD_PRIMARY_BASE_URL = "https://external-api.kalshi.com/trade-api/v2"
PROD_FALLBACK_BASE_URL = "https://api.elections.kalshi.com/trade-api/v2"

DEMO_PRIMARY_BASE_URL = "https://external-api.demo.kalshi.co/trade-api/v2"
DEMO_FALLBACK_BASE_URL = "https://demo-api.kalshi.co/trade-api/v2"

DEFAULT_PAPER_BANKROLL_USD = 1000.0
DEFAULT_MAX_ORDER_USD = 50.0
DEFAULT_MAX_DAILY_EXPOSURE_USD = 200.0

MONTH_ABBR_MAP = {
    "JAN": 1,
    "FEB": 2,
    "MAR": 3,
    "APR": 4,
    "MAY": 5,
    "JUN": 6,
    "JUL": 7,
    "AUG": 8,
    "SEP": 9,
    "OCT": 10,
    "NOV": 11,
    "DEC": 12,
}


def normalize_pem_key(raw_pem: str) -> str:
    """Normalize escaped \\n sequences and surrounding whitespace in a PEM private key."""
    if not raw_pem:
        return ""
    cleaned = raw_pem.strip()
    if "\\n" in cleaned and "\n" not in cleaned:
        cleaned = cleaned.replace("\\n", "\n")
    elif "\\n" in cleaned:
        cleaned = cleaned.replace("\\r\\n", "\n").replace("\\n", "\n")
    cleaned = cleaned.replace("\r\n", "\n").strip()
    return cleaned + ("\n" if not cleaned.endswith("\n") else "")


def mask_api_key_id(key_id: Optional[str]) -> Optional[str]:
    """Return a safe masked identifier like 'a952...a608c' without exposing full key."""
    if not key_id:
        return None
    s = key_id.strip()
    if not s:
        return None
    if len(s) <= 9:
        return f"{s[:2]}...{s[-2:]}" if len(s) >= 4 else "***"
    return f"{s[:4]}...{s[-5:]}"


def load_and_detect_private_key(raw_pem: str) -> Tuple[Any, str]:
    """
    Load PEM private key and detect algorithm:
    - Ed25519PrivateKey -> 'Ed25519'
    - RSAPrivateKey     -> 'RSA-PSS'
    Raises ValueError on invalid or unsupported key.
    """
    pem_norm = normalize_pem_key(raw_pem)
    if not pem_norm:
        raise ValueError("کلید خصوصی PEM خالی است.")
    try:
        key_obj = serialization.load_pem_private_key(pem_norm.encode("utf-8"), password=None)
    except Exception as exc:
        raise ValueError(f"فرمت کلید خصوصی PEM نامعتبر است: {type(exc).__name__}") from exc

    if isinstance(key_obj, ed25519.Ed25519PrivateKey):
        return key_obj, "Ed25519"
    if isinstance(key_obj, rsa.RSAPrivateKey):
        return key_obj, "RSA-PSS"
    raise ValueError(
        f"نوع کلید پشتیبانی نمی‌شود ({type(key_obj).__name__}). فقط Ed25519 و RSA-PSS مجاز هستند."
    )


def strip_query_for_kalshi_signature(full_url_or_path: str) -> str:
    """
    Extract exact `path_without_query` starting with `/trade-api/v2/...` and stripping `?` and query params.
    Example:
      'https://external-api.kalshi.com/trade-api/v2/portfolio/positions?limit=100'
      -> '/trade-api/v2/portfolio/positions'
      '/portfolio/events/orders/123?market_ticker=KXGOLDD-26DEC1717-T3700'
      -> '/trade-api/v2/portfolio/events/orders/123'
    """
    raw = (full_url_or_path or "").strip()
    no_q = raw.split("?", 1)[0]
    if no_q.startswith("http://") or no_q.startswith("https://"):
        parsed = urlparse(no_q)
        path = parsed.path
    else:
        path = no_q
    if not path.startswith("/"):
        path = "/" + path
    if not path.startswith("/trade-api/v2"):
        path = "/trade-api/v2" + path
    return path


def sign_kalshi_request(
    private_key_obj: Any,
    timestamp_ms: str,
    method: str,
    full_url_or_path: str,
) -> Tuple[str, str]:
    """
    Sign Kalshi Trade API v2 pre-hash string `f"{timestamp_ms}{method.upper()}{path_without_query}"`.
    Returns `(signature_b64, path_without_query)`.
    """
    path_without_query = strip_query_for_kalshi_signature(full_url_or_path)
    prehash = f"{timestamp_ms}{method.upper()}{path_without_query}"
    msg_bytes = prehash.encode("utf-8")

    if isinstance(private_key_obj, ed25519.Ed25519PrivateKey):
        sig_bytes = private_key_obj.sign(msg_bytes)
    elif isinstance(private_key_obj, rsa.RSAPrivateKey):
        sig_bytes = private_key_obj.sign(
            msg_bytes,
            padding.PSS(
                mgf=padding.MGF1(hashes.SHA256()),
                salt_length=padding.PSS.DIGEST_LENGTH,
            ),
            hashes.SHA256(),
        )
    else:
        raise ValueError("کلید خصوصی نامعتبر برای امضای کالشی.")

    return base64.b64encode(sig_bytes).decode("ascii"), path_without_query


# ---- Exact Verbatim Kalshi Fee, Net Edge, Quarter-Kelly & V2 Order Payload Functions ----
def compute_kalshi_taker_fee_dollars(contracts: int, price_dollars: float) -> float:
    """Verbatim Kalshi Taker Fee: ceil(0.07 * C * P * (1 - P) * 100) / 100."""
    c = max(0, int(contracts))
    if c <= 0 or price_dollars <= 0.0 or price_dollars >= 1.0:
        return 0.0
    return math.ceil(0.07 * c * price_dollars * (1.0 - price_dollars) * 100.0) / 100.0


def compute_kalshi_maker_fee_dollars(contracts: int, price_dollars: float) -> float:
    """Verbatim Kalshi Maker Fee: ceil(0.0175 * C * P * (1 - P) * 100) / 100."""
    c = max(0, int(contracts))
    if c <= 0 or price_dollars <= 0.0 or price_dollars >= 1.0:
        return 0.0
    return math.ceil(0.0175 * c * price_dollars * (1.0 - price_dollars) * 100.0) / 100.0


def compute_fee_adjusted_edge_and_kelly(
    fair_prob: float,
    price_cents: Optional[float],
    contracts: int = 1,
    is_maker: bool = False,
) -> Dict[str, Any]:
    """
    Compute Kalshi fee, gross_edge_cents, effective_cost, net_edge_cents, and fee-adjusted Quarter-Kelly
    using the exact verbatim user formulas.
    """
    if (
        price_cents is None
        or math.isnan(price_cents)
        or math.isinf(price_cents)
        or price_cents < 1.0
        or price_cents > 99.0
    ):
        return {
            "valid_price": False,
            "price_cents": None,
            "price_dollars": None,
            "fee_dollars": 0.0,
            "maker_fee_dollars": 0.0,
            "fee_per_contract_cents": 0.0,
            "effective_cost": None,
            "gross_edge_cents": None,
            "net_edge_cents": None,
            "full_kelly": 0.0,
            "quarter_kelly": 0.0,
            "quarter_kelly_pct": 0.0,
            "is_positive_net_edge": False,
        }

    c = max(1, int(contracts))
    fp = max(0.0, min(1.0, float(fair_prob)))
    price_dollars = round(float(price_cents) / 100.0, 4)

    taker_fee = compute_kalshi_taker_fee_dollars(c, price_dollars)
    maker_fee = compute_kalshi_maker_fee_dollars(c, price_dollars)
    active_fee = maker_fee if is_maker else taker_fee

    gross_edge_cents = (fp - price_dollars) * 100.0
    effective_cost = price_dollars + (active_fee / c)
    net_edge_cents = (fp - effective_cost) * 100.0

    if fp <= effective_cost or effective_cost >= 1.0:
        full_kelly = 0.0
        quarter_kelly = 0.0
    else:
        full_kelly = (fp - effective_cost) / (1.0 - effective_cost)
        quarter_kelly = 0.25 * full_kelly

    return {
        "valid_price": True,
        "price_cents": round(float(price_cents), 2),
        "price_dollars": price_dollars,
        "fee_dollars": round(taker_fee, 2),
        "maker_fee_dollars": round(maker_fee, 2),
        "active_fee_dollars": round(active_fee, 2),
        "fee_per_contract_cents": round((active_fee / c) * 100.0, 2),
        "effective_cost": round(effective_cost, 4),
        "gross_edge_cents": round(gross_edge_cents, 2),
        "net_edge_cents": round(net_edge_cents, 2),
        "full_kelly": round(full_kelly, 6),
        "quarter_kelly": round(quarter_kelly, 6),
        "quarter_kelly_pct": round(quarter_kelly * 100.0, 2),
        "is_positive_net_edge": bool(net_edge_cents > 0.0 and quarter_kelly > 0.0),
    }


def compute_recommended_contracts(
    fair_prob: float,
    price_cents: Optional[float],
    bankroll_usd: float,
    max_order_usd: float = DEFAULT_MAX_ORDER_USD,
    remaining_daily_exposure_usd: float = DEFAULT_MAX_DAILY_EXPOSURE_USD,
    is_maker: bool = False,
    sizing_multiplier: float = 1.0,
) -> Dict[str, Any]:
    """
    Compute recommended contracts from Quarter-Kelly bankroll sizing while strictly respecting
    `max_order_usd * sizing_multiplier`, `remaining_daily_exposure_usd`, and available `bankroll_usd`.
    Keeps `net_edge_cents` and empirical `fair_prob` 100% invariant to `sizing_multiplier`.
    """
    eff_mult = max(0.0, min(1.0, float(sizing_multiplier))) if not (
        math.isnan(float(sizing_multiplier)) or math.isinf(float(sizing_multiplier))
    ) else 1.0

    unit_metrics = compute_fee_adjusted_edge_and_kelly(
        fair_prob=fair_prob,
        price_cents=price_cents,
        contracts=1,
        is_maker=is_maker,
    )
    zero_extra = {
        "raw_quarter_kelly": 0.0,
        "raw_quarter_kelly_pct": 0.0,
        "adjusted_quarter_kelly": 0.0,
        "adjusted_quarter_kelly_pct": 0.0,
        "sizing_multiplier": round(eff_mult, 2),
        "raw_recommended_contracts": 0,
        "raw_recommended_cost_usd": 0.0,
        "recommended_contracts": 0,
        "recommended_cost_usd": 0.0,
    }
    if price_cents is None or price_cents < 1.0 or price_cents > 99.0:
        return {**unit_metrics, **zero_extra}

    price_dollars = round(float(price_cents) / 100.0, 4)
    fee_rate = 0.0175 if is_maker else 0.07
    asym_eff_cost = price_dollars + fee_rate * price_dollars * (1.0 - price_dollars)
    fp = max(0.0, min(1.0, float(fair_prob)))
    if fp <= asym_eff_cost or asym_eff_cost >= 1.0 or bankroll_usd <= 0:
        return {**unit_metrics, **zero_extra}

    asym_qk = 0.25 * ((fp - asym_eff_cost) / (1.0 - asym_eff_cost))

    def _solve_contracts_for_mult(mult_val: float) -> Tuple[int, float, float]:
        if mult_val <= 0.0 or price_dollars <= 0.0:
            return 0, 0.0, 0.0
        eff_order_cap = float(max_order_usd) * mult_val
        u_cap = max(
            0.0,
            min(
                float(bankroll_usd) * asym_qk * mult_val,
                eff_order_cap,
                float(remaining_daily_exposure_usd),
                float(bankroll_usd),
            ),
        )
        c_try = int(math.floor(u_cap / price_dollars))
        h_lim = max(
            0.0,
            min(eff_order_cap, float(remaining_daily_exposure_usd), float(bankroll_usd)),
        )
        while c_try > 0:
            f_c = (
                compute_kalshi_maker_fee_dollars(c_try, price_dollars)
                if is_maker
                else compute_kalshi_taker_fee_dollars(c_try, price_dollars)
            )
            outlay = round(c_try * price_dollars + f_c, 2)
            eff_c = price_dollars + (f_c / c_try)
            if outlay <= h_lim + 1e-9 and fp > eff_c:
                return c_try, outlay, f_c
            c_try -= 1
        return 0, 0.0, 0.0

    raw_c, raw_outlay, _ = _solve_contracts_for_mult(1.0)
    if raw_c <= 0:
        return {**unit_metrics, **zero_extra}

    # Anchor Net Edge & Raw Quarter-Kelly strictly to the 1.00x baseline so Net Edge NEVER mutates with multiplier
    raw_sized_metrics = compute_fee_adjusted_edge_and_kelly(
        fair_prob=fp,
        price_cents=price_cents,
        contracts=raw_c,
        is_maker=is_maker,
    )
    raw_qk = float(raw_sized_metrics["quarter_kelly"])
    raw_qk_pct = float(raw_sized_metrics["quarter_kelly_pct"])
    adj_qk = round(raw_qk * eff_mult, 6)
    adj_qk_pct = round(raw_qk_pct * eff_mult, 2)

    if abs(eff_mult - 1.0) < 1e-9:
        adj_c, adj_outlay = raw_c, raw_outlay
        t_fee = raw_sized_metrics["fee_dollars"]
        m_fee = raw_sized_metrics["maker_fee_dollars"]
        act_fee = raw_sized_metrics["active_fee_dollars"]
    else:
        adj_c, adj_outlay, _ = _solve_contracts_for_mult(eff_mult)
        t_fee = round(compute_kalshi_taker_fee_dollars(adj_c, price_dollars), 2) if adj_c > 0 else 0.0
        m_fee = round(compute_kalshi_maker_fee_dollars(adj_c, price_dollars), 2) if adj_c > 0 else 0.0
        act_fee = m_fee if is_maker else t_fee

    return {
        **raw_sized_metrics,
        "fee_dollars": t_fee,
        "maker_fee_dollars": m_fee,
        "active_fee_dollars": act_fee,
        "quarter_kelly": adj_qk,
        "quarter_kelly_pct": adj_qk_pct,
        "raw_quarter_kelly": raw_qk,
        "raw_quarter_kelly_pct": raw_qk_pct,
        "adjusted_quarter_kelly": adj_qk,
        "adjusted_quarter_kelly_pct": adj_qk_pct,
        "sizing_multiplier": round(eff_mult, 2),
        "unit_fee_dollars": unit_metrics["fee_dollars"],
        "unit_net_edge_cents": unit_metrics["net_edge_cents"],
        "raw_recommended_contracts": raw_c,
        "raw_recommended_cost_usd": raw_outlay,
        "recommended_contracts": adj_c,
        "recommended_cost_usd": adj_outlay,
    }


def build_v2_event_order_payload(
    ticker: str,
    action: str,  # 'buy' | 'sell'
    outcome: str,  # 'YES' | 'NO'
    count: int,
    price_cents: int,
    time_in_force: str = "good_till_canceled",
    client_order_id: Optional[str] = None,
    post_only: bool = False,
) -> Dict[str, Any]:
    """
    Convert human-centric (Buy/Sell YES/NO at `price_cents` 1..99) into Kalshi Trade API v2
    `/trade-api/v2/portfolio/events/orders` YES-basis request schema:
      - Buy YES @ `yes_price_cents`:  side="bid", price=f"{yes_price_cents / 100.0:.4f}"
      - Buy NO  @ `no_price_cents`:   side="ask", price=f"{(100 - no_price_cents) / 100.0:.4f}"
      - Sell YES @ `tp_yes_cents`:    side="ask", price=f"{tp_yes_cents / 100.0:.4f}"
      - Sell NO  @ `tp_no_cents`:     side="bid", price=f"{(100 - tp_no_cents) / 100.0:.4f}"
    """
    clean_ticker = (ticker or "").strip()
    if not clean_ticker:
        raise ValueError("تیکر مارکت کالشی الزامی است.")
    clean_action = (action or "buy").strip().lower()
    if clean_action not in ("buy", "sell"):
        raise ValueError(f"نوع عملیات سفارش نامعتبر است: {action}")
    clean_outcome = (outcome or "YES").strip().upper()
    if clean_outcome not in ("YES", "NO"):
        raise ValueError(f"سمت قرارداد باید YES یا NO باشد: {outcome}")

    c_int = int(count)
    if c_int < 1:
        raise ValueError("تعداد قرارداد باید حداقل ۱ عدد صحیح باشد.")

    p_int = int(round(float(price_cents)))
    if p_int < 1 or p_int > 99:
        raise ValueError("قیمت سفارش کالشی باید بین ۱ تا ۹۹ سنت باشد.")

    tif = (time_in_force or "good_till_canceled").strip().lower()
    if tif not in ("good_till_canceled", "immediate_or_cancel", "fill_or_kill"):
        raise ValueError(f"time_in_force نامعتبر است: {time_in_force}")

    if clean_action == "buy" and clean_outcome == "YES":
        v2_side = "bid"
        yes_basis_cents = p_int
    elif clean_action == "buy" and clean_outcome == "NO":
        v2_side = "ask"
        yes_basis_cents = 100 - p_int
    elif clean_action == "sell" and clean_outcome == "YES":
        v2_side = "ask"
        yes_basis_cents = p_int
    else:  # sell NO
        v2_side = "bid"
        yes_basis_cents = 100 - p_int

    if yes_basis_cents < 1 or yes_basis_cents > 99:
        raise ValueError("قیمت تبدیل‌شده پایه YES خارج از محدوده ۰.۰۱ تا ۰.۹۹ دلار است.")

    cid = (client_order_id or "").strip() or f"gfp-{uuid.uuid4().hex[:16]}"
    payload: Dict[str, Any] = {
        "ticker": clean_ticker,
        "client_order_id": cid,
        "side": v2_side,
        "count": str(int(c_int)),
        "price": f"{yes_basis_cents / 100.0:.4f}",
        "time_in_force": tif,
        "self_trade_prevention_type": "taker_at_cross",
    }
    if post_only and tif == "good_till_canceled":
        payload["post_only"] = True
    return payload


# ---- Price, Strike & Settlement Date Helpers ----
def parse_kalshi_price_to_cents(
    market: Dict[str, Any],
    dollars_key: str,
    cents_key: str,
    extra_dollars_keys: Tuple[str, ...] = (),
    extra_cents_keys: Tuple[str, ...] = (),
) -> Optional[float]:
    """Safely parse either V2 fixed-point dollar strings ('0.4200') or legacy cent integers (42) into 0..100¢."""
    fallback_zero: Optional[float] = None
    for dk in (dollars_key, *extra_dollars_keys):
        raw_d = market.get(dk)
        if raw_d is not None and str(raw_d).strip() != "":
            try:
                val = float(raw_d) * 100.0
                if not math.isnan(val) and not math.isinf(val):
                    r_val = round(val, 2)
                    if r_val > 0.0:
                        return r_val
                    if fallback_zero is None:
                        fallback_zero = r_val
            except (TypeError, ValueError):
                pass
    for ck in (cents_key, *extra_cents_keys):
        raw_c = market.get(ck)
        if raw_c is not None and str(raw_c).strip() != "":
            try:
                val = float(raw_c)
                if not math.isnan(val) and not math.isinf(val):
                    r_val = round(val, 2)
                    if r_val > 0.0:
                        return r_val
                    if fallback_zero is None:
                        fallback_zero = r_val
            except (TypeError, ValueError):
                pass
    return fallback_zero


def parse_fp_number(obj: Dict[str, Any], fp_key: str, legacy_key: str) -> float:
    for k in (fp_key, legacy_key):
        v = obj.get(k)
        if v is not None and str(v).strip() != "":
            try:
                f = float(v)
                if not math.isnan(f) and not math.isinf(f):
                    return round(f, 2)
            except (TypeError, ValueError):
                continue
    return 0.0


def extract_ny_settlement_date_and_time(
    event_or_market: Dict[str, Any],
    event_ticker: str = "",
) -> Tuple[Optional[str], Optional[str]]:
    """
    Extract New York (America/New_York) settlement date ('YYYY-MM-DD') and time ('HH:MM ET')
    from `strike_date` / `expected_expiration_time` / `close_time` or ticker pattern like `KXGOLDD-26DEC1717`.
    """
    iso_candidates = [
        event_or_market.get("strike_date"),
        (event_or_market.get("custom_strike") or {}).get("strike_date")
        if isinstance(event_or_market.get("custom_strike"), dict)
        else None,
        event_or_market.get("expected_expiration_time"),
        event_or_market.get("occurrence_datetime"),
        event_or_market.get("close_time"),
    ]
    for raw_ts in iso_candidates:
        if not raw_ts or not isinstance(raw_ts, str):
            continue
        ts_clean = raw_ts.strip()
        if not ts_clean:
            continue
        try:
            if ts_clean.endswith("Z"):
                ts_clean = ts_clean[:-1] + "+00:00"
            dt_utc = datetime.datetime.fromisoformat(ts_clean)
            if dt_utc.tzinfo is None:
                dt_utc = dt_utc.replace(tzinfo=datetime.timezone.utc)
            dt_ny = dt_utc.astimezone(NY_TZ)
            tz_abbr = dt_ny.tzname() or "ET"
            return dt_ny.strftime("%Y-%m-%d"), f"{dt_ny.strftime('%H:%M')} {tz_abbr}"
        except Exception:
            continue

    # Fallback: parse ticker token like KXGOLDD-26DEC1717 or KXGOLDW-26DEC1817
    tkr = (event_ticker or event_or_market.get("event_ticker") or event_or_market.get("ticker") or "").upper()
    m = re.search(r"-(\d{2})([A-Z]{3})(\d{2})(\d{2})?(?:-|$)", tkr)
    if m:
        yy = int(m.group(1))
        mon_str = m.group(2)
        dd = int(m.group(3))
        hh = m.group(4)
        mon = MONTH_ABBR_MAP.get(mon_str)
        if mon:
            try:
                d_obj = datetime.date(2000 + yy, mon, dd)
                t_label = f"{hh}:00 ET" if hh else "17:00 ET"
                return d_obj.strftime("%Y-%m-%d"), t_label
            except ValueError:
                pass
    return None, None


def evaluate_strike_on_twins(
    strike_type: str,
    floor_strike: Optional[float],
    cap_strike: Optional[float],
    projected_closes: List[float],
) -> Tuple[int, int, float, float]:
    """
    Count exact empirical Excel twins winning YES and NO on a real Kalshi strike.
    Kalshi Gold settlement rounds to 2 decimal places (`round(c, 2)`).
    Unbiased denominator `N = len(projected_closes) = N_UP + N_DOWN`.
    """
    n_total = len(projected_closes)
    if n_total == 0:
        return 0, 0, 0.0, 0.0

    st = (strike_type or "greater").strip().lower()
    rounded = [round(float(c), 2) for c in projected_closes]

    yes_wins = 0
    if st == "greater" and floor_strike is not None:
        fl = float(floor_strike)
        yes_wins = sum(1 for c in rounded if c > fl)
    elif st == "greater_or_equal" and floor_strike is not None:
        fl = float(floor_strike)
        yes_wins = sum(1 for c in rounded if c >= fl)
    elif st == "less":
        threshold = float(cap_strike if cap_strike is not None else (floor_strike or 0.0))
        yes_wins = sum(1 for c in rounded if c < threshold)
    elif st == "less_or_equal":
        threshold = float(cap_strike if cap_strike is not None else (floor_strike or 0.0))
        yes_wins = sum(1 for c in rounded if c <= threshold)
    elif st == "between" and floor_strike is not None and cap_strike is not None:
        fl = float(floor_strike)
        cp = float(cap_strike)
        yes_wins = sum(1 for c in rounded if fl <= c <= cp)
    elif floor_strike is not None:
        fl = float(floor_strike)
        yes_wins = sum(1 for c in rounded if c > fl)

    no_wins = n_total - yes_wins
    fair_yes_prob = yes_wins / n_total
    fair_no_prob = 1.0 - fair_yes_prob
    return yes_wins, no_wins, fair_yes_prob, fair_no_prob


class KalshiTradingManager:
    """
    Thread-safe Kalshi Trade API v2 Client, Public Market Board Cache, Empirical Twin Strike Matcher,
    Dry-Run Paper Blotter, and Live V2 Execution Manager.
    """

    def __init__(self, data_dir: Path, cache_ttl_sec: float = 8.0) -> None:
        self.data_dir = data_dir
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.auth_file = self.data_dir / "kalshi_auth.json"
        self.paper_file = self.data_dir / "kalshi_paper_trades.json"
        self.cache_ttl_sec = cache_ttl_sec
        self._lock = threading.RLock()
        self._public_cache: Dict[str, Tuple[float, Any]] = {}
        self._last_good_public_cache: Dict[str, Tuple[float, Any]] = {}
        self._http = httpx.Client(timeout=12.0, follow_redirects=True)

    # ---- Credential & Risk Configuration Persistence (0600 Permissions, Strict Redaction) ----
    def _load_saved_config_raw(self) -> Dict[str, Any]:
        with self._lock:
            if not self.auth_file.exists():
                return {}
            try:
                with open(self.auth_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                return data if isinstance(data, dict) else {}
            except Exception:
                return {}

    def _write_saved_config_raw(self, data: Dict[str, Any]) -> None:
        with self._lock:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.auth_file.with_suffix(".json.tmp")
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False, indent=2)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.auth_file)
            os.chmod(self.auth_file, 0o600)

    def _resolve_credentials_and_settings(self) -> Dict[str, Any]:
        """
        Resolve active credentials & risk settings.
        Priority for API key: `/app/data/kalshi_auth.json` if configured -> else `KALSHI_*` env vars.
        NEVER expose `private_key_pem` outside internal signing methods.
        """
        saved = self._load_saved_config_raw()
        saved_key_id = str(saved.get("api_key_id") or "").strip()
        saved_pem = str(saved.get("private_key_pem") or "").strip()

        env_key_id = os.environ.get("KALSHI_API_KEY_ID", "").strip()
        env_pem = os.environ.get("KALSHI_PRIVATE_KEY", "").strip()
        env_mode = os.environ.get("KALSHI_ENV", "prod").strip().lower()

        if saved_key_id and saved_pem:
            api_key_id = saved_key_id
            raw_pem = saved_pem
            cred_source = "volume_file"
            active_env = str(saved.get("env") or env_mode or "prod").strip().lower()
        elif env_key_id and env_pem:
            api_key_id = env_key_id
            raw_pem = env_pem
            cred_source = "env"
            active_env = str(saved.get("env") or env_mode or "prod").strip().lower()
        else:
            api_key_id = ""
            raw_pem = ""
            cred_source = "none"
            active_env = str(saved.get("env") or env_mode or "prod").strip().lower()

        if active_env not in ("prod", "demo"):
            active_env = "prod"

        key_obj = None
        key_type = "none"
        key_error: Optional[str] = None
        if api_key_id and raw_pem:
            try:
                key_obj, key_type = load_and_detect_private_key(raw_pem)
            except ValueError as exc:
                key_error = str(exc)
                key_obj = None
                key_type = "invalid"

        paper_bankroll = float(saved.get("paper_bankroll_usd") or DEFAULT_PAPER_BANKROLL_USD)
        max_order_usd = float(saved.get("max_order_usd") or DEFAULT_MAX_ORDER_USD)
        max_daily_exposure_usd = float(
            saved.get("max_daily_exposure_usd") or DEFAULT_MAX_DAILY_EXPOSURE_USD
        )

        return {
            "env": active_env,
            "api_key_id": api_key_id,
            "key_obj": key_obj,
            "key_type": key_type,
            "key_error": key_error,
            "cred_source": cred_source,
            "has_credentials": bool(api_key_id and key_obj is not None),
            "paper_bankroll_usd": round(max(10.0, paper_bankroll), 2),
            "max_order_usd": round(max(1.0, max_order_usd), 2),
            "max_daily_exposure_usd": round(max(1.0, max_daily_exposure_usd), 2),
        }

    def get_base_urls(self, env: Optional[str] = None) -> List[str]:
        """Return ordered primary + fallback Kalshi Trade API v2 base URLs."""
        override = os.environ.get("KALSHI_BASE_URL", "").strip().rstrip("/")
        if override:
            return [override]
        eff_env = (env or self._resolve_credentials_and_settings()["env"]).lower()
        if eff_env == "demo":
            return [DEMO_PRIMARY_BASE_URL, DEMO_FALLBACK_BASE_URL]
        return [PROD_PRIMARY_BASE_URL, PROD_FALLBACK_BASE_URL]

    def get_public_status(self) -> Dict[str, Any]:
        """Safe status payload for `GET /api/kalshi/status` (zero private-key exposure)."""
        cfg = self._resolve_credentials_and_settings()
        base_urls = self.get_base_urls(cfg["env"])
        paper_summary = self._compute_paper_summary(cfg["paper_bankroll_usd"])
        return {
            "connected": cfg["has_credentials"],
            "public_board_enabled": True,
            "env": cfg["env"],
            "base_url": base_urls[0],
            "fallback_base_url": base_urls[1] if len(base_urls) > 1 else None,
            "key_type": cfg["key_type"],
            "masked_key_id": mask_api_key_id(cfg["api_key_id"]) if cfg["api_key_id"] else None,
            "credential_source": cfg["cred_source"],
            "key_error": cfg["key_error"],
            "dry_run": True,  # Default execution mode lock is always Dry-Run First
            "paper_bankroll_usd": cfg["paper_bankroll_usd"],
            "paper_available_usd": paper_summary["available_cash_usd"],
            "max_order_usd": cfg["max_order_usd"],
            "max_daily_exposure_usd": cfg["max_daily_exposure_usd"],
        }

    def save_config_and_test(
        self,
        api_key_id: Optional[str] = None,
        private_key_pem: Optional[str] = None,
        env: Optional[str] = None,
        paper_bankroll_usd: Optional[float] = None,
        max_order_usd: Optional[float] = None,
        max_daily_exposure_usd: Optional[float] = None,
        test_connection: bool = True,
    ) -> Dict[str, Any]:
        """
        Save/update Kalshi auth & risk config in `<data_dir>/kalshi_auth.json` (`0600`)
        and optionally run an immediate signed test against `GET /portfolio/balance`.
        """
        existing = self._load_saved_config_raw()

        next_env = (env or existing.get("env") or "prod").strip().lower()
        if next_env not in ("prod", "demo"):
            raise ValueError("محیط کالشی باید 'prod' یا 'demo' باشد.")

        next_key_id = (
            api_key_id.strip()
            if api_key_id is not None and api_key_id.strip() != ""
            else str(existing.get("api_key_id") or "").strip()
        )
        next_pem = (
            normalize_pem_key(private_key_pem)
            if private_key_pem is not None and private_key_pem.strip() != ""
            else str(existing.get("private_key_pem") or "")
        )

        # Validate key before persisting if provided
        detected_type = "none"
        if next_pem or next_key_id:
            if not next_key_id:
                raise ValueError("شناسه کلید (API Key ID) کالشی وارد نشده است.")
            if not next_pem:
                raise ValueError("متن کلید خصوصی (Private Key PEM) وارد نشده است.")
            _, detected_type = load_and_detect_private_key(next_pem)

        updated = {
            "env": next_env,
            "api_key_id": next_key_id,
            "private_key_pem": next_pem,
            "paper_bankroll_usd": round(
                max(
                    10.0,
                    float(
                        paper_bankroll_usd
                        if paper_bankroll_usd is not None
                        else existing.get("paper_bankroll_usd", DEFAULT_PAPER_BANKROLL_USD)
                    ),
                ),
                2,
            ),
            "max_order_usd": round(
                max(
                    1.0,
                    float(
                        max_order_usd
                        if max_order_usd is not None
                        else existing.get("max_order_usd", DEFAULT_MAX_ORDER_USD)
                    ),
                ),
                2,
            ),
            "max_daily_exposure_usd": round(
                max(
                    1.0,
                    float(
                        max_daily_exposure_usd
                        if max_daily_exposure_usd is not None
                        else existing.get("max_daily_exposure_usd", DEFAULT_MAX_DAILY_EXPOSURE_USD)
                    ),
                ),
                2,
            ),
            "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        self._write_saved_config_raw(updated)

        balance_test: Optional[Dict[str, Any]] = None
        test_ok = False
        test_message = "تنظیمات ریسک و کیف‌پول کاغذی با موفقیت ذخیره شد."
        if test_connection and next_key_id and next_pem:
            try:
                bal = self.fetch_live_balance()
                balance_test = bal
                test_ok = True
                test_message = (
                    f"اتصال و امضای دیجیتال ({detected_type}) به کالشی ({next_env.upper()}) تایید شد. "
                    f"موجودی نقد: ${bal['balance_dollars']:.2f}"
                )
            except Exception as exc:
                test_ok = False
                test_message = f"کلید ذخیره شد اما تست اتصال به کالشی خطا داد: {exc}"

        return {
            "status": self.get_public_status(),
            "connection_verified": test_ok,
            "balance": balance_test,
            "message": test_message,
        }

    def delete_saved_credentials(self) -> Dict[str, Any]:
        """Remove stored API key & PEM from volume while preserving risk/paper settings."""
        existing = self._load_saved_config_raw()
        if self.auth_file.exists():
            cleaned = {
                "env": existing.get("env", "prod"),
                "api_key_id": "",
                "private_key_pem": "",
                "paper_bankroll_usd": existing.get("paper_bankroll_usd", DEFAULT_PAPER_BANKROLL_USD),
                "max_order_usd": existing.get("max_order_usd", DEFAULT_MAX_ORDER_USD),
                "max_daily_exposure_usd": existing.get(
                    "max_daily_exposure_usd", DEFAULT_MAX_DAILY_EXPOSURE_USD
                ),
                "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            }
            self._write_saved_config_raw(cleaned)
        return self.get_public_status()

    # ---- Low-Level HTTP Dispatch with Fallback & Exact Timestamp Signing ----
    def _request_kalshi(
        self,
        method: str,
        endpoint_path: str,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        authenticated: bool = False,
        env_override: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Execute an HTTP request against Kalshi Trade API v2 with automatic primary -> fallback retry
        on network errors and fresh millisecond signature generation right at dispatch time.
        """
        cfg = self._resolve_credentials_and_settings()
        base_urls = self.get_base_urls(env_override or cfg["env"])
        rel_path = endpoint_path if endpoint_path.startswith("/") else f"/{endpoint_path}"

        if authenticated and not cfg["has_credentials"]:
            raise PermissionError(
                "کلید API کالشی متصل نیست. ابتدا از بخش «تنظیمات حساب Kalshi API» کلید خود را وارد کنید یا از حالت Dry-Run استفاده نمایید."
            )

        last_network_exc: Optional[Exception] = None
        for base in base_urls:
            full_url = f"{base}{rel_path}"
            headers: Dict[str, str] = {"Accept": "application/json"}
            if json_body is not None:
                headers["Content-Type"] = "application/json"

            if authenticated:
                # Generate timestamp_ms strictly at request dispatch time (±30s Kalshi window)
                timestamp_ms = str(int(time.time() * 1000))
                sig_b64, _ = sign_kalshi_request(
                    private_key_obj=cfg["key_obj"],
                    timestamp_ms=timestamp_ms,
                    method=method.upper(),
                    full_url_or_path=full_url,
                )
                headers["KALSHI-ACCESS-KEY"] = cfg["api_key_id"]
                headers["KALSHI-ACCESS-TIMESTAMP"] = timestamp_ms
                headers["KALSHI-ACCESS-SIGNATURE"] = sig_b64

            try:
                resp = self._http.request(
                    method=method.upper(),
                    url=full_url,
                    params=params,
                    json=json_body,
                    headers=headers,
                )
            except httpx.RequestError as exc:
                last_network_exc = exc
                continue

            if resp.status_code in (200, 201):
                if not resp.content:
                    return {}
                return resp.json()

            # Extract clean Kalshi V2 error details without ever echoing headers/keys
            err_detail = f"HTTP {resp.status_code}"
            try:
                err_json = resp.json()
                if isinstance(err_json, dict):
                    code = err_json.get("code") or (err_json.get("error") or {}).get("code")
                    msg = (
                        err_json.get("message")
                        or err_json.get("details")
                        or (err_json.get("error") or {}).get("message")
                        or (err_json.get("error") or {}).get("details")
                    )
                    details_extra = err_json.get("details")
                    parts = [p for p in [code, msg, details_extra if details_extra != msg else None] if p]
                    if parts:
                        err_detail = f"Kalshi API ({resp.status_code}): {' — '.join(str(p) for p in parts)}"
            except Exception:
                body_preview = (resp.text or "").strip()[:240]
                if body_preview:
                    err_detail = f"Kalshi API ({resp.status_code}): {body_preview}"

            if method.upper() == "GET" and resp.status_code in (429, 500, 502, 503, 504) and base != base_urls[-1]:
                last_network_exc = RuntimeError(err_detail)
                continue
            raise RuntimeError(err_detail)

        if isinstance(last_network_exc, RuntimeError):
            raise last_network_exc
        raise ConnectionError(
            f"عدم دسترسی شبکه به سرورهای کالشی ({', '.join(base_urls)}): {last_network_exc}"
        )

    # ---- Public Read-Only Market Board & Orderbook Layer (Works 100% Without API Key) ----
    def _cached_public_get(
        self,
        cache_key: str,
        endpoint_path: str,
        params: Optional[Dict[str, Any]] = None,
        force_refresh: bool = False,
    ) -> Dict[str, Any]:
        now = time.monotonic()
        if not force_refresh:
            with self._lock:
                hit = self._public_cache.get(cache_key)
                if hit and (now - hit[0]) <= self.cache_ttl_sec:
                    return hit[1]
        # Public market board always reads live prod market data unless KALSHI_BASE_URL overrides;
        # on HTTP 429 or transient network errors, fall back to the last valid cached board if available.
        try:
            data = self._request_kalshi(
                method="GET",
                endpoint_path=endpoint_path,
                params=params,
                authenticated=False,
                env_override="prod",
            )
        except Exception:
            with self._lock:
                stale = self._last_good_public_cache.get(cache_key) or self._public_cache.get(cache_key)
                if stale is not None and isinstance(stale[1], dict) and stale[1]:
                    return stale[1]
            raise
        ts_done = time.monotonic()
        with self._lock:
            self._public_cache[cache_key] = (ts_done, data)
            if isinstance(data, dict) and data:
                self._last_good_public_cache[cache_key] = (ts_done, data)
        return data

    @staticmethod
    def _normalize_market_dict(raw_m: Dict[str, Any], series_ticker: str = "") -> Dict[str, Any]:
        """Normalize a Kalshi V2 market object (supporting all dollar-string, fp, best_* and legacy cent fields)."""
        ticker = str(raw_m.get("ticker") or "")
        event_ticker = str(raw_m.get("event_ticker") or "")
        inferred_series = series_ticker or (event_ticker.split("-", 1)[0] if "-" in event_ticker else "")

        yes_bid = parse_kalshi_price_to_cents(
            raw_m,
            "yes_bid_dollars",
            "yes_bid",
            extra_dollars_keys=("best_yes_bid_dollars", "yes_bid_fp"),
            extra_cents_keys=("yes_bid_cents", "best_yes_bid", "best_yes_bid_cents"),
        )
        yes_ask = parse_kalshi_price_to_cents(
            raw_m,
            "yes_ask_dollars",
            "yes_ask",
            extra_dollars_keys=("best_yes_ask_dollars", "yes_ask_fp"),
            extra_cents_keys=("yes_ask_cents", "best_yes_ask", "best_yes_ask_cents"),
        )
        no_bid = parse_kalshi_price_to_cents(
            raw_m,
            "no_bid_dollars",
            "no_bid",
            extra_dollars_keys=("best_no_bid_dollars", "no_bid_fp"),
            extra_cents_keys=("no_bid_cents", "best_no_bid", "best_no_bid_cents"),
        )
        no_ask = parse_kalshi_price_to_cents(
            raw_m,
            "no_ask_dollars",
            "no_ask",
            extra_dollars_keys=("best_no_ask_dollars", "no_ask_fp"),
            extra_cents_keys=("no_ask_cents", "best_no_ask", "best_no_ask_cents"),
        )
        last_price = parse_kalshi_price_to_cents(
            raw_m,
            "last_price_dollars",
            "last_price",
            extra_dollars_keys=("last_price_fp",),
            extra_cents_keys=("last_price_cents",),
        )

        # Derive complementary quotes if only one side was populated (or placeholder 0 / 100)
        if no_ask is None and yes_bid is not None and 0.0 <= yes_bid <= 100.0:
            no_ask = round(100.0 - yes_bid, 2)
        elif (no_ask is not None and (no_ask <= 0.0 or no_ask >= 100.0)) and (
            yes_bid is not None and 1.0 <= yes_bid <= 99.0
        ):
            no_ask = round(100.0 - yes_bid, 2)

        if yes_ask is None and no_bid is not None and 0.0 <= no_bid <= 100.0:
            yes_ask = round(100.0 - no_bid, 2)
        elif (yes_ask is not None and (yes_ask <= 0.0 or yes_ask >= 100.0)) and (
            no_bid is not None and 1.0 <= no_bid <= 99.0
        ):
            yes_ask = round(100.0 - no_bid, 2)

        if (yes_bid is None or yes_bid <= 0.0) and (no_ask is not None and 1.0 <= no_ask <= 99.0):
            yes_bid = round(100.0 - no_ask, 2)
        if (no_bid is None or no_bid <= 0.0) and (yes_ask is not None and 1.0 <= yes_ask <= 99.0):
            no_bid = round(100.0 - yes_ask, 2)

        yes_mid: Optional[float] = None
        if yes_bid is not None and yes_ask is not None and (yes_bid > 0 or yes_ask < 100):
            yes_mid = round((yes_bid + yes_ask) / 2.0, 2)
        elif last_price is not None and last_price > 0:
            yes_mid = last_price

        strike_type = str(raw_m.get("strike_type") or "greater").strip().lower()
        floor_strike: Optional[float] = None
        cap_strike: Optional[float] = None
        if raw_m.get("floor_strike") is not None and str(raw_m.get("floor_strike")) != "":
            try:
                floor_strike = float(raw_m["floor_strike"])
            except (TypeError, ValueError):
                floor_strike = None
        if raw_m.get("cap_strike") is not None and str(raw_m.get("cap_strike")) != "":
            try:
                cap_strike = float(raw_m["cap_strike"])
            except (TypeError, ValueError):
                cap_strike = None

        # Human-readable strike label
        if strike_type == "between" and floor_strike is not None and cap_strike is not None:
            strike_display = f"${floor_strike:,.2f} – ${cap_strike:,.2f}"
            sort_strike = (floor_strike + cap_strike) / 2.0
        elif strike_type in ("less", "less_or_equal"):
            k_ref = cap_strike if cap_strike is not None else (floor_strike or 0.0)
            op_sym = "≤" if strike_type == "less_or_equal" else "<"
            strike_display = f"{op_sym} ${k_ref:,.2f}"
            sort_strike = k_ref
        else:
            k_ref = floor_strike if floor_strike is not None else (cap_strike or 0.0)
            # Note: Kalshi Gold `greater` uses e.g. 3794.99 meaning ">= $3,795.00" (Above $3794.99)
            op_sym = "≥" if strike_type == "greater_or_equal" else ">"
            strike_display = f"{op_sym} ${k_ref:,.2f}"
            sort_strike = k_ref

        ny_date, ny_time = extract_ny_settlement_date_and_time(raw_m, event_ticker=event_ticker)
        status = str(raw_m.get("status") or "").lower()
        volume = parse_fp_number(raw_m, "volume_fp", "volume")
        volume_24h = parse_fp_number(raw_m, "volume_24h_fp", "volume_24h")
        open_interest = parse_fp_number(raw_m, "open_interest_fp", "open_interest")

        # Official Kalshi web market link
        series_slug = inferred_series.lower()
        event_slug = event_ticker.lower()
        kalshi_url = (
            f"https://kalshi.com/markets/{series_slug}/{event_slug}"
            if series_slug and event_slug
            else f"https://kalshi.com/markets/{ticker.lower()}"
        )

        return {
            "ticker": ticker,
            "event_ticker": event_ticker,
            "series_ticker": inferred_series,
            "title": str(raw_m.get("title") or ""),
            "subtitle": str(raw_m.get("subtitle") or ""),
            "yes_sub_title": str(raw_m.get("yes_sub_title") or ""),
            "no_sub_title": str(raw_m.get("no_sub_title") or ""),
            "status": status,
            "is_tradable": status in ("open", "active"),
            "result": str(raw_m.get("result") or ""),
            "expiration_value": str(raw_m.get("expiration_value") or ""),
            "strike_type": strike_type,
            "floor_strike": floor_strike,
            "cap_strike": cap_strike,
            "sort_strike": sort_strike,
            "strike_display": strike_display,
            "settlement_date": ny_date,
            "settlement_time_et": ny_time,
            "close_time": raw_m.get("close_time") or raw_m.get("expected_expiration_time"),
            "yes_bid_cents": yes_bid,
            "yes_ask_cents": yes_ask,
            "yes_mid_cents": yes_mid,
            "no_bid_cents": no_bid,
            "no_ask_cents": no_ask,
            "last_price_cents": last_price,
            "volume": volume,
            "volume_24h": volume_24h,
            "open_interest": open_interest,
            "kalshi_url": kalshi_url,
        }

    @staticmethod
    def _estimate_implied_spot_from_markets(markets: List[Dict[str, Any]]) -> Optional[float]:
        """
        Estimate implied live underlying price from open `greater`/`greater_or_equal` Kalshi strikes
        by finding where YES midpoint crosses 50¢ (linearly interpolating between bracketing strikes).
        """
        pts: List[Tuple[float, float]] = []
        for m in markets:
            if m.get("strike_type") not in ("greater", "greater_or_equal"):
                continue
            fl = m.get("floor_strike")
            yb_raw = m.get("yes_bid_cents")
            ya_raw = m.get("yes_ask_cents")
            if fl is None or (yb_raw is None and ya_raw is None):
                continue
            yb = float(yb_raw) if yb_raw is not None else 0.0
            ya = float(ya_raw) if ya_raw is not None else 100.0
            # Ignore completely empty 0/100 wide quotes without any side quote
            if yb <= 0.0 and ya >= 100.0:
                continue
            mid = (yb + ya) / 2.0
            pts.append((float(fl), mid))

        if not pts:
            return None
        pts.sort(key=lambda x: x[0])

        # Look for adjacent pair crossing 50¢
        for i in range(len(pts) - 1):
            k_lo, p_lo = pts[i]
            k_hi, p_hi = pts[i + 1]
            if p_lo >= 50.0 >= p_hi and p_lo > p_hi:
                frac = (p_lo - 50.0) / (p_lo - p_hi)
                est = k_lo + frac * (k_hi - k_lo)
                return round(est, 2)

        # Fallback: strike whose midpoint is closest to 50¢ (provided 5¢ < mid < 95¢)
        interior = [pt for pt in pts if 5.0 <= pt[1] <= 95.0]
        if interior:
            best = min(interior, key=lambda pt: abs(pt[1] - 50.0))
            return round(best[0], 2)
        return None

    def fetch_orderbook(self, ticker: str, force_refresh: bool = False) -> Dict[str, Any]:
        """Fetch live orderbook depth for `ticker` (`GET /markets/{ticker}/orderbook`)."""
        clean_tkr = (ticker or "").strip()
        if not clean_tkr:
            raise ValueError("تیکر مارکت الزامی است.")
        raw = self._cached_public_get(
            cache_key=f"ob:{clean_tkr}",
            endpoint_path=f"/markets/{clean_tkr}/orderbook",
            force_refresh=force_refresh,
        )
        ob_fp = raw.get("orderbook_fp") or {}
        ob_legacy = raw.get("orderbook") or {}

        def _parse_levels(fp_list: Any, legacy_list: Any) -> List[Dict[str, float]]:
            levels: List[Dict[str, float]] = []
            if isinstance(fp_list, list) and fp_list:
                for entry in fp_list:
                    if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                        try:
                            p_c = round(float(entry[0]) * 100.0, 2)
                            qty = round(float(entry[1]), 2)
                            if qty > 0 and 0.0 < p_c < 100.0:
                                levels.append({"price_cents": p_c, "count": qty})
                        except (TypeError, ValueError):
                            continue
            elif isinstance(legacy_list, list) and legacy_list:
                for entry in legacy_list:
                    if isinstance(entry, (list, tuple)) and len(entry) >= 2:
                        try:
                            p_c = round(float(entry[0]), 2)
                            qty = round(float(entry[1]), 2)
                            if qty > 0 and 0.0 < p_c < 100.0:
                                levels.append({"price_cents": p_c, "count": qty})
                        except (TypeError, ValueError):
                            continue
            # Sort best (highest) bid first
            levels.sort(key=lambda x: x["price_cents"], reverse=True)
            return levels

        yes_bids = _parse_levels(ob_fp.get("yes_dollars"), ob_legacy.get("yes"))
        no_bids = _parse_levels(ob_fp.get("no_dollars"), ob_legacy.get("no"))

        # Implied asks: a resting NO bid at `p` is an executable YES ask at `100 - p` (lowest ask first)
        yes_asks = sorted(
            [{"price_cents": round(100.0 - lv["price_cents"], 2), "count": lv["count"]} for lv in no_bids],
            key=lambda x: x["price_cents"],
        )
        no_asks = sorted(
            [{"price_cents": round(100.0 - lv["price_cents"], 2), "count": lv["count"]} for lv in yes_bids],
            key=lambda x: x["price_cents"],
        )

        return {
            "ticker": clean_tkr,
            "best_yes_bid_cents": yes_bids[0]["price_cents"] if yes_bids else None,
            "best_yes_ask_cents": yes_asks[0]["price_cents"] if yes_asks else None,
            "best_no_bid_cents": no_bids[0]["price_cents"] if no_bids else None,
            "best_no_ask_cents": no_asks[0]["price_cents"] if no_asks else None,
            "yes_bids": yes_bids[:8],
            "yes_asks": yes_asks[:8],
            "no_bids": no_bids[:8],
            "no_asks": no_asks[:8],
            "total_yes_bid_depth": round(sum(x["count"] for x in yes_bids), 2),
            "total_no_bid_depth": round(sum(x["count"] for x in no_bids), 2),
        }

    @staticmethod
    def is_weekly_contract_allowed_in_daily_mode(
        target_date: str,
        event_settlement_date: Optional[str],
        now_utc: Optional[datetime.datetime] = None,
    ) -> Tuple[bool, float]:
        """
        Enforce strict 24-hour horizon guard when `timeframe == 'daily'`:
          1. Mon–Thu target dates (`weekday != 4`) NEVER match `KXGOLDW` weekly contracts.
          2. Friday target dates (`weekday == 4`) may match Friday's `KXGOLDW` contract ONLY inside
             its final 24h window (after Thursday 17:00 ET / `hours_to_settlement <= 28.0`).
        Returns `(allowed, hours_to_settlement)`.
        """
        settle_iso = (event_settlement_date or target_date or "").strip()
        try:
            t_dt = datetime.date.fromisoformat((target_date or "").strip())
            s_dt = datetime.date.fromisoformat(settle_iso)
        except ValueError:
            return False, 999.0

        settle_ny = datetime.datetime(s_dt.year, s_dt.month, s_dt.day, 17, 0, 0, tzinfo=NY_TZ)
        ref_now_ny = (now_utc or datetime.datetime.now(datetime.timezone.utc)).astimezone(NY_TZ)
        hours_remaining = round((settle_ny - ref_now_ny).total_seconds() / 3600.0, 2)

        # Mon..Thu target dates or mismatched settlement dates can NEVER use KXGOLDW in daily mode
        if t_dt.weekday() != 4 or s_dt.weekday() != 4 or t_dt != s_dt:
            return False, hours_remaining

        thursday_17_ny = settle_ny - datetime.timedelta(hours=24)
        allowed = (ref_now_ny >= thursday_17_ny) or (hours_remaining <= 28.0)
        return bool(allowed), hours_remaining

    def fetch_and_match_markets(
        self,
        target_date: str,
        kalshi_targets: Dict[str, Any],
        daily_series: str = "KXGOLDD",
        weekly_series: str = "KXGOLDW",
        selected_event_ticker: Optional[str] = None,
        execution_mode: str = "dry_run",
        live_balance_usd: Optional[float] = None,
        force_refresh: bool = False,
        timeframe: str = "daily",
        recompute_targets_fn: Optional[Any] = None,
        now_utc: Optional[datetime.datetime] = None,
        consensus_sizing: Optional[Dict[str, Any]] = None,
        consensus_sizing_enabled: bool = True,
        max_order_usd_override: Optional[float] = None,
        min_net_edge_cents: float = 0.0,
        anchor_daily_pending_to_spot: bool = False,
    ) -> Dict[str, Any]:
        """
        Fetch live Kalshi markets for `[daily_series, weekly_series]`, enforce strict `timeframe`
        horizon isolation (`daily` <-> `KXGOLDD` + final-24h Friday `KXGOLDW`; `weekly` <-> `KXGOLDW`),
        apply daily stale-sheet `implied_spot_price` `$P_0$` fix while preserving weekly `Week_Open_Price`,
        evaluate exact Excel twin probabilities (`Date < Target`, `N = N_UP + N_DOWN`), and build the
        Consensus-Scaled Quarter-Kelly & Dynamic Barbell Strike Recommendation.
        """
        tf = "weekly" if str(timeframe or "daily").strip().lower() == "weekly" else "daily"
        d_series = (daily_series or "KXGOLDD").strip().upper()
        w_series = (weekly_series or "KXGOLDW").strip().upper()

        cfg = self._resolve_credentials_and_settings()
        eff_max_order_usd = (
            round(float(max_order_usd_override), 2)
            if (max_order_usd_override is not None and float(max_order_usd_override) > 0)
            else cfg["max_order_usd"]
        )
        series_list = [s for s in ([w_series, d_series] if tf == "weekly" else [d_series, w_series]) if s]
        seen_s = set()
        unique_series: List[str] = []
        for s in series_list:
            if s not in seen_s:
                seen_s.add(s)
                unique_series.append(s)

        open_events_map: Dict[str, Dict[str, Any]] = {}
        recent_events_by_date: Dict[str, List[Dict[str, Any]]] = {}
        open_markets_by_event: Dict[str, List[Dict[str, Any]]] = {}
        board_error: Optional[str] = None

        try:
            for s_tkr in unique_series:
                # 1) Fetch currently open markets for this series (`GET /markets?series_ticker=...&status=open&limit=200`)
                open_res = self._cached_public_get(
                    cache_key=f"mkts_open:{s_tkr}",
                    endpoint_path="/markets",
                    params={"series_ticker": s_tkr, "status": "open", "limit": 200},
                    force_refresh=force_refresh,
                )
                for raw_m in open_res.get("markets") or []:
                    nm = self._normalize_market_dict(raw_m, series_ticker=s_tkr)
                    ev_tkr = nm["event_ticker"]
                    if not ev_tkr:
                        continue
                    open_markets_by_event.setdefault(ev_tkr, []).append(nm)
                    if ev_tkr not in open_events_map:
                        open_events_map[ev_tkr] = {
                            "event_ticker": ev_tkr,
                            "series_ticker": s_tkr,
                            "title": nm["title"].split("?")[0] + "?" if nm["title"] else ev_tkr,
                            "settlement_date": nm["settlement_date"],
                            "settlement_time_et": nm["settlement_time_et"],
                            "status": "open",
                            "markets_count": 0,
                        }
                    open_events_map[ev_tkr]["markets_count"] += 1

                # 2) Fetch recent events (`GET /events?series_ticker=...&limit=25`) to match recent dates & titles
                try:
                    ev_res = self._cached_public_get(
                        cache_key=f"events:{s_tkr}",
                        endpoint_path="/events",
                        params={"series_ticker": s_tkr, "limit": 25},
                        force_refresh=force_refresh,
                    )
                    for ev in ev_res.get("events") or []:
                        ev_tkr = str(ev.get("event_ticker") or "")
                        if not ev_tkr:
                            continue
                        ny_d, ny_t = extract_ny_settlement_date_and_time(ev, event_ticker=ev_tkr)
                        ev_info = {
                            "event_ticker": ev_tkr,
                            "series_ticker": s_tkr,
                            "title": str(ev.get("title") or ev_tkr),
                            "sub_title": str(ev.get("sub_title") or ""),
                            "settlement_date": ny_d,
                            "settlement_time_et": ny_t,
                            "is_open": ev_tkr in open_events_map,
                        }
                        if ev_tkr in open_events_map:
                            open_events_map[ev_tkr]["title"] = ev_info["title"]
                            open_events_map[ev_tkr]["sub_title"] = ev_info["sub_title"]
                            if ny_d:
                                open_events_map[ev_tkr]["settlement_date"] = ny_d
                            if ny_t:
                                open_events_map[ev_tkr]["settlement_time_et"] = ny_t
                        if ny_d:
                            recent_events_by_date.setdefault(ny_d, []).append(ev_info)
                except Exception as ev_exc:
                    if not open_events_map:
                        raise ev_exc
        except Exception as exc:
            if not open_events_map:
                board_error = str(exc)

        all_open_events = sorted(
            open_events_map.values(),
            key=lambda e: (e.get("settlement_date") or "9999-99-99", e["event_ticker"]),
        )

        # Annotate open events with horizon metadata and filter visible open_events per timeframe
        open_events: List[Dict[str, Any]] = []
        for oe in all_open_events:
            oe_copy = dict(oe)
            if tf == "weekly":
                if oe_copy.get("series_ticker") == w_series:
                    oe_copy["requires_weekly_mode"] = False
                    open_events.append(oe_copy)
            else:
                if oe_copy.get("series_ticker") == w_series:
                    ev_sd = oe_copy.get("settlement_date")
                    ok_24h, hrs_rem = self.is_weekly_contract_allowed_in_daily_mode(
                        ev_sd or target_date, ev_sd, now_utc=now_utc
                    )
                    oe_copy["requires_weekly_mode"] = not ok_24h
                    oe_copy["hours_to_settlement"] = hrs_rem
                else:
                    oe_copy["requires_weekly_mode"] = False
                open_events.append(oe_copy)

        # Decide which Kalshi event to load while enforcing strict DAILY vs WEEKLY horizon rules
        chosen_event_ticker: Optional[str] = None
        market_board_status = "offline" if board_error else "unlisted_pending"
        matched_target_date_exact = False
        blocked_weekly_event: Optional[Dict[str, Any]] = None
        blocked_hours_remaining: Optional[float] = None

        if selected_event_ticker and selected_event_ticker.strip() and not board_error:
            req_tkr = selected_event_ticker.strip().upper()
            req_series = req_tkr.split("-", 1)[0] if "-" in req_tkr else ""
            if tf == "weekly" and req_series and req_series != w_series:
                # Ignore daily event ticker when in weekly mode; fall through to weekly auto-match
                req_tkr = ""

            if req_tkr:
                if tf == "daily" and req_series == w_series:
                    known_oe = open_events_map.get(req_tkr)
                    sel_sd = (
                        (known_oe or {}).get("settlement_date")
                        or extract_ny_settlement_date_and_time({}, event_ticker=req_tkr)[0]
                        or target_date
                    )
                    # Check both: (1) is this event inside final 24h window AND (2) is target_date that Friday?
                    ok_24h, hrs_rem = self.is_weekly_contract_allowed_in_daily_mode(
                        target_date, sel_sd, now_utc=now_utc
                    )
                    if not ok_24h:
                        market_board_status = "horizon_mismatch_use_weekly"
                        blocked_hours_remaining = hrs_rem
                        blocked_weekly_event = dict(known_oe) if known_oe else {
                            "event_ticker": req_tkr,
                            "series_ticker": w_series,
                            "settlement_date": sel_sd,
                            "hours_to_settlement": hrs_rem,
                        }
                    else:
                        chosen_event_ticker = req_tkr
                        matched_target_date_exact = sel_sd == target_date
                        market_board_status = "open_matched" if req_tkr in open_events_map else "selected_event"
                else:
                    chosen_event_ticker = req_tkr
                    matched_target_date_exact = any(
                        e["event_ticker"] == chosen_event_ticker and e.get("settlement_date") == target_date
                        for e in open_events
                    )
                    market_board_status = (
                        "open_matched"
                        if chosen_event_ticker in open_events_map
                        else "selected_event"
                    )

        if chosen_event_ticker is None and market_board_status != "horizon_mismatch_use_weekly" and not board_error:
            date_cands = list(recent_events_by_date.get(target_date) or [])
            for oe in all_open_events:
                if oe.get("settlement_date") == target_date and not any(
                    c["event_ticker"] == oe["event_ticker"] for c in date_cands
                ):
                    date_cands.append({**oe, "is_open": True})

            if tf == "weekly":
                # WEEKLY mode connects EXCLUSIVELY to `weekly_series` (KXGOLDW)
                weekly_cands = [c for c in date_cands if c.get("series_ticker") == w_series]
                if weekly_cands:
                    weekly_cands.sort(key=lambda c: (0 if c.get("is_open") else 1, c["event_ticker"]))
                    chosen_event_ticker = weekly_cands[0]["event_ticker"]
                    matched_target_date_exact = True
                    market_board_status = "open_matched" if weekly_cands[0].get("is_open") else "settled_matched"
                else:
                    market_board_status = "unlisted_pending"
            else:
                # DAILY mode: Mon–Thu match ONLY `daily_series` (KXGOLDD);
                # Friday may match `weekly_series` (KXGOLDW) ONLY inside final 24h window (<= 28h to Fri 17:00 ET).
                daily_cands = [c for c in date_cands if c.get("series_ticker") == d_series]
                weekly_cands_on_date = [c for c in date_cands if c.get("series_ticker") == w_series]

                if daily_cands:
                    daily_cands.sort(key=lambda c: (0 if c.get("is_open") else 1, c["event_ticker"]))
                    chosen_event_ticker = daily_cands[0]["event_ticker"]
                    matched_target_date_exact = True
                    market_board_status = "open_matched" if daily_cands[0].get("is_open") else "settled_matched"
                elif weekly_cands_on_date:
                    weekly_cands_on_date.sort(key=lambda c: (0 if c.get("is_open") else 1, c["event_ticker"]))
                    cand_w = weekly_cands_on_date[0]
                    ok_24h, hrs_rem = self.is_weekly_contract_allowed_in_daily_mode(
                        target_date, cand_w.get("settlement_date") or target_date, now_utc=now_utc
                    )
                    if ok_24h:
                        chosen_event_ticker = cand_w["event_ticker"]
                        matched_target_date_exact = True
                        market_board_status = "open_matched" if cand_w.get("is_open") else "settled_matched"
                    else:
                        market_board_status = "horizon_mismatch_use_weekly"
                        blocked_hours_remaining = hrs_rem
                        blocked_weekly_event = cand_w
                else:
                    # Check if target_date is Mon..Thu inside an active multi-day KXGOLDW week with no KXGOLDD listed
                    try:
                        t_dt = datetime.date.fromisoformat(target_date)
                        fri_dt = t_dt + datetime.timedelta(days=(4 - t_dt.weekday())) if t_dt.weekday() < 4 else None
                    except ValueError:
                        fri_dt = None
                    same_week_open_w = (
                        next(
                            (
                                oe
                                for oe in all_open_events
                                if oe.get("series_ticker") == w_series
                                and oe.get("settlement_date") == fri_dt.isoformat()
                            ),
                            None,
                        )
                        if fri_dt is not None
                        else None
                    )
                    any_open_daily = any(oe.get("series_ticker") == d_series for oe in all_open_events)
                    if same_week_open_w and not any_open_daily:
                        _, hrs_rem = self.is_weekly_contract_allowed_in_daily_mode(
                            target_date, same_week_open_w.get("settlement_date"), now_utc=now_utc
                        )
                        market_board_status = "horizon_mismatch_use_weekly"
                        blocked_hours_remaining = hrs_rem
                        blocked_weekly_event = same_week_open_w
                    else:
                        market_board_status = "unlisted_pending"

        # Fetch full markets for chosen_event_ticker (`GET /events/{event_ticker}`) if not already in open_markets_by_event
        active_event_meta: Optional[Dict[str, Any]] = None
        raw_norm_markets: List[Dict[str, Any]] = []

        if chosen_event_ticker and not board_error:
            try:
                ev_detail = self._cached_public_get(
                    cache_key=f"event_detail:{chosen_event_ticker}",
                    endpoint_path=f"/events/{chosen_event_ticker}",
                    force_refresh=force_refresh,
                )
                ev_obj = ev_detail.get("event") or {}
                s_tkr = str(
                    ev_obj.get("series_ticker")
                    or (chosen_event_ticker.split("-", 1)[0] if "-" in chosen_event_ticker else "")
                )
                ny_d, ny_t = extract_ny_settlement_date_and_time(ev_obj, event_ticker=chosen_event_ticker)
                embedded_mkts = ev_detail.get("markets") or ev_obj.get("markets") or []
                if embedded_mkts:
                    raw_norm_markets = [
                        self._normalize_market_dict(m, series_ticker=s_tkr) for m in embedded_mkts
                    ]
                    if chosen_event_ticker in open_markets_by_event:
                        open_by_tkr = {
                            om["ticker"]: om for om in open_markets_by_event[chosen_event_ticker]
                        }
                        for nm_item in raw_norm_markets:
                            om_match = open_by_tkr.get(nm_item["ticker"])
                            if om_match is not None:
                                for qk in (
                                    "yes_bid_cents",
                                    "yes_ask_cents",
                                    "no_bid_cents",
                                    "no_ask_cents",
                                    "yes_mid_cents",
                                    "last_price_cents",
                                ):
                                    cur_q = nm_item.get(qk)
                                    alt_q = om_match.get(qk)
                                    if (cur_q is None or cur_q <= 0.0 or cur_q >= 100.0) and (
                                        alt_q is not None and 1.0 <= float(alt_q) <= 99.0
                                    ):
                                        nm_item[qk] = alt_q
                elif chosen_event_ticker in open_markets_by_event:
                    raw_norm_markets = list(open_markets_by_event[chosen_event_ticker])
                else:
                    m_res = self._cached_public_get(
                        cache_key=f"mkts_by_ev:{chosen_event_ticker}",
                        endpoint_path="/markets",
                        params={"event_ticker": chosen_event_ticker, "limit": 200},
                        force_refresh=force_refresh,
                    )
                    raw_norm_markets = [
                        self._normalize_market_dict(m, series_ticker=s_tkr)
                        for m in (m_res.get("markets") or [])
                    ]

                any_open = any(m["is_tradable"] for m in raw_norm_markets)
                if market_board_status == "selected_event":
                    market_board_status = "open_selected" if any_open else "settled_selected"
                elif market_board_status == "open_matched" and not any_open:
                    market_board_status = "settled_matched"

                active_event_meta = {
                    "event_ticker": chosen_event_ticker,
                    "series_ticker": s_tkr,
                    "title": str(ev_obj.get("title") or chosen_event_ticker),
                    "sub_title": str(ev_obj.get("sub_title") or ""),
                    "settlement_date": ny_d,
                    "settlement_time_et": ny_t,
                    "is_open": any_open,
                    "matched_target_date": matched_target_date_exact,
                    "markets_count": len(raw_norm_markets),
                    "kalshi_url": f"https://kalshi.com/markets/{s_tkr.lower()}/{chosen_event_ticker.lower()}",
                }
            except Exception as exc:
                fallback_open = open_markets_by_event.get(chosen_event_ticker) or []
                if fallback_open:
                    raw_norm_markets = list(fallback_open)
                    oe_meta = open_events_map.get(chosen_event_ticker) or {}
                    s_tkr = str(
                        oe_meta.get("series_ticker")
                        or (chosen_event_ticker.split("-", 1)[0] if "-" in chosen_event_ticker else "")
                    )
                    ny_d, ny_t = extract_ny_settlement_date_and_time({}, event_ticker=chosen_event_ticker)
                    any_open = any(m["is_tradable"] for m in raw_norm_markets)
                    active_event_meta = {
                        "event_ticker": chosen_event_ticker,
                        "series_ticker": s_tkr,
                        "title": str(oe_meta.get("title") or chosen_event_ticker),
                        "sub_title": str(oe_meta.get("sub_title") or ""),
                        "settlement_date": oe_meta.get("settlement_date") or ny_d,
                        "settlement_time_et": oe_meta.get("settlement_time_et") or ny_t,
                        "is_open": any_open,
                        "matched_target_date": matched_target_date_exact,
                        "markets_count": len(raw_norm_markets),
                        "kalshi_url": f"https://kalshi.com/markets/{s_tkr.lower()}/{chosen_event_ticker.lower()}",
                    }
                else:
                    board_error = str(exc)
                    market_board_status = "offline"

        # Compute implied live spot from chosen open event, OR from the nearest open event on Kalshi!
        implied_spot_price = self._estimate_implied_spot_from_markets(
            [m for m in raw_norm_markets if m.get("is_tradable")]
        )
        implied_spot_event = chosen_event_ticker if implied_spot_price is not None else None
        if implied_spot_price is None and all_open_events:
            for cand_oe in all_open_events:
                cand_ev = cand_oe["event_ticker"]
                cand_mkts = open_markets_by_event.get(cand_ev) or []
                est = self._estimate_implied_spot_from_markets(cand_mkts)
                if est is not None:
                    implied_spot_price = est
                    implied_spot_event = cand_ev
                    break

        # Auto-reanchor `$P_0$` when appropriate:
        #   - DAILY mode: if PENDING target has stale Excel sheet (>= 2 trading days behind, or AutoPilot live pending day)
        #     and no user override, re-anchor `$P_0$` to `implied_spot_price` (`base_price_source = 'kalshi_implied_spot'`).
        #   - WEEKLY mode: NEVER overwrite known `Week_Open_Price` (`base_price_source == 'week_open'`);
        #     only unstarted future `PENDING` weeks without `Week_Open_Price` re-anchor to `implied_spot_price`.
        reanchored_to_implied_spot = False
        if (
            implied_spot_price is not None
            and implied_spot_price > 0
            and recompute_targets_fn is not None
            and kalshi_targets.get("base_price_source") == "latest_settled_close"
            and kalshi_targets.get("actual_dir") == "PENDING"
        ):
            if tf == "daily" and (
                int(kalshi_targets.get("stale_trading_days_gap") or 0) >= 2
                or (anchor_daily_pending_to_spot and kalshi_targets.get("actual_open_price") is None)
            ):
                kalshi_targets = recompute_targets_fn(implied_spot_price)
                reanchored_to_implied_spot = True
            elif tf == "weekly" and kalshi_targets.get("actual_open_price") is None:
                kalshi_targets = recompute_targets_fn(implied_spot_price)
                reanchored_to_implied_spot = True

        # Extract leak-free Excel twins (`Date < Target`) & scaling mode from `kalshi_targets`
        scaling_mode = str(kalshi_targets.get("scaling_mode") or "pct").lower()
        twins = kalshi_targets.get("twins") or []
        proj_key = "projected_close_dollar" if scaling_mode == "dollar" else "projected_close_pct"
        projected_closes: List[float] = [
            float(tw[proj_key])
            for tw in twins
            if tw.get(proj_key) is not None and not math.isnan(float(tw[proj_key]))
        ]
        n_twins = len(projected_closes)
        predicted_dir = str(kalshi_targets.get("predicted_dir") or "UP").upper()
        recommended_side = "NO" if predicted_dir == "DOWN" else "YES"

        # Determine active bankroll & remaining daily exposure for contract sizing
        is_live_mode = str(execution_mode).lower() == "live" and cfg["has_credentials"]
        if is_live_mode and live_balance_usd is not None and live_balance_usd > 0:
            active_bankroll = float(live_balance_usd)
        else:
            paper_sum = self._compute_paper_summary(cfg["paper_bankroll_usd"])
            active_bankroll = paper_sum["available_cash_usd"]

        today_exposure = self._compute_today_exposure_usd(mode="live" if is_live_mode else "dry_run")
        remaining_daily_exp = max(0.0, cfg["max_daily_exposure_usd"] - today_exposure)

        # Resolve active Consensus-Scaled Quarter-Kelly & Dynamic Barbell Split metadata
        raw_cs = consensus_sizing or kalshi_targets.get("consensus_sizing") or {}
        cs_enabled = bool(consensus_sizing_enabled)
        raw_tier = str(raw_cs.get("tier") or "FULL").upper()
        raw_mult_val = float(raw_cs.get("raw_multiplier") if raw_cs.get("raw_multiplier") is not None else 1.0)
        raw_anchor_w = int(
            raw_cs.get("raw_anchor_weight_pct")
            if raw_cs.get("raw_anchor_weight_pct") is not None
            else 70
        )
        raw_sniper_w = int(
            raw_cs.get("raw_sniper_weight_pct")
            if raw_cs.get("raw_sniper_weight_pct") is not None
            else 30
        )
        eff_mult = round(raw_mult_val if cs_enabled else 1.0, 2)
        eff_anchor_w = raw_anchor_w if cs_enabled else 70
        eff_sniper_w = raw_sniper_w if cs_enabled else 30
        eff_split_lbl = f"{eff_anchor_w}/{eff_sniper_w}"

        base_badge = str(
            raw_cs.get("badge_text")
            or "توافق کامل ★ · سایز ۱۰۰٪ (1.00x) · باربل ۷۰/۳۰"
        )
        eff_cs: Dict[str, Any] = {
            **raw_cs,
            "enabled": cs_enabled,
            "consensus_sizing_enabled": cs_enabled,
            "tier": raw_tier,
            "predicted_dir": predicted_dir,
            "raw_multiplier": round(raw_mult_val, 2),
            "effective_multiplier": eff_mult,
            "multiplier": eff_mult,
            "raw_anchor_weight_pct": raw_anchor_w,
            "raw_sniper_weight_pct": raw_sniper_w,
            "anchor_weight_pct": eff_anchor_w,
            "sniper_weight_pct": eff_sniper_w,
            "raw_barbell_split_label": f"{raw_anchor_w}/{raw_sniper_w}",
            "barbell_split_label": eff_split_lbl,
            "badge_text": base_badge,
            "effective_badge_text": (
                base_badge
                if cs_enabled
                else f"ضریب هوشمند غیرفعال · سایز ۱۰۰٪ (1.00x) · باربل ۷۰/۳۰ [وضعیت توافق: {raw_tier}]"
            ),
        }

        # Evaluate every real Kalshi market against the Excel twin distribution
        tp1_price = (kalshi_targets.get("tp1") or {}).get("price")
        tp2_price = (kalshi_targets.get("tp2") or {}).get("price")
        tp3_price = (kalshi_targets.get("tp3") or {}).get("price")
        base_price = float(kalshi_targets.get("base_price") or 0.0)
        base_price_source = str(kalshi_targets.get("base_price_source") or "latest_settled_close")

        enriched_markets: List[Dict[str, Any]] = []
        raw_norm_markets.sort(key=lambda m: m.get("sort_strike") or 0.0)

        for m in raw_norm_markets:
            yes_wins, no_wins, fair_yes_prob, fair_no_prob = evaluate_strike_on_twins(
                strike_type=m["strike_type"],
                floor_strike=m["floor_strike"],
                cap_strike=m["cap_strike"],
                projected_closes=projected_closes,
            )
            fair_yes_cents = round(fair_yes_prob * 100.0, 2)
            fair_no_cents = round(fair_no_prob * 100.0, 2)

            yes_eval = compute_recommended_contracts(
                fair_prob=fair_yes_prob,
                price_cents=m["yes_ask_cents"],
                bankroll_usd=active_bankroll,
                max_order_usd=eff_max_order_usd,
                remaining_daily_exposure_usd=remaining_daily_exp,
                is_maker=False,
                sizing_multiplier=eff_mult,
            )
            no_eval = compute_recommended_contracts(
                fair_prob=fair_no_prob,
                price_cents=m["no_ask_cents"],
                bankroll_usd=active_bankroll,
                max_order_usd=eff_max_order_usd,
                remaining_daily_exposure_usd=remaining_daily_exp,
                is_maker=False,
                sizing_multiplier=eff_mult,
            )

            # Proximity tags to P0 / TP1 / TP2 / TP3
            k_val = float(m["sort_strike"] or 0.0)
            tags: List[str] = []
            tol_tag = 12.0 if base_price >= 500 else max(1.0, base_price * 0.004)
            if base_price > 0 and abs(k_val - base_price) <= tol_tag:
                tags.append("P0")
            if tp1_price is not None and abs(k_val - float(tp1_price)) <= tol_tag:
                tags.append("TP1")
            if tp2_price is not None and abs(k_val - float(tp2_price)) <= tol_tag:
                tags.append("TP2")
            if tp3_price is not None and abs(k_val - float(tp3_price)) <= tol_tag:
                tags.append("TP3")

            sig_eval = yes_eval if recommended_side == "YES" else no_eval
            sig_fair_cents = fair_yes_cents if recommended_side == "YES" else fair_no_cents

            enriched_markets.append(
                {
                    **m,
                    "total_twins": n_twins,
                    "yes_win_count": yes_wins,
                    "no_win_count": no_wins,
                    "fair_yes_prob": round(fair_yes_prob, 6),
                    "fair_no_prob": round(fair_no_prob, 6),
                    "fair_yes_cents": fair_yes_cents,
                    "fair_no_cents": fair_no_cents,
                    "fair_value_cents": sig_fair_cents,
                    "net_edge_cents": sig_eval["net_edge_cents"],
                    "raw_quarter_kelly_pct": sig_eval["raw_quarter_kelly_pct"],
                    "adjusted_quarter_kelly_pct": sig_eval["adjusted_quarter_kelly_pct"],
                    "raw_recommended_contracts": sig_eval["raw_recommended_contracts"],
                    "recommended_contracts": sig_eval["recommended_contracts"],
                    "sizing_multiplier": eff_mult,
                    "yes_metrics": yes_eval,
                    "no_metrics": no_eval,
                    "signal_side": recommended_side,
                    "signal_metrics": sig_eval,
                    "tags": tags,
                }
            )

        min_edge_thresh = float(min_net_edge_cents or 0.0)
        markets_for_barbell = (
            [
                m
                for m in enriched_markets
                if (m.get("signal_metrics", {}).get("net_edge_cents") is not None)
                and float(m["signal_metrics"]["net_edge_cents"]) >= min_edge_thresh
            ]
            if min_edge_thresh > 0.0
            else enriched_markets
        )

        barbell_plan = self._select_barbell_pair(
            markets=markets_for_barbell,
            predicted_dir=predicted_dir,
            tp1_price=tp1_price,
            tp3_price=tp3_price,
            bankroll_usd=active_bankroll,
            max_order_usd=eff_max_order_usd,
            remaining_daily_exposure_usd=remaining_daily_exp,
            consensus_sizing=eff_cs,
        )

        blocked_tkr_lbl = (blocked_weekly_event or {}).get("event_ticker") or w_series
        hrs_txt = f" ({blocked_hours_remaining:.0f} ساعت مانده به تسویه جمعه ۱۷:۰۰)" if blocked_hours_remaining else ""
        unit_lbl = "هفته" if tf == "weekly" else "روز"
        status_messages = {
            "open_matched": f"تابلوی زنده کالشی ({chosen_event_ticker}) برای {unit_lbl} هدف {target_date} باز و آماده معامله است.",
            "open_selected": f"تابلوی زنده رویداد انتخابی {chosen_event_ticker} باز و فعال است.",
            "settled_matched": f"رویداد کالشی {unit_lbl} {target_date} ({chosen_event_ticker}) تسویه شده است. برای معامله زنده می‌توانید به تابلوی باز فعلی سوییچ کنید.",
            "settled_selected": f"رویداد انتخابی {chosen_event_ticker} تسویه/بسته شده است.",
            "horizon_mismatch_use_weekly": (
                f"قرارداد هفتگی {blocked_tkr_lbl}{hrs_txt} دارای افق چندروزه است و در «حالت روزانه (DAILY — افق ۲۴ ساعته)» "
                f"مطلقاً بازده ۱ روزه روی آن اعمال نمی‌شود. برای معامله دقیق با همزادهای هفتگی، روی دکمه «سوییچ به حالت هفتگی (WEEKLY)» کلیک کنید."
            ),
            "unlisted_pending": (
                f"برای {unit_lbl} {target_date} هنوز رویداد مستقیمی در سری {w_series if tf == 'weekly' else d_series} باز نشده است؛ "
                f"می‌توانید از نردبان شبیه‌ساز اکسل استفاده کنید یا به تابلوی باز فعلی کالشی سوییچ نمایید."
            ),
            "offline": f"عدم دسترسی موقت به تابلوی عمومی کالشی ({board_error})؛ نردبان شبیه‌ساز اکسل کاملاً فعال است.",
        }

        return {
            "timeframe": tf,
            "target_date": target_date,
            "daily_series": d_series,
            "weekly_series": w_series,
            "market_board_status": market_board_status,
            "market_board_message": status_messages.get(market_board_status, ""),
            "suggest_switch_timeframe": "weekly" if market_board_status == "horizon_mismatch_use_weekly" else None,
            "blocked_weekly_event": blocked_weekly_event,
            "board_error": board_error,
            "active_event": active_event_meta,
            "open_events": open_events,
            "implied_spot_price": implied_spot_price,
            "implied_spot_event": implied_spot_event,
            "reanchored_to_implied_spot": reanchored_to_implied_spot,
            "predicted_dir": predicted_dir,
            "recommended_side": recommended_side,
            "scaling_mode": scaling_mode,
            "base_price": base_price,
            "base_price_source": base_price_source,
            "updated_kalshi_targets": kalshi_targets if reanchored_to_implied_spot else None,
            "total_twins": n_twins,
            "up_twins": int(kalshi_targets.get("up_twins") or 0),
            "down_twins": int(kalshi_targets.get("down_twins") or 0),
            "consensus_sizing_enabled": cs_enabled,
            "consensus_sizing": eff_cs,
            "sizing_context": {
                "mode": "live" if is_live_mode else "dry_run",
                "bankroll_usd": round(active_bankroll, 2),
                "max_order_usd": eff_max_order_usd,
                "effective_max_order_usd": round(eff_max_order_usd * eff_mult, 2),
                "sizing_multiplier": eff_mult,
                "barbell_split_label": eff_split_lbl,
                "max_daily_exposure_usd": cfg["max_daily_exposure_usd"],
                "today_exposure_usd": round(today_exposure, 2),
                "remaining_daily_exposure_usd": round(remaining_daily_exp, 2),
            },
            "markets": enriched_markets,
            "barbell_recommendation": barbell_plan,
            "fetched_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }

    @staticmethod
    def _select_barbell_pair(
        markets: List[Dict[str, Any]],
        predicted_dir: str,
        tp1_price: Optional[float],
        tp3_price: Optional[float],
        bankroll_usd: float,
        max_order_usd: float,
        remaining_daily_exposure_usd: float,
        consensus_sizing: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """
        Consensus-Scaled Dynamic Barbell Strike Selector on real open Kalshi markets in `predicted_dir`
        (`YES` for `UP`, `NO` for `DOWN`) strictly requiring `net_edge_cents > 0`:
          - FULL       (1.00x): 70% Anchor (TP1) / 30% Sniper (TP3)
          - STRONG     (0.80x): 80% Anchor (TP1) / 20% Sniper (TP3)
          - CAUTIOUS   (0.50x): 85% Anchor (TP1) / 15% Sniper (TP3)
          - CONTRARIAN (0.25x): 100% Anchor (TP1) / 0% Sniper (0 Sniper contracts; defensive Anchor-only)
        """
        fa_digits = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")

        def _fa_pct(val: int) -> str:
            return f"{str(int(val)).translate(fa_digits)}٪"

        cs = consensus_sizing or {}
        eff_mult = float(cs.get("effective_multiplier") if cs.get("effective_multiplier") is not None else 1.0)
        eff_mult = max(0.0, min(1.0, eff_mult))
        target_anchor_pct = int(cs.get("anchor_weight_pct") if cs.get("anchor_weight_pct") is not None else 70)
        target_sniper_pct = int(cs.get("sniper_weight_pct") if cs.get("sniper_weight_pct") is not None else 30)
        split_label = f"{target_anchor_pct}/{target_sniper_pct}"

        side = "NO" if predicted_dir == "DOWN" else "YES"
        pos_candidates: List[Dict[str, Any]] = []

        for m in markets:
            if not m.get("is_tradable"):
                continue
            met = m["yes_metrics"] if side == "YES" else m["no_metrics"]
            fair_p = m["fair_yes_prob"] if side == "YES" else m["fair_no_prob"]
            fair_c = m["fair_yes_cents"] if side == "YES" else m["fair_no_cents"]
            ask_c = met.get("price_cents")
            net_e = met.get("net_edge_cents")
            if (
                met.get("valid_price")
                and ask_c is not None
                and 1.0 <= ask_c <= 99.0
                and net_e is not None
                and net_e > 0.0
            ):
                pos_candidates.append(
                    {
                        "market": m,
                        "metrics": met,
                        "fair_prob": fair_p,
                        "fair_cents": fair_c,
                        "ask_cents": float(ask_c),
                        "net_edge_cents": float(net_e),
                    }
                )

        if not pos_candidates:
            return {
                "available": False,
                "side": side,
                "reason": "در حال حاضر هیچ استرایک بازی با برتری خالص مثبت (+Net Edge پس از کارمزد) در این رویداد یافت نشد.",
                "anchor_weight_pct": target_anchor_pct,
                "sniper_weight_pct": target_sniper_pct,
                "split_label": split_label,
                "sizing_multiplier": round(eff_mult, 2),
                "raw_budget_usd": 0.0,
                "recommended_budget_usd": 0.0,
                "anchor_contracts": 0,
                "sniper_contracts": 0,
                "consensus_sizing": cs or None,
                "safe_anchor": None,
                "sniper_leg": None,
                "total_cost_usd": 0.0,
                "total_fee_usd": 0.0,
                "total_max_payout_usd": 0.0,
                "total_max_profit_usd": 0.0,
            }

        # Leg 1: Safe Anchor — prefer 55%..85% win prob closest to TP1, else closest to TP1 / highest Net Edge
        anchor_band = [c for c in pos_candidates if 0.55 <= c["fair_prob"] <= 0.85]
        anchor_pool = anchor_band if anchor_band else pos_candidates
        if tp1_price is not None:
            anchor_pick = min(
                anchor_pool,
                key=lambda c: (
                    abs(float(c["market"]["sort_strike"] or 0.0) - float(tp1_price)),
                    -c["net_edge_cents"],
                ),
            )
        else:
            anchor_pick = max(anchor_pool, key=lambda c: c["net_edge_cents"])

        # Leg 2: Sniper — distinct ticker, cheap 5¢..35¢ closest to TP3 with high R/R
        remaining_cands = [
            c for c in pos_candidates if c["market"]["ticker"] != anchor_pick["market"]["ticker"]
        ]
        cheap_sniper_pool = [c for c in remaining_cands if 5.0 <= c["ask_cents"] <= 35.0]
        if not cheap_sniper_pool:
            cheap_sniper_pool = [
                c for c in remaining_cands if c["ask_cents"] <= anchor_pick["ask_cents"]
            ] or remaining_cands

        sniper_pick: Optional[Dict[str, Any]] = None
        if cheap_sniper_pool:
            if tp3_price is not None:
                sniper_pick = min(
                    cheap_sniper_pool,
                    key=lambda c: (
                        abs(float(c["market"]["sort_strike"] or 0.0) - float(tp3_price)),
                        -(c["net_edge_cents"] / max(1.0, c["ask_cents"])),
                    ),
                )
            else:
                sniper_pick = max(
                    cheap_sniper_pool,
                    key=lambda c: c["net_edge_cents"] / max(1.0, c["ask_cents"]),
                )

        # Compute baseline 1.00x (70/30) Raw Barbell Budget using unscaled raw_quarter_kelly,
        # capped strictly by `max_order_usd` so the total Barbell basket never exceeds `max_order_usd`,
        # then scale cleanly by `eff_mult` (so 0.50x halves the Barbell budget verbatim!).
        raw_qk_anchor = float(
            anchor_pick["metrics"].get("raw_quarter_kelly", anchor_pick["metrics"]["quarter_kelly"])
        )
        raw_qk_sniper = (
            float(sniper_pick["metrics"].get("raw_quarter_kelly", sniper_pick["metrics"]["quarter_kelly"]))
            if sniper_pick
            else 0.0
        )
        raw_blended_qk = (0.70 * raw_qk_anchor + 0.30 * raw_qk_sniper) if sniper_pick else raw_qk_anchor
        hard_basket_cap = max(
            0.0,
            min(float(max_order_usd), float(remaining_daily_exposure_usd), float(bankroll_usd)),
        )
        raw_total_budget = round(
            max(0.0, min(float(bankroll_usd) * raw_blended_qk, hard_basket_cap)),
            2,
        )
        total_barbell_budget = round(raw_total_budget * eff_mult, 2)

        def _solve_leg_contracts(pick: Dict[str, Any], leg_budget_usd: float, max_leg_cap_usd: float) -> int:
            p_c = int(round(pick["ask_cents"]))
            p_d = round(p_c / 100.0, 4)
            if p_d <= 0 or leg_budget_usd <= 0 or max_leg_cap_usd <= 0:
                return 0
            eff_cap = min(leg_budget_usd, max_leg_cap_usd)
            cnt_try = max(1, int(math.floor(eff_cap / p_d))) if eff_cap >= p_d else 1
            while cnt_try > 1:
                f_chk = compute_kalshi_taker_fee_dollars(cnt_try, p_d)
                if cnt_try * p_d + f_chk <= eff_cap + 1e-9:
                    break
                cnt_try -= 1
            f_final = compute_kalshi_taker_fee_dollars(cnt_try, p_d)
            if cnt_try * p_d + f_final > max_leg_cap_usd + 1e-9:
                return 0
            return cnt_try

        def _build_leg(
            pick: Optional[Dict[str, Any]],
            weight_pct: int,
            raw_weight_pct: int,
            role_code: str,
            role_title: str,
            remaining_basket_cap_usd: float,
        ) -> Optional[Dict[str, Any]]:
            if not pick or weight_pct <= 0:
                return None
            p_cents = int(round(pick["ask_cents"]))
            p_dollars = round(p_cents / 100.0, 4)
            leg_budget = total_barbell_budget * (weight_pct / 100.0)
            max_leg_cap = min(max_order_usd, remaining_daily_exposure_usd, remaining_basket_cap_usd)
            cnt = _solve_leg_contracts(pick, leg_budget, max_leg_cap)
            if cnt <= 0:
                return None

            raw_cnt = _solve_leg_contracts(
                pick,
                raw_total_budget * (raw_weight_pct / 100.0),
                min(max_order_usd, remaining_daily_exposure_usd),
            )
            fee_usd = compute_kalshi_taker_fee_dollars(cnt, p_dollars)
            cost_usd = round(cnt * p_dollars + fee_usd, 2)
            leg_eval = compute_fee_adjusted_edge_and_kelly(
                fair_prob=pick["fair_prob"],
                price_cents=p_cents,
                contracts=cnt,
                is_maker=False,
            )
            if not leg_eval["is_positive_net_edge"] or cost_usd > max_leg_cap + 1e-9:
                return None

            raw_qk_pct = float(pick["metrics"].get("raw_quarter_kelly_pct", leg_eval["quarter_kelly_pct"]))
            adj_qk_pct = round(raw_qk_pct * eff_mult, 2)
            suggested_tp = min(99, max(p_cents + 1, int(round(pick["fair_cents"]))))
            return {
                "role": role_code,
                "role_label": role_title,
                "weight_pct": int(weight_pct),
                "raw_weight_pct": int(raw_weight_pct),
                "ticker": pick["market"]["ticker"],
                "event_ticker": pick["market"]["event_ticker"],
                "strike_type": pick["market"]["strike_type"],
                "strike_display": pick["market"]["strike_display"],
                "floor_strike": pick["market"]["floor_strike"],
                "cap_strike": pick["market"]["cap_strike"],
                "side": side,
                "price_cents": p_cents,
                "fair_cents": pick["fair_cents"],
                "auto_tp_cents": suggested_tp,
                "raw_contracts": max(cnt, raw_cnt),
                "contracts": cnt,
                "fee_dollars": round(fee_usd, 2),
                "total_cost_usd": cost_usd,
                "max_payout_usd": round(float(cnt), 2),
                "max_profit_usd": round(float(cnt) - cost_usd, 2),
                "net_edge_cents": pick["metrics"]["net_edge_cents"],
                "raw_quarter_kelly_pct": raw_qk_pct,
                "adjusted_quarter_kelly_pct": adj_qk_pct,
                "quarter_kelly_pct": adj_qk_pct,
                "win_twins": (
                    pick["market"]["yes_win_count"]
                    if side == "YES"
                    else pick["market"]["no_win_count"]
                ),
                "total_twins": pick["market"]["total_twins"],
            }

        # In 100/0 CONTRARIAN mode (`target_sniper_pct == 0`), Sniper receives 0 contracts and 100% goes to Anchor
        has_active_sniper = bool(sniper_pick is not None and target_sniper_pct > 0)
        eff_anchor_pct = target_anchor_pct if has_active_sniper else 100
        eff_sniper_pct = target_sniper_pct if has_active_sniper else 0
        raw_anchor_ref_pct = 70 if sniper_pick is not None else 100

        anchor_title = (
            f"پایه ۱ · لنگر امن دفاعی ({_fa_pct(eff_anchor_pct)} · تمرکز کامل روی TP1)"
            if target_sniper_pct == 0
            else f"پایه ۱ · لنگر امن ({_fa_pct(eff_anchor_pct)} · نزدیک TP1)"
        )
        anchor_leg = _build_leg(
            anchor_pick,
            eff_anchor_pct,
            raw_anchor_ref_pct,
            "safe_anchor",
            anchor_title,
            hard_basket_cap,
        )
        rem_after_anchor = max(
            0.0,
            hard_basket_cap - (anchor_leg["total_cost_usd"] if anchor_leg else 0.0),
        )
        sniper_leg = (
            _build_leg(
                sniper_pick,
                eff_sniper_pct,
                30,
                "sniper",
                f"پایه ۲ · اسنایپر ({_fa_pct(eff_sniper_pct)} · نزدیک TP3)",
                rem_after_anchor,
            )
            if has_active_sniper
            else None
        )

        legs = [lg for lg in [anchor_leg, sniper_leg] if lg is not None]
        return {
            "available": len(legs) > 0,
            "side": side,
            "reason": None,
            "anchor_weight_pct": target_anchor_pct,
            "sniper_weight_pct": target_sniper_pct,
            "split_label": split_label,
            "sizing_multiplier": round(eff_mult, 2),
            "raw_budget_usd": raw_total_budget,
            "recommended_budget_usd": total_barbell_budget,
            "anchor_budget_usd": round(total_barbell_budget * (eff_anchor_pct / 100.0), 2),
            "sniper_budget_usd": round(total_barbell_budget * (eff_sniper_pct / 100.0), 2),
            "anchor_contracts": int(anchor_leg["contracts"]) if anchor_leg else 0,
            "sniper_contracts": int(sniper_leg["contracts"]) if sniper_leg else 0,
            "consensus_sizing": cs or None,
            "safe_anchor": anchor_leg,
            "sniper_leg": sniper_leg,
            "total_cost_usd": round(sum(lg["total_cost_usd"] for lg in legs), 2),
            "total_fee_usd": round(sum(lg["fee_dollars"] for lg in legs), 2),
            "total_max_payout_usd": round(sum(lg["max_payout_usd"] for lg in legs), 2),
            "total_max_profit_usd": round(sum(lg["max_profit_usd"] for lg in legs), 2),
        }

    # ---- Dry-Run Paper Trading Storage & Automatic Settlement PnL Updater ----
    def _load_paper_trades(self) -> List[Dict[str, Any]]:
        with self._lock:
            if not self.paper_file.exists():
                return []
            try:
                with open(self.paper_file, "r", encoding="utf-8") as f:
                    items = json.load(f)
                return items if isinstance(items, list) else []
            except Exception:
                return []

    def _save_paper_trades(self, items: List[Dict[str, Any]]) -> None:
        with self._lock:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            tmp = self.paper_file.with_suffix(".json.tmp")
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(items, f, ensure_ascii=False, indent=2)
            os.replace(tmp, self.paper_file)

    def _compute_paper_summary(self, paper_bankroll_usd: float) -> Dict[str, Any]:
        trades = self._load_paper_trades()
        open_exposure = 0.0
        realized_pnl = 0.0
        open_count = 0
        settled_count = 0
        for tr in trades:
            st = tr.get("status")
            if st in ("open", "resting"):
                open_exposure += float(tr.get("total_cost_usd") or 0.0)
                open_count += 1
            elif st == "settled":
                realized_pnl += float(tr.get("pnl_usd") or 0.0)
                settled_count += 1
        available = max(0.0, round(paper_bankroll_usd + realized_pnl - open_exposure, 2))
        equity = round(paper_bankroll_usd + realized_pnl, 2)
        return {
            "starting_bankroll_usd": round(paper_bankroll_usd, 2),
            "available_cash_usd": available,
            "open_exposure_usd": round(open_exposure, 2),
            "realized_pnl_usd": round(realized_pnl, 2),
            "total_equity_usd": equity,
            "open_trades_count": open_count,
            "settled_trades_count": settled_count,
        }

    def _compute_today_exposure_usd(self, mode: str = "dry_run") -> float:
        today_prefix = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        if mode == "dry_run":
            trades = self._load_paper_trades()
            return round(
                sum(
                    float(t.get("total_cost_usd") or 0.0)
                    for t in trades
                    if t.get("status") in ("open", "resting", "settled")
                    and str(t.get("created_at") or "").startswith(today_prefix)
                ),
                2,
            )
        return 0.0

    def reconcile_paper_trades_settlement(
        self,
        settled_close_by_date: Optional[Dict[str, float]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Auto-update open Dry-Run paper trades whenever either:
        1) The Excel dataset has a settled `Close_Price` (> 0) for `target_date`, OR
        2) The Kalshi market itself has `status == 'finalized'` / `result in ('yes', 'no')`.
        """
        trades = self._load_paper_trades()
        if not trades:
            return []
        changed = False
        settled_map = settled_close_by_date or {}

        for tr in trades:
            if tr.get("status") not in ("open", "resting"):
                continue
            if tr.get("action") == "sell":
                continue

            t_date = str(tr.get("target_date") or "")
            won_yes: Optional[bool] = None
            settle_source: Optional[str] = None
            settle_price_val: Optional[float] = None

            if t_date and t_date in settled_map and settled_map[t_date] > 0:
                settle_price_val = round(float(settled_map[t_date]), 2)
                st_type = str(tr.get("strike_type") or "greater").lower()
                fl = tr.get("floor_strike")
                cp = tr.get("cap_strike")
                if st_type in ("greater", "greater_or_equal", "less", "less_or_equal", "between") and (
                    fl is not None or cp is not None
                ):
                    yw, _, _, _ = evaluate_strike_on_twins(
                        strike_type=st_type,
                        floor_strike=float(fl) if fl is not None else None,
                        cap_strike=float(cp) if cp is not None else None,
                        projected_closes=[settle_price_val],
                    )
                    won_yes = bool(yw == 1)
                    settle_source = f"excel_close:{settle_price_val}"

            if won_yes is None:
                # Lightweight cached check if Kalshi market finalized
                tkr = str(tr.get("ticker") or "")
                if tkr:
                    try:
                        m_raw = self._cached_public_get(
                            cache_key=f"mkt_single:{tkr}",
                            endpoint_path=f"/markets/{tkr}",
                        )
                        m_obj = m_raw.get("market") or m_raw
                        res_str = str(m_obj.get("result") or "").lower()
                        if res_str in ("yes", "no"):
                            won_yes = res_str == "yes"
                            exp_v = m_obj.get("expiration_value")
                            settle_source = f"kalshi_finalized:{exp_v or res_str}"
                    except Exception:
                        pass

            if won_yes is not None:
                side = str(tr.get("side") or "YES").upper()
                cnt = int(tr.get("count") or 0)
                cost = float(tr.get("total_cost_usd") or 0.0)
                user_won = (won_yes and side == "YES") or ((not won_yes) and side == "NO")
                payout = round(float(cnt) if user_won else 0.0, 2)
                pnl = round(payout - cost, 2)
                tr["status"] = "settled"
                tr["outcome"] = "WIN" if user_won else "LOSS"
                tr["payout_usd"] = payout
                tr["pnl_usd"] = pnl
                tr["settled_source"] = settle_source
                tr["settled_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                changed = True

        if changed:
            self._save_paper_trades(trades)
        return list(reversed(trades))

    # ---- Live Portfolio (Balance, Unsettled Positions, Resting Orders) + Paper Blotter ----
    def fetch_live_balance(self) -> Dict[str, Any]:
        raw = self._request_kalshi("GET", "/portfolio/balance", authenticated=True)
        if raw.get("balance_dollars") is not None:
            bal_d = float(raw["balance_dollars"])
        else:
            bal_d = float(raw.get("balance") or 0.0) / 100.0

        if raw.get("portfolio_value_dollars") is not None:
            pv_d = float(raw["portfolio_value_dollars"])
        else:
            pv_d = float(raw.get("portfolio_value") or 0.0) / 100.0

        return {
            "balance_dollars": round(bal_d, 2),
            "portfolio_value_dollars": round(pv_d, 2),
            "total_equity_dollars": round(bal_d + pv_d, 2),
            "updated_ts": raw.get("updated_ts"),
        }

    def fetch_portfolio_blotter(
        self,
        settled_close_by_date: Optional[Dict[str, float]] = None,
        gold_series_prefixes: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """
        Return unified portfolio view (`GET /api/kalshi/portfolio`):
        - Live Kalshi balance, unsettled positions (`GET /portfolio/positions?limit=100&settlement_status=unsettled`),
          and resting orders (`GET /portfolio/orders?status=resting`) when API key is connected.
        - Reconciled Dry-Run paper trades & paper bankroll summary from `/app/data/kalshi_paper_trades.json`.
        """
        cfg = self._resolve_credentials_and_settings()
        paper_trades = self.reconcile_paper_trades_settlement(settled_close_by_date=settled_close_by_date)
        paper_summary = self._compute_paper_summary(cfg["paper_bankroll_usd"])
        prefixes = [p.upper() for p in (gold_series_prefixes or ["KXGOLDD", "KXGOLDW"]) if p]

        live_connected = cfg["has_credentials"]
        live_error: Optional[str] = None
        balance: Optional[Dict[str, Any]] = None
        positions: List[Dict[str, Any]] = []
        gold_positions_count = 0
        resting_orders: List[Dict[str, Any]] = []

        if live_connected:
            try:
                balance = self.fetch_live_balance()
                pos_raw = self._request_kalshi(
                    "GET",
                    "/portfolio/positions",
                    params={"limit": 100, "settlement_status": "unsettled"},
                    authenticated=True,
                )
                for mp in pos_raw.get("market_positions") or []:
                    tkr = str(mp.get("ticker") or "")
                    pos_qty = parse_fp_number(mp, "position_fp", "position")
                    if abs(pos_qty) < 1e-6:
                        continue
                    side = "YES" if pos_qty > 0 else "NO"
                    abs_qty = abs(pos_qty)
                    exp_usd = parse_fp_number(mp, "market_exposure_dollars", "market_exposure")
                    if "market_exposure_dollars" not in mp and "market_exposure" in mp:
                        exp_usd = round(exp_usd / 100.0, 2)
                    realized_usd = parse_fp_number(mp, "realized_pnl_dollars", "realized_pnl")
                    if "realized_pnl_dollars" not in mp and "realized_pnl" in mp:
                        realized_usd = round(realized_usd / 100.0, 2)
                    fees_usd = parse_fp_number(mp, "fees_paid_dollars", "fees_paid")
                    if "fees_paid_dollars" not in mp and "fees_paid" in mp:
                        fees_usd = round(fees_usd / 100.0, 2)

                    is_gold = any(tkr.upper().startswith(pref) for pref in prefixes)
                    if is_gold:
                        gold_positions_count += 1
                    positions.append(
                        {
                            "ticker": tkr,
                            "side": side,
                            "contracts": int(round(abs_qty)),
                            "position_fp": pos_qty,
                            "market_exposure_dollars": round(exp_usd, 2),
                            "realized_pnl_dollars": round(realized_usd, 2),
                            "fees_paid_dollars": round(fees_usd, 2),
                            "is_gold": is_gold,
                            "last_updated_ts": mp.get("last_updated_ts"),
                        }
                    )

                ord_raw = self._request_kalshi(
                    "GET",
                    "/portfolio/orders",
                    params={"status": "resting", "limit": 100},
                    authenticated=True,
                )
                for od in ord_raw.get("orders") or []:
                    tkr = str(od.get("ticker") or "")
                    yes_p = parse_kalshi_price_to_cents(od, "yes_price_dollars", "yes_price")
                    no_p = parse_kalshi_price_to_cents(od, "no_price_dollars", "no_price")
                    rem_cnt = parse_fp_number(od, "remaining_count_fp", "remaining_count")
                    fill_cnt = parse_fp_number(od, "fill_count_fp", "fill_count")
                    init_cnt = parse_fp_number(od, "initial_count_fp", "initial_count") or (
                        rem_cnt + fill_cnt
                    )
                    side_str = str(od.get("outcome_side") or od.get("side") or "yes").upper()
                    act_str = str(od.get("action") or "buy").lower()
                    disp_price = yes_p if side_str == "YES" else (no_p if no_p is not None else (100.0 - (yes_p or 0.0)))
                    resting_orders.append(
                        {
                            "order_id": str(od.get("order_id") or ""),
                            "client_order_id": str(od.get("client_order_id") or ""),
                            "ticker": tkr,
                            "side": side_str,
                            "action": act_str,
                            "book_side": str(od.get("book_side") or ""),
                            "price_cents": disp_price,
                            "yes_price_cents": yes_p,
                            "no_price_cents": no_p,
                            "remaining_count": int(round(rem_cnt)),
                            "fill_count": int(round(fill_cnt)),
                            "initial_count": int(round(init_cnt)),
                            "status": str(od.get("status") or "resting"),
                            "created_time": od.get("created_time"),
                        }
                    )
            except Exception as exc:
                live_error = str(exc)

        return {
            "connected": live_connected,
            "env": cfg["env"],
            "live_error": live_error,
            "balance": balance,
            "positions": positions,
            "gold_positions_count": gold_positions_count,
            "resting_orders": resting_orders,
            "paper_summary": paper_summary,
            "paper_trades": paper_trades[:100],
        }

    # ---- Order Execution (Dry-Run First Safety Lock + Live V2 Order + Auto-TP + Cancel) ----
    def place_order(
        self,
        mode: str,  # 'dry_run' | 'live'
        ticker: str,
        side: str,  # 'YES' | 'NO'
        action: str = "buy",  # 'buy' | 'sell'
        count: int = 1,
        price_cents: int = 50,
        time_in_force: str = "good_till_canceled",
        confirm_live: bool = False,
        auto_tp_cents: Optional[int] = None,
        target_date: Optional[str] = None,
        strike_type: Optional[str] = None,
        floor_strike: Optional[float] = None,
        cap_strike: Optional[float] = None,
        fair_cents: Optional[float] = None,
        predicted_dir: Optional[str] = None,
        total_twins: Optional[int] = None,
        win_twins: Optional[int] = None,
        barbell_leg: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Execute a single order in either `dry_run` (default safety lock, zero requests sent to Kalshi)
        or `live` (requires `confirm_live == True`, enforces `max_order_usd`, posts V2 payload to
        `POST /trade-api/v2/portfolio/events/orders`, and places resting GTC `Auto-TP` if filled).
        """
        cfg = self._resolve_credentials_and_settings()
        clean_mode = (mode or "dry_run").strip().lower()
        if clean_mode not in ("dry_run", "live"):
            raise ValueError("حالت اجرا باید 'dry_run' یا 'live' باشد.")

        clean_side = (side or "YES").strip().upper()
        clean_action = (action or "buy").strip().lower()
        c_int = int(count)
        p_int = int(round(float(price_cents)))

        # Validate & construct exact V2 payload upfront (verifies 1..99¢, count>=1, bid/ask conversion)
        v2_payload = build_v2_event_order_payload(
            ticker=ticker,
            action=clean_action,
            outcome=clean_side,
            count=c_int,
            price_cents=p_int,
            time_in_force=time_in_force,
        )

        price_dollars = round(p_int / 100.0, 4)
        est_fee = (
            compute_kalshi_taker_fee_dollars(c_int, price_dollars)
            if clean_action == "buy"
            else compute_kalshi_maker_fee_dollars(c_int, price_dollars)
        )
        total_cost_usd = round(c_int * price_dollars + est_fee, 2) if clean_action == "buy" else 0.0

        # Enforce risk caps on BUY orders
        if clean_action == "buy":
            if total_cost_usd > cfg["max_order_usd"] + 1e-9:
                raise ValueError(
                    f"مبلغ سفارش (${total_cost_usd:.2f} با کارمزد) از سقف مجاز هر سفارش (${cfg['max_order_usd']:.2f}) بیشتر است."
                )
            today_exp = self._compute_today_exposure_usd(mode=clean_mode)
            if today_exp + total_cost_usd > cfg["max_daily_exposure_usd"] + 1e-9:
                raise ValueError(
                    f"مجموع ریسک روزانه (${today_exp + total_cost_usd:.2f}) از سقف روزانه (${cfg['max_daily_exposure_usd']:.2f}) عبور می‌کند."
                )

        auto_tp_clean: Optional[int] = None
        if auto_tp_cents is not None and clean_action == "buy":
            tp_i = int(round(float(auto_tp_cents)))
            if tp_i <= p_int or tp_i > 99:
                raise ValueError(f"حد سود خودکار (Auto-TP = {tp_i}¢) باید بزرگ‌تر از قیمت خرید ({p_int}¢) و حداکثر ۹۹ سنت باشد.")
            auto_tp_clean = tp_i

        # ---- Branch A: DRY-RUN Paper Execution (Zero External Order Sent) ----
        if clean_mode == "dry_run":
            # Fetch live orderbook snapshot if reachable to record realistic fill vs resting status
            ob_snap: Optional[Dict[str, Any]] = None
            paper_status = "open"
            exec_price_cents = p_int
            try:
                ob_snap = self.fetch_orderbook(ticker)
                best_ask = (
                    ob_snap.get("best_yes_ask_cents")
                    if clean_side == "YES"
                    else ob_snap.get("best_no_ask_cents")
                )
                if clean_action == "buy" and best_ask is not None:
                    if p_int >= int(round(best_ask)):
                        exec_price_cents = int(round(best_ask))
                        paper_status = "open"
                    else:
                        paper_status = "resting"
            except Exception:
                paper_status = "open"

            exec_p_dollars = round(exec_price_cents / 100.0, 4)
            paper_fee = (
                compute_kalshi_taker_fee_dollars(c_int, exec_p_dollars)
                if paper_status == "open"
                else compute_kalshi_maker_fee_dollars(c_int, exec_p_dollars)
            )
            paper_total_cost = round(c_int * exec_p_dollars + paper_fee, 2) if clean_action == "buy" else 0.0

            fair_prob = (float(fair_cents) / 100.0) if fair_cents is not None else 0.5
            edge_info = compute_fee_adjusted_edge_and_kelly(
                fair_prob=fair_prob,
                price_cents=exec_price_cents,
                contracts=c_int,
                is_maker=(paper_status == "resting"),
            )

            paper_id = f"paper-{uuid.uuid4().hex[:12]}"
            record: Dict[str, Any] = {
                "order_id": paper_id,
                "client_order_id": v2_payload["client_order_id"],
                "mode": "dry_run",
                "ticker": ticker.strip(),
                "side": clean_side,
                "action": clean_action,
                "count": c_int,
                "requested_price_cents": p_int,
                "price_cents": exec_price_cents,
                "fee_dollars": round(paper_fee, 2),
                "total_cost_usd": paper_total_cost,
                "max_payout_usd": round(float(c_int), 2),
                "auto_tp_cents": auto_tp_clean,
                "time_in_force": time_in_force,
                "v2_preview": v2_payload,
                "status": paper_status,
                "outcome": "PENDING",
                "payout_usd": None,
                "pnl_usd": None,
                "target_date": target_date,
                "predicted_dir": predicted_dir,
                "strike_type": strike_type,
                "floor_strike": floor_strike,
                "cap_strike": cap_strike,
                "fair_cents": fair_cents,
                "net_edge_cents": edge_info["net_edge_cents"] if fair_cents is not None else None,
                "total_twins": total_twins,
                "win_twins": win_twins,
                "barbell_leg": barbell_leg,
                "orderbook_best_ask_cents": (
                    ob_snap.get("best_yes_ask_cents")
                    if (ob_snap and clean_side == "YES")
                    else (ob_snap.get("best_no_ask_cents") if ob_snap else None)
                ),
                "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            }
            trades = self._load_paper_trades()
            trades.append(record)
            self._save_paper_trades(trades)

            return {
                "mode": "dry_run",
                "live_sent": False,
                "order": record,
                "auto_tp_order": (
                    build_v2_event_order_payload(
                        ticker=ticker,
                        action="sell",
                        outcome=clean_side,
                        count=c_int,
                        price_cents=auto_tp_clean,
                        time_in_force="good_till_canceled",
                    )
                    if auto_tp_clean is not None
                    else None
                ),
                "message": (
                    f"سفارش کاغذی (Dry-Run) ثبت شد: {clean_action.upper()} {c_int}× {clean_side} "
                    f"روی {ticker} به قیمت {exec_price_cents}¢ (کارمزد واقعی کالشی: ${paper_fee:.2f})."
                ),
            }

        # ---- Branch B: LIVE Kalshi Trade API v2 Execution (`POST /portfolio/events/orders`) ----
        if not confirm_live:
            raise ValueError(
                "برای ارسال سفارش واقعی (LIVE) به صرافی کالشی، پرچم تایید صریح `confirm_live: true` الزامی است."
            )
        if not cfg["has_credentials"]:
            raise PermissionError("کلید API کالشی متصل نیست. ابتدا کلید معتبر را در تنظیمات حساب ثبت کنید.")

        live_resp = self._request_kalshi(
            method="POST",
            endpoint_path="/portfolio/events/orders",
            json_body=v2_payload,
            authenticated=True,
        )
        ord_body = live_resp.get("order") if isinstance(live_resp.get("order"), dict) else live_resp
        order_id = str(ord_body.get("order_id") or "")
        fill_count_int = int(round(float(ord_body.get("fill_count") or 0)))
        rem_count_int = int(round(float(ord_body.get("remaining_count") or 0)))

        auto_tp_result: Optional[Dict[str, Any]] = None
        auto_tp_error: Optional[str] = None
        if auto_tp_clean is not None and fill_count_int > 0:
            tp_payload = build_v2_event_order_payload(
                ticker=ticker,
                action="sell",
                outcome=clean_side,
                count=fill_count_int,
                price_cents=auto_tp_clean,
                time_in_force="good_till_canceled",
            )
            try:
                tp_resp = self._request_kalshi(
                    method="POST",
                    endpoint_path="/portfolio/events/orders",
                    json_body=tp_payload,
                    authenticated=True,
                )
                auto_tp_result = {
                    "tp_price_cents": auto_tp_clean,
                    "filled_contracts_covered": fill_count_int,
                    "v2_payload": tp_payload,
                    "response": tp_resp,
                }
            except Exception as exc:
                auto_tp_error = str(exc)

        return {
            "mode": "live",
            "live_sent": True,
            "order_id": order_id,
            "fill_count": fill_count_int,
            "remaining_count": rem_count_int,
            "v2_payload": v2_payload,
            "kalshi_response": ord_body,
            "auto_tp_order": auto_tp_result,
            "auto_tp_error": auto_tp_error,
            "message": (
                f"سفارش واقعی در کالشی ثبت شد (ID: {order_id[:8]}...): "
                f"پرشده={fill_count_int} | استراحت‌کننده={rem_count_int}"
                + (
                    f" + سفارش حد سود Auto-TP در {auto_tp_clean}¢ ثبت شد."
                    if auto_tp_result
                    else ""
                )
            ),
        }

    def place_barbell_orders(
        self,
        mode: str,
        legs: List[Dict[str, Any]],
        confirm_live: bool = False,
        target_date: Optional[str] = None,
        predicted_dir: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Execute a 2-leg (or N-leg) 70/30 Barbell order basket in `dry_run` or `live` mode."""
        if not legs:
            raise ValueError("سبد باربل حداقل باید شامل یک پایه سفارش معتبر باشد.")
        clean_mode = (mode or "dry_run").strip().lower()
        if clean_mode == "live" and not confirm_live:
            raise ValueError("تایید صریح `confirm_live: true` برای اجرای زنده سبد باربل الزامی است.")

        results: List[Dict[str, Any]] = []
        for idx, lg in enumerate(legs, start=1):
            res = self.place_order(
                mode=clean_mode,
                ticker=str(lg["ticker"]),
                side=str(lg.get("side") or "YES"),
                action="buy",
                count=int(lg["count"]),
                price_cents=int(lg["price_cents"]),
                time_in_force=str(lg.get("time_in_force") or "good_till_canceled"),
                confirm_live=confirm_live,
                auto_tp_cents=int(lg["auto_tp_cents"]) if lg.get("auto_tp_cents") else None,
                target_date=target_date,
                strike_type=lg.get("strike_type"),
                floor_strike=lg.get("floor_strike"),
                cap_strike=lg.get("cap_strike"),
                fair_cents=lg.get("fair_cents"),
                predicted_dir=predicted_dir,
                total_twins=lg.get("total_twins"),
                win_twins=lg.get("win_twins"),
                barbell_leg=str(lg.get("role") or f"leg_{idx}"),
            )
            results.append(res)

        return {
            "mode": clean_mode,
            "live_sent": clean_mode == "live",
            "legs_executed": len(results),
            "results": results,
            "message": (
                f"سبد باربل ({len(results)} پایه) در حالت "
                f"{'زنده کالشی (LIVE)' if clean_mode == 'live' else 'معامله کاغذی (DRY-RUN)'} با موفقیت ثبت شد."
            ),
        }

    def cancel_order(
        self,
        order_id: str,
        market_ticker: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Cancel either:
        - A Dry-Run paper order (`order_id.startswith('paper-')`) in `kalshi_paper_trades.json`, OR
        - A live resting Kalshi order via `DELETE /trade-api/v2/portfolio/events/orders/{order_id}?market_ticker={ticker}`
          (signing path WITHOUT `?market_ticker=...` while passing `market_ticker` query param for shard auto-routing).
        """
        oid = (order_id or "").strip()
        if not oid:
            raise ValueError("شناسه سفارش (`order_id`) الزامی است.")

        if oid.startswith("paper-"):
            trades = self._load_paper_trades()
            target = next((t for t in trades if t.get("order_id") == oid), None)
            if not target:
                raise KeyError(f"سفارش کاغذی '{oid}' یافت نشد.")
            if target.get("status") == "settled":
                raise ValueError("این معامله کاغذی قبلاً تسویه شده و قابل لغو نیست.")
            target["status"] = "canceled"
            target["canceled_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
            self._save_paper_trades(trades)
            return {
                "mode": "dry_run",
                "order_id": oid,
                "status": "canceled",
                "message": f"سفارش کاغذی {oid} لغو و بودجه کاغذی آزاد شد.",
            }

        params: Optional[Dict[str, Any]] = None
        if market_ticker and market_ticker.strip():
            params = {"market_ticker": market_ticker.strip()}

        resp = self._request_kalshi(
            method="DELETE",
            endpoint_path=f"/portfolio/events/orders/{oid}",
            params=params,
            authenticated=True,
        )
        return {
            "mode": "live",
            "order_id": oid,
            "market_ticker": market_ticker,
            "kalshi_response": resp,
            "message": f"سفارش باز کالشی ({oid[:8]}...) با موفقیت لغو شد.",
        }
