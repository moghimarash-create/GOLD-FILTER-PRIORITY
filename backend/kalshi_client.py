"""Official Kalshi Trade API v2 Client, Asymmetric Auth (Ed25519 / RSA-PSS),
Empirical Twin Strike Matcher, Fee/Net-Edge/Quarter-Kelly & Barbell Execution Engine.

100% Zero External Coupling: connects ONLY to official Kalshi Trade API v2 endpoints.
100% Empirical Database Math: zero linear regression, zero Gaussian/normal distribution assumptions.
Strict Private-Key Redaction: private_key_pem is NEVER logged or returned in any response dict.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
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
DEFAULT_MAX_ORDER_USD = 100.0
DEFAULT_MAX_DAILY_EXPOSURE_USD = 301.0

GOLD_CLIENT_ORDER_ID_PREFIX = "gfp"
GOLD_SERIES_PREFIXES: Tuple[str, ...] = ("KXGOLDD", "KXGOLDW")
FORBIDDEN_FOREIGN_CLIENT_ORDER_PREFIXES: Tuple[str, ...] = ("sfp",)
FORBIDDEN_FOREIGN_SERIES_PREFIXES: Tuple[str, ...] = ("KXSILVER",)


def is_forbidden_foreign_client_order_id(client_order_id: Optional[str]) -> bool:
    """Return True if `client_order_id` belongs to a foreign service (e.g. Silver `sfp` / `sfp-*`)."""
    cid = str(client_order_id or "").strip().lower()
    if not cid:
        return False
    return any(
        cid == pref or cid.startswith(f"{pref}-") or cid.startswith(f"{pref}_")
        for pref in FORBIDDEN_FOREIGN_CLIENT_ORDER_PREFIXES
    )


def is_gold_series_ticker(
    ticker: Optional[str],
    extra_allowed_prefixes: Optional[List[str]] = None,
) -> bool:
    """Return True iff `ticker` belongs to Gold Kalshi series (`KXGOLDD` / `KXGOLDW`) and NOT Silver."""
    tkr = str(ticker or "").strip().upper()
    if not tkr:
        return False
    if any(tkr.startswith(bad) for bad in FORBIDDEN_FOREIGN_SERIES_PREFIXES):
        return False
    allowed = list(GOLD_SERIES_PREFIXES)
    if extra_allowed_prefixes:
        for item in extra_allowed_prefixes:
            clean_p = str(item or "").strip().upper()
            if clean_p and not any(clean_p.startswith(bad) for bad in FORBIDDEN_FOREIGN_SERIES_PREFIXES):
                if clean_p not in allowed:
                    allowed.append(clean_p)
    series_part = tkr.split("-", 1)[0]
    return any(series_part == pref or tkr.startswith(f"{pref}-") for pref in allowed)


def assert_gold_ticker_isolation(
    ticker: Optional[str],
    extra_allowed_prefixes: Optional[List[str]] = None,
) -> str:
    """Reject any non-Gold ticker (especially `KXSILVERD` / `KXSILVERW`) from executing or canceling in Gold."""
    clean_ticker = str(ticker or "").strip()
    if not clean_ticker:
        raise ValueError("تیکر مارکت کالشی الزامی است.")
    if not is_gold_series_ticker(clean_ticker, extra_allowed_prefixes=extra_allowed_prefixes):
        raise ValueError(
            f"ایزولاسیون حساب مشترک کالشی: تیکر '{clean_ticker}' متعلق به مارکت طلا (KXGOLDD / KXGOLDW) نیست و مسدود شد."
        )
    return clean_ticker


def normalize_and_assert_gold_client_order_id(client_order_id: Optional[str]) -> str:
    """Ensure every Gold order carries a `gfp-*` client_order_id and strictly block `sfp-*` IDs."""
    raw_cid = str(client_order_id or "").strip()
    if is_forbidden_foreign_client_order_id(raw_cid):
        raise ValueError(
            f"ایزولاسیون حساب مشترک کالشی: شناسه سفارش '{raw_cid}' متعلق به سرویس نقره (sfp) است و در سرویس طلا مجاز نیست."
        )
    if not raw_cid:
        return f"{GOLD_CLIENT_ORDER_ID_PREFIX}-{uuid.uuid4().hex[:16]}"
    low = raw_cid.lower()
    if low == GOLD_CLIENT_ORDER_ID_PREFIX or low.startswith(f"{GOLD_CLIENT_ORDER_ID_PREFIX}-") or low.startswith(f"{GOLD_CLIENT_ORDER_ID_PREFIX}_"):
        return raw_cid
    return f"{GOLD_CLIENT_ORDER_ID_PREFIX}-{raw_cid}"


STRATEGY4_ID = "strategy_4_adaptive_hybrid_freeroll"
STRATEGY4_BADGE_FA = "🎯 هیبرید تطبیقی (14¢–62¢) + خروج Free-Roll"

DUAL_PULLBACK_STRATEGY_ID = "DUAL_ATM_PULLBACK_V1"
DUAL_PULLBACK_BADGE_FA = (
    "🎯 دو پوزیشنی دقیق: پله ۱ ATM (~50¢) + پله ۲ لیمیت پولبک (انقضا 11:30 ET · بدون TP)"
)
DUAL_P1_PRIMARY_MIN_ASK_CENTS = 42
DUAL_P1_PRIMARY_MAX_ASK_CENTS = 60
DUAL_P1_FALLBACK_MIN_ASK_CENTS = 38
DUAL_P1_FALLBACK_MAX_ASK_CENTS = 64
DUAL_P1_TARGET_ASK_CENTS = 50
DUAL_P2_PRIMARY_MIN_ASK_CENTS = 56
DUAL_P2_PRIMARY_MAX_ASK_CENTS = 78
DUAL_P2_TARGET_CURRENT_ASK_CENTS = 63
DUAL_P2_LIMIT_3OF3_CENTS = 45
DUAL_P2_LIMIT_2OF3_CENTS = 43
DUAL_P2_LIMIT_MIN_CENTS = 35
DUAL_P2_LIMIT_MAX_CENTS = 48
DUAL_P2_CANCEL_AFTER_ET = "11:30"

DEFAULT_MIN_ASK_CENTS = 14
DEFAULT_MAX_ASK_CENTS = 62
DEFAULT_MAX_SPREAD_CENTS = 12
DEFAULT_MIN_NET_EDGE_CENTS = 2.0
DEFAULT_MIN_EV_PER_DOLLAR = 0.15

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


# ---- Exact Verbatim Kalshi Fee, Net Edge, EV/$, Quarter-Kelly & V2 Order Payload Functions ----
def compute_kalshi_taker_fee_dollars(contracts: int, price_dollars: float) -> float:
    """Verbatim Kalshi Taker Fee: ceil(7 * C * p * (1 - p)) / 100."""
    c = max(0, int(contracts))
    if c <= 0 or price_dollars <= 0.0 or price_dollars >= 1.0:
        return 0.0
    return math.ceil(round(7.0 * c * price_dollars * (1.0 - price_dollars), 9)) / 100.0


def compute_kalshi_maker_fee_dollars(contracts: int, price_dollars: float) -> float:
    """Verbatim Kalshi Maker Fee: ceil(1.75 * C * p * (1 - p)) / 100."""
    c = max(0, int(contracts))
    if c <= 0 or price_dollars <= 0.0 or price_dollars >= 1.0:
        return 0.0
    return math.ceil(round(1.75 * c * price_dollars * (1.0 - price_dollars), 9)) / 100.0


def compute_maker_fee_per_contract(price_cents: int) -> float:
    """Unit Maker fee in USD at `price_cents` (`ceil(1.75 * p * (1 - p)) / 100`)."""
    p = round(float(price_cents) / 100.0, 4)
    return compute_kalshi_maker_fee_dollars(1, p)


def compute_dual_pullback_maker_fee_per_contract(limit_2_cents: int) -> float:
    """Exact marginal Kalshi Maker fee per contract (`0.0175 * p * (1 - p)`) for multi-contract resting orders."""
    p = max(0.01, min(0.99, float(limit_2_cents) / 100.0))
    return 0.0175 * p * (1.0 - p)


def compute_dual_pullback_unit_cost_c2(limit_2_cents: int) -> float:
    """
    Effective unit cost `c2 = (limit_2_cents / 100.0) + maker_fee_per_contract(limit_2_cents)`
    for `DUAL_ATM_PULLBACK_V1` middle-zone break-even weight `w1_be = round(1.0 - c2, 4)` (≈ 0.5457 at 45¢).
    """
    p = max(0.01, min(0.99, float(limit_2_cents) / 100.0))
    return p + compute_dual_pullback_maker_fee_per_contract(limit_2_cents)


def is_directional_threshold_market(market: Dict[str, Any]) -> bool:
    """
    Strictly allow ONLY directional threshold (`T`-strike / Above-Below) Kalshi markets.
    Permanently rejects `B`-bracket / ranged (`between`) markets.
    """
    tkr_up = str(market.get("ticker") or "").strip().upper()
    if re.search(r"-B\d", tkr_up):
        return False
    st = str(market.get("strike_type") or "greater").strip().lower()
    if st not in ("greater", "greater_or_equal", "less", "less_or_equal"):
        return False
    if market.get("floor_strike") is not None and market.get("cap_strike") is not None:
        return False
    return True


def compute_fee_adjusted_edge_and_kelly(
    fair_prob: float,
    price_cents: Optional[float],
    contracts: int = 1,
    is_maker: bool = False,
) -> Dict[str, Any]:
    """
    Compute Kalshi fee, gross_edge_cents, effective_cost (`c_eff`), net_edge_cents,
    `ev_per_dollar = (q_model - c_eff) / c_eff`, and `kelly_f = max(0, (q_model - c_eff) / (1 - c_eff))`.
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
            "ev_per_dollar": None,
            "ev_per_dollar_pct": None,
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
    effective_cost = price_dollars + (active_fee / max(c, 1))
    valid_ceff = 0.01 <= effective_cost < 0.99
    net_edge_cents = 100.0 * (fp - effective_cost)
    ev_per_dollar = ((fp - effective_cost) / effective_cost) if effective_cost >= 0.01 else -1.0

    if (not valid_ceff) or fp <= effective_cost:
        full_kelly = 0.0
        quarter_kelly = 0.0
    else:
        full_kelly = max(0.0, (fp - effective_cost) / (1.0 - effective_cost))
        quarter_kelly = 0.25 * full_kelly

    return {
        "valid_price": bool(valid_ceff),
        "price_cents": round(float(price_cents), 2),
        "price_dollars": price_dollars,
        "fee_dollars": round(taker_fee, 2),
        "maker_fee_dollars": round(maker_fee, 2),
        "active_fee_dollars": round(active_fee, 2),
        "fee_per_contract_cents": round((active_fee / max(c, 1)) * 100.0, 2),
        "effective_cost": round(effective_cost, 4),
        "gross_edge_cents": round(gross_edge_cents, 2),
        "net_edge_cents": round(net_edge_cents, 2),
        "ev_per_dollar": round(ev_per_dollar, 6),
        "ev_per_dollar_pct": round(ev_per_dollar * 100.0, 2),
        "full_kelly": round(full_kelly, 6),
        "quarter_kelly": round(quarter_kelly, 6),
        "quarter_kelly_pct": round(quarter_kelly * 100.0, 2),
        "is_positive_net_edge": bool(valid_ceff and net_edge_cents > 0.0 and quarter_kelly > 0.0),
    }


def compute_strategy4_exit_plan(
    legs: List[Dict[str, Any]],
    runner_tp_cents: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Compute Strategy 4 Fill-Gated Free-Roll & Convex Exit plan across a 1..3 leg basket:
      - Leg 1 (`safe_anchor`):
          `tp1_cents = min(90, max(entry1_cents + 24, int(round(fair_prob1_cents)) - 2, 78))`
          clamped strictly in `[76, 90]` with `tp1_cents > entry1_cents + 8` (never > 90 / > 99).
          `net_proceeds_per_contract = (tp1_cents / 100.0) - maker_fee_per_contract(tp1_cents)`
          `freeroll_sell_count = min(filled_count_leg1, ceil(total_filled_basket_cost_usd / net_proceeds_per_contract))` (>= 1)
          `order_sell_count = min(filled_count_leg1 - existing_resting_sell_count, freeroll_sell_count)`
          Remaining `filled_count_leg1 - freeroll_sell_count` contracts ride free as `FREEROLL_RUNNER` to 17:00 ET ($1.00).
      - Leg 2 (`accelerator`):
          `tp2_cents = min(90, max(88, entry2_cents + 35))` (ceiling 88..90¢ so 2.5x..3.5x convexity is preserved).
      - Leg 3 (`convex_runner`, < 26¢):
          No premature sell under 90¢; held to 17:00 ET $1.00 settlement (0 exit fee) unless optional `runner_tp_cents` (>= 90, e.g. 92¢) is set.
    """
    total_filled_cost = round(
        sum(
            float(lg.get("total_cost_usd") or 0.0)
            for lg in legs
            if int(
                lg.get("filled_count")
                if lg.get("filled_count") is not None
                else (lg.get("contracts") or 0)
            )
            >= 1
        ),
        2,
    )

    plan_by_index: List[Dict[str, Any]] = []
    for lg in legs:
        role = str(lg.get("role") or "safe_anchor").strip().lower()
        filled_cnt = max(
            0,
            int(
                lg.get("filled_count")
                if lg.get("filled_count") is not None
                else (lg.get("contracts") or 0)
            ),
        )
        existing_sell = max(0, int(lg.get("existing_resting_sell_count") or 0))
        raw_kalshi_pos = lg.get("kalshi_position_count")
        if raw_kalshi_pos is not None:
            kalshi_pos_cnt: Optional[int] = max(0, int(raw_kalshi_pos))
            free_inventory = max(0, kalshi_pos_cnt - existing_sell)
            avail_to_sell = min(filled_cnt, free_inventory)
        else:
            kalshi_pos_cnt = None
            free_inventory = max(0, filled_cnt - existing_sell)
            avail_to_sell = free_inventory
        entry_c = int(
            round(
                float(
                    lg.get("entry_price_cents")
                    if lg.get("entry_price_cents") is not None
                    else (lg.get("price_cents") or 50)
                )
            )
        )
        fair_c = float(lg.get("fair_cents") if lg.get("fair_cents") is not None else 50.0)

        tp_cents: Optional[int] = None
        freeroll_target = 0
        order_sell_cnt = 0
        runner_cnt = filled_cnt
        net_proc_unit: Optional[float] = None
        exit_strategy = "HOLD_TO_SETTLEMENT"

        if role in ("safe_anchor", "anchor_atm"):
            cand_tp1 = min(90, max(entry_c + 24, int(round(fair_c)) - 2, 78))
            cand_tp1 = max(76, min(90, int(cand_tp1)))
            if cand_tp1 <= entry_c + 8:
                cand_tp1 = min(90, entry_c + 9)
            if cand_tp1 > entry_c + 8 and 76 <= cand_tp1 <= 90:
                tp_cents = cand_tp1
                m_fee_u = compute_maker_fee_per_contract(tp_cents)
                net_proc_unit = round((tp_cents / 100.0) - m_fee_u, 6)
                if filled_cnt >= 1 and net_proc_unit > 0:
                    raw_needed = (
                        int(math.ceil((total_filled_cost - 1e-9) / net_proc_unit))
                        if total_filled_cost > 0
                        else 1
                    )
                    freeroll_target = max(1, min(filled_cnt, raw_needed))
                    order_sell_cnt = min(avail_to_sell, freeroll_target)
                    runner_cnt = max(0, filled_cnt - order_sell_cnt)
                    exit_strategy = (
                        "FREEROLL_PARTIAL_AND_RUNNER" if runner_cnt > 0 else "FREEROLL_FULL_LEG1"
                    )
                else:
                    exit_strategy = "FREEROLL_PENDING_FILL"
        elif role in ("accelerator", "sniper"):
            cand_tp2 = min(90, max(88, entry_c + 35))
            if cand_tp2 > entry_c and cand_tp2 <= 90:
                tp_cents = int(cand_tp2)
                if filled_cnt >= 1:
                    order_sell_cnt = avail_to_sell
                    runner_cnt = max(0, filled_cnt - order_sell_cnt)
                exit_strategy = "CONVEX_CEILING_88C"
        else:  # convex_runner
            if runner_tp_cents is not None and int(runner_tp_cents) >= 90:
                cand_tp3 = max(90, min(95, int(runner_tp_cents)))
                if cand_tp3 > entry_c:
                    tp_cents = cand_tp3
                    if filled_cnt >= 1:
                        order_sell_cnt = avail_to_sell
                        runner_cnt = max(0, filled_cnt - order_sell_cnt)
                    exit_strategy = f"RUNNER_CEILING_{cand_tp3}C"
            else:
                tp_cents = None
                order_sell_cnt = 0
                runner_cnt = filled_cnt
                exit_strategy = "HOLD_TO_SETTLEMENT"

        plan_by_index.append(
            {
                "role": role,
                "filled_count": filled_cnt,
                "kalshi_position_count": kalshi_pos_cnt,
                "existing_resting_sell_count": existing_sell,
                "free_inventory_count": free_inventory,
                "available_to_sell": avail_to_sell,
                "auto_tp_cents": tp_cents,
                "freeroll_sell_count": freeroll_target if role in ("safe_anchor", "anchor_atm") else order_sell_cnt,
                "tp_sell_contracts": order_sell_cnt,
                "runner_contracts": runner_cnt,
                "net_proceeds_per_contract": net_proc_unit,
                "exit_strategy": exit_strategy,
            }
        )

    return {
        "total_filled_basket_cost_usd": total_filled_cost,
        "legs_exit_plan": plan_by_index,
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
    reduce_only: bool = False,
) -> Dict[str, Any]:
    """
    Convert human-centric (Buy/Sell YES/NO at `price_cents` 1..99) into Kalshi Trade API v2
    `/trade-api/v2/portfolio/events/orders` YES-basis request schema:
      - Buy YES @ `yes_price_cents`:  side="bid", price=f"{yes_price_cents / 100.0:.4f}"
      - Buy NO  @ `no_price_cents`:   side="ask", price=f"{(100 - no_price_cents) / 100.0:.4f}"
      - Sell YES @ `tp_yes_cents`:    side="ask", price=f"{tp_yes_cents / 100.0:.4f}"
      - Sell NO  @ `tp_no_cents`:     side="bid", price=f"{(100 - tp_no_cents) / 100.0:.4f}"
    """
    clean_ticker = assert_gold_ticker_isolation(ticker)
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

    cid = normalize_and_assert_gold_client_order_id(client_order_id)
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
    if reduce_only and clean_action == "sell":
        payload["reduce_only"] = True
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


MIN_LIVE_IMPLIED_MOVE_USD = 15.0
MAX_LIVE_IMPLIED_MOVE_USD = 130.0
MAX_P0_BOARD_SPREAD_CENTS = 14.0


def compute_live_p0_board_metrics(
    markets: Optional[List[Dict[str, Any]]],
    *,
    predicted_dir: str = "UP",
    anchor_price_p0: Optional[float] = None,
    existing_anchor_ticker: Optional[str] = None,
    fallback_atr_14d: float = 38.0,
    max_quote_spread_cents: float = MAX_P0_BOARD_SPREAD_CENTS,
) -> Dict[str, Any]:
    """
    Phase 2.5 Native Kalshi Gold Ladder Engine (`P0 Implied Cents + Live Ladder Implied Move`):
      1. Outlier-Resistant Liquidity Filter:
         - Keeps ONLY open/tradable directional `T`-strikes (`Above-Below`; rejects `B`-bracket `between` markets)
           whose quotes satisfy `1 <= bid <= ask <= 99` and `ask - bid <= max_quote_spread_cents` (default `14¢`).
         - Computes `dir_mid_cents` (`yes_mid` for `UP`, `no_mid` for `DOWN`) and `dir_ask_cents`.
      2. Anchor Strike Binding (`anchor_ticker`, `anchor_strike_val`, `anchor_dir_ask_cents`):
         - Resolves the nearest directional `T`-strike to `anchor_price_p0` (preserving `existing_anchor_ticker`
           when already locked on `/app/data/daily_anchors.json`).
      3. Exact Linear Interpolation of `p0_implied_cents` at `$P_0$`:
         - Linearly interpolates `dir_mid_cents` between the bracketing liquid strikes `K_low <= P_0 <= K_high`
           in `[1.0, 99.0]` cents (eliminating Gold's `$10` strike-step quantization error).
         - Clamps cleanly to the boundary liquid strike's probability if `$P_0$` lies outside `[K_min, K_max]`
           (zero division impossible).
      4. Live Ladder Implied Move (`live_implied_move_usd`) & `Tier-3 Fallback`:
         - Extracts 25th/75th percentile strikes (`yes_mid = 75¢ -> K_75` and `yes_mid = 25¢ -> K_25`) via
           piecewise-linear crossing or `[15¢..85¢]` logit-slope regression across liquid strikes:
           `live_implied_move_usd = clamp(|K_25 - K_75| * 1.15, 15.0, 130.0)` (`volatility_source = "KALSHI_LIVE_LADDER"`).
         - Falls back gracefully to `fallback_atr_14d` (`volatility_source = "PARQUET_ATR_FALLBACK"`) ONLY when
           fewer than 2 liquid `T`-strikes exist on the board.
    """
    is_up = str(predicted_dir or "UP").strip().upper() != "DOWN"
    clean_dir = "UP" if is_up else "DOWN"
    rec_side = "YES" if is_up else "NO"
    safe_fallback_atr = round(max(15.0, min(130.0, float(fallback_atr_14d or 38.0))), 2)
    spread_cap = float(max_quote_spread_cents if max_quote_spread_cents is not None else MAX_P0_BOARD_SPREAD_CENTS)

    by_strike_liquid: Dict[float, Dict[str, Any]] = {}
    all_directional_t: List[Dict[str, Any]] = []

    for raw_m in markets or []:
        if not isinstance(raw_m, dict):
            continue
        if raw_m.get("is_tradable") is False:
            continue
        raw_status = str(raw_m.get("status") or "").strip().lower()
        if raw_status and raw_status not in ("open", "active", "trading"):
            continue
        if not is_directional_threshold_market(raw_m):
            continue

        # Support both normalized market dicts and raw Kalshi V2 dicts seamlessly
        if "yes_bid_cents" in raw_m and "yes_ask_cents" in raw_m and "strike_type" in raw_m:
            nm = raw_m
        else:
            nm = KalshiTradingManager._normalize_market_dict(raw_m)
            if not is_directional_threshold_market(nm):
                continue

        st_type = str(nm.get("strike_type") or "greater").strip().lower()
        if st_type in ("less", "less_or_equal"):
            k_raw = nm.get("cap_strike") if nm.get("cap_strike") is not None else nm.get("floor_strike")
        else:
            k_raw = nm.get("floor_strike") if nm.get("floor_strike") is not None else nm.get("cap_strike")

        if k_raw is None:
            m_tkr = re.search(r"-T(\d+(?:\.\d+)?)$", str(nm.get("ticker") or "").strip().upper())
            if m_tkr:
                k_raw = float(m_tkr.group(1))
        try:
            k_val = round(float(k_raw), 2) if k_raw is not None else 0.0
        except (TypeError, ValueError):
            k_val = 0.0
        if k_val <= 0.0 or math.isnan(k_val) or math.isinf(k_val):
            continue

        yb = nm.get("yes_bid_cents")
        ya = nm.get("yes_ask_cents")
        nb = nm.get("no_bid_cents")
        na = nm.get("no_ask_cents")
        if yb is None and na is not None:
            yb = round(100.0 - float(na), 2)
        if ya is None and nb is not None:
            ya = round(100.0 - float(nb), 2)
        if nb is None and ya is not None:
            nb = round(100.0 - float(ya), 2)
        if na is None and yb is not None:
            na = round(100.0 - float(yb), 2)

        tkr_str = str(nm.get("ticker") or "").strip()
        yb_f = float(yb) if yb is not None else None
        ya_f = float(ya) if ya is not None else None
        nb_f = float(nb) if nb is not None else None
        na_f = float(na) if na is not None else None

        if st_type in ("less", "less_or_equal"):
            # Convert `< K` market to uniform `>= K` orientation for curve interpolation
            above_bid_f, above_ask_f = nb_f, na_f
            below_bid_f, below_ask_f = yb_f, ya_f
        else:
            above_bid_f, above_ask_f = yb_f, ya_f
            below_bid_f, below_ask_f = nb_f, na_f

        dir_bid_f = above_bid_f if is_up else below_bid_f
        dir_ask_f = above_ask_f if is_up else below_ask_f
        raw_spread = (
            round(dir_ask_f - dir_bid_f, 2)
            if (dir_bid_f is not None and dir_ask_f is not None)
            else 999.0
        )

        cand_info: Dict[str, Any] = {
            "ticker": tkr_str,
            "strike_val": k_val,
            "strike_type": st_type,
            "yes_above_bid_cents": above_bid_f,
            "yes_above_ask_cents": above_ask_f,
            "yes_above_mid_cents": (
                round((above_bid_f + above_ask_f) / 2.0, 4)
                if (above_bid_f is not None and above_ask_f is not None)
                else None
            ),
            "dir_bid_cents": round(dir_bid_f, 2) if dir_bid_f is not None else None,
            "dir_ask_cents": round(dir_ask_f, 2) if dir_ask_f is not None else None,
            "dir_mid_cents": (
                round((dir_bid_f + dir_ask_f) / 2.0, 4)
                if (dir_bid_f is not None and dir_ask_f is not None)
                else None
            ),
            "spread_cents": raw_spread,
        }
        all_directional_t.append(cand_info)

        # Strict Rule 1.1 Liquidity & Outlier Filter: `1 <= bid <= ask <= 99` and `ask - bid <= 14`
        if (
            dir_bid_f is None
            or dir_ask_f is None
            or above_bid_f is None
            or above_ask_f is None
            or dir_bid_f < 1.0 - 1e-9
            or dir_ask_f > 99.0 + 1e-9
            or dir_bid_f > dir_ask_f + 1e-9
            or (dir_ask_f - dir_bid_f) > spread_cap + 1e-9
        ):
            continue

        prev_k = by_strike_liquid.get(k_val)
        if prev_k is None or raw_spread < prev_k["spread_cents"]:
            by_strike_liquid[k_val] = cand_info

    liquid_pts = [by_strike_liquid[k] for k in sorted(by_strike_liquid.keys())]

    # Resolve reference P0 (explicit locked P0 if provided, else 50¢ crossing of liquid strikes)
    ref_p0: Optional[float] = None
    if anchor_price_p0 is not None:
        try:
            p0_clean = round(float(anchor_price_p0), 2)
            if p0_clean > 0 and not math.isnan(p0_clean) and not math.isinf(p0_clean):
                ref_p0 = p0_clean
        except (TypeError, ValueError):
            ref_p0 = None

    if ref_p0 is None and liquid_pts:
        for idx in range(len(liquid_pts) - 1):
            lo_pt, hi_pt = liquid_pts[idx], liquid_pts[idx + 1]
            y_lo = float(lo_pt["yes_above_mid_cents"])
            y_hi = float(hi_pt["yes_above_mid_cents"])
            if y_lo >= 50.0 >= y_hi and y_lo > y_hi:
                frac_50 = (y_lo - 50.0) / (y_lo - y_hi)
                ref_p0 = round(lo_pt["strike_val"] + frac_50 * (hi_pt["strike_val"] - lo_pt["strike_val"]), 2)
                break
        if ref_p0 is None:
            closest_50 = min(liquid_pts, key=lambda p: abs(float(p["yes_above_mid_cents"]) - 50.0))
            ref_p0 = round(float(closest_50["strike_val"]), 2)

    # Rule 1.2: Nearest directional T-strike to `anchor_price_p0` (`anchor_ticker`, `anchor_strike_val`, `anchor_dir_ask_cents`)
    anchor_item: Optional[Dict[str, Any]] = None
    clean_existing_tkr = (existing_anchor_ticker or "").strip()
    if clean_existing_tkr:
        anchor_item = next(
            (p for p in liquid_pts if p["ticker"] == clean_existing_tkr),
            next((p for p in all_directional_t if p["ticker"] == clean_existing_tkr), None),
        )
    if anchor_item is None and ref_p0 is not None:
        search_pool = liquid_pts if liquid_pts else all_directional_t
        if search_pool:
            anchor_item = min(
                search_pool,
                key=lambda p: (abs(float(p["strike_val"]) - ref_p0), float(p["spread_cents"])),
            )

    # Rule 1.3: Exact linear interpolation of `p0_implied_cents` at `ref_p0` in `[1.0, 99.0]`
    p0_implied_cents: Optional[float] = None
    if ref_p0 is not None and liquid_pts:
        if len(liquid_pts) == 1 or ref_p0 <= liquid_pts[0]["strike_val"] + 1e-9:
            raw_p0_c = float(liquid_pts[0]["dir_mid_cents"])
        elif ref_p0 >= liquid_pts[-1]["strike_val"] - 1e-9:
            raw_p0_c = float(liquid_pts[-1]["dir_mid_cents"])
        else:
            raw_p0_c = float(liquid_pts[-1]["dir_mid_cents"])
            for idx in range(len(liquid_pts) - 1):
                lo_pt = liquid_pts[idx]
                hi_pt = liquid_pts[idx + 1]
                k_lo = float(lo_pt["strike_val"])
                k_hi = float(hi_pt["strike_val"])
                if k_lo - 1e-9 <= ref_p0 <= k_hi + 1e-9:
                    dk = k_hi - k_lo
                    c_lo = float(lo_pt["dir_mid_cents"])
                    c_hi = float(hi_pt["dir_mid_cents"])
                    if abs(dk) <= 1e-9:
                        raw_p0_c = (c_lo + c_hi) / 2.0
                    else:
                        w = (ref_p0 - k_lo) / dk
                        raw_p0_c = c_lo + w * (c_hi - c_lo)
                    break
        p0_implied_cents = round(max(1.0, min(99.0, raw_p0_c)), 2)

    # Rule 1.4: Live Ladder Implied Move (`|K_25 - K_75| * 1.15` clamped `[15.0, 130.0]`) vs Tier-3 Parquet ATR Fallback
    k_75: Optional[float] = None
    k_25: Optional[float] = None
    if len(liquid_pts) < 2:
        volatility_source = "PARQUET_ATR_FALLBACK"
        live_implied_move_usd = safe_fallback_atr
    else:
        volatility_source = "KALSHI_LIVE_LADDER"

        def _interp_crossing_yes_cents(target_yes_c: float) -> Optional[float]:
            for idx in range(len(liquid_pts) - 1):
                k_a = float(liquid_pts[idx]["strike_val"])
                y_a = float(liquid_pts[idx]["yes_above_mid_cents"])
                k_b = float(liquid_pts[idx + 1]["strike_val"])
                y_b = float(liquid_pts[idx + 1]["yes_above_mid_cents"])
                if (y_a - target_yes_c) * (y_b - target_yes_c) <= 0.0 and abs(y_a - y_b) > 1e-6:
                    frac = (target_yes_c - y_a) / (y_b - y_a)
                    return k_a + frac * (k_b - k_a)
            return None

        k_75 = _interp_crossing_yes_cents(75.0)
        k_25 = _interp_crossing_yes_cents(25.0)

        if k_75 is None or k_25 is None:
            # Logit-slope regression across liquid strikes in `[15¢..85¢]` (or full liquid set if <2 in 15..85¢)
            interior_pts = [
                p for p in liquid_pts if 15.0 - 1e-9 <= float(p["yes_above_mid_cents"]) <= 85.0 + 1e-9
            ]
            reg_pool = interior_pts if len(interior_pts) >= 2 else liquid_pts
            ks: List[float] = []
            logits: List[float] = []
            for p in reg_pool:
                prob = max(0.01, min(0.99, float(p["yes_above_mid_cents"]) / 100.0))
                ks.append(float(p["strike_val"]))
                logits.append(math.log(prob / (1.0 - prob)))

            mean_k = sum(ks) / len(ks)
            mean_l = sum(logits) / len(logits)
            denom_k = sum((kv - mean_k) ** 2 for kv in ks)
            cov_kl = sum((kv - mean_k) * (lv - mean_l) for kv, lv in zip(ks, logits))
            slope_dl_dk = (cov_kl / denom_k) if denom_k > 1e-9 else 0.0

            if abs(slope_dl_dk) > 1e-6:
                ln3 = math.log(3.0)
                if k_75 is None:
                    k_75 = mean_k + (ln3 - mean_l) / slope_dl_dk
                if k_25 is None:
                    k_25 = mean_k + (-ln3 - mean_l) / slope_dl_dk

        if k_75 is not None and k_25 is not None:
            raw_move = abs(k_25 - k_75) * 1.15
            live_implied_move_usd = round(
                max(MIN_LIVE_IMPLIED_MOVE_USD, min(MAX_LIVE_IMPLIED_MOVE_USD, raw_move)),
                2,
            )
        else:
            # Degenerate flat ladder (all strikes identical mid): clamp fallback ATR inside [15.0, 130.0]
            live_implied_move_usd = round(
                max(MIN_LIVE_IMPLIED_MOVE_USD, min(MAX_LIVE_IMPLIED_MOVE_USD, safe_fallback_atr)),
                2,
            )

    return {
        "volatility_source": volatility_source,
        "predicted_dir": clean_dir,
        "recommended_side": rec_side,
        "anchor_price_p0": ref_p0,
        "p0_implied_cents": p0_implied_cents,
        "live_implied_move_usd": live_implied_move_usd,
        "k_75": round(k_75, 2) if k_75 is not None else None,
        "k_25": round(k_25, 2) if k_25 is not None else None,
        "anchor_ticker": anchor_item["ticker"] if (anchor_item and anchor_item.get("ticker")) else (clean_existing_tkr or None),
        "anchor_strike_val": anchor_item["strike_val"] if anchor_item else None,
        "anchor_dir_ask_cents": anchor_item["dir_ask_cents"] if anchor_item else None,
        "anchor_dir_mid_cents": (
            round(float(anchor_item["dir_mid_cents"]), 2)
            if (anchor_item and anchor_item.get("dir_mid_cents") is not None)
            else None
        ),
        "liquid_strikes_count": len(liquid_pts),
        "liquid_strikes": liquid_pts,
    }


class KalshiTradingManager:
    """
    Thread-safe Kalshi Trade API v2 Client, Public Market Board Cache, Empirical Twin Strike Matcher,
    Dry-Run Paper Blotter, and Live V2 Execution Manager.
    """

    compute_live_p0_board_metrics = staticmethod(compute_live_p0_board_metrics)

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
        self._migrate_weekly_100_risk_caps_once()

    def _migrate_weekly_100_risk_caps_once(self) -> None:
        """
        One-time non-destructive migration on existing `/app/data/kalshi_auth.json`:
        upgrades `max_order_usd` (< 100 -> 100.0) and `max_daily_exposure_usd` (< 301 -> 301.0)
        so $100 weekly `KXGOLDW` and concurrent $50 daily + $100 weekly orders are never blocked,
        while preserving `api_key_id`, `private_key_pem`, `env`, and `paper_bankroll_usd` verbatim.
        """
        with self._lock:
            if not self.auth_file.exists():
                return
            existing = self._load_saved_config_raw()
            if not existing or existing.get("weekly_100_risk_caps_migrated"):
                return
            migrated = dict(existing)
            cur_max_ord = float(migrated.get("max_order_usd") or 0.0)
            cur_max_daily = float(migrated.get("max_daily_exposure_usd") or 0.0)
            migrated["max_order_usd"] = round(max(cur_max_ord, DEFAULT_MAX_ORDER_USD), 2)
            migrated["max_daily_exposure_usd"] = round(max(cur_max_daily, DEFAULT_MAX_DAILY_EXPOSURE_USD), 2)
            migrated["weekly_100_risk_caps_migrated"] = True
            self._write_saved_config_raw(migrated)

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
            "weekly_100_risk_caps_migrated": True,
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
                "weekly_100_risk_caps_migrated": True,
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
        timeout_override: Optional[float] = None,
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

            req_kwargs: Dict[str, Any] = {
                "method": method.upper(),
                "url": full_url,
                "params": params,
                "json": json_body,
                "headers": headers,
            }
            if timeout_override is not None and timeout_override > 0:
                req_kwargs["timeout"] = float(timeout_override)

            try:
                resp = self._http.request(**req_kwargs)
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

    def fetch_event_session_open_implied_spot(
        self,
        *,
        series_ticker: str,
        event_ticker: str,
        target_date: str,
        markets: Optional[List[Dict[str, Any]]] = None,
        timeout_sec: float = 3.0,
    ) -> Optional[float]:
        """
        Recover the `T-1 18:00 ET` evening gold session opening implied spot (`50¢` crossing)
        from Kalshi Trade API v2 public event candlesticks (`GET /series/{series}/events/{event}/candlesticks`)
        with a strict 3-second timeout. Returns `None` on timeout or any error without ever raising.
        """
        clean_series = (series_ticker or "KXGOLDD").strip().upper()
        clean_event = (event_ticker or "").strip().upper()
        if not clean_series or not clean_event or not target_date:
            return None
        try:
            t_date = datetime.date.fromisoformat(str(target_date).strip())
            t_minus_1 = t_date - datetime.timedelta(days=1)
            open_1800_et = datetime.datetime(
                t_minus_1.year, t_minus_1.month, t_minus_1.day, 18, 0, 0, tzinfo=NY_TZ
            )
            start_ts = int(open_1800_et.timestamp())
            end_ts = start_ts + 3600

            if "_cached_public_get" in self.__dict__ and "_request_kalshi" not in self.__dict__:
                raw = self._cached_public_get(
                    cache_key=f"candlesticks:{clean_event}:{start_ts}",
                    endpoint_path=f"/series/{clean_series}/events/{clean_event}/candlesticks",
                    params={"start_ts": start_ts, "end_ts": end_ts, "period_interval": 60},
                    force_refresh=True,
                )
            else:
                raw = self._request_kalshi(
                    method="GET",
                    endpoint_path=f"/series/{clean_series}/events/{clean_event}/candlesticks",
                    params={"start_ts": start_ts, "end_ts": end_ts, "period_interval": 60},
                    authenticated=False,
                    timeout_override=max(0.5, float(timeout_sec)),
                )
            if not isinstance(raw, dict):
                return None

            mkt_by_tkr: Dict[str, Dict[str, Any]] = {
                str(m.get("ticker") or "").strip().upper(): m
                for m in (markets or [])
                if isinstance(m, dict) and m.get("ticker")
            }

            tickers_list = raw.get("market_tickers") or []
            candles_matrix = raw.get("market_candlesticks") or []
            synth_markets: List[Dict[str, Any]] = []

            for tkr_raw, candle_seq in zip(tickers_list, candles_matrix):
                tkr = str(tkr_raw or "").strip().upper()
                if not tkr or not isinstance(candle_seq, list) or not candle_seq:
                    continue
                ref_m = mkt_by_tkr.get(tkr)
                strike_type = str((ref_m or {}).get("strike_type") or "")
                floor_strike = (ref_m or {}).get("floor_strike")
                if floor_strike is None:
                    m_t = re.search(r"-T(\d+(?:\.\d+)?)$", tkr)
                    if not m_t:
                        continue
                    floor_strike = float(m_t.group(1))
                    strike_type = strike_type or "greater"
                if strike_type not in ("greater", "greater_or_equal"):
                    continue

                yb_c: Optional[float] = None
                ya_c: Optional[float] = None
                for c_item in candle_seq:
                    if not isinstance(c_item, dict):
                        continue
                    yb_obj = c_item.get("yes_bid") if isinstance(c_item.get("yes_bid"), dict) else {}
                    ya_obj = c_item.get("yes_ask") if isinstance(c_item.get("yes_ask"), dict) else {}
                    cand_yb = parse_kalshi_price_to_cents(yb_obj, "open_dollars", "open")
                    if cand_yb is None:
                        cand_yb = parse_kalshi_price_to_cents(yb_obj, "close_dollars", "close")
                    cand_ya = parse_kalshi_price_to_cents(ya_obj, "open_dollars", "open")
                    if cand_ya is None:
                        cand_ya = parse_kalshi_price_to_cents(ya_obj, "close_dollars", "close")
                    if cand_yb is not None or cand_ya is not None:
                        yb_c = cand_yb
                        ya_c = cand_ya
                        if not ((yb_c is None or yb_c <= 0.0) and (ya_c is None or ya_c >= 100.0)):
                            break

                if yb_c is None and ya_c is None:
                    continue
                synth_markets.append(
                    {
                        "ticker": tkr,
                        "strike_type": strike_type,
                        "floor_strike": float(floor_strike),
                        "yes_bid_cents": yb_c,
                        "yes_ask_cents": ya_c,
                    }
                )

            if not synth_markets:
                return None
            return self._estimate_implied_spot_from_markets(synth_markets)
        except Exception:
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
        min_net_edge_cents: float = DEFAULT_MIN_NET_EDGE_CENTS,
        min_ev_per_dollar: float = DEFAULT_MIN_EV_PER_DOLLAR,
        min_ask_cents: int = DEFAULT_MIN_ASK_CENTS,
        max_ask_cents: int = DEFAULT_MAX_ASK_CENTS,
        max_spread_cents: int = DEFAULT_MAX_SPREAD_CENTS,
        runner_tp_cents: Optional[int] = None,
        anchor_daily_pending_to_spot: bool = False,
        tranche_budget_cap_usd: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Fetch live Kalshi markets for `[daily_series, weekly_series]`, enforce strict `timeframe`
        horizon isolation (`daily` <-> `KXGOLDD` + final-24h Friday `KXGOLDW`; `weekly` <-> `KXGOLDW`),
        apply daily stale-sheet `implied_spot_price` `$P_0$` fix while preserving weekly `Week_Open_Price`,
        evaluate exact Excel twin probabilities (`Date < Target`, `N = N_UP + N_DOWN`), and build
        Strategy 4: Adaptive Hybrid Consensus (14¢..62¢) + Waterfall + Free-Roll Exit Recommendation.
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

        # Resolve DUAL_ATM_PULLBACK_V1 Consensus & Signal Probability `q` metadata
        up_twins_cnt = int(kalshi_targets.get("up_twins") or 0)
        down_twins_cnt = int(kalshi_targets.get("down_twins") or 0)
        aligned_cnt_raw = kalshi_targets.get("aligned_count")
        aligned_cnt = (
            int(aligned_cnt_raw)
            if aligned_cnt_raw is not None
            else (up_twins_cnt if predicted_dir == "UP" else down_twins_cnt)
        )
        tot_twins_cnt = int(kalshi_targets.get("total_twins") or n_twins or 0)
        signal_win_prob_q = round(aligned_cnt / float(tot_twins_cnt), 6) if tot_twins_cnt > 0 else 0.75

        raw_cs = consensus_sizing or kalshi_targets.get("consensus_sizing") or {}
        cs_enabled = bool(consensus_sizing_enabled)
        raw_tier = str(raw_cs.get("tier") or "FULL").upper()
        raw_mult_val = float(raw_cs.get("raw_multiplier") if raw_cs.get("raw_multiplier") is not None else 1.0)
        vote_lbl = str(raw_cs.get("vote_ratio_label") or "3/3")

        c2_ref_45 = compute_dual_pullback_unit_cost_c2(DUAL_P2_LIMIT_3OF3_CENTS)
        w1_be_45 = round(1.0 - c2_ref_45, 4)
        full_w1_ref = 0.60 if signal_win_prob_q >= 0.80 - 1e-9 else w1_be_45
        full_anchor_pct_ref = int(round(full_w1_ref * 100))
        full_pullback_pct_ref = 100 - full_anchor_pct_ref
        full_split_ref = f"{full_anchor_pct_ref}/{full_pullback_pct_ref}"

        if raw_tier == "CAUTIOUS":
            raw_anchor_w, raw_accel_w, raw_runner_w = 50, 50, 0
            raw_split_dual = "50/50"
            raw_dual_badge = (
                f"توافق احتیاطی ({vote_lbl}) ⚠️ · سایز ۵۰٪ (0.50x) · دو پوزیشنی ۵۰/۵۰ (لیمیت پولبک ۴۳¢)"
            )
        elif raw_tier == "CONTRARIAN":
            raw_anchor_w, raw_accel_w, raw_runner_w = 100, 0, 0
            raw_split_dual = "100/0"
            raw_dual_badge = (
                f"خلاف اجماع مرجع ({vote_lbl}) ⛔ · سایز دفاعی ۲۵٪ (0.25x) · فقط پله ۱ ATM ۱۰۰/۰"
            )
        elif raw_tier == "STRONG":
            raw_anchor_w, raw_accel_w, raw_runner_w = full_anchor_pct_ref, full_pullback_pct_ref, 0
            raw_split_dual = full_split_ref
            raw_dual_badge = (
                f"توافق قوی ({vote_lbl}) ★ · سایز ۸۰٪ (0.80x) · دو پوزیشنی {full_split_ref} "
                f"(q={signal_win_prob_q * 100:.0f}% · لیمیت پولبک ۴۵¢)"
            )
        else:  # FULL (3/3, 5/5, 1/1)
            raw_anchor_w, raw_accel_w, raw_runner_w = full_anchor_pct_ref, full_pullback_pct_ref, 0
            raw_split_dual = full_split_ref
            raw_dual_badge = (
                f"توافق کامل ({vote_lbl}) ★ · سایز ۱۰۰٪ (1.00x) · دو پوزیشنی {full_split_ref} "
                f"(q={signal_win_prob_q * 100:.0f}% · لیمیت پولبک ۴۵¢)"
            )

        eff_mult = round(raw_mult_val if cs_enabled else 1.0, 2)
        eff_anchor_w = raw_anchor_w if cs_enabled else full_anchor_pct_ref
        eff_accel_w = raw_accel_w if cs_enabled else full_pullback_pct_ref
        eff_runner_w = 0
        eff_sniper_w = eff_accel_w
        eff_split_lbl = raw_split_dual if cs_enabled else full_split_ref

        eff_cs: Dict[str, Any] = {
            **raw_cs,
            "enabled": cs_enabled,
            "consensus_sizing_enabled": cs_enabled,
            "strategy_id": DUAL_PULLBACK_STRATEGY_ID,
            "strategy_badge_fa": DUAL_PULLBACK_BADGE_FA,
            "tier": raw_tier,
            "predicted_dir": predicted_dir,
            "signal_win_prob_q": signal_win_prob_q,
            "raw_multiplier": round(raw_mult_val, 2),
            "effective_multiplier": eff_mult,
            "multiplier": eff_mult,
            "raw_anchor_weight_pct": raw_anchor_w,
            "raw_accelerator_weight_pct": raw_accel_w,
            "raw_runner_weight_pct": raw_runner_w,
            "raw_sniper_weight_pct": raw_accel_w + raw_runner_w,
            "anchor_weight_pct": eff_anchor_w,
            "accelerator_weight_pct": eff_accel_w,
            "runner_weight_pct": eff_runner_w,
            "sniper_weight_pct": eff_sniper_w,
            "raw_barbell_split_label": raw_split_dual,
            "barbell_split_label": eff_split_lbl,
            "badge_text": raw_dual_badge,
            "effective_badge_text": (
                raw_dual_badge
                if cs_enabled
                else f"ضریب هوشمند غیرفعال · سایز ۱۰۰٪ (1.00x) · دو پوزیشنی {full_split_ref} [وضعیت توافق: {raw_tier}]"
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
                    "is_directional_threshold": is_directional_threshold_market(m),
                    "total_twins": n_twins,
                    "yes_win_count": yes_wins,
                    "no_win_count": no_wins,
                    "fair_yes_prob": round(fair_yes_prob, 6),
                    "fair_no_prob": round(fair_no_prob, 6),
                    "fair_yes_cents": fair_yes_cents,
                    "fair_no_cents": fair_no_cents,
                    "fair_value_cents": sig_fair_cents,
                    "net_edge_cents": sig_eval["net_edge_cents"],
                    "ev_per_dollar": sig_eval.get("ev_per_dollar"),
                    "ev_per_dollar_pct": sig_eval.get("ev_per_dollar_pct"),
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

        barbell_plan = self._select_dual_atm_pullback_pair(
            markets=enriched_markets,
            predicted_dir=predicted_dir,
            bankroll_usd=active_bankroll,
            max_order_usd=eff_max_order_usd,
            remaining_daily_exposure_usd=remaining_daily_exp,
            consensus_sizing=eff_cs,
            signal_win_prob=signal_win_prob_q,
            max_spread_cents=int(max_spread_cents),
            budget_cap_usd=tranche_budget_cap_usd,
        )
        if barbell_plan.get("split_label"):
            eff_split_lbl = str(barbell_plan["split_label"])
            eff_cs["barbell_split_label"] = eff_split_lbl
            eff_cs["anchor_weight_pct"] = int(barbell_plan.get("anchor_weight_pct", eff_anchor_w))
            eff_cs["sniper_weight_pct"] = int(barbell_plan.get("sniper_weight_pct", eff_sniper_w))
            eff_cs["w1"] = barbell_plan.get("w1")
            eff_cs["w2"] = barbell_plan.get("w2")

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
            "strategy_id": DUAL_PULLBACK_STRATEGY_ID,
            "strategy_badge_fa": DUAL_PULLBACK_BADGE_FA,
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
            "signal_win_prob_q": signal_win_prob_q,
            "scaling_mode": scaling_mode,
            "base_price": base_price,
            "base_price_source": base_price_source,
            "updated_kalshi_targets": kalshi_targets if reanchored_to_implied_spot else None,
            "total_twins": n_twins,
            "up_twins": up_twins_cnt,
            "down_twins": down_twins_cnt,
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
    def _select_dual_atm_pullback_pair(
        markets: List[Dict[str, Any]],
        predicted_dir: str,
        bankroll_usd: float,
        max_order_usd: float,
        remaining_daily_exposure_usd: float,
        consensus_sizing: Optional[Dict[str, Any]] = None,
        signal_win_prob: Optional[float] = None,
        max_spread_cents: int = DEFAULT_MAX_SPREAD_CENTS,
        budget_cap_usd: Optional[float] = None,
        consensus_sizing_enabled: Optional[bool] = None,
    ) -> Dict[str, Any]:
        """
        DUAL_ATM_PULLBACK_V1: Position 1 ATM (~50¢, No-TP) + Position 2 Resting Pullback Limit Buy (No-TP, 11:30 ET Auto-Expiry):
          1. Directional `T`-strikes ONLY (zero `B`-brackets) with valid quotes `1 <= side_bid <= side_ask <= 99`
             and `side_ask - side_bid <= max_spread_cents` (12¢). `side = "YES"` for `UP`, `side = "NO"` for `DOWN`.
          2. Position 1 (`role="atm_50"`): closest `side_ask` to `50¢` inside primary `[42, 60]` cents
             (or fallback `[38, 64]` cents for Gold $10 strike steps). Buying `< 38¢` or `> 64¢` is strictly prohibited!
             Immediate execution, `hold_to_settlement = True`, ZERO Take-Profit.
          3. Position 2 (`role="pullback_limit"`): symmetric safer behind-strike (`strike_2 < strike_1` for `UP`,
             `strike_2 > strike_1` for `DOWN`) with `side_ask_2 > side_ask_1`:
             - Closest to `63¢` inside `[56, 78]` cents; if all safer strikes are `> 78¢`, picks nearest adjacent
               safer strike to `strike_1` (or remaining safer strike with `side_ask_2 > side_ask_1` and `side_bid_2 >= 37`).
             - Non-Crossing Resting Limit Guard: `target_limit_cents = 43` on `2/3 CAUTIOUS` else `45`,
               `limit_2_cents = clamp(min(target_limit_cents, side_bid_2 - 2, side_ask_2 - 3), 35, 48)` (strictly `< side_bid_2`).
             - Resting Limit Buy (`order_status="RESTING"`, `cancel_after_et="11:30"`), `hold_to_settlement = True`, ZERO Take-Profit.
          4. Exact Mathematical Sizing from Signal Win Probability `q` and Consensus:
             - `B_eff`: `1.00 * max_budget_usd` on `3/3` (`FULL`), `0.50 * max_budget_usd` on `2/3 CAUTIOUS` (when smart sizing enabled).
             - `c2 = (limit_2_cents / 100.0) + maker_fee_per_contract(limit_2_cents)`.
             - `3/3` & `q >= 0.80`: `w1 = 0.60, w2 = 0.40` (`limit_2 target = 45¢`).
             - `3/3` & `q < 0.80`: `w1 = round(1.0 - c2, 4)` (≈ `0.5457`), `w2 = round(1.0 - w1, 4)` (≈ `0.4543`) (`limit_2 target = 45¢`).
             - `2/3 CAUTIOUS` (smart sizing enabled): `w1 = 0.50, w2 = 0.50` (`limit_2 target = 43¢`).
             - `N1` integer contracts with Taker fee in `B_eff * w1`; `N2` integer contracts with Maker fee in
               `B_rem = B_eff - cost_1`, strictly guaranteeing `cost_1 + committed_cost_2 <= min(B_eff, max_order_usd)`.
        """
        fa_digits = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")

        def _fa_pct(val: float) -> str:
            return f"{str(int(round(val))).translate(fa_digits)}٪"

        is_up = str(predicted_dir or "UP").strip().upper() != "DOWN"
        side = "YES" if is_up else "NO"

        cs = consensus_sizing or {}
        cs_enabled = bool(consensus_sizing_enabled if consensus_sizing_enabled is not None else cs.get("enabled", True))
        tier = str(cs.get("tier") or "FULL").upper()
        raw_mult = float(
            cs.get("effective_multiplier")
            if cs.get("effective_multiplier") is not None
            else (0.50 if tier == "CAUTIOUS" else (0.25 if tier == "CONTRARIAN" else 1.00))
        )
        eff_mult = max(0.0, min(1.0, raw_mult if cs_enabled else 1.0))

        hard_cap = round(
            max(0.0, min(float(max_order_usd), float(remaining_daily_exposure_usd), float(bankroll_usd))),
            2,
        )
        raw_total_budget = hard_cap
        if budget_cap_usd is not None:
            effective_budget_usd = round(max(0.0, min(float(budget_cap_usd), hard_cap)), 2)
        else:
            effective_budget_usd = round(min(raw_total_budget * eff_mult, hard_cap), 2)

        eff_max_spread = max(1, int(max_spread_cents))

        def _max_affordable_taker(price_cents_int: int, cap_usd: float) -> int:
            if price_cents_int < 1 or price_cents_int > 99 or cap_usd <= 0.0:
                return 0
            p_d = round(price_cents_int / 100.0, 4)
            min_one = round(p_d + compute_kalshi_taker_fee_dollars(1, p_d), 2)
            if cap_usd + 1e-9 < min_one:
                return 0
            c_try = max(1, int(math.floor((cap_usd + 1e-9) / p_d)))
            while c_try > 0:
                f_c = compute_kalshi_taker_fee_dollars(c_try, p_d)
                if round(c_try * p_d + f_c, 2) <= cap_usd + 1e-9:
                    return c_try
                c_try -= 1
            return 0

        def _max_affordable_maker(price_cents_int: int, cap_usd: float) -> int:
            if price_cents_int < 1 or price_cents_int > 99 or cap_usd <= 0.0:
                return 0
            p_d = round(price_cents_int / 100.0, 4)
            min_one = round(p_d + compute_kalshi_maker_fee_dollars(1, p_d), 2)
            if cap_usd + 1e-9 < min_one:
                return 0
            c_try = max(1, int(math.floor((cap_usd + 1e-9) / p_d)))
            while c_try > 0:
                f_c = compute_kalshi_maker_fee_dollars(c_try, p_d)
                if round(c_try * p_d + f_c, 2) <= cap_usd + 1e-9:
                    return c_try
                c_try -= 1
            return 0

        q_ref_default = float(
            signal_win_prob
            if signal_win_prob is not None
            else (cs.get("signal_win_prob_q") if cs.get("signal_win_prob_q") is not None else 0.75)
        )
        q_ref_default = max(0.0, min(1.0, q_ref_default))
        c2_default = compute_dual_pullback_unit_cost_c2(
            DUAL_P2_LIMIT_2OF3_CENTS if (cs_enabled and tier == "CAUTIOUS") else DUAL_P2_LIMIT_3OF3_CENTS
        )
        if cs_enabled and tier == "CONTRARIAN":
            def_w1, def_w2 = 1.0, 0.0
        elif cs_enabled and tier == "CAUTIOUS":
            def_w1, def_w2 = 0.50, 0.50
        elif q_ref_default >= 0.80 - 1e-9:
            def_w1, def_w2 = 0.60, 0.40
        else:
            def_w1 = round(1.0 - c2_default, 4)
            def_w2 = round(1.0 - def_w1, 4)

        def_anchor_pct = int(round(def_w1 * 100))
        def_sniper_pct = 100 - def_anchor_pct
        def_split_lbl = f"{def_anchor_pct}/{def_sniper_pct}"

        def _empty_dual_plan(reason_fa: str) -> Dict[str, Any]:
            return {
                "available": False,
                "strategy_id": DUAL_PULLBACK_STRATEGY_ID,
                "strategy_badge_fa": DUAL_PULLBACK_BADGE_FA,
                "side": side,
                "reason": reason_fa,
                "w1": def_w1,
                "w2": def_w2,
                "signal_win_prob_q": round(q_ref_default, 4),
                "unit_cost_c2": round(c2_default, 6),
                "anchor_weight_pct": def_anchor_pct,
                "accelerator_weight_pct": def_sniper_pct,
                "runner_weight_pct": 0,
                "sniper_weight_pct": def_sniper_pct,
                "base_split_label": def_split_lbl,
                "effective_split_label": def_split_lbl,
                "split_label": def_split_lbl,
                "waterfall_applied": False,
                "sizing_multiplier": round(eff_mult, 2),
                "raw_budget_usd": raw_total_budget,
                "recommended_budget_usd": effective_budget_usd,
                "anchor_contracts": 0,
                "accelerator_contracts": 0,
                "runner_contracts": 0,
                "sniper_contracts": 0,
                "consensus_sizing": cs or None,
                "legs": [],
                "anchor_leg": None,
                "accelerator_leg": None,
                "runner_leg": None,
                "safe_anchor": None,
                "sniper_leg": None,
                "total_cost_usd": 0.0,
                "total_fee_usd": 0.0,
                "total_max_payout_usd": 0.0,
                "total_max_profit_usd": 0.0,
            }

        if effective_budget_usd <= 0.0:
            return _empty_dual_plan("بودجه فعال یا سقف ریسک روزانه باقی‌مانده برای ثبت سفارش کافی نیست.")

        # 1) Screen valid directional threshold `T`-strikes (`1 <= side_bid <= side_ask <= 99` and `spread <= 12¢`)
        valid_t_pool: List[Dict[str, Any]] = []
        for raw_m in markets or []:
            if not isinstance(raw_m, dict):
                continue
            if raw_m.get("is_tradable") is False:
                continue
            raw_st = str(raw_m.get("status") or "").strip().lower()
            if raw_st and raw_st not in ("open", "active", "trading"):
                continue
            if not is_directional_threshold_market(raw_m):
                continue

            if "yes_bid_cents" in raw_m and "yes_ask_cents" in raw_m and "strike_type" in raw_m:
                m = raw_m
            else:
                m = KalshiTradingManager._normalize_market_dict(raw_m)
                if not is_directional_threshold_market(m):
                    continue

            st_type = str(m.get("strike_type") or "greater").strip().lower()
            if st_type not in ("greater", "greater_or_equal"):
                continue

            k_raw = m.get("floor_strike") if m.get("floor_strike") is not None else m.get("sort_strike")
            if k_raw is None:
                m_tkr = re.search(r"-T(\d+(?:\.\d+)?)$", str(m.get("ticker") or "").strip().upper())
                if m_tkr:
                    k_raw = float(m_tkr.group(1))
            try:
                strike_val = round(float(k_raw), 2) if k_raw is not None else 0.0
            except (TypeError, ValueError):
                strike_val = 0.0
            if strike_val <= 0.0 or math.isnan(strike_val) or math.isinf(strike_val):
                continue

            yb = m.get("yes_bid_cents")
            ya = m.get("yes_ask_cents")
            nb = m.get("no_bid_cents")
            na = m.get("no_ask_cents")
            if yb is None and na is not None:
                yb = round(100.0 - float(na), 2)
            if ya is None and nb is not None:
                ya = round(100.0 - float(nb), 2)
            if nb is None and ya is not None:
                nb = round(100.0 - float(ya), 2)
            if na is None and yb is not None:
                na = round(100.0 - float(yb), 2)

            raw_bid = yb if side == "YES" else nb
            raw_ask = ya if side == "YES" else na
            if raw_bid is None or raw_ask is None:
                continue
            try:
                bid_f = float(raw_bid)
                ask_f = float(raw_ask)
            except (TypeError, ValueError):
                continue
            if (
                math.isnan(bid_f)
                or math.isnan(ask_f)
                or math.isinf(bid_f)
                or math.isinf(ask_f)
                or bid_f < 1.0 - 1e-9
                or ask_f > 99.0 + 1e-9
                or bid_f > ask_f + 1e-9
            ):
                continue
            spread_f = round(ask_f - bid_f, 2)
            if spread_f > float(eff_max_spread) + 1e-9:
                continue
            bid_int = int(round(bid_f))
            ask_int = int(round(ask_f))
            if not (1 <= bid_int <= ask_int <= 99):
                continue

            q_strike = float(
                (m.get("fair_yes_prob") if side == "YES" else m.get("fair_no_prob"))
                if (m.get("fair_yes_prob") is not None or m.get("fair_no_prob") is not None)
                else q_ref_default
            )
            fair_c = float(
                (m.get("fair_yes_cents") if side == "YES" else m.get("fair_no_cents"))
                if (m.get("fair_yes_cents") is not None or m.get("fair_no_cents") is not None)
                else round(q_strike * 100.0, 2)
            )
            valid_t_pool.append(
                {
                    "market": m,
                    "ticker": str(m.get("ticker") or "").strip(),
                    "strike_val": strike_val,
                    "bid_f": bid_f,
                    "ask_f": ask_f,
                    "bid_int": bid_int,
                    "ask_int": ask_int,
                    "spread_f": spread_f,
                    "q_strike": q_strike,
                    "fair_cents": fair_c,
                }
            )

        if not valid_t_pool:
            return _empty_dual_plan(
                f"هیچ استرایک جهت‌دار T-strike با مظنه معتبر (1 ≤ Bid ≤ Ask ≤ 99) و اسپرد ≤ {eff_max_spread}¢ یافت نشد."
            )

        # 2) Position 1 (`Leg 1 - ATM_50`): primary `[42, 60]¢`, fallback `[38, 64]¢` (< 38¢ and > 64¢ strictly banned!)
        p1_primary = [
            c
            for c in valid_t_pool
            if DUAL_P1_PRIMARY_MIN_ASK_CENTS <= c["ask_int"] <= DUAL_P1_PRIMARY_MAX_ASK_CENTS
        ]
        if p1_primary:
            p1_pool = p1_primary
            p1_window_used = [DUAL_P1_PRIMARY_MIN_ASK_CENTS, DUAL_P1_PRIMARY_MAX_ASK_CENTS]
        else:
            p1_pool = [
                c
                for c in valid_t_pool
                if DUAL_P1_FALLBACK_MIN_ASK_CENTS <= c["ask_int"] <= DUAL_P1_FALLBACK_MAX_ASK_CENTS
            ]
            p1_window_used = [DUAL_P1_FALLBACK_MIN_ASK_CENTS, DUAL_P1_FALLBACK_MAX_ASK_CENTS]

        if not p1_pool:
            return _empty_dual_plan(
                f"در بازه مجاز ATM پله ۱ [{DUAL_P1_PRIMARY_MIN_ASK_CENTS}¢..{DUAL_P1_PRIMARY_MAX_ASK_CENTS}¢] "
                f"(پشتیبان [{DUAL_P1_FALLBACK_MIN_ASK_CENTS}¢..{DUAL_P1_FALLBACK_MAX_ASK_CENTS}¢]) استرایک معتبری یافت نشد "
                "(خرید زیر ۳۸¢ و بالای ۶۴¢ مطلقاً ممنوع است)."
            )

        pick_1 = min(
            p1_pool,
            key=lambda c: (
                round(abs(c["ask_f"] - float(DUAL_P1_TARGET_ASK_CENTS)), 6),
                round(c["spread_f"], 4),
                -round(c["q_strike"], 6),
                c["strike_val"] if is_up else -c["strike_val"],
            ),
        )
        strike_1 = pick_1["strike_val"]
        ask_1 = pick_1["ask_int"]

        # 3) Position 2 (`Leg 2 - PULLBACK_LIMIT`): Strict 1-Bracket Adjacent Safer Behind-Strike
        #    - DOWN (`NO`): smallest valid `strike_2 > strike_1` (1st strike immediately above `strike_1`)
        #    - UP (`YES`):  largest valid `strike_2 < strike_1` (1st strike immediately below `strike_1`)
        #    - Advances to the next adjacent bracket ONLY if the 1st adjacent bracket lacks valid quotes,
        #      has spread > `max_spread_cents` (12¢), `side_ask_2 <= side_ask_1`, or fails Non-Crossing Guard.
        target_limit_cents = (
            DUAL_P2_LIMIT_2OF3_CENTS if (cs_enabled and tier == "CAUTIOUS") else DUAL_P2_LIMIT_3OF3_CENTS
        )
        limit_2_cents = target_limit_cents
        pick_2: Optional[Dict[str, Any]] = None
        p2_selection_mode = "NONE"

        if not (cs_enabled and tier == "CONTRARIAN"):
            raw_safer_strikes: List[float] = []
            for raw_m in markets or []:
                if not isinstance(raw_m, dict) or not is_directional_threshold_market(raw_m):
                    continue
                k_r = raw_m.get("floor_strike") if raw_m.get("floor_strike") is not None else raw_m.get("sort_strike")
                if k_r is None:
                    m_t = re.search(r"-T(\d+(?:\.\d+)?)$", str(raw_m.get("ticker") or "").strip().upper())
                    if m_t:
                        k_r = float(m_t.group(1))
                try:
                    kv = round(float(k_r), 2) if k_r is not None else 0.0
                except (TypeError, ValueError):
                    kv = 0.0
                if kv > 0.0 and ((kv < strike_1 - 1e-9) if is_up else (kv > strike_1 + 1e-9)):
                    raw_safer_strikes.append(kv)
            nearest_raw_safer_k: Optional[float] = (
                (max(raw_safer_strikes) if is_up else min(raw_safer_strikes)) if raw_safer_strikes else None
            )

            safer_pool = [
                c
                for c in valid_t_pool
                if c["ticker"] != pick_1["ticker"]
                and ((c["strike_val"] < strike_1 - 1e-9) if is_up else (c["strike_val"] > strike_1 + 1e-9))
                and c["ask_int"] > ask_1
                and c["bid_int"] > DUAL_P2_LIMIT_MIN_CENTS
            ]
            safer_sorted = sorted(
                safer_pool,
                key=lambda c: (
                    -c["strike_val"] if is_up else c["strike_val"],
                    round(c["spread_f"], 4),
                ),
            )

            # 4) Non-Crossing Resting Limit Guard (`limit_2_cents = clamp(min(target, bid_2 - 2, ask_2 - 3), 35, 48)`)
            for idx_adj, cand_2 in enumerate(safer_sorted):
                raw_lim_2 = min(
                    int(target_limit_cents),
                    int(cand_2["bid_int"]) - 2,
                    int(cand_2["ask_int"]) - 3,
                )
                cand_lim_2 = max(DUAL_P2_LIMIT_MIN_CENTS, min(DUAL_P2_LIMIT_MAX_CENTS, raw_lim_2))
                if cand_lim_2 < int(cand_2["bid_int"]):
                    pick_2 = cand_2
                    limit_2_cents = cand_lim_2
                    skipped_first_raw = (
                        nearest_raw_safer_k is not None
                        and abs(cand_2["strike_val"] - nearest_raw_safer_k) > 1e-6
                    )
                    p2_selection_mode = (
                        "ADJACENT_FALLBACK_NEXT_LIQUID"
                        if (idx_adj > 0 or skipped_first_raw)
                        else "STRICT_1_BRACKET_ADJACENT"
                    )
                    break

        # 5) Exact Mathematical Sizing (`B_eff`, `c2`, `w1`, `w2`, `N1`, `N2`)
        q_sig = float(
            signal_win_prob
            if signal_win_prob is not None
            else (cs.get("signal_win_prob_q") if cs.get("signal_win_prob_q") is not None else pick_1["q_strike"])
        )
        q_sig = max(0.0, min(1.0, q_sig))
        c2_val = compute_dual_pullback_unit_cost_c2(limit_2_cents)

        if cs_enabled and tier == "CONTRARIAN":
            w1, w2 = 1.0, 0.0
        elif cs_enabled and tier == "CAUTIOUS":
            w1, w2 = 0.50, 0.50
        elif q_sig >= 0.80 - 1e-9:
            w1, w2 = 0.60, 0.40
        else:
            w1 = round(1.0 - c2_val, 4)
            w2 = round(1.0 - w1, 4)

        hard_order_cap = round(min(effective_budget_usd, float(max_order_usd), hard_cap), 2)
        leg1_budget_share = hard_order_cap if w2 <= 0.0 else round(effective_budget_usd * w1, 4)
        n1 = _max_affordable_taker(ask_1, min(leg1_budget_share, hard_order_cap))
        if n1 == 0 and _max_affordable_taker(ask_1, hard_order_cap) >= 1:
            n1 = 1
        if n1 < 1:
            return _empty_dual_plan("بودجه فعال برای خرید حداقل ۱ قرارداد در پله ۱ ATM (~50¢) کافی نیست.")

        p1_d = round(ask_1 / 100.0, 4)
        fee_1 = compute_kalshi_taker_fee_dollars(n1, p1_d)
        cost_1 = round(n1 * p1_d + fee_1, 2)

        b_rem = round(max(0.0, hard_order_cap - cost_1), 2)
        n2 = 0
        fee_2 = 0.0
        committed_cost_2 = 0.0
        if pick_2 is not None and w2 > 0.0 and b_rem > 0.0:
            n2 = _max_affordable_maker(limit_2_cents, b_rem)
            p2_d = round(limit_2_cents / 100.0, 4)
            while n2 > 0:
                f2_try = compute_kalshi_maker_fee_dollars(n2, p2_d)
                c2_try = round(n2 * p2_d + f2_try, 2)
                if c2_try <= b_rem + 1e-9 and round(cost_1 + c2_try, 2) <= hard_order_cap + 1e-9:
                    fee_2 = f2_try
                    committed_cost_2 = c2_try
                    break
                n2 -= 1
            if n2 == 0:
                committed_cost_2 = 0.0
                fee_2 = 0.0

        w1_pct_int = int(round(w1 * 100))
        w2_pct_int = 100 - w1_pct_int if (pick_2 is not None and n2 >= 1 and w2 > 0) else 0
        if w2_pct_int == 0 and (w2 <= 0 or pick_2 is None or n2 == 0):
            eff_split_str = "100/0" if w2 <= 0 else f"{w1_pct_int}/{100 - w1_pct_int}"
        else:
            eff_split_str = f"{w1_pct_int}/{w2_pct_int}"

        # Build Leg 1 (`atm_50`, immediate execution, No-TP)
        m1 = pick_1["market"]
        eval_1 = compute_fee_adjusted_edge_and_kelly(
            fair_prob=max(pick_1["q_strike"], q_sig),
            price_cents=ask_1,
            contracts=n1,
            is_maker=False,
        )
        raw_n1 = max(
            n1,
            _max_affordable_taker(
                ask_1,
                min(raw_total_budget * (1.0 if w2 <= 0.0 else w1), float(max_order_usd), float(remaining_daily_exposure_usd)),
            ),
        )
        met_1 = (m1.get("yes_metrics") if side == "YES" else m1.get("no_metrics")) or {}
        raw_qk_1 = float(met_1.get("raw_quarter_kelly_pct", eval_1["quarter_kelly_pct"]))
        adj_qk_1 = round(raw_qk_1 * eff_mult, 2)
        leg1_dict: Dict[str, Any] = {
            "role": "atm_50",
            "role_label": (
                f"پله ۱ · ATM فوری (~۵۰¢ · {_fa_pct(w1_pct_int)} · بازه {p1_window_used[0]}¢–{p1_window_used[1]}¢ · بدون TP)"
            ),
            "bucket_label": f"ATM {p1_window_used[0]}¢–{p1_window_used[1]}¢",
            "order_execution_type": "IMMEDIATE_MAKER_FIRST",
            "order_status": "IMMEDIATE",
            "cancel_after_et": None,
            "hold_to_settlement": True,
            "base_weight_pct": w1_pct_int,
            "normalized_weight": round(w1, 6),
            "weight_pct": w1_pct_int,
            "raw_weight_pct": w1_pct_int,
            "bucket_range_cents": p1_window_used,
            "ticker": m1["ticker"],
            "event_ticker": m1.get("event_ticker") or "",
            "strike_type": m1.get("strike_type") or "greater",
            "strike_display": m1.get("strike_display") or f"> ${strike_1:,.2f}",
            "floor_strike": m1.get("floor_strike") if m1.get("floor_strike") is not None else strike_1,
            "cap_strike": m1.get("cap_strike"),
            "side": side,
            "bid_cents": pick_1["bid_int"],
            "current_ask_cents": ask_1,
            "spread_cents": pick_1["spread_f"],
            "price_cents": ask_1,
            "fair_cents": round(max(pick_1["fair_cents"], q_sig * 100.0), 2),
            "fair_prob": round(max(pick_1["q_strike"], q_sig), 6),
            "effective_cost": eval_1["effective_cost"],
            "net_edge_cents": eval_1["net_edge_cents"],
            "ev_per_dollar": eval_1["ev_per_dollar"],
            "ev_per_dollar_pct": eval_1["ev_per_dollar_pct"],
            "kelly_f": eval_1["full_kelly"],
            "raw_quarter_kelly_pct": raw_qk_1,
            "adjusted_quarter_kelly_pct": adj_qk_1,
            "quarter_kelly_pct": adj_qk_1,
            "raw_contracts": raw_n1,
            "contracts": n1,
            "fee_dollars": round(fee_1, 2),
            "total_cost_usd": cost_1,
            "committed_cost_usd": cost_1,
            "max_payout_usd": round(float(n1), 2),
            "max_profit_usd": round(float(n1) - cost_1, 2),
            "win_twins": int(m1.get("yes_win_count" if side == "YES" else "no_win_count") or 0),
            "total_twins": int(m1.get("total_twins") or 0),
            "auto_tp_cents": None,
            "freeroll_sell_count": 0,
            "tp_sell_contracts": 0,
            "runner_contracts": n1,
            "net_proceeds_per_contract": None,
            "exit_strategy": "HOLD_TO_SETTLEMENT",
        }
        built_legs: List[Dict[str, Any]] = [leg1_dict]
        leg2_dict: Optional[Dict[str, Any]] = None

        # Build Leg 2 (`pullback_limit`, Non-Crossing Resting Limit Buy @ `limit_2_cents`, 11:30 ET Auto-Expiry, No-TP)
        if pick_2 is not None and n2 >= 1:
            m2 = pick_2["market"]
            strike_2 = pick_2["strike_val"]
            eval_2 = compute_fee_adjusted_edge_and_kelly(
                fair_prob=max(pick_2["q_strike"], q_sig),
                price_cents=limit_2_cents,
                contracts=n2,
                is_maker=True,
            )
            raw_rem_1x = max(
                0.0,
                min(raw_total_budget, float(max_order_usd), float(remaining_daily_exposure_usd))
                - round(
                    raw_n1 * p1_d + compute_kalshi_taker_fee_dollars(raw_n1, p1_d),
                    2,
                ),
            )
            raw_n2 = max(n2, _max_affordable_maker(limit_2_cents, raw_rem_1x))
            met_2 = (m2.get("yes_metrics") if side == "YES" else m2.get("no_metrics")) or {}
            raw_qk_2 = float(met_2.get("raw_quarter_kelly_pct", eval_2["quarter_kelly_pct"]))
            adj_qk_2 = round(raw_qk_2 * eff_mult, 2)
            leg2_pct_disp = 100 - w1_pct_int
            leg2_dict = {
                "role": "pullback_limit",
                "role_label": (
                    f"پله ۲ · لیمیت پولبک امن ({_fa_pct(leg2_pct_disp)} · Limit {limit_2_cents}¢ روی مظنه {pick_2['ask_int']}¢ · انقضا ۱۱:۳۰ ET · بدون TP)"
                ),
                "bucket_label": f"Pullback Limit {limit_2_cents}¢ (Now {pick_2['bid_int']}¢/{pick_2['ask_int']}¢)",
                "order_execution_type": "RESTING_LIMIT_BUY",
                "order_status": "RESTING",
                "cancel_after_et": DUAL_P2_CANCEL_AFTER_ET,
                "hold_to_settlement": True,
                "selection_mode": p2_selection_mode,
                "target_limit_cents": target_limit_cents,
                "base_weight_pct": leg2_pct_disp,
                "normalized_weight": round(w2, 6),
                "weight_pct": leg2_pct_disp,
                "raw_weight_pct": leg2_pct_disp,
                "bucket_range_cents": [DUAL_P2_PRIMARY_MIN_ASK_CENTS, DUAL_P2_PRIMARY_MAX_ASK_CENTS],
                "ticker": m2["ticker"],
                "event_ticker": m2.get("event_ticker") or "",
                "strike_type": m2.get("strike_type") or "greater",
                "strike_display": m2.get("strike_display") or f"> ${strike_2:,.2f}",
                "floor_strike": m2.get("floor_strike") if m2.get("floor_strike") is not None else strike_2,
                "cap_strike": m2.get("cap_strike"),
                "side": side,
                "bid_cents": pick_2["bid_int"],
                "current_ask_cents": pick_2["ask_int"],
                "spread_cents": pick_2["spread_f"],
                "price_cents": limit_2_cents,
                "fair_cents": round(max(pick_2["fair_cents"], q_sig * 100.0), 2),
                "fair_prob": round(max(pick_2["q_strike"], q_sig), 6),
                "effective_cost": eval_2["effective_cost"],
                "net_edge_cents": eval_2["net_edge_cents"],
                "ev_per_dollar": eval_2["ev_per_dollar"],
                "ev_per_dollar_pct": eval_2["ev_per_dollar_pct"],
                "kelly_f": eval_2["full_kelly"],
                "raw_quarter_kelly_pct": raw_qk_2,
                "adjusted_quarter_kelly_pct": adj_qk_2,
                "quarter_kelly_pct": adj_qk_2,
                "raw_contracts": raw_n2,
                "contracts": n2,
                "fee_dollars": round(fee_2, 2),
                "total_cost_usd": committed_cost_2,
                "committed_cost_usd": committed_cost_2,
                "max_payout_usd": round(float(n2), 2),
                "max_profit_usd": round(float(n2) - committed_cost_2, 2),
                "win_twins": int(m2.get("yes_win_count" if side == "YES" else "no_win_count") or 0),
                "total_twins": int(m2.get("total_twins") or 0),
                "auto_tp_cents": None,
                "freeroll_sell_count": 0,
                "tp_sell_contracts": 0,
                "runner_contracts": n2,
                "net_proceeds_per_contract": None,
                "exit_strategy": "HOLD_TO_SETTLEMENT",
            }
            built_legs.append(leg2_dict)

        total_committed_cost = round(cost_1 + committed_cost_2, 2)
        total_committed_fee = round(fee_1 + fee_2, 2)

        return {
            "available": True,
            "strategy_id": DUAL_PULLBACK_STRATEGY_ID,
            "strategy_badge_fa": DUAL_PULLBACK_BADGE_FA,
            "side": side,
            "reason": None,
            "w1": round(w1, 4),
            "w2": round(w2, 4),
            "signal_win_prob_q": round(q_sig, 4),
            "unit_cost_c2": round(c2_val, 6),
            "limit_2_cents": limit_2_cents if leg2_dict is not None else None,
            "cancel_after_et": DUAL_P2_CANCEL_AFTER_ET if leg2_dict is not None else None,
            "anchor_weight_pct": w1_pct_int if leg2_dict is not None or w2 > 0 else 100,
            "accelerator_weight_pct": (100 - w1_pct_int) if leg2_dict is not None else 0,
            "runner_weight_pct": 0,
            "sniper_weight_pct": (100 - w1_pct_int) if leg2_dict is not None else 0,
            "base_split_label": eff_split_str,
            "effective_split_label": eff_split_str,
            "split_label": eff_split_str,
            "waterfall_applied": False,
            "sizing_multiplier": round(eff_mult, 2),
            "raw_budget_usd": raw_total_budget,
            "recommended_budget_usd": effective_budget_usd,
            "anchor_budget_usd": cost_1,
            "accelerator_budget_usd": committed_cost_2,
            "runner_budget_usd": 0.0,
            "sniper_budget_usd": committed_cost_2,
            "remaining_unallocated_usd": round(max(0.0, effective_budget_usd - total_committed_cost), 2),
            "anchor_contracts": n1,
            "accelerator_contracts": n2,
            "runner_contracts": 0,
            "sniper_contracts": n2,
            "legs_count": len(built_legs),
            "total_contracts": n1 + n2,
            "consensus_sizing": cs or None,
            "legs": built_legs,
            "anchor_leg": leg1_dict,
            "accelerator_leg": leg2_dict,
            "runner_leg": None,
            "safe_anchor": leg1_dict,
            "sniper_leg": leg2_dict,
            "immediate_cost_usd": cost_1,
            "resting_committed_cost_usd": committed_cost_2,
            "total_cost_usd": total_committed_cost,
            "total_fee_usd": total_committed_fee,
            "total_max_payout_usd": round(sum(l["max_payout_usd"] for l in built_legs), 2),
            "total_max_profit_usd": round(sum(l["max_profit_usd"] for l in built_legs), 2),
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
        min_net_edge_cents: float = DEFAULT_MIN_NET_EDGE_CENTS,
        min_ev_per_dollar: float = DEFAULT_MIN_EV_PER_DOLLAR,
        min_ask_cents: int = DEFAULT_MIN_ASK_CENTS,
        max_ask_cents: int = DEFAULT_MAX_ASK_CENTS,
        max_spread_cents: int = DEFAULT_MAX_SPREAD_CENTS,
        runner_tp_cents: Optional[int] = None,
        tranche_budget_cap_usd: Optional[float] = None,
    ) -> Dict[str, Any]:
        """
        Strategy 4: Adaptive Hybrid Consensus + Empty-Bucket Waterfall + Free-Roll Exit Selector:
          1. Directional `T`-strikes ONLY (`Above-Below`; never `B`-bracket `between` markets).
          2. Hard Ask Clamp `[min_ask_cents=14, max_ask_cents=62]` (rejects Deep-ITM 63..99¢ & lotteries 1..13¢).
          3. Liquidity/Spread filter: rejects `ask_cents - bid_cents > max_spread_cents` (default 12¢) or missing Ask.
          4. Requires BOTH `net_edge_cents >= min_net_edge_cents` (2.0¢) AND `ev_per_dollar >= min_ev_per_dollar` (0.15);
             ranks within each bucket strictly by highest `ev_per_dollar`.
          5. Adaptive Consensus Tiers:
             - FULL / STRONG (3/3, 5/5 -> 1.00x; 4/5 -> 0.80x; or smart sizing disabled -> 1.00x):
               3 convex legs: 50% Anchor ATM [42, 62] / 30% Accelerator [26, 41] / 20% Convex Runner [14, 25]
             - CAUTIOUS (2/3, 3/5 -> 0.50x):
               2 focused legs: 75% Anchor ATM [42, 62] / 25% Accelerator [18, 41]
             - CONTRARIAN (1/3, 0/3 single chain -> 0.25x):
               1 defensive leg: 100% Anchor ATM [42, 62]
          6. Empty-Bucket Waterfall (`normalized_weight = leg_weight / sum_available_weights`) + sub-contract
             residual reallocation into primary Anchor leg without exceeding `effective_budget_usd` or `max_order_usd`
             by even $0.01.
        """
        fa_digits = str.maketrans("0123456789", "۰۱۲۳۴۵۶۷۸۹")

        def _fa_pct(val: float) -> str:
            return f"{str(int(round(val))).translate(fa_digits)}٪"

        cs = consensus_sizing or {}
        cs_enabled = bool(cs.get("enabled", True))
        tier = str(cs.get("tier") or "FULL").upper()
        eff_mult = float(cs.get("effective_multiplier") if cs.get("effective_multiplier") is not None else 1.0)
        if not cs_enabled:
            eff_mult = 1.0
        eff_mult = max(0.0, min(1.0, eff_mult))

        if (not cs_enabled) or tier in ("FULL", "STRONG"):
            bucket_specs = [
                ("safe_anchor", "پله ۱ · لنگر ATM", 50, 42, 62),
                ("accelerator", "پله ۲ · شتاب‌دهنده", 30, 26, 41),
                ("convex_runner", "پله ۳ · رانر محدب", 20, 14, 25),
            ]
            base_split_label = "50/30/20"
            target_anchor_pct, target_accel_pct, target_runner_pct = 50, 30, 20
        elif tier == "CAUTIOUS":
            bucket_specs = [
                ("safe_anchor", "پله ۱ · لنگر ATM", 75, 42, 62),
                ("accelerator", "پله ۲ · شتاب‌دهنده", 25, 18, 41),
            ]
            base_split_label = "75/25"
            target_anchor_pct, target_accel_pct, target_runner_pct = 75, 25, 0
        else:  # CONTRARIAN
            bucket_specs = [
                ("safe_anchor", "پله ۱ · لنگر دفاعی ATM", 100, 42, 62),
            ]
            base_split_label = "100/0"
            target_anchor_pct, target_accel_pct, target_runner_pct = 100, 0, 0

        target_sniper_pct = target_accel_pct + target_runner_pct
        side = "NO" if str(predicted_dir or "UP").upper() == "DOWN" else "YES"

        hard_basket_cap = round(
            max(0.0, min(float(max_order_usd), float(remaining_daily_exposure_usd), float(bankroll_usd))),
            2,
        )
        raw_total_budget = hard_basket_cap
        if tranche_budget_cap_usd is not None:
            effective_budget_usd = round(max(0.0, min(float(tranche_budget_cap_usd), hard_basket_cap)), 2)
        else:
            effective_budget_usd = round(min(raw_total_budget * eff_mult, hard_basket_cap), 2)

        def _max_affordable_contracts(ask_cents_int: int, cap_usd: float) -> int:
            if ask_cents_int < 1 or ask_cents_int > 99 or cap_usd <= 0.0:
                return 0
            p_d = round(ask_cents_int / 100.0, 4)
            min_one_cost = round(p_d + compute_kalshi_taker_fee_dollars(1, p_d), 2)
            if cap_usd + 1e-9 < min_one_cost:
                return 0
            c_try = max(1, int(math.floor((cap_usd + 1e-9) / p_d)))
            while c_try > 0:
                f_c = compute_kalshi_taker_fee_dollars(c_try, p_d)
                if round(c_try * p_d + f_c, 2) <= cap_usd + 1e-9:
                    return c_try
                c_try -= 1
            return 0

        eff_min_ask = max(1, int(min_ask_cents))
        eff_max_ask = min(99, int(max_ask_cents))
        eff_max_spread = max(0, int(max_spread_cents))
        eff_min_edge = float(min_net_edge_cents)
        eff_min_ev = float(min_ev_per_dollar)

        def _empty_plan(reason_fa: str) -> Dict[str, Any]:
            return {
                "available": False,
                "strategy_id": STRATEGY4_ID,
                "strategy_badge_fa": STRATEGY4_BADGE_FA,
                "side": side,
                "reason": reason_fa,
                "anchor_weight_pct": target_anchor_pct,
                "accelerator_weight_pct": target_accel_pct,
                "runner_weight_pct": target_runner_pct,
                "sniper_weight_pct": target_sniper_pct,
                "base_split_label": base_split_label,
                "effective_split_label": base_split_label,
                "split_label": base_split_label,
                "waterfall_applied": False,
                "sizing_multiplier": round(eff_mult, 2),
                "raw_budget_usd": raw_total_budget,
                "recommended_budget_usd": effective_budget_usd,
                "anchor_contracts": 0,
                "accelerator_contracts": 0,
                "runner_contracts": 0,
                "sniper_contracts": 0,
                "consensus_sizing": cs or None,
                "legs": [],
                "anchor_leg": None,
                "accelerator_leg": None,
                "runner_leg": None,
                "safe_anchor": None,
                "sniper_leg": None,
                "total_cost_usd": 0.0,
                "total_fee_usd": 0.0,
                "total_max_payout_usd": 0.0,
                "total_max_profit_usd": 0.0,
            }

        if effective_budget_usd <= 0.0:
            return _empty_plan("بودجه فعال یا سقف ریسک روزانه باقی‌مانده برای ثبت سفارش کافی نیست.")

        # Screen directional T-strikes within [min_ask_cents..max_ask_cents] and spread <= max_spread_cents
        pre_candidates: List[Dict[str, Any]] = []
        for m in markets:
            if not m.get("is_tradable"):
                continue
            if not is_directional_threshold_market(m):
                continue
            raw_ask = m.get("yes_ask_cents") if side == "YES" else m.get("no_ask_cents")
            raw_bid = m.get("yes_bid_cents") if side == "YES" else m.get("no_bid_cents")
            if raw_ask is None:
                continue
            try:
                ask_f = float(raw_ask)
            except (TypeError, ValueError):
                continue
            if math.isnan(ask_f) or math.isinf(ask_f) or ask_f <= 0.0:
                continue
            ask_int = int(round(ask_f))
            if (
                ask_f < float(eff_min_ask) - 1e-9
                or ask_f > float(eff_max_ask) + 1e-9
                or ask_int < eff_min_ask
                or ask_int > eff_max_ask
            ):
                continue

            spread_c: Optional[float] = None
            bid_f: Optional[float] = None
            if raw_bid is not None:
                try:
                    bid_f = float(raw_bid)
                    if not math.isnan(bid_f) and not math.isinf(bid_f):
                        spread_c = round(ask_f - bid_f, 2)
                        if spread_c < -1e-9 or spread_c > float(eff_max_spread) + 1e-9:
                            continue
                except (TypeError, ValueError):
                    bid_f = None

            q_model = float(m.get("fair_yes_prob") if side == "YES" else m.get("fair_no_prob") or 0.0)
            fair_c = float(m.get("fair_yes_cents") if side == "YES" else m.get("fair_no_cents") or 0.0)
            pre_candidates.append(
                {
                    "market": m,
                    "ticker": str(m.get("ticker") or ""),
                    "ask_cents": ask_f,
                    "ask_cents_int": ask_int,
                    "bid_cents": bid_f,
                    "spread_cents": spread_c,
                    "q_model": q_model,
                    "fair_cents": fair_c,
                }
            )

        if not pre_candidates:
            return _empty_plan(
                f"در بازه قیمت مجاز [{eff_min_ask}¢..{eff_max_ask}¢] و اسپرد ≤ {eff_max_spread}¢ استرایک جهت‌دار معتبری یافت نشد."
            )

        # Bucket matching & ranking strictly by `ev_per_dollar` (with distinct ticker enforcement)
        used_tickers: set[str] = set()
        matched_buckets: List[Dict[str, Any]] = []
        for role_code, role_base_title, base_w, b_lo, b_hi in bucket_specs:
            if base_w <= 0:
                continue
            lo_c = max(eff_min_ask, b_lo)
            hi_c = min(eff_max_ask, b_hi)
            if lo_c > hi_c:
                continue

            est_bucket_budget = effective_budget_usd * (base_w / 100.0)
            eligible_in_bucket: List[Dict[str, Any]] = []
            for cand in pre_candidates:
                if cand["ticker"] in used_tickers:
                    continue
                if not (lo_c <= cand["ask_cents_int"] <= hi_c):
                    continue
                c_est = max(1, _max_affordable_contracts(cand["ask_cents_int"], est_bucket_budget))
                q_eval = compute_fee_adjusted_edge_and_kelly(
                    fair_prob=cand["q_model"],
                    price_cents=cand["ask_cents_int"],
                    contracts=c_est,
                    is_maker=False,
                )
                if not q_eval["valid_price"]:
                    continue
                ne_c = float(q_eval["net_edge_cents"] or -999.0)
                ev_d = float(q_eval["ev_per_dollar"] if q_eval.get("ev_per_dollar") is not None else -999.0)
                if ne_c + 1e-9 < eff_min_edge or ev_d + 1e-9 < eff_min_ev:
                    continue
                eligible_in_bucket.append({**cand, "screen_eval": q_eval, "net_edge_cents": ne_c, "ev_per_dollar": ev_d})

            if not eligible_in_bucket:
                continue

            best_in_bucket = max(
                eligible_in_bucket,
                key=lambda x: (
                    round(x["ev_per_dollar"], 8),
                    round(x["net_edge_cents"], 6),
                    -(x["spread_cents"] if x["spread_cents"] is not None else 99.0),
                ),
            )
            used_tickers.add(best_in_bucket["ticker"])
            matched_buckets.append(
                {
                    "role": role_code,
                    "role_base_title": role_base_title,
                    "base_weight": base_w,
                    "bucket_range": [lo_c, hi_c],
                    "pick": best_in_bucket,
                }
            )

        if not matched_buckets:
            return _empty_plan(
                f"در بازه [{eff_min_ask}¢..{eff_max_ask}¢] هیچ استرایکی به حد نصاب برتری "
                f"(Net Edge ≥ {eff_min_edge:.1f}¢ و EV/$ ≥ +{eff_min_ev * 100:.0f}%) نرسید."
            )

        # Empty-Bucket Waterfall Reallocation (`normalized_weight = leg_weight / sum_available_weights`)
        # If any bucket cannot afford >= 1 contract on its normalized share, drop it and re-normalize cleanly.
        active_buckets = list(matched_buckets)
        solved_counts: List[int] = []
        norm_weights: List[float] = []

        while active_buckets:
            sum_avail_w = float(sum(b["base_weight"] for b in active_buckets))
            norm_weights = [b["base_weight"] / sum_avail_w for b in active_buckets]
            temp_counts: List[int] = []
            dropped_idx: Optional[int] = None
            rem_cap = effective_budget_usd

            for idx, (b, nw) in enumerate(zip(active_buckets, norm_weights)):
                leg_share = min(rem_cap, round(effective_budget_usd * nw, 4))
                # If single active bucket remains, allow full effective_budget_usd
                if len(active_buckets) == 1:
                    leg_share = effective_budget_usd
                cnt_i = _max_affordable_contracts(b["pick"]["ask_cents_int"], leg_share)
                if cnt_i < 1 and len(active_buckets) > 1:
                    dropped_idx = idx
                    break
                p_d = round(b["pick"]["ask_cents_int"] / 100.0, 4)
                cost_i = round(cnt_i * p_d + compute_kalshi_taker_fee_dollars(cnt_i, p_d), 2) if cnt_i >= 1 else 0.0
                rem_cap = round(max(0.0, rem_cap - cost_i), 4)
                temp_counts.append(cnt_i)

            if dropped_idx is not None:
                active_buckets.pop(dropped_idx)
                continue

            if len(active_buckets) == 1 and temp_counts[0] < 1:
                active_buckets = []
                break

            solved_counts = temp_counts
            break

        if not active_buckets or not solved_counts:
            return _empty_plan("بودجه فعال برای خرید حداقل ۱ قرارداد در استرایک منتخب کافی نیست.")

        # Residual Budget Waterfall into Primary Leg (first active leg, i.e., Anchor)
        # Strictly ensures total basket cost + fees NEVER exceeds `effective_budget_usd` or `max_order_usd` by even $0.01!
        other_cost_sum = 0.0
        for b, cnt_i in zip(active_buckets[1:], solved_counts[1:]):
            p_d = round(b["pick"]["ask_cents_int"] / 100.0, 4)
            other_cost_sum = round(
                other_cost_sum + round(cnt_i * p_d + compute_kalshi_taker_fee_dollars(cnt_i, p_d), 2),
                2,
            )
        primary_max_cap = round(
            max(0.0, min(effective_budget_usd, float(max_order_usd), hard_basket_cap) - other_cost_sum),
            2,
        )
        upgraded_primary_cnt = _max_affordable_contracts(
            active_buckets[0]["pick"]["ask_cents_int"],
            primary_max_cap,
        )
        if upgraded_primary_cnt > solved_counts[0]:
            solved_counts[0] = upgraded_primary_cnt

        total_configured_buckets = len([b for b in bucket_specs if b[2] > 0])
        waterfall_applied = len(active_buckets) < total_configured_buckets

        # Build preliminary legs at exact solved contract counts
        built_legs: List[Dict[str, Any]] = []
        for b, nw, cnt_i in zip(active_buckets, norm_weights, solved_counts):
            if cnt_i < 1:
                continue
            pick = b["pick"]
            m_obj = pick["market"]
            p_cents = int(pick["ask_cents_int"])
            p_dollars = round(p_cents / 100.0, 4)
            fee_usd = compute_kalshi_taker_fee_dollars(cnt_i, p_dollars)
            cost_usd = round(cnt_i * p_dollars + fee_usd, 2)

            exact_eval = compute_fee_adjusted_edge_and_kelly(
                fair_prob=pick["q_model"],
                price_cents=p_cents,
                contracts=cnt_i,
                is_maker=False,
            )
            if (
                not exact_eval["valid_price"]
                or float(exact_eval["net_edge_cents"] or -999.0) + 1e-9 < eff_min_edge
                or float(exact_eval["ev_per_dollar"] or -999.0) + 1e-9 < eff_min_ev
            ):
                continue

            raw_share_cap = min(
                raw_total_budget * nw,
                float(max_order_usd),
                float(remaining_daily_exposure_usd),
            )
            raw_cnt = max(cnt_i, _max_affordable_contracts(p_cents, raw_share_cap))
            norm_pct_int = int(round(nw * 100.0))
            base_w_int = int(b["base_weight"])
            wf_tag = f" ← آبشاری {_fa_pct(norm_pct_int)}" if waterfall_applied and norm_pct_int != base_w_int else ""
            lo_c, hi_c = b["bucket_range"]
            role_label = f"{b['role_base_title']} ({_fa_pct(base_w_int)}{wf_tag} · بازه {lo_c}¢–{hi_c}¢)"

            met_row = m_obj["yes_metrics"] if side == "YES" else m_obj["no_metrics"]
            raw_qk_pct = float(met_row.get("raw_quarter_kelly_pct", exact_eval["quarter_kelly_pct"]))
            adj_qk_pct = round(raw_qk_pct * eff_mult, 2)

            built_legs.append(
                {
                    "role": b["role"],
                    "role_label": role_label,
                    "base_weight_pct": base_w_int,
                    "normalized_weight": round(nw, 6),
                    "weight_pct": norm_pct_int,
                    "raw_weight_pct": base_w_int,
                    "bucket_range_cents": [lo_c, hi_c],
                    "ticker": m_obj["ticker"],
                    "event_ticker": m_obj["event_ticker"],
                    "strike_type": m_obj["strike_type"],
                    "strike_display": m_obj["strike_display"],
                    "floor_strike": m_obj["floor_strike"],
                    "cap_strike": m_obj["cap_strike"],
                    "side": side,
                    "bid_cents": pick["bid_cents"],
                    "spread_cents": pick["spread_cents"],
                    "price_cents": p_cents,
                    "fair_cents": pick["fair_cents"],
                    "fair_prob": round(pick["q_model"], 6),
                    "effective_cost": exact_eval["effective_cost"],
                    "net_edge_cents": exact_eval["net_edge_cents"],
                    "ev_per_dollar": exact_eval["ev_per_dollar"],
                    "ev_per_dollar_pct": exact_eval["ev_per_dollar_pct"],
                    "kelly_f": exact_eval["full_kelly"],
                    "raw_quarter_kelly_pct": raw_qk_pct,
                    "adjusted_quarter_kelly_pct": adj_qk_pct,
                    "quarter_kelly_pct": adj_qk_pct,
                    "raw_contracts": raw_cnt,
                    "contracts": cnt_i,
                    "fee_dollars": round(fee_usd, 2),
                    "total_cost_usd": cost_usd,
                    "max_payout_usd": round(float(cnt_i), 2),
                    "max_profit_usd": round(float(cnt_i) - cost_usd, 2),
                    "win_twins": m_obj["yes_win_count"] if side == "YES" else m_obj["no_win_count"],
                    "total_twins": m_obj["total_twins"],
                }
            )

        if not built_legs:
            return _empty_plan("پس از محاسبه دقیق کارمزد کالشی، هیچ پله‌ای شرایط Net Edge و EV/$ را احراز نکرد.")

        # Attach Strategy 4 Free-Roll & Convex Exit Plan across the basket
        exit_plan = compute_strategy4_exit_plan(built_legs, runner_tp_cents=runner_tp_cents)
        for lg, ex in zip(built_legs, exit_plan["legs_exit_plan"]):
            lg["auto_tp_cents"] = ex["auto_tp_cents"]
            lg["freeroll_sell_count"] = ex["freeroll_sell_count"]
            lg["tp_sell_contracts"] = ex["tp_sell_contracts"]
            lg["runner_contracts"] = ex["runner_contracts"]
            lg["net_proceeds_per_contract"] = ex["net_proceeds_per_contract"]
            lg["exit_strategy"] = ex["exit_strategy"]

        anchor_leg = next((l for l in built_legs if l["role"] == "safe_anchor"), None)
        accelerator_leg = next((l for l in built_legs if l["role"] == "accelerator"), None)
        runner_leg = next((l for l in built_legs if l["role"] == "convex_runner"), None)

        # Backward-compatible aliases (`safe_anchor`, `sniper_leg`) for 1..3 leg callers
        safe_anchor_alias = anchor_leg or built_legs[0]
        sniper_alias: Optional[Dict[str, Any]] = None
        if len(built_legs) >= 2:
            sniper_alias = next(
                (l for l in reversed(built_legs) if l["ticker"] != safe_anchor_alias["ticker"]),
                None,
            )

        eff_split_str = "/".join(str(int(round(l["weight_pct"]))) for l in built_legs)
        total_cost_final = round(sum(l["total_cost_usd"] for l in built_legs), 2)
        total_fee_final = round(sum(l["fee_dollars"] for l in built_legs), 2)

        return {
            "available": True,
            "strategy_id": STRATEGY4_ID,
            "strategy_badge_fa": STRATEGY4_BADGE_FA,
            "side": side,
            "reason": None,
            "anchor_weight_pct": target_anchor_pct,
            "accelerator_weight_pct": target_accel_pct,
            "runner_weight_pct": target_runner_pct,
            "sniper_weight_pct": target_sniper_pct,
            "base_split_label": base_split_label,
            "effective_split_label": eff_split_str,
            "split_label": base_split_label,
            "waterfall_applied": waterfall_applied,
            "sizing_multiplier": round(eff_mult, 2),
            "raw_budget_usd": raw_total_budget,
            "recommended_budget_usd": effective_budget_usd,
            "anchor_budget_usd": round(anchor_leg["total_cost_usd"], 2) if anchor_leg else 0.0,
            "accelerator_budget_usd": round(accelerator_leg["total_cost_usd"], 2) if accelerator_leg else 0.0,
            "runner_budget_usd": round(runner_leg["total_cost_usd"], 2) if runner_leg else 0.0,
            "sniper_budget_usd": round(
                (accelerator_leg["total_cost_usd"] if accelerator_leg else 0.0)
                + (runner_leg["total_cost_usd"] if runner_leg else 0.0),
                2,
            ),
            "anchor_contracts": int(anchor_leg["contracts"]) if anchor_leg else 0,
            "accelerator_contracts": int(accelerator_leg["contracts"]) if accelerator_leg else 0,
            "runner_contracts": int(runner_leg["contracts"]) if runner_leg else 0,
            "sniper_contracts": (
                (int(accelerator_leg["contracts"]) if accelerator_leg else 0)
                + (int(runner_leg["contracts"]) if runner_leg else 0)
            ),
            "consensus_sizing": cs or None,
            "legs": built_legs,
            "anchor_leg": anchor_leg,
            "accelerator_leg": accelerator_leg,
            "runner_leg": runner_leg,
            "safe_anchor": safe_anchor_alias,
            "sniper_leg": sniper_alias,
            "total_cost_usd": total_cost_final,
            "total_fee_usd": total_fee_final,
            "total_max_payout_usd": round(sum(l["max_payout_usd"] for l in built_legs), 2),
            "total_max_profit_usd": round(sum(l["max_profit_usd"] for l in built_legs), 2),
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
            if st == "open":
                open_exposure += float(tr.get("total_cost_usd") or 0.0)
                open_count += 1
            elif st == "resting":
                open_exposure += float(
                    tr.get("committed_cost_usd")
                    if tr.get("committed_cost_usd") is not None
                    else (tr.get("total_cost_usd") or 0.0)
                )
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
            total_today = 0.0
            for t in trades:
                if not is_gold_series_ticker(t.get("ticker")) or is_forbidden_foreign_client_order_id(
                    t.get("client_order_id")
                ):
                    continue
                st = t.get("status")
                if st not in ("open", "resting", "settled"):
                    continue
                if not str(t.get("created_at") or "").startswith(today_prefix):
                    continue
                if st == "resting":
                    total_today += float(
                        t.get("committed_cost_usd")
                        if t.get("committed_cost_usd") is not None
                        else (t.get("total_cost_usd") or 0.0)
                    )
                else:
                    total_today += float(t.get("total_cost_usd") or 0.0)
            return round(total_today, 2)
        return 0.0

    def reconcile_paper_trades_settlement(
        self,
        settled_close_by_date: Optional[Dict[str, float]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Auto-update open Dry-Run paper trades whenever either:
        1) The Excel dataset has a settled `Close_Price` (> 0) for `target_date`, OR
        2) The Kalshi market itself has `status == 'finalized'` / `result in ('yes', 'no')`.
        Unfilled `pullback_limit` / `cancel_after_et` resting limit orders NEVER settle as filled;
        they expire/cancel at $0.00 cost & $0.00 PnL.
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
                if tr.get("status") == "resting" and (
                    tr.get("cancel_after_et") or tr.get("barbell_leg") == "pullback_limit"
                ):
                    tr["status"] = "canceled"
                    tr["outcome"] = "CANCELED"
                    tr["committed_cost_usd"] = 0.0
                    tr["total_cost_usd"] = 0.0
                    tr["fee_dollars"] = 0.0
                    tr["payout_usd"] = 0.0
                    tr["pnl_usd"] = 0.0
                    tr["canceled_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat()
                    changed = True
                    continue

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
        - Live Kalshi balance, unsettled Gold positions (`KXGOLDD` / `KXGOLDW` only),
          and Gold resting orders (`gfp-*` / `KXGOLDD` / `KXGOLDW`, strictly excluding Silver `sfp-*` / `KXSILVER*`)
          when API key is connected.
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
                    if not is_gold_series_ticker(tkr, extra_allowed_prefixes=prefixes):
                        continue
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
                            "is_gold": True,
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
                    if isinstance(od, dict):
                        norm_od = self._normalize_resting_order_dict(od)
                        if is_forbidden_foreign_client_order_id(norm_od.get("client_order_id")):
                            continue
                        if not is_gold_series_ticker(norm_od.get("ticker"), extra_allowed_prefixes=prefixes):
                            continue
                        resting_orders.append(norm_od)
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

    @staticmethod
    def _normalize_resting_order_dict(od: Dict[str, Any]) -> Dict[str, Any]:
        """
        Normalize a Kalshi Trade API v2 resting order from either `/portfolio/orders`
        (`side='yes'|'no'`, `action='buy'|'sell'`, `yes_price_dollars`/`no_price_dollars`/`price_dollars`)
        or `/portfolio/events/orders` YES-basis schema (`side='bid'|'ask'`, `price='0.5500'`).
        """
        tkr = str(od.get("ticker") or "").strip()
        ev_tkr = str(
            od.get("event_ticker") or (tkr.rsplit("-", 1)[0] if "-" in tkr else "")
        ).strip()
        yes_p = parse_kalshi_price_to_cents(od, "yes_price_dollars", "yes_price")
        no_p = parse_kalshi_price_to_cents(od, "no_price_dollars", "no_price")

        gen_p: Optional[float] = parse_kalshi_price_to_cents(
            od,
            "price_dollars",
            "price_cents",
            extra_dollars_keys=("limit_price_dollars",),
            extra_cents_keys=("limit_price",),
        )
        if gen_p is None and od.get("price") is not None and str(od.get("price")).strip() != "":
            try:
                raw_pf = float(od["price"])
                if not math.isnan(raw_pf) and not math.isinf(raw_pf) and raw_pf > 0.0:
                    gen_p = round(raw_pf * 100.0, 2) if raw_pf < 1.0 else round(raw_pf, 2)
            except (TypeError, ValueError):
                gen_p = None

        act_raw = str(od.get("action") or "").strip().lower()
        reduce_only = bool(od.get("reduce_only"))
        out_raw = str(od.get("outcome_side") or "").strip().upper()
        side_raw = str(od.get("side") or "").strip().upper()
        book_raw = str(od.get("book_side") or "").strip().lower()

        price_is_yes_basis = False
        if out_raw in ("YES", "NO"):
            side_str = out_raw
            act_str = act_raw if act_raw in ("buy", "sell") else ("sell" if reduce_only else "buy")
        elif side_raw in ("YES", "NO"):
            side_str = side_raw
            act_str = act_raw if act_raw in ("buy", "sell") else ("sell" if reduce_only else "buy")
        elif side_raw in ("BID", "ASK") or book_raw in ("bid", "ask"):
            b_side = side_raw.lower() if side_raw in ("BID", "ASK") else book_raw
            act_str = act_raw if act_raw in ("buy", "sell") else ("sell" if reduce_only else "buy")
            price_is_yes_basis = True
            if act_str == "buy":
                side_str = "YES" if b_side == "bid" else "NO"
            else:
                side_str = "YES" if b_side == "ask" else "NO"
        else:
            side_str = "YES"
            act_str = act_raw or "buy"

        disp_price: Optional[float] = None
        if side_str == "YES":
            if yes_p is not None and 1.0 <= yes_p <= 99.0:
                disp_price = yes_p
            elif no_p is not None and 1.0 <= no_p <= 99.0:
                disp_price = round(100.0 - no_p, 2)
            elif gen_p is not None and 1.0 <= gen_p <= 99.0:
                disp_price = gen_p
        else:
            if no_p is not None and 1.0 <= no_p <= 99.0:
                disp_price = no_p
            elif yes_p is not None and 1.0 <= yes_p <= 99.0:
                disp_price = round(100.0 - yes_p, 2)
            elif gen_p is not None and 1.0 <= gen_p <= 99.0:
                disp_price = round(100.0 - gen_p, 2) if price_is_yes_basis else gen_p

        rem_cnt = parse_fp_number(od, "remaining_count_fp", "remaining_count")
        fill_cnt = parse_fp_number(od, "fill_count_fp", "fill_count")
        init_cnt = (
            parse_fp_number(od, "initial_count_fp", "initial_count")
            or parse_fp_number(od, "count_fp", "count")
            or (rem_cnt + fill_cnt)
        )
        return {
            "order_id": str(od.get("order_id") or "").strip(),
            "client_order_id": str(od.get("client_order_id") or "").strip(),
            "ticker": tkr,
            "event_ticker": ev_tkr,
            "side": side_str,
            "action": act_str,
            "book_side": book_raw or (side_raw.lower() if side_raw in ("BID", "ASK") else ""),
            "price_cents": disp_price,
            "yes_price_cents": yes_p,
            "no_price_cents": no_p,
            "remaining_count": max(0, int(round(rem_cnt))),
            "fill_count": max(0, int(round(fill_cnt))),
            "initial_count": max(0, int(round(init_cnt))),
            "status": str(od.get("status") or "resting").strip().lower(),
            "created_time": od.get("created_time"),
        }

    def find_live_resting_buy_orders_for_event(
        self,
        event_ticker: str,
        side: str,
        exclude_order_ids: Optional[set[str]] = None,
        exclude_tickers: Optional[set[str]] = None,
        preloaded_resting_orders: Optional[List[Dict[str, Any]]] = None,
    ) -> List[Dict[str, Any]]:
        """
        Read active Kalshi resting `buy` orders (`status="resting"`, `action="buy"`) on the same
        `event_ticker` and `side` (`YES`/`NO`), excluding Leg 1's `order_id` and `market_ticker`.
        Never submits or modifies any orders (strictly read-only).
        """
        clean_ev = (event_ticker or "").strip().upper()
        clean_side = (side or "YES").strip().upper()
        if not clean_ev or clean_side not in ("YES", "NO"):
            return []
        excl_oids = {str(x).strip() for x in (exclude_order_ids or set()) if str(x).strip()}
        excl_tkrs = {str(x).strip().upper() for x in (exclude_tickers or set()) if str(x).strip()}

        if preloaded_resting_orders is not None:
            norm_orders = [
                o if ("remaining_count" in o and "event_ticker" in o) else self._normalize_resting_order_dict(o)
                for o in preloaded_resting_orders
                if isinstance(o, dict)
            ]
        else:
            try:
                ord_raw = self._request_kalshi(
                    method="GET",
                    endpoint_path="/portfolio/orders",
                    params={"status": "resting", "limit": 100},
                    authenticated=True,
                )
                norm_orders = [
                    self._normalize_resting_order_dict(od)
                    for od in (ord_raw.get("orders") or [])
                    if isinstance(od, dict)
                ]
            except Exception:
                return []

        matches: List[Dict[str, Any]] = []
        for no_item in norm_orders:
            oid = str(no_item.get("order_id") or "").strip()
            tkr = str(no_item.get("ticker") or "").strip()
            tkr_up = tkr.upper()
            ev_up = str(no_item.get("event_ticker") or "").strip().upper()
            if not oid or not tkr:
                continue
            if is_forbidden_foreign_client_order_id(no_item.get("client_order_id")):
                continue
            if not is_gold_series_ticker(tkr):
                continue
            if oid in excl_oids or tkr_up in excl_tkrs:
                continue
            if str(no_item.get("status") or "resting").lower() != "resting":
                continue
            if str(no_item.get("action") or "").lower() != "buy":
                continue
            if str(no_item.get("side") or "").upper() != clean_side:
                continue
            if int(no_item.get("remaining_count") or 0) < 1:
                continue
            if not (ev_up == clean_ev or tkr_up.startswith(clean_ev + "-")):
                continue
            if not is_directional_threshold_market({"ticker": tkr, "strike_type": "greater"}):
                continue
            p_c = no_item.get("price_cents")
            if p_c is None or not (1.0 <= float(p_c) <= 99.0):
                continue
            m_k = re.search(r"-T(\d+(?:\.\d+)?)$", tkr_up)
            strike_val = round(float(m_k.group(1)), 2) if m_k else None
            matches.append({**no_item, "strike_val": strike_val})
        return matches

    # ---- Order Execution (Dry-Run First Safety Lock + Live V2 Order + Maker-First + Free-Roll Auto-TP + Cancel) ----
    @staticmethod
    def _deterministic_client_order_id(seed_key: str, prefix: str = "gfp") -> str:
        digest = hashlib.sha256(seed_key.encode("utf-8")).hexdigest()[:20]
        return f"{prefix}-{digest}"

    def fetch_order_status(
        self,
        order_id: str,
        market_ticker: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Query single live Kalshi V2 order status (`GET /portfolio/orders/{order_id}`) to read
        authoritative `fill_count` and `remaining_count` (especially after `DELETE` cancel).
        """
        oid = (order_id or "").strip()
        if not oid:
            raise ValueError("شناسه سفارش (`order_id`) الزامی است.")
        params = {"market_ticker": market_ticker.strip()} if (market_ticker and market_ticker.strip()) else None
        try:
            raw = self._request_kalshi(
                method="GET",
                endpoint_path=f"/portfolio/orders/{oid}",
                params=params,
                authenticated=True,
            )
        except Exception:
            raw = self._request_kalshi(
                method="GET",
                endpoint_path=f"/portfolio/events/orders/{oid}",
                params=params,
                authenticated=True,
            )
        ord_obj = raw.get("order") if isinstance(raw.get("order"), dict) else raw
        fill_cnt = int(round(parse_fp_number(ord_obj, "fill_count_fp", "fill_count")))
        rem_cnt = int(round(parse_fp_number(ord_obj, "remaining_count_fp", "remaining_count")))
        init_cnt = int(round(parse_fp_number(ord_obj, "initial_count_fp", "initial_count"))) or (fill_cnt + rem_cnt)
        return {
            "order_id": str(ord_obj.get("order_id") or oid),
            "status": str(ord_obj.get("status") or "").lower(),
            "fill_count": max(0, fill_cnt),
            "remaining_count": max(0, rem_cnt),
            "initial_count": max(0, init_cnt),
            "raw": ord_obj,
        }

    def count_live_resting_sell_contracts(self, ticker: str, side: str) -> int:
        """
        Count currently resting `sell` contracts on `(ticker, side)` so `Auto-TP / Free-Roll`
        NEVER exceeds `kalshi_position_count - count_live_resting_sell_contracts`.
        """
        clean_tkr = (ticker or "").strip()
        clean_side = (side or "YES").strip().upper()
        if not clean_tkr:
            return 0
        try:
            ord_raw = self._request_kalshi(
                method="GET",
                endpoint_path="/portfolio/orders",
                params={"status": "resting", "ticker": clean_tkr, "limit": 100},
                authenticated=True,
            )
        except Exception:
            return 0

        total_resting_sell = 0
        for od in ord_raw.get("orders") or []:
            od_tkr = str(od.get("ticker") or "").strip()
            if od_tkr and od_tkr != clean_tkr:
                continue
            rem_cnt = int(round(parse_fp_number(od, "remaining_count_fp", "remaining_count")))
            if rem_cnt <= 0:
                continue
            act_str = str(od.get("action") or "").strip().lower()
            out_side = str(od.get("outcome_side") or od.get("side") or "").strip().upper()
            book_side = str(od.get("book_side") or "").strip().lower()
            is_matching_sell = False
            if act_str == "sell" and out_side == clean_side:
                is_matching_sell = True
            elif act_str == "sell" and out_side in ("ASK", "BID"):
                if (clean_side == "YES" and out_side == "ASK") or (clean_side == "NO" and out_side == "BID"):
                    is_matching_sell = True
            elif not act_str and book_side in ("ask", "bid") and bool(od.get("reduce_only")):
                if (clean_side == "YES" and book_side == "ask") or (clean_side == "NO" and book_side == "bid"):
                    is_matching_sell = True
            if is_matching_sell:
                total_resting_sell += rem_cnt
        return total_resting_sell

    def get_existing_resting_sell_count(self, ticker: str, side: str) -> int:
        """Alias for `count_live_resting_sell_contracts(ticker, side)`."""
        return self.count_live_resting_sell_contracts(ticker, side)

    def get_kalshi_position_count(self, ticker: str, side: str) -> Optional[int]:
        """
        Query unsettled live Kalshi contract inventory on `(ticker, side)` (`GET /portfolio/positions`).
        Returns `Optional[int]`: integer `>= 0` when `market_positions` is present in response,
        or `None` when positions endpoint is unavailable / unmocked.
        """
        clean_tkr = (ticker or "").strip()
        clean_side = (side or "YES").strip().upper()
        if not clean_tkr:
            return None
        try:
            pos_raw = self._request_kalshi(
                method="GET",
                endpoint_path="/portfolio/positions",
                params={"settlement_status": "unsettled", "ticker": clean_tkr, "limit": 100},
                authenticated=True,
            )
        except Exception:
            return None

        if not isinstance(pos_raw, dict) or "market_positions" not in pos_raw:
            return None
        mps = pos_raw.get("market_positions")
        if not isinstance(mps, list):
            return None

        total_contracts = 0
        found_ticker = False
        for mp in mps:
            if not isinstance(mp, dict):
                continue
            mp_tkr = str(mp.get("ticker") or "").strip()
            if mp_tkr and mp_tkr != clean_tkr:
                continue
            found_ticker = True
            pos_qty = parse_fp_number(mp, "position_fp", "position")
            if abs(pos_qty) < 1e-6:
                continue
            mp_side = str(mp.get("side") or ("YES" if pos_qty > 0 else "NO")).strip().upper()
            if "side" not in mp:
                mp_side = "YES" if pos_qty > 0 else "NO"
            if mp_side == clean_side:
                total_contracts += int(round(abs(pos_qty)))
        if not found_ticker:
            return None
        return max(0, total_contracts)

    def _fetch_live_side_quotes_cents(
        self,
        ticker: str,
        side: str,
    ) -> Tuple[Optional[int], Optional[int]]:
        """Return fresh `(bid_cents_int, ask_cents_int)` for `side` ('YES' | 'NO') on `ticker`."""
        clean_tkr = (ticker or "").strip()
        clean_side = (side or "YES").strip().upper()
        bid_c: Optional[float] = None
        ask_c: Optional[float] = None
        try:
            m_raw = self._cached_public_get(
                cache_key=f"mkt_single:{clean_tkr}",
                endpoint_path=f"/markets/{clean_tkr}",
                force_refresh=True,
            )
            m_obj = m_raw.get("market") if isinstance(m_raw.get("market"), dict) else m_raw
            if isinstance(m_obj, dict) and m_obj:
                s_pref = clean_tkr.split("-", 1)[0] if "-" in clean_tkr else ""
                nm = self._normalize_market_dict(m_obj, series_ticker=s_pref)
                bid_c = nm.get("yes_bid_cents") if clean_side == "YES" else nm.get("no_bid_cents")
                ask_c = nm.get("yes_ask_cents") if clean_side == "YES" else nm.get("no_ask_cents")
        except Exception:
            pass

        if ask_c is None or ask_c <= 0:
            try:
                ob = self.fetch_orderbook(clean_tkr, force_refresh=True)
                if clean_side == "YES":
                    bid_c = bid_c if bid_c is not None else ob.get("best_yes_bid_cents")
                    ask_c = ob.get("best_yes_ask_cents")
                else:
                    bid_c = bid_c if bid_c is not None else ob.get("best_no_bid_cents")
                    ask_c = ob.get("best_no_ask_cents")
            except Exception:
                pass

        b_int = int(round(float(bid_c))) if (bid_c is not None and 0.0 <= float(bid_c) <= 99.0) else None
        a_int = int(round(float(ask_c))) if (ask_c is not None and 1.0 <= float(ask_c) <= 99.0) else None
        return b_int, a_int

    def place_fill_gated_sell_order(
        self,
        *,
        mode: str,
        ticker: str,
        side: str,
        confirmed_filled_count: int,
        requested_sell_count: int,
        tp_price_cents: int,
        client_order_id: Optional[str] = None,
        existing_resting_sell_override: Optional[int] = None,
        kalshi_position_count_override: Optional[int] = None,
    ) -> Optional[Dict[str, Any]]:
        """
        Fill-Gated Sell (`Auto-TP / Free-Roll`):
          - Strictly requires `confirmed_filled_count >= 1`.
          - Never sells more than actual free inventory on Kalshi:
            `kalshi_position_count - count_live_resting_sell_contracts` (or `confirmed_filled_count - existing_resting_sell`
            when positions endpoint is unmocked), AND never more than this tranche's `confirmed_filled_count`.
          - Clamps `tp_price_cents` in `[1, 99]` (Strategy 4 already clamps <= 90/92¢).
          - Sets `reduce_only=True` (with automatic retry without `reduce_only` if a Kalshi shard rejects unknown field).
        """
        clean_mode = (mode or "dry_run").strip().lower()
        clean_side = (side or "YES").strip().upper()
        filled_i = max(0, int(confirmed_filled_count))
        req_i = max(0, int(requested_sell_count))
        if filled_i < 1 or req_i < 1:
            return None

        tp_int = int(round(float(tp_price_cents)))
        if tp_int < 1 or tp_int > 99:
            raise ValueError(f"قیمت فروش حد سود ({tp_int}¢) خارج از بازه معتبر ۱ تا ۹۹ سنت است.")

        if clean_mode == "dry_run":
            allowed_i = min(filled_i, req_i)
            preview = build_v2_event_order_payload(
                ticker=ticker,
                action="sell",
                outcome=clean_side,
                count=allowed_i,
                price_cents=tp_int,
                time_in_force="good_till_canceled",
                client_order_id=client_order_id,
                reduce_only=True,
            )
            return {
                "tp_price_cents": tp_int,
                "filled_contracts_covered": allowed_i,
                "kalshi_position_count": None,
                "existing_resting_sell_count": 0,
                "free_inventory_count": allowed_i,
                "v2_payload": preview,
                "response": None,
            }

        existing_sell = (
            max(0, int(existing_resting_sell_override))
            if existing_resting_sell_override is not None
            else self.count_live_resting_sell_contracts(ticker, clean_side)
        )
        pos_cnt = (
            max(0, int(kalshi_position_count_override))
            if kalshi_position_count_override is not None
            else self.get_kalshi_position_count(ticker, clean_side)
        )
        free_inventory = (
            max(0, pos_cnt - existing_sell)
            if pos_cnt is not None
            else max(0, filled_i - existing_sell)
        )
        allowed_i = max(0, min(req_i, filled_i, free_inventory))
        if allowed_i < 1:
            return None

        tp_payload = build_v2_event_order_payload(
            ticker=ticker,
            action="sell",
            outcome=clean_side,
            count=allowed_i,
            price_cents=tp_int,
            time_in_force="good_till_canceled",
            client_order_id=client_order_id,
            reduce_only=True,
        )
        try:
            tp_resp = self._request_kalshi(
                method="POST",
                endpoint_path="/portfolio/events/orders",
                json_body=tp_payload,
                authenticated=True,
            )
        except Exception as exc:
            err_s = str(exc).lower()
            if "reduce_only" in err_s and "400" in err_s:
                fallback_payload = dict(tp_payload)
                fallback_payload.pop("reduce_only", None)
                tp_resp = self._request_kalshi(
                    method="POST",
                    endpoint_path="/portfolio/events/orders",
                    json_body=fallback_payload,
                    authenticated=True,
                )
                tp_payload = fallback_payload
            else:
                raise

        return {
            "tp_price_cents": tp_int,
            "filled_contracts_covered": allowed_i,
            "kalshi_position_count": pos_cnt,
            "existing_resting_sell_count": existing_sell,
            "free_inventory_count": free_inventory,
            "v2_payload": tp_payload,
            "response": tp_resp,
        }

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
        tp_sell_count: Optional[int] = None,
        client_order_id: Optional[str] = None,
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
            client_order_id=client_order_id,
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

            eff_paper_tp_cnt = (
                min(c_int, int(tp_sell_count))
                if (tp_sell_count is not None and int(tp_sell_count) >= 1)
                else c_int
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
                "tp_sell_contracts": eff_paper_tp_cnt if auto_tp_clean is not None else 0,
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
                "ev_per_dollar": edge_info["ev_per_dollar"] if fair_cents is not None else None,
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
                        count=eff_paper_tp_cnt,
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
        fill_count_int = int(round(parse_fp_number(ord_body, "fill_count_fp", "fill_count")))
        rem_count_int = int(round(parse_fp_number(ord_body, "remaining_count_fp", "remaining_count")))

        auto_tp_result: Optional[Dict[str, Any]] = None
        auto_tp_error: Optional[str] = None
        if auto_tp_clean is not None and fill_count_int > 0:
            req_tp_cnt = (
                min(fill_count_int, int(tp_sell_count))
                if (tp_sell_count is not None and int(tp_sell_count) >= 1)
                else fill_count_int
            )
            try:
                auto_tp_result = self.place_fill_gated_sell_order(
                    mode="live",
                    ticker=ticker,
                    side=clean_side,
                    confirmed_filled_count=fill_count_int,
                    requested_sell_count=req_tp_cnt,
                    tp_price_cents=auto_tp_clean,
                    existing_resting_sell_override=0,
                    kalshi_position_count_override=fill_count_int,
                )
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

    def execute_strategy4_basket(
        self,
        *,
        mode: str,
        legs: List[Dict[str, Any]],
        confirm_live: bool = False,
        target_date: Optional[str] = None,
        predicted_dir: Optional[str] = None,
        idem_seed: Optional[str] = None,
        auto_tp_enabled: bool = True,
        maker_first_enabled: bool = True,
        maker_wait_sec: float = 5.0,
        max_ask_cents: int = DEFAULT_MAX_ASK_CENTS,
        runner_tp_cents: Optional[int] = None,
        max_budget_cap_usd: Optional[float] = None,
        sleep_fn: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Execute a 1..3 leg Strategy 4 Adaptive Hybrid basket in two strictly ordered stages:
          Stage 1 (Entry):
            - `dry_run`: paper fills with exact Kalshi fee & orderbook check.
            - `live`: optional `Maker-First` (`ask - bid >= 2` -> `maker_price = ask - 1` with deterministic
              `client_order_id` -> wait up to `maker_wait_sec` (5s) in worker thread without blocking FastAPI
              event loop -> query status -> if incomplete, `Cancel` -> re-read authoritative `confirmed_maker_filled`
              -> buy ONLY `remaining = target_count - confirmed_maker_filled` if `remaining >= 1` and
              `current_ask <= max_ask_cents`).
          Stage 2 (Fill-Gated Free-Roll & Convex Exit):
            - Computes `total_filled_basket_cost_usd` across ALL actually filled legs.
            - Computes Leg 1 `tp1_cents` (`[76, 90]`) & `freeroll_sell_count <= filled_count_leg1` to recover 100%
              of total filled basket principal while leaving surplus Leg 1 contracts as `FREEROLL_RUNNER` to $1.00.
            - Places Leg 2 protective sell at `88¢` (`<= 90¢`) and holds Leg 3 Convex Runner to 17:00 ET $1.00
              (or optional `runner_tp_cents >= 90`).
            - Strictly checks `existing_resting_sell_count` and sets `reduce_only=True`.
        """
        if not legs:
            raise ValueError("سبد سفارش حداقل باید شامل یک پله معتبر باشد.")
        cfg = self._resolve_credentials_and_settings()
        clean_mode = (mode or "dry_run").strip().lower()
        if clean_mode not in ("dry_run", "live"):
            raise ValueError("حالت اجرا باید 'dry_run' یا 'live' باشد.")
        if clean_mode == "live":
            if not confirm_live:
                raise ValueError("تایید صریح `confirm_live: true` برای اجرای زنده سبد الزامی است.")
            if not cfg["has_credentials"]:
                raise PermissionError("کلید API کالشی متصل نیست.")

        eff_basket_cap = round(
            min(
                float(cfg["max_order_usd"]),
                float(max_budget_cap_usd) if (max_budget_cap_usd is not None and float(max_budget_cap_usd) > 0) else float(cfg["max_order_usd"]),
            ),
            2,
        )
        est_total_cost = round(
            sum(
                int(lg["count"]) * round(int(lg["price_cents"]) / 100.0, 4)
                + compute_kalshi_taker_fee_dollars(int(lg["count"]), round(int(lg["price_cents"]) / 100.0, 4))
                for lg in legs
            ),
            2,
        )
        if est_total_cost > eff_basket_cap + 1e-9:
            raise ValueError(
                f"مجموع هزینه سبد (${est_total_cost:.2f} با کارمزد) از سقف مجاز (${eff_basket_cap:.2f}) بیشتر است."
            )
        today_exp = self._compute_today_exposure_usd(mode=clean_mode)
        if today_exp + est_total_cost > cfg["max_daily_exposure_usd"] + 1e-9:
            raise ValueError(
                f"مجموع ریسک روزانه (${today_exp + est_total_cost:.2f}) از سقف روزانه (${cfg['max_daily_exposure_usd']:.2f}) عبور می‌کند."
            )

        seed_base = (idem_seed or f"{target_date or 'nodate'}:{uuid.uuid4().hex[:10]}").strip()
        waiter = sleep_fn if callable(sleep_fn) else time.sleep
        eff_max_ask = max(1, min(99, int(max_ask_cents)))

        stage1_legs: List[Dict[str, Any]] = []
        spent_so_far = 0.0

        for idx, lg in enumerate(legs, start=1):
            tkr = str(lg["ticker"]).strip()
            side = str(lg.get("side") or "YES").strip().upper()
            role = str(lg.get("role") or f"leg_{idx}").strip().lower()
            target_cnt = max(1, int(lg["count"]))
            ask_c = int(round(float(lg["price_cents"])))
            if ask_c > eff_max_ask:
                raise ValueError(
                    f"قیمت ورود استرایک {tkr} ({ask_c}¢) بالای سقف مجاز ورود ({eff_max_ask}¢) است و توسط قفل ایمنی رد شد."
                )
            raw_bid = lg.get("bid_cents")
            bid_c: Optional[int] = int(round(float(raw_bid))) if raw_bid is not None else None

            if clean_mode == "dry_run":
                dr_cid = self._deterministic_client_order_id(f"{seed_base}:{tkr}:{side}:{role}:dry", "gfp-dry")
                dr_res = self.place_order(
                    mode="dry_run",
                    ticker=tkr,
                    side=side,
                    action="buy",
                    count=target_cnt,
                    price_cents=ask_c,
                    time_in_force=str(lg.get("time_in_force") or "good_till_canceled"),
                    confirm_live=False,
                    auto_tp_cents=None,
                    client_order_id=dr_cid,
                    target_date=target_date,
                    strike_type=lg.get("strike_type"),
                    floor_strike=lg.get("floor_strike"),
                    cap_strike=lg.get("cap_strike"),
                    fair_cents=lg.get("fair_cents"),
                    predicted_dir=predicted_dir,
                    total_twins=lg.get("total_twins"),
                    win_twins=lg.get("win_twins"),
                    barbell_leg=role,
                )
                rec = dr_res["order"]
                is_filled = rec.get("status") == "open"
                filled_cnt = target_cnt if is_filled else 0
                rem_cnt = 0 if is_filled else target_cnt
                actual_p = int(rec["price_cents"])
                actual_fee = float(rec["fee_dollars"])
                actual_cost = float(rec["total_cost_usd"])
                spent_so_far = round(spent_so_far + actual_cost, 2)
                stage1_legs.append(
                    {
                        "leg_input": lg,
                        "mode": "dry_run",
                        "role": role,
                        "ticker": tkr,
                        "side": side,
                        "order_id": str(rec["order_id"]),
                        "maker_order_id": None,
                        "taker_order_id": None,
                        "maker_filled_count": 0,
                        "taker_filled_count": filled_cnt,
                        "filled_count": filled_cnt,
                        "remaining_count": rem_cnt,
                        "entry_price_cents": actual_p,
                        "fair_cents": float(lg.get("fair_cents") or 50.0),
                        "fee_dollars": round(actual_fee, 2),
                        "total_cost_usd": round(actual_cost, 2),
                        "paper_order": rec,
                        "auto_tp_order": None,
                        "auto_tp_error": None,
                    }
                )
                continue

            # ---- LIVE Execution for Leg (Maker-First when enabled and spread >= 2¢) ----
            if bid_c is None:
                live_b, live_a = self._fetch_live_side_quotes_cents(tkr, side)
                bid_c = live_b
                if live_a is not None and 1 <= live_a <= eff_max_ask:
                    ask_c = live_a

            use_maker_first = bool(maker_first_enabled and bid_c is not None and (ask_c - bid_c) >= 2)
            maker_oid: Optional[str] = None
            taker_oid: Optional[str] = None
            confirmed_maker_filled = 0
            confirmed_taker_filled = 0
            taker_resting = 0
            maker_exec_p = max(1, ask_c - 1)
            taker_exec_p = ask_c

            if use_maker_first:
                maker_cid = self._deterministic_client_order_id(
                    f"{seed_base}:{tkr}:{side}:{role}:maker",
                    "gfp-mkr",
                )
                mkr_payload = build_v2_event_order_payload(
                    ticker=tkr,
                    action="buy",
                    outcome=side,
                    count=target_cnt,
                    price_cents=maker_exec_p,
                    time_in_force="good_till_canceled",
                    client_order_id=maker_cid,
                )
                mkr_resp = self._request_kalshi(
                    method="POST",
                    endpoint_path="/portfolio/events/orders",
                    json_body=mkr_payload,
                    authenticated=True,
                )
                mkr_body = mkr_resp.get("order") if isinstance(mkr_resp.get("order"), dict) else mkr_resp
                maker_oid = str(mkr_body.get("order_id") or "")
                init_fill = int(round(parse_fp_number(mkr_body, "fill_count_fp", "fill_count")))
                init_rem = int(round(parse_fp_number(mkr_body, "remaining_count_fp", "remaining_count")))

                if init_fill >= target_cnt and init_rem == 0:
                    confirmed_maker_filled = target_cnt
                else:
                    if maker_wait_sec and float(maker_wait_sec) > 0:
                        waiter(float(maker_wait_sec))
                    st1_fill = init_fill
                    st1_rem = init_rem
                    if maker_oid:
                        try:
                            st1 = self.fetch_order_status(maker_oid, market_ticker=tkr)
                            st1_fill = max(init_fill, st1["fill_count"])
                            st1_rem = st1["remaining_count"]
                        except Exception:
                            pass

                    if st1_fill >= target_cnt and st1_rem == 0:
                        confirmed_maker_filled = target_cnt
                    else:
                        cancel_fill = st1_fill
                        if maker_oid:
                            try:
                                c_res = self.cancel_order(maker_oid, market_ticker=tkr)
                                c_raw = c_res.get("kalshi_response") or {}
                                c_ord = c_raw.get("order") if isinstance(c_raw.get("order"), dict) else c_raw
                                if isinstance(c_ord, dict):
                                    cancel_fill = max(
                                        cancel_fill,
                                        int(round(parse_fp_number(c_ord, "fill_count_fp", "fill_count"))),
                                    )
                            except Exception:
                                pass
                            try:
                                st2 = self.fetch_order_status(maker_oid, market_ticker=tkr)
                                cancel_fill = max(cancel_fill, st2["fill_count"])
                            except Exception:
                                pass
                        confirmed_maker_filled = min(target_cnt, max(0, cancel_fill))

                remaining = max(0, target_cnt - confirmed_maker_filled)
                maker_cost_now = (
                    round(
                        confirmed_maker_filled * round(maker_exec_p / 100.0, 4)
                        + compute_kalshi_maker_fee_dollars(confirmed_maker_filled, round(maker_exec_p / 100.0, 4)),
                        2,
                    )
                    if confirmed_maker_filled > 0
                    else 0.0
                )

                if remaining >= 1:
                    _, fresh_ask = self._fetch_live_side_quotes_cents(tkr, side)
                    cur_ask = fresh_ask if fresh_ask is not None else ask_c
                    if 1 <= cur_ask <= eff_max_ask:
                        taker_exec_p = cur_ask
                        rem_budget_for_leg = max(0.0, eff_basket_cap - spent_so_far - maker_cost_now)
                        p_tk = round(taker_exec_p / 100.0, 4)
                        while remaining > 0:
                            f_tk = compute_kalshi_taker_fee_dollars(remaining, p_tk)
                            if round(remaining * p_tk + f_tk, 2) <= rem_budget_for_leg + 1e-9:
                                break
                            remaining -= 1
                        if remaining >= 1:
                            taker_cid = self._deterministic_client_order_id(
                                f"{seed_base}:{tkr}:{side}:{role}:taker:{remaining}",
                                "gfp-tkr",
                            )
                            tkr_payload = build_v2_event_order_payload(
                                ticker=tkr,
                                action="buy",
                                outcome=side,
                                count=remaining,
                                price_cents=taker_exec_p,
                                time_in_force="good_till_canceled",
                                client_order_id=taker_cid,
                            )
                            tkr_resp = self._request_kalshi(
                                method="POST",
                                endpoint_path="/portfolio/events/orders",
                                json_body=tkr_payload,
                                authenticated=True,
                            )
                            tkr_body = (
                                tkr_resp.get("order") if isinstance(tkr_resp.get("order"), dict) else tkr_resp
                            )
                            taker_oid = str(tkr_body.get("order_id") or "")
                            confirmed_taker_filled = int(
                                round(parse_fp_number(tkr_body, "fill_count_fp", "fill_count"))
                            )
                            taker_resting = int(
                                round(parse_fp_number(tkr_body, "remaining_count_fp", "remaining_count"))
                            )
            else:
                direct_cid = self._deterministic_client_order_id(
                    f"{seed_base}:{tkr}:{side}:{role}:direct",
                    "gfp-buy",
                )
                dir_payload = build_v2_event_order_payload(
                    ticker=tkr,
                    action="buy",
                    outcome=side,
                    count=target_cnt,
                    price_cents=ask_c,
                    time_in_force=str(lg.get("time_in_force") or "good_till_canceled"),
                    client_order_id=direct_cid,
                )
                dir_resp = self._request_kalshi(
                    method="POST",
                    endpoint_path="/portfolio/events/orders",
                    json_body=dir_payload,
                    authenticated=True,
                )
                dir_body = dir_resp.get("order") if isinstance(dir_resp.get("order"), dict) else dir_resp
                taker_oid = str(dir_body.get("order_id") or "")
                taker_exec_p = ask_c
                confirmed_taker_filled = int(round(parse_fp_number(dir_body, "fill_count_fp", "fill_count")))
                taker_resting = int(round(parse_fp_number(dir_body, "remaining_count_fp", "remaining_count")))

            total_filled = confirmed_maker_filled + confirmed_taker_filled
            if total_filled > 0:
                m_fee = (
                    compute_kalshi_maker_fee_dollars(confirmed_maker_filled, round(maker_exec_p / 100.0, 4))
                    if confirmed_maker_filled > 0
                    else 0.0
                )
                t_fee = (
                    compute_kalshi_taker_fee_dollars(confirmed_taker_filled, round(taker_exec_p / 100.0, 4))
                    if confirmed_taker_filled > 0
                    else 0.0
                )
                tot_fee = round(m_fee + t_fee, 2)
                gross_principal = round(
                    confirmed_maker_filled * (maker_exec_p / 100.0)
                    + confirmed_taker_filled * (taker_exec_p / 100.0),
                    4,
                )
                tot_cost = round(gross_principal + tot_fee, 2)
                avg_entry_c = int(
                    round(
                        (
                            confirmed_maker_filled * maker_exec_p
                            + confirmed_taker_filled * taker_exec_p
                        )
                        / total_filled
                    )
                )
            elif taker_resting > 0:
                # Resting limit order not yet filled -> 0 filled contracts (Fill-Gated Sell will NOT fire!)
                p_rest = round(taker_exec_p / 100.0, 4)
                tot_fee = round(compute_kalshi_taker_fee_dollars(taker_resting, p_rest), 2)
                tot_cost = round(taker_resting * p_rest + tot_fee, 2)
                avg_entry_c = taker_exec_p
            else:
                # Maker cancelled with 0 fills and Ask moved above max_ask_cents -> 0 contracts placed
                tot_fee = 0.0
                tot_cost = 0.0
                avg_entry_c = ask_c

            spent_so_far = round(spent_so_far + tot_cost, 2)
            primary_oid = taker_oid or maker_oid or ""
            stage1_legs.append(
                {
                    "leg_input": lg,
                    "mode": "live",
                    "role": role,
                    "ticker": tkr,
                    "side": side,
                    "order_id": primary_oid,
                    "maker_order_id": maker_oid,
                    "taker_order_id": taker_oid,
                    "maker_filled_count": confirmed_maker_filled,
                    "taker_filled_count": confirmed_taker_filled,
                    "filled_count": total_filled,
                    "remaining_count": taker_resting,
                    "entry_price_cents": avg_entry_c,
                    "fair_cents": float(lg.get("fair_cents") or 50.0),
                    "fee_dollars": tot_fee,
                    "total_cost_usd": tot_cost,
                    "paper_order": None,
                    "auto_tp_order": None,
                    "auto_tp_error": None,
                }
            )

        # ---- Stage 2: Basket-Wide Free-Roll & Convex Exit Calculation + Fill-Gated Sell Orders ----
        for s1 in stage1_legs:
            if clean_mode == "live" and s1["filled_count"] >= 1:
                s1["existing_resting_sell_count"] = self.count_live_resting_sell_contracts(
                    s1["ticker"], s1["side"]
                )
                s1["kalshi_position_count"] = self.get_kalshi_position_count(
                    s1["ticker"], s1["side"]
                )
            else:
                s1["existing_resting_sell_count"] = 0
                s1["kalshi_position_count"] = None

        exit_plan = compute_strategy4_exit_plan(stage1_legs, runner_tp_cents=runner_tp_cents)
        paper_updated = False
        paper_all = self._load_paper_trades() if clean_mode == "dry_run" else []
        paper_map = {str(p.get("order_id")): p for p in paper_all if p.get("order_id")}

        for s1, ex in zip(stage1_legs, exit_plan["legs_exit_plan"]):
            s1["exit_plan"] = ex
            tp_c = ex["auto_tp_cents"]
            sell_cnt = ex["tp_sell_contracts"]
            if auto_tp_enabled and tp_c is not None and sell_cnt >= 1 and s1["filled_count"] >= 1:
                tp_cid = self._deterministic_client_order_id(
                    f"{seed_base}:{s1['ticker']}:{s1['side']}:{s1['role']}:tp:{tp_c}:{sell_cnt}",
                    "gfp-tp",
                )
                try:
                    tp_res = self.place_fill_gated_sell_order(
                        mode=clean_mode,
                        ticker=s1["ticker"],
                        side=s1["side"],
                        confirmed_filled_count=s1["filled_count"],
                        requested_sell_count=sell_cnt,
                        tp_price_cents=int(tp_c),
                        client_order_id=tp_cid,
                        existing_resting_sell_override=s1["existing_resting_sell_count"],
                        kalshi_position_count_override=s1["kalshi_position_count"],
                    )
                    s1["auto_tp_order"] = tp_res
                except Exception as exc:
                    s1["auto_tp_error"] = str(exc)

            if clean_mode == "dry_run" and s1["order_id"] in paper_map:
                pt = paper_map[s1["order_id"]]
                pt["auto_tp_cents"] = tp_c if auto_tp_enabled else None
                pt["tp_sell_contracts"] = sell_cnt if (auto_tp_enabled and tp_c is not None) else 0
                pt["runner_contracts"] = ex["runner_contracts"] if auto_tp_enabled else s1["filled_count"]
                pt["exit_strategy"] = ex["exit_strategy"] if auto_tp_enabled else "HOLD_TO_SETTLEMENT"
                if s1["paper_order"] is not None:
                    s1["paper_order"].update(
                        {
                            "auto_tp_cents": pt["auto_tp_cents"],
                            "tp_sell_contracts": pt["tp_sell_contracts"],
                            "runner_contracts": pt["runner_contracts"],
                            "exit_strategy": pt["exit_strategy"],
                        }
                    )
                paper_updated = True

        if paper_updated:
            self._save_paper_trades(paper_all)

        results_compat: List[Dict[str, Any]] = []
        for s1 in stage1_legs:
            ex = s1["exit_plan"]
            if clean_mode == "dry_run":
                results_compat.append(
                    {
                        "mode": "dry_run",
                        "live_sent": False,
                        "order": s1["paper_order"],
                        "filled_count": s1["filled_count"],
                        "remaining_count": s1["remaining_count"],
                        "maker_filled_count": 0,
                        "taker_filled_count": s1["filled_count"],
                        "auto_tp_order": s1["auto_tp_order"],
                        "auto_tp_error": s1["auto_tp_error"],
                        "exit_plan": ex,
                    }
                )
            else:
                results_compat.append(
                    {
                        "mode": "live",
                        "live_sent": True,
                        "order_id": s1["order_id"],
                        "maker_order_id": s1["maker_order_id"],
                        "taker_order_id": s1["taker_order_id"],
                        "fill_count": s1["filled_count"],
                        "filled_count": s1["filled_count"],
                        "remaining_count": s1["remaining_count"],
                        "maker_filled_count": s1["maker_filled_count"],
                        "taker_filled_count": s1["taker_filled_count"],
                        "entry_price_cents": s1["entry_price_cents"],
                        "fee_dollars": s1["fee_dollars"],
                        "total_cost_usd": s1["total_cost_usd"],
                        "auto_tp_order": s1["auto_tp_order"],
                        "auto_tp_error": s1["auto_tp_error"],
                        "exit_plan": ex,
                    }
                )

        return {
            "mode": clean_mode,
            "strategy_id": STRATEGY4_ID,
            "strategy_badge_fa": STRATEGY4_BADGE_FA,
            "live_sent": clean_mode == "live",
            "legs_executed": len(results_compat),
            "total_filled_basket_cost_usd": exit_plan["total_filled_basket_cost_usd"],
            "results": results_compat,
            "message": (
                f"سبد هیبرید تطبیقی ({len(results_compat)} پله · خروج Free-Roll) در حالت "
                f"{'زنده کالشی (LIVE)' if clean_mode == 'live' else 'معامله کاغذی (DRY-RUN)'} با موفقیت ثبت شد."
            ),
        }

    def safe_cancel_order_and_read_fills(
        self,
        order_id: str,
        market_ticker: Optional[str] = None,
        previous_filled: int = 0,
    ) -> Dict[str, Any]:
        """
        Safely cancel a resting/partial Kalshi or Paper order (gracefully handling HTTP 404,
        `not found`, `already canceled`, `executed`, or `closed`) and return the authoritative
        final `final_filled_count` so unfilled contracts never count toward cost or PnL.
        """
        oid = (order_id or "").strip()
        prev_fill = max(0, int(previous_filled or 0))
        if not oid:
            return {
                "order_id": "",
                "cancel_ok": True,
                "cancel_note": "empty_order_id",
                "final_filled_count": prev_fill,
                "remaining_count": 0,
                "final_status": "executed" if prev_fill > 0 else "canceled",
            }

        if oid.startswith("paper-"):
            trades = self._load_paper_trades()
            target = next((t for t in trades if t.get("order_id") == oid), None)
            if not target:
                return {
                    "order_id": oid,
                    "cancel_ok": True,
                    "cancel_note": "paper_not_found_404",
                    "final_filled_count": prev_fill,
                    "remaining_count": 0,
                    "final_status": "executed" if prev_fill > 0 else "canceled",
                }
            st = str(target.get("status") or "").lower()
            if st in ("open", "settled"):
                filled_p = max(prev_fill, int(target.get("filled_count") or target.get("count") or 0))
                return {
                    "order_id": oid,
                    "cancel_ok": True,
                    "cancel_note": "paper_already_executed",
                    "final_filled_count": filled_p,
                    "remaining_count": 0,
                    "final_status": "executed",
                }
            if st == "canceled":
                filled_p = max(prev_fill, int(target.get("filled_count") or 0))
                return {
                    "order_id": oid,
                    "cancel_ok": True,
                    "cancel_note": "paper_already_canceled",
                    "final_filled_count": filled_p,
                    "remaining_count": 0,
                    "final_status": "executed" if filled_p > 0 else "canceled",
                }
            try:
                self.cancel_order(oid, market_ticker=market_ticker)
            except (KeyError, ValueError):
                pass
            return {
                "order_id": oid,
                "cancel_ok": True,
                "cancel_note": "paper_canceled",
                "final_filled_count": prev_fill,
                "remaining_count": 0,
                "final_status": "executed" if prev_fill > 0 else "canceled",
            }

        best_filled = prev_fill
        cancel_succeeded_or_benign = False
        cancel_note = "canceled"
        rem_after = 0
        final_status = "canceled"

        try:
            c_res = self.cancel_order(oid, market_ticker=market_ticker)
            cancel_succeeded_or_benign = True
            c_raw = c_res.get("kalshi_response") or {}
            c_ord = c_raw.get("order") if isinstance(c_raw.get("order"), dict) else c_raw
            if isinstance(c_ord, dict):
                best_filled = max(
                    best_filled,
                    int(round(parse_fp_number(c_ord, "fill_count_fp", "fill_count"))),
                )
        except Exception as exc:
            msg_low = str(exc).lower()
            benign_tokens = (
                "404",
                "not found",
                "not_found",
                "already cancel",
                "already_cancel",
                "executed",
                "closed",
                "cannot cancel",
                "not resting",
                "order is not open",
            )
            if any(tok in msg_low for tok in benign_tokens):
                cancel_succeeded_or_benign = True
                cancel_note = f"benign:{exc}"
            else:
                cancel_note = f"error:{exc}"

        try:
            st_obj = self.fetch_order_status(oid, market_ticker=market_ticker)
            best_filled = max(best_filled, int(st_obj.get("fill_count") or 0))
            rem_after = int(st_obj.get("remaining_count") or 0)
            st_low = str(st_obj.get("status") or "").lower()
            if st_low == "executed" or (best_filled > 0 and rem_after == 0):
                final_status = "executed"
                cancel_succeeded_or_benign = True
            elif rem_after == 0 or st_low in ("canceled", "cancelled"):
                final_status = "executed" if best_filled > 0 else "canceled"
                cancel_succeeded_or_benign = True
            else:
                final_status = st_low or "resting"
                if cancel_succeeded_or_benign:
                    rem_after = 0
                    final_status = "executed" if best_filled > 0 else "canceled"
        except Exception as st_exc:
            st_low_msg = str(st_exc).lower()
            if "404" in st_low_msg or "not found" in st_low_msg or "not_found" in st_low_msg:
                cancel_succeeded_or_benign = True
            if cancel_succeeded_or_benign:
                rem_after = 0
                final_status = "executed" if best_filled > 0 else "canceled"
            else:
                final_status = "resting"

        return {
            "order_id": oid,
            "cancel_ok": cancel_succeeded_or_benign,
            "cancel_note": cancel_note,
            "final_filled_count": best_filled,
            "remaining_count": 0 if cancel_succeeded_or_benign else rem_after,
            "final_status": final_status,
        }

    def execute_dual_atm_pullback_basket(
        self,
        *,
        mode: str,
        legs: List[Dict[str, Any]],
        confirm_live: bool = False,
        target_date: Optional[str] = None,
        predicted_dir: Optional[str] = None,
        idem_seed: Optional[str] = None,
        maker_first_enabled: bool = True,
        maker_wait_sec: float = 5.0,
        max_budget_cap_usd: Optional[float] = None,
        sleep_fn: Optional[Any] = None,
    ) -> Dict[str, Any]:
        """
        Execute `DUAL_ATM_PULLBACK_V1` (Zero Auto-TP, Hold-to-Settlement 17:00 ET, $0.00 exit fee):
          - Position 1 (`role="atm_50"`): hard clamp `[38¢, 64¢]` (< 38¢ and > 64¢ strictly banned);
            immediate execution (5-second `Maker-First` at `ask - 1` when `spread >= 2`, deterministic
            cancel + supplementary Taker fill only if `current_ask <= 64¢`). ZERO Auto-TP orders!
          - Position 2 (`role="pullback_limit"`): Non-Crossing Resting Limit Guard
            `limit_2_cents = clamp(min(target_limit_cents, bid_2 - 2, ask_2 - 3), 35, 48) < bid_2`;
            real GTC Limit Buy resting order (`order_status="RESTING"`, `cancel_after_et="11:30"`),
            recording `$0.00` filled cost while unfilled and strictly capping
            `cost_1 + committed_cost_2 <= min(effective_budget_usd, max_order_usd)`. ZERO Auto-TP orders!
        """
        if not legs:
            raise ValueError("سبد دوپله‌ای حداقل باید شامل پله اول ATM (~50¢) باشد.")

        cfg = self._resolve_credentials_and_settings()
        clean_mode = (mode or "dry_run").strip().lower()
        if clean_mode not in ("dry_run", "live"):
            raise ValueError("حالت اجرا باید 'dry_run' یا 'live' باشد.")
        if clean_mode == "live":
            if not confirm_live:
                raise ValueError("تایید صریح `confirm_live: true` برای اجرای زنده سبد دوپله‌ای الزامی است.")
            if not cfg["has_credentials"]:
                raise PermissionError("کلید API کالشی متصل نیست. ابتدا کلید معتبر را در تنظیمات حساب ثبت کنید.")

        waiter = sleep_fn if callable(sleep_fn) else time.sleep
        seed_base = idem_seed or f"dual:{target_date or 'na'}:{uuid.uuid4().hex[:10]}"

        today_exp = self._compute_today_exposure_usd(mode=clean_mode)
        rem_daily_cap = max(0.0, float(cfg["max_daily_exposure_usd"]) - today_exp)
        eff_basket_cap = float(cfg["max_order_usd"])
        if max_budget_cap_usd is not None:
            eff_basket_cap = min(eff_basket_cap, float(max_budget_cap_usd))
        eff_basket_cap = round(max(0.0, min(eff_basket_cap, rem_daily_cap)), 2)
        if eff_basket_cap <= 0.0:
            raise ValueError("سقف بودجه مجاز سبد یا سقف ریسک روزانه باقی‌مانده به پایان رسیده است.")

        leg1_in = next(
            (lg for lg in legs if str(lg.get("role") or "").lower() != "pullback_limit"),
            None,
        )
        leg2_in = next(
            (lg for lg in legs if str(lg.get("role") or "").lower() == "pullback_limit"),
            None,
        )
        if leg1_in is None:
            raise ValueError("پله اول ATM (~50¢) در سبد یافت نشد.")

        # ---- Leg 1 (`atm_50`): Immediate Execution in [38¢..64¢], ZERO Auto-TP ----
        tkr1 = str(leg1_in["ticker"]).strip()
        side1 = str(leg1_in.get("side") or "YES").strip().upper()
        n1_target = int(leg1_in.get("count") if leg1_in.get("count") is not None else (leg1_in.get("contracts") or 0))
        ask_1 = int(round(float(leg1_in.get("price_cents") or 50)))
        if ask_1 < DUAL_P1_FALLBACK_MIN_ASK_CENTS or ask_1 > DUAL_P1_FALLBACK_MAX_ASK_CENTS:
            raise ValueError(
                f"قیمت خرید پله ۱ ({ask_1}¢) خارج از بازه مجاز [{DUAL_P1_FALLBACK_MIN_ASK_CENTS}¢..{DUAL_P1_FALLBACK_MAX_ASK_CENTS}¢] است "
                "(خرید زیر ۳۸¢ و بالای ۶۴¢ مطلقاً ممنوع است)."
            )

        p1_d_est = round(ask_1 / 100.0, 4)
        while n1_target > 0:
            f1_est = compute_kalshi_taker_fee_dollars(n1_target, p1_d_est)
            if round(n1_target * p1_d_est + f1_est, 2) <= eff_basket_cap + 1e-9:
                break
            n1_target -= 1
        if n1_target < 1:
            raise ValueError("بودجه مؤثر برای خرید حداقل ۱ قرارداد در پله اول ATM (~50¢) کافی نیست.")

        results_out: List[Dict[str, Any]] = []
        spent_leg1 = 0.0

        if clean_mode == "dry_run":
            exec_p1 = ask_1
            ob_ask_1: Optional[float] = None
            try:
                ob1 = self.fetch_orderbook(tkr1)
                ob_ask_1 = (
                    ob1.get("best_yes_ask_cents") if side1 == "YES" else ob1.get("best_no_ask_cents")
                )
                if ob_ask_1 is not None:
                    ob_int = int(round(float(ob_ask_1)))
                    if DUAL_P1_FALLBACK_MIN_ASK_CENTS <= ob_int <= min(ask_1, DUAL_P1_FALLBACK_MAX_ASK_CENTS):
                        exec_p1 = ob_int
            except Exception:
                ob_ask_1 = None

            p1_d = round(exec_p1 / 100.0, 4)
            fee_1 = round(compute_kalshi_taker_fee_dollars(n1_target, p1_d), 2)
            cost_1 = round(n1_target * p1_d + fee_1, 2)
            spent_leg1 = cost_1

            cid_1 = self._deterministic_client_order_id(f"{seed_base}:{tkr1}:{side1}:atm_50", "gfp-p1")
            v2_1 = build_v2_event_order_payload(
                ticker=tkr1,
                action="buy",
                outcome=side1,
                count=n1_target,
                price_cents=exec_p1,
                time_in_force="good_till_canceled",
                client_order_id=cid_1,
            )
            fair_1 = float(leg1_in.get("fair_cents") or 50.0)
            edge_1 = compute_fee_adjusted_edge_and_kelly(
                fair_prob=fair_1 / 100.0,
                price_cents=exec_p1,
                contracts=n1_target,
                is_maker=False,
            )
            pid_1 = f"paper-{uuid.uuid4().hex[:12]}"
            rec_1: Dict[str, Any] = {
                "order_id": pid_1,
                "client_order_id": cid_1,
                "mode": "dry_run",
                "strategy_id": DUAL_PULLBACK_STRATEGY_ID,
                "ticker": tkr1,
                "side": side1,
                "action": "buy",
                "count": n1_target,
                "filled_count": n1_target,
                "remaining_count": 0,
                "requested_price_cents": ask_1,
                "price_cents": exec_p1,
                "fee_dollars": fee_1,
                "total_cost_usd": cost_1,
                "committed_cost_usd": cost_1,
                "max_payout_usd": round(float(n1_target), 2),
                "auto_tp_cents": None,
                "tp_sell_contracts": 0,
                "runner_contracts": n1_target,
                "hold_to_settlement": True,
                "exit_strategy": "HOLD_TO_SETTLEMENT",
                "cancel_after_et": None,
                "order_status": "FILLED",
                "time_in_force": "good_till_canceled",
                "v2_preview": v2_1,
                "status": "open",
                "outcome": "PENDING",
                "payout_usd": None,
                "pnl_usd": None,
                "target_date": target_date,
                "predicted_dir": predicted_dir,
                "strike_type": leg1_in.get("strike_type") or "greater",
                "floor_strike": leg1_in.get("floor_strike"),
                "cap_strike": leg1_in.get("cap_strike"),
                "fair_cents": fair_1,
                "net_edge_cents": edge_1["net_edge_cents"],
                "ev_per_dollar": edge_1["ev_per_dollar"],
                "total_twins": leg1_in.get("total_twins"),
                "win_twins": leg1_in.get("win_twins"),
                "barbell_leg": "atm_50",
                "orderbook_best_ask_cents": ob_ask_1,
                "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            }
            trades = self._load_paper_trades()
            trades.append(rec_1)
            self._save_paper_trades(trades)

            results_out.append(
                {
                    "mode": "dry_run",
                    "role": "atm_50",
                    "live_sent": False,
                    "order": rec_1,
                    "order_id": pid_1,
                    "order_status": "FILLED",
                    "requested_count": n1_target,
                    "filled_count": n1_target,
                    "remaining_count": 0,
                    "maker_filled_count": 0,
                    "taker_filled_count": n1_target,
                    "entry_price_cents": exec_p1,
                    "fee_dollars": fee_1,
                    "total_cost_usd": cost_1,
                    "committed_cost_usd": cost_1,
                    "cancel_after_et": None,
                    "hold_to_settlement": True,
                    "auto_tp_cents": None,
                    "auto_tp_order": None,
                    "auto_tp_error": None,
                }
            )
        else:
            bid_1_opt = (
                int(round(float(leg1_in["bid_cents"])))
                if leg1_in.get("bid_cents") is not None
                else None
            )
            if bid_1_opt is None:
                live_b1, live_a1 = self._fetch_live_side_quotes_cents(tkr1, side1)
                bid_1_opt = live_b1
                if (
                    live_a1 is not None
                    and DUAL_P1_FALLBACK_MIN_ASK_CENTS <= live_a1 <= DUAL_P1_FALLBACK_MAX_ASK_CENTS
                ):
                    ask_1 = live_a1

            use_maker_first = bool(maker_first_enabled and bid_1_opt is not None and (ask_1 - bid_1_opt) >= 2)
            maker_oid: Optional[str] = None
            taker_oid: Optional[str] = None
            confirmed_maker_filled = 0
            confirmed_taker_filled = 0
            taker_resting = 0
            maker_exec_p = max(1, ask_1 - 1)
            taker_exec_p = ask_1

            if use_maker_first:
                maker_cid = self._deterministic_client_order_id(
                    f"{seed_base}:{tkr1}:{side1}:atm_50:maker",
                    "gfp-mkr",
                )
                mkr_payload = build_v2_event_order_payload(
                    ticker=tkr1,
                    action="buy",
                    outcome=side1,
                    count=n1_target,
                    price_cents=maker_exec_p,
                    time_in_force="good_till_canceled",
                    client_order_id=maker_cid,
                )
                mkr_resp = self._request_kalshi(
                    method="POST",
                    endpoint_path="/portfolio/events/orders",
                    json_body=mkr_payload,
                    authenticated=True,
                )
                mkr_body = mkr_resp.get("order") if isinstance(mkr_resp.get("order"), dict) else mkr_resp
                maker_oid = str(mkr_body.get("order_id") or "")
                init_fill = int(round(parse_fp_number(mkr_body, "fill_count_fp", "fill_count")))
                init_rem = int(round(parse_fp_number(mkr_body, "remaining_count_fp", "remaining_count")))

                if init_fill >= n1_target and init_rem == 0:
                    confirmed_maker_filled = n1_target
                else:
                    if maker_wait_sec and float(maker_wait_sec) > 0:
                        waiter(float(maker_wait_sec))
                    st1_fill = init_fill
                    st1_rem = init_rem
                    if maker_oid:
                        try:
                            st1 = self.fetch_order_status(maker_oid, market_ticker=tkr1)
                            st1_fill = max(init_fill, int(st1["fill_count"]))
                            st1_rem = int(st1["remaining_count"])
                        except Exception:
                            pass

                    if st1_fill >= n1_target and st1_rem == 0:
                        confirmed_maker_filled = n1_target
                    else:
                        if maker_oid:
                            c_info = self.safe_cancel_order_and_read_fills(
                                maker_oid,
                                market_ticker=tkr1,
                                previous_filled=st1_fill,
                            )
                            confirmed_maker_filled = min(n1_target, max(0, int(c_info["final_filled_count"])))
                        else:
                            confirmed_maker_filled = min(n1_target, max(0, st1_fill))

                remaining = max(0, n1_target - confirmed_maker_filled)
                maker_cost_now = (
                    round(
                        confirmed_maker_filled * round(maker_exec_p / 100.0, 4)
                        + compute_kalshi_maker_fee_dollars(confirmed_maker_filled, round(maker_exec_p / 100.0, 4)),
                        2,
                    )
                    if confirmed_maker_filled > 0
                    else 0.0
                )

                if remaining >= 1:
                    _, fresh_ask = self._fetch_live_side_quotes_cents(tkr1, side1)
                    cur_ask = fresh_ask if fresh_ask is not None else ask_1
                    if DUAL_P1_FALLBACK_MIN_ASK_CENTS <= cur_ask <= DUAL_P1_FALLBACK_MAX_ASK_CENTS:
                        taker_exec_p = cur_ask
                        rem_budget_1 = max(0.0, eff_basket_cap - maker_cost_now)
                        p_tk = round(taker_exec_p / 100.0, 4)
                        while remaining > 0:
                            f_tk = compute_kalshi_taker_fee_dollars(remaining, p_tk)
                            if round(remaining * p_tk + f_tk, 2) <= rem_budget_1 + 1e-9:
                                break
                            remaining -= 1
                        if remaining >= 1:
                            taker_cid = self._deterministic_client_order_id(
                                f"{seed_base}:{tkr1}:{side1}:atm_50:taker:{remaining}",
                                "gfp-tkr",
                            )
                            tkr_payload = build_v2_event_order_payload(
                                ticker=tkr1,
                                action="buy",
                                outcome=side1,
                                count=remaining,
                                price_cents=taker_exec_p,
                                time_in_force="good_till_canceled",
                                client_order_id=taker_cid,
                            )
                            tkr_resp = self._request_kalshi(
                                method="POST",
                                endpoint_path="/portfolio/events/orders",
                                json_body=tkr_payload,
                                authenticated=True,
                            )
                            tkr_body = (
                                tkr_resp.get("order") if isinstance(tkr_resp.get("order"), dict) else tkr_resp
                            )
                            taker_oid = str(tkr_body.get("order_id") or "")
                            confirmed_taker_filled = int(
                                round(parse_fp_number(tkr_body, "fill_count_fp", "fill_count"))
                            )
                            taker_resting = int(
                                round(parse_fp_number(tkr_body, "remaining_count_fp", "remaining_count"))
                            )
            else:
                direct_cid = self._deterministic_client_order_id(
                    f"{seed_base}:{tkr1}:{side1}:atm_50:direct",
                    "gfp-p1",
                )
                dir_payload = build_v2_event_order_payload(
                    ticker=tkr1,
                    action="buy",
                    outcome=side1,
                    count=n1_target,
                    price_cents=ask_1,
                    time_in_force="good_till_canceled",
                    client_order_id=direct_cid,
                )
                dir_resp = self._request_kalshi(
                    method="POST",
                    endpoint_path="/portfolio/events/orders",
                    json_body=dir_payload,
                    authenticated=True,
                )
                dir_body = dir_resp.get("order") if isinstance(dir_resp.get("order"), dict) else dir_resp
                taker_oid = str(dir_body.get("order_id") or "")
                taker_exec_p = ask_1
                confirmed_taker_filled = int(round(parse_fp_number(dir_body, "fill_count_fp", "fill_count")))
                taker_resting = int(round(parse_fp_number(dir_body, "remaining_count_fp", "remaining_count")))

            total_filled_1 = confirmed_maker_filled + confirmed_taker_filled
            if total_filled_1 > 0:
                m_fee = (
                    compute_kalshi_maker_fee_dollars(confirmed_maker_filled, round(maker_exec_p / 100.0, 4))
                    if confirmed_maker_filled > 0
                    else 0.0
                )
                t_fee = (
                    compute_kalshi_taker_fee_dollars(confirmed_taker_filled, round(taker_exec_p / 100.0, 4))
                    if confirmed_taker_filled > 0
                    else 0.0
                )
                fee_1 = round(m_fee + t_fee, 2)
                gross_1 = round(
                    confirmed_maker_filled * (maker_exec_p / 100.0)
                    + confirmed_taker_filled * (taker_exec_p / 100.0),
                    4,
                )
                cost_1 = round(gross_1 + fee_1, 2)
                avg_p1 = int(
                    round(
                        (
                            confirmed_maker_filled * maker_exec_p
                            + confirmed_taker_filled * taker_exec_p
                        )
                        / total_filled_1
                    )
                )
                ord1_status = "PARTIAL" if taker_resting > 0 else "FILLED"
            elif taker_resting > 0:
                p_rest = round(taker_exec_p / 100.0, 4)
                fee_1 = 0.0
                cost_1 = 0.0
                avg_p1 = taker_exec_p
                ord1_status = "RESTING"
            else:
                fee_1 = 0.0
                cost_1 = 0.0
                avg_p1 = ask_1
                ord1_status = "CANCELED"

            committed_1 = (
                round(
                    cost_1
                    + (
                        taker_resting * round(taker_exec_p / 100.0, 4)
                        + compute_kalshi_taker_fee_dollars(taker_resting, round(taker_exec_p / 100.0, 4))
                        if taker_resting > 0
                        else 0.0
                    ),
                    2,
                )
            )
            spent_leg1 = committed_1
            results_out.append(
                {
                    "mode": "live",
                    "role": "atm_50",
                    "live_sent": True,
                    "order_id": taker_oid or maker_oid or "",
                    "maker_order_id": maker_oid,
                    "taker_order_id": taker_oid,
                    "order_status": ord1_status,
                    "requested_count": n1_target,
                    "fill_count": total_filled_1,
                    "filled_count": total_filled_1,
                    "remaining_count": taker_resting,
                    "maker_filled_count": confirmed_maker_filled,
                    "taker_filled_count": confirmed_taker_filled,
                    "entry_price_cents": avg_p1,
                    "fee_dollars": fee_1,
                    "total_cost_usd": cost_1,
                    "committed_cost_usd": committed_1,
                    "cancel_after_et": None,
                    "hold_to_settlement": True,
                    "auto_tp_cents": None,
                    "auto_tp_order": None,
                    "auto_tp_error": None,
                }
            )

        # ---- Leg 2 (`pullback_limit`): Non-Crossing Resting Maker Limit Buy, 11:30 ET Auto-Expiry, ZERO Auto-TP ----
        b_rem = round(max(0.0, eff_basket_cap - spent_leg1), 2)
        if leg2_in is not None and b_rem > 0.0:
            tkr2 = str(leg2_in["ticker"]).strip()
            side2 = str(leg2_in.get("side") or side1).strip().upper()
            n2_req = int(leg2_in.get("count") if leg2_in.get("count") is not None else (leg2_in.get("contracts") or 0))
            cancel_after_et = str(leg2_in.get("cancel_after_et") or DUAL_P2_CANCEL_AFTER_ET)
            target_lim = int(
                round(
                    float(
                        leg2_in.get("target_limit_cents")
                        or leg2_in.get("price_cents")
                        or DUAL_P2_LIMIT_3OF3_CENTS
                    )
                )
            )
            bid_2_opt = (
                int(round(float(leg2_in["bid_cents"])))
                if leg2_in.get("bid_cents") is not None
                else None
            )
            ask_2_opt = (
                int(round(float(leg2_in["current_ask_cents"])))
                if leg2_in.get("current_ask_cents") is not None
                else None
            )
            live_b2, live_a2 = self._fetch_live_side_quotes_cents(tkr2, side2)
            if live_b2 is not None:
                bid_2_opt = live_b2
            if live_a2 is not None:
                ask_2_opt = live_a2

            non_crossing_ok = True
            if bid_2_opt is not None and ask_2_opt is not None:
                raw_lim_2 = min(target_lim, int(bid_2_opt) - 2, int(ask_2_opt) - 3)
                limit_2_c = max(DUAL_P2_LIMIT_MIN_CENTS, min(DUAL_P2_LIMIT_MAX_CENTS, raw_lim_2))
                if limit_2_c >= int(bid_2_opt):
                    non_crossing_ok = False
            elif bid_2_opt is not None:
                raw_lim_2 = min(target_lim, int(bid_2_opt) - 2)
                limit_2_c = max(DUAL_P2_LIMIT_MIN_CENTS, min(DUAL_P2_LIMIT_MAX_CENTS, raw_lim_2))
                if limit_2_c >= int(bid_2_opt):
                    non_crossing_ok = False
            else:
                limit_2_c = max(
                    DUAL_P2_LIMIT_MIN_CENTS,
                    min(DUAL_P2_LIMIT_MAX_CENTS, int(round(float(leg2_in.get("price_cents") or target_lim)))),
                )

            p2_d = round(limit_2_c / 100.0, 4)
            n2_final = n2_req if non_crossing_ok else 0
            fee_2_comm = 0.0
            committed_2 = 0.0
            while n2_final > 0:
                f2_try = compute_kalshi_maker_fee_dollars(n2_final, p2_d)
                c2_try = round(n2_final * p2_d + f2_try, 2)
                if c2_try <= b_rem + 1e-9 and round(spent_leg1 + c2_try, 2) <= eff_basket_cap + 1e-9:
                    fee_2_comm = round(f2_try, 2)
                    committed_2 = c2_try
                    break
                n2_final -= 1

            if n2_final >= 1:
                cid_2 = self._deterministic_client_order_id(
                    f"{seed_base}:{tkr2}:{side2}:pullback_limit:{limit_2_c}:{n2_final}",
                    "gfp-pbk",
                )
                v2_2 = build_v2_event_order_payload(
                    ticker=tkr2,
                    action="buy",
                    outcome=side2,
                    count=n2_final,
                    price_cents=limit_2_c,
                    time_in_force="good_till_canceled",
                    client_order_id=cid_2,
                )
                if clean_mode == "dry_run":
                    fair_2 = float(leg2_in.get("fair_cents") or 50.0)
                    edge_2 = compute_fee_adjusted_edge_and_kelly(
                        fair_prob=fair_2 / 100.0,
                        price_cents=limit_2_c,
                        contracts=n2_final,
                        is_maker=True,
                    )
                    pid_2 = f"paper-{uuid.uuid4().hex[:12]}"
                    rec_2: Dict[str, Any] = {
                        "order_id": pid_2,
                        "client_order_id": cid_2,
                        "mode": "dry_run",
                        "strategy_id": DUAL_PULLBACK_STRATEGY_ID,
                        "ticker": tkr2,
                        "side": side2,
                        "action": "buy",
                        "count": n2_final,
                        "filled_count": 0,
                        "remaining_count": n2_final,
                        "requested_price_cents": limit_2_c,
                        "price_cents": limit_2_c,
                        "fee_dollars": 0.0,
                        "total_cost_usd": 0.0,
                        "committed_fee_usd": fee_2_comm,
                        "committed_cost_usd": committed_2,
                        "max_payout_usd": round(float(n2_final), 2),
                        "auto_tp_cents": None,
                        "tp_sell_contracts": 0,
                        "runner_contracts": n2_final,
                        "hold_to_settlement": True,
                        "exit_strategy": "HOLD_TO_SETTLEMENT",
                        "cancel_after_et": cancel_after_et,
                        "order_status": "RESTING",
                        "time_in_force": "good_till_canceled",
                        "v2_preview": v2_2,
                        "status": "resting",
                        "outcome": "PENDING",
                        "payout_usd": None,
                        "pnl_usd": None,
                        "target_date": target_date,
                        "predicted_dir": predicted_dir,
                        "strike_type": leg2_in.get("strike_type") or "greater",
                        "floor_strike": leg2_in.get("floor_strike"),
                        "cap_strike": leg2_in.get("cap_strike"),
                        "fair_cents": fair_2,
                        "net_edge_cents": edge_2["net_edge_cents"],
                        "ev_per_dollar": edge_2["ev_per_dollar"],
                        "total_twins": leg2_in.get("total_twins"),
                        "win_twins": leg2_in.get("win_twins"),
                        "barbell_leg": "pullback_limit",
                        "orderbook_best_ask_cents": ask_2_opt,
                        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                    }
                    trades = self._load_paper_trades()
                    trades.append(rec_2)
                    self._save_paper_trades(trades)

                    results_out.append(
                        {
                            "mode": "dry_run",
                            "role": "pullback_limit",
                            "live_sent": False,
                            "order": rec_2,
                            "order_id": pid_2,
                            "order_status": "RESTING",
                            "requested_count": n2_final,
                            "filled_count": 0,
                            "remaining_count": n2_final,
                            "maker_filled_count": 0,
                            "taker_filled_count": 0,
                            "entry_price_cents": limit_2_c,
                            "fee_dollars": 0.0,
                            "total_cost_usd": 0.0,
                            "committed_fee_usd": fee_2_comm,
                            "committed_cost_usd": committed_2,
                            "cancel_after_et": cancel_after_et,
                            "hold_to_settlement": True,
                            "auto_tp_cents": None,
                            "auto_tp_order": None,
                            "auto_tp_error": None,
                        }
                    )
                else:
                    pbk_resp = self._request_kalshi(
                        method="POST",
                        endpoint_path="/portfolio/events/orders",
                        json_body=v2_2,
                        authenticated=True,
                    )
                    pbk_body = pbk_resp.get("order") if isinstance(pbk_resp.get("order"), dict) else pbk_resp
                    oid_2 = str(pbk_body.get("order_id") or "")
                    fill_2 = int(round(parse_fp_number(pbk_body, "fill_count_fp", "fill_count")))
                    if "remaining_count_fp" in pbk_body or "remaining_count" in pbk_body:
                        rem_2 = int(round(parse_fp_number(pbk_body, "remaining_count_fp", "remaining_count")))
                    else:
                        st_raw_2 = str(pbk_body.get("status") or "resting").lower()
                        rem_2 = 0 if st_raw_2 in ("canceled", "cancelled", "executed") else max(0, n2_final - fill_2)

                    if fill_2 >= n2_final or (fill_2 > 0 and rem_2 == 0):
                        ord2_status = "FILLED"
                    elif fill_2 > 0 and rem_2 > 0:
                        ord2_status = "PARTIAL"
                    elif rem_2 > 0:
                        ord2_status = "RESTING"
                    else:
                        ord2_status = "CANCELED"

                    filled_fee_2 = round(compute_kalshi_maker_fee_dollars(fill_2, p2_d), 2) if fill_2 > 0 else 0.0
                    filled_cost_2 = round(fill_2 * p2_d + filled_fee_2, 2) if fill_2 > 0 else 0.0
                    rem_comm_2 = (
                        round(rem_2 * p2_d + compute_kalshi_maker_fee_dollars(rem_2, p2_d), 2)
                        if rem_2 > 0
                        else 0.0
                    )
                    results_out.append(
                        {
                            "mode": "live",
                            "role": "pullback_limit",
                            "live_sent": True,
                            "order_id": oid_2,
                            "v2_payload": v2_2,
                            "order_status": ord2_status,
                            "requested_count": n2_final,
                            "fill_count": fill_2,
                            "filled_count": fill_2,
                            "remaining_count": rem_2,
                            "maker_filled_count": fill_2,
                            "taker_filled_count": 0,
                            "entry_price_cents": limit_2_c,
                            "fee_dollars": filled_fee_2,
                            "total_cost_usd": filled_cost_2,
                            "committed_fee_usd": fee_2_comm,
                            "committed_cost_usd": round(filled_cost_2 + rem_comm_2, 2),
                            "cancel_after_et": cancel_after_et,
                            "hold_to_settlement": True,
                            "auto_tp_cents": None,
                            "auto_tp_order": None,
                            "auto_tp_error": None,
                        }
                    )

        total_filled_cost = round(sum(float(r.get("total_cost_usd") or 0.0) for r in results_out), 2)
        total_committed_cost = round(sum(float(r.get("committed_cost_usd") or 0.0) for r in results_out), 2)
        return {
            "mode": clean_mode,
            "strategy_id": DUAL_PULLBACK_STRATEGY_ID,
            "strategy_badge_fa": DUAL_PULLBACK_BADGE_FA,
            "live_sent": clean_mode == "live",
            "legs_executed": len(results_out),
            "total_filled_basket_cost_usd": total_filled_cost,
            "total_committed_basket_cost_usd": total_committed_cost,
            "results": results_out,
            "message": (
                f"سبد دوپوزیشنی دقیق (پله ۱ ATM + پله ۲ لیمیت پولبک تا ۱۱:۳۰ ET · بدون TP) در حالت "
                f"{'زنده کالشی (LIVE)' if clean_mode == 'live' else 'معامله کاغذی (DRY-RUN)'} با موفقیت ثبت شد."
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
        """Execute a Dual ATM+Pullback or 1..3 leg Hybrid/Barbell order basket in `dry_run` or `live` mode."""
        if not legs:
            raise ValueError("سبد باربل حداقل باید شامل یک پایه سفارش معتبر باشد.")
        clean_mode = (mode or "dry_run").strip().lower()
        if clean_mode == "live" and not confirm_live:
            raise ValueError("تایید صریح `confirm_live: true` برای اجرای زنده سبد باربل الزامی است.")

        has_dual_pullback_roles = any(
            str(lg.get("role") or "").lower() in ("atm_50", "pullback_limit")
            for lg in legs
        )
        if has_dual_pullback_roles:
            return self.execute_dual_atm_pullback_basket(
                mode=clean_mode,
                legs=legs,
                confirm_live=confirm_live,
                target_date=target_date,
                predicted_dir=predicted_dir,
                maker_first_enabled=True,
                maker_wait_sec=5.0,
            )

        any_tp_requested = any(lg.get("auto_tp_cents") for lg in legs)
        # Compute basket-wide Free-Roll sell counts if Strategy 4 roles are present without explicit tp_sell_count
        has_s4_roles = any(
            str(lg.get("role") or "").lower() in ("safe_anchor", "accelerator", "convex_runner")
            for lg in legs
        )
        computed_tp_counts: List[Optional[int]] = [
            int(lg["tp_sell_count"]) if lg.get("tp_sell_count") else None for lg in legs
        ]
        if any_tp_requested and has_s4_roles and all(c is None for c in computed_tp_counts):
            est_legs = []
            for lg in legs:
                c_i = int(lg["count"])
                p_i = int(lg["price_cents"])
                p_d = round(p_i / 100.0, 4)
                est_legs.append(
                    {
                        "role": lg.get("role"),
                        "contracts": c_i,
                        "price_cents": p_i,
                        "fair_cents": lg.get("fair_cents") or 50.0,
                        "total_cost_usd": round(c_i * p_d + compute_kalshi_taker_fee_dollars(c_i, p_d), 2),
                    }
                )
            s4_plan = compute_strategy4_exit_plan(est_legs)
            computed_tp_counts = [
                ex["tp_sell_contracts"] if ex["tp_sell_contracts"] >= 1 else None
                for ex in s4_plan["legs_exit_plan"]
            ]

        results: List[Dict[str, Any]] = []
        for idx, (lg, tp_cnt_ov) in enumerate(zip(legs, computed_tp_counts), start=1):
            tp_c_val = int(lg["auto_tp_cents"]) if lg.get("auto_tp_cents") else None
            if str(lg.get("role") or "").lower() == "convex_runner" and tp_c_val is not None and tp_c_val < 90:
                tp_c_val = None
            res = self.place_order(
                mode=clean_mode,
                ticker=str(lg["ticker"]),
                side=str(lg.get("side") or "YES"),
                action="buy",
                count=int(lg["count"]),
                price_cents=int(lg["price_cents"]),
                time_in_force=str(lg.get("time_in_force") or "good_till_canceled"),
                confirm_live=confirm_live,
                auto_tp_cents=tp_c_val,
                tp_sell_count=tp_cnt_ov,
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
                f"سبد هیبرید/باربل ({len(results)} پایه) در حالت "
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
            if target.get("status") == "resting" and int(target.get("filled_count") or 0) == 0:
                target["committed_cost_usd"] = 0.0
                target["total_cost_usd"] = 0.0
                target["fee_dollars"] = 0.0
                target["payout_usd"] = 0.0
                target["pnl_usd"] = 0.0
                target["remaining_count"] = 0
                target["order_status"] = "CANCELED"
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
            clean_mkt_tkr = assert_gold_ticker_isolation(market_ticker)
            params = {"market_ticker": clean_mkt_tkr}
        else:
            # Shared-account safety guard when `market_ticker` is omitted: inspect order metadata before DELETE
            st_check = self.fetch_order_status(oid)
            raw_ord = st_check.get("raw") if isinstance(st_check.get("raw"), dict) else {}
            st_tkr = str(raw_ord.get("ticker") or "").strip()
            st_cid = str(raw_ord.get("client_order_id") or "").strip()
            if is_forbidden_foreign_client_order_id(st_cid):
                raise ValueError(
                    f"ایزولاسیون حساب مشترک کالشی: لغو سفارش متعلق به سرویس نقره ('{st_cid}') در سرویس طلا مسدود شد."
                )
            if st_tkr:
                assert_gold_ticker_isolation(st_tkr)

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

