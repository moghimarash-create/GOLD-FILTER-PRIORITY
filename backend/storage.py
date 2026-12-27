"""Persistent profile, dataset Parquet path, and Priority Formula Bank storage manager."""
from __future__ import annotations

import datetime
import json
import os
import re
import shutil
import threading
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SEEDS_DIR = PROJECT_ROOT / "seeds"
_STORAGE_IO_LOCK = threading.RLock()


def resolve_data_dir() -> Path:
    """
    Use DATA_DIR env var if set, else /app/data when running in container (/app writable),
    else <PROJECT_ROOT>/data for local dev/pytest.
    """
    env_dir = os.environ.get("DATA_DIR", "").strip()
    if env_dir:
        p = Path(env_dir)
        p.mkdir(parents=True, exist_ok=True)
        return p
    app_dir = Path("/app")
    if app_dir.exists() and os.access(app_dir, os.W_OK):
        p = app_dir / "data"
        p.mkdir(parents=True, exist_ok=True)
        return p
    p = PROJECT_ROOT / "data"
    p.mkdir(parents=True, exist_ok=True)
    return p


DEFAULT_GOLD_PROFILE: Dict[str, Any] = {
    "id": "gold",
    "name": "GOLD (XAUUSD · 94 Cols)",
    "symbol": "XAUUSD",
    "spreadsheet_url": "https://docs.google.com/spreadsheets/d/1G83p-Ar9YnrrQmVcXiG_uQxvpM__hFg5CMoyzA44QHU/edit?gid=192258515#gid=192258515",
    "spreadsheet_id": "1G83p-Ar9YnrrQmVcXiG_uQxvpM__hFg5CMoyzA44QHU",
    "sheet_tab": "GOLD_TAB3_MERGED_2012_2027",
    "gid": "192258515",
    "kalshi_daily_series": "KXGOLDD",
    "kalshi_weekly_series": "KXGOLDW",
    "is_default": True,
    "created_at": "2026-12-17T00:00:00+00:00",
    "last_synced_at": "2026-12-17T05:30:00+00:00",
    "last_sync_source": "seed_parquet",
}


# Authentic 80%+ - 100% Gold formulas discovered directly from GOLD_TAB3_MERGED_2012_2027 (3,862 settled rows)
DEFAULT_SAVED_FORMULAS: List[Dict[str, Any]] = [
    {
        "id": "gold-prio-1",
        "priority": 1,
        "name": "اولویت ۱ · قفل نزولی ۱۰۰٪ هوا-خاک و ۲ سیاره برگشتی",
        "description": "ELE-PRIM-2 = 5 AIR + ELE-PRIM-4 = 9 EARTH + Retro_Count = 2 (100% DOWN · 16/16)",
        "enabled": True,
        "expected_dir": "DOWN",
        "filters": [
            {"col_key": "ELE-PRIM-2", "mode": "categorical", "values": ["5 AIR"], "negate": False, "enabled": True},
            {"col_key": "ELE-PRIM-4", "mode": "categorical", "values": ["9 EARTH"], "negate": False, "enabled": True},
            {"col_key": "Retro_Count", "mode": "categorical", "values": ["2"], "negate": False, "enabled": True},
        ],
        "created_at": "2026-12-17T05:30:00+00:00",
    },
    {
        "id": "gold-prio-2",
        "priority": 2,
        "name": "اولویت ۲ · جهش صعودی ۹۳.۸٪ آتش اولیه ۶ و زوایای سخت",
        "description": "ELE-PRIM-1 = 6 FIRE + Hard_Soft_Regime = HARD_DOMINANT + Venus_Pol = - (93.75% UP)",
        "enabled": True,
        "expected_dir": "UP",
        "filters": [
            {"col_key": "ELE-PRIM-1", "mode": "categorical", "values": ["6 FIRE"], "negate": False, "enabled": True},
            {"col_key": "Hard_Soft_Regime", "mode": "categorical", "values": ["HARD_DOMINANT"], "negate": False, "enabled": True},
            {"col_key": "Venus_Pol", "mode": "categorical", "values": ["-"], "negate": False, "enabled": True},
        ],
        "created_at": "2026-12-17T05:30:00+00:00",
    },
    {
        "id": "gold-prio-3",
        "priority": 3,
        "name": "اولویت ۳ · صعودی ۹۲.۶٪ خاک نهایی ۲ و کانال C منفی متعادل",
        "description": "ELE-FINAL-4 = 2 EARTH + Channel_C_Sign = - + Hard_Soft_Regime = BALANCED (92.59% UP · N=27)",
        "enabled": True,
        "expected_dir": "UP",
        "filters": [
            {"col_key": "ELE-FINAL-4", "mode": "categorical", "values": ["2 EARTH"], "negate": False, "enabled": True},
            {"col_key": "Channel_C_Sign", "mode": "categorical", "values": ["-"], "negate": False, "enabled": True},
            {"col_key": "Hard_Soft_Regime", "mode": "categorical", "values": ["BALANCED"], "negate": False, "enabled": True},
        ],
        "created_at": "2026-12-17T05:30:00+00:00",
    },
    {
        "id": "gold-prio-4",
        "priority": 4,
        "name": "اولویت ۴ · صعودی ۹۳.۸٪ سه‌شنبه متعادل با ۳ برگشتی",
        "description": "Weekday = TUE + Fast5_Polarity = BALANCED + Retro_Count = 3 (93.75% UP)",
        "enabled": True,
        "expected_dir": "UP",
        "filters": [
            {"col_key": "Weekday", "mode": "categorical", "values": ["TUE"], "negate": False, "enabled": True},
            {"col_key": "Fast5_Polarity", "mode": "categorical", "values": ["BALANCED"], "negate": False, "enabled": True},
            {"col_key": "Retro_Count", "mode": "categorical", "values": ["3"], "negate": False, "enabled": True},
        ],
        "created_at": "2026-12-17T05:30:00+00:00",
    },
    {
        "id": "gold-prio-5",
        "priority": 5,
        "name": "اولویت ۵ · صعودی ۹۳.۸٪ حاکم خاکی و قدرت نجومی EXTREME",
        "description": "ELE-PRIM-4 = 5 EARTH + Ruler_Elem = Earth + Astro_Power_Tier = EXTREME (93.75% UP)",
        "enabled": True,
        "expected_dir": "UP",
        "filters": [
            {"col_key": "ELE-PRIM-4", "mode": "categorical", "values": ["5 EARTH"], "negate": False, "enabled": True},
            {"col_key": "Ruler_Elem", "mode": "categorical", "values": ["Earth"], "negate": False, "enabled": True},
            {"col_key": "Astro_Power_Tier", "mode": "categorical", "values": ["EXTREME"], "negate": False, "enabled": True},
        ],
        "created_at": "2026-12-17T05:30:00+00:00",
    },
    {
        "id": "gold-prio-6",
        "priority": 6,
        "name": "اولویت ۶ · صعودی ۹۰.۰٪ پنج‌شنبه خاک ۳ و آتش دوم",
        "description": "Weekday = THU + ELE-FINAL-4 = 3 EARTH + Dom_Elem_2 = Fire (90.0% UP · N=20)",
        "enabled": True,
        "expected_dir": "UP",
        "filters": [
            {"col_key": "Weekday", "mode": "categorical", "values": ["THU"], "negate": False, "enabled": True},
            {"col_key": "ELE-FINAL-4", "mode": "categorical", "values": ["3 EARTH"], "negate": False, "enabled": True},
            {"col_key": "Dom_Elem_2", "mode": "categorical", "values": ["Fire"], "negate": False, "enabled": True},
        ],
        "created_at": "2026-12-17T05:30:00+00:00",
    },
    {
        "id": "gold-prio-7",
        "priority": 7,
        "name": "اولویت ۷ · نزولی ۹۰.۰٪ هم‌عنصر ۴ با ۵ سیاره سریع هوایی",
        "description": "Same_Count = 4 + Hard_Soft_Regime = BALANCED + Fast5_Dom_Elem = Air (90.0% DOWN · N=20)",
        "enabled": True,
        "expected_dir": "DOWN",
        "filters": [
            {"col_key": "Same_Count", "mode": "categorical", "values": ["4"], "negate": False, "enabled": True},
            {"col_key": "Hard_Soft_Regime", "mode": "categorical", "values": ["BALANCED"], "negate": False, "enabled": True},
            {"col_key": "Fast5_Dom_Elem", "mode": "categorical", "values": ["Air"], "negate": False, "enabled": True},
        ],
        "created_at": "2026-12-17T05:30:00+00:00",
    },
    {
        "id": "gold-prio-8",
        "priority": 8,
        "name": "اولویت ۸ · نزولی ۸۹.۵٪ خلأ آب و آتش با خاک اولیه ۹",
        "description": "ELE-P-3 = 0 WATER + ELE-FINAL-1 = 0 FIRE + ELE-PRIM-4 = 9 EARTH (89.47% DOWN · N=19)",
        "enabled": True,
        "expected_dir": "DOWN",
        "filters": [
            {"col_key": "ELE-P-3", "mode": "categorical", "values": ["0 WATER"], "negate": False, "enabled": True},
            {"col_key": "ELE-FINAL-1", "mode": "categorical", "values": ["0 FIRE"], "negate": False, "enabled": True},
            {"col_key": "ELE-PRIM-4", "mode": "categorical", "values": ["9 EARTH"], "negate": False, "enabled": True},
        ],
        "created_at": "2026-12-17T05:30:00+00:00",
    },
]


class StorageManager:
    """Manages persistent JSON configs and Parquet dataset files under DATA_DIR (/app/data)."""

    def __init__(self, data_dir: Optional[Path] = None) -> None:
        self.data_dir = data_dir or resolve_data_dir()
        self.datasets_dir = self.data_dir / "datasets"
        self.profiles_file = self.data_dir / "profiles.json"
        self.formulas_file = self.data_dir / "saved_formulas.json"
        self.chains_file = self.data_dir / "priority_chains.json"
        self.ensure_initialized()

    def ensure_initialized(self) -> None:
        with _STORAGE_IO_LOCK:
            self.datasets_dir.mkdir(parents=True, exist_ok=True)

            # Seed or schema-upgrade gold.parquet (and any custom profile Parquet) with raw-sum WEEKLY columns
            gold_parquet = self.parquet_path("gold")
            seed_parquet = SEEDS_DIR / "gold.parquet"
            required_pq_cols = {"n05", "n15", "n28", "is_weekly", "week_start_date", "week_end_date", "trading_days_count"}

            last_gold_source = "seed_parquet"
            if self.profiles_file.exists():
                try:
                    with open(self.profiles_file, "r", encoding="utf-8") as pf:
                        p_state = json.load(pf)
                    for p_item in p_state.get("profiles") or []:
                        if p_item.get("id") == "gold":
                            last_gold_source = str(p_item.get("last_sync_source") or "seed_parquet")
                            break
                except Exception:
                    last_gold_source = "seed_parquet"

            if seed_parquet.exists():
                if not gold_parquet.exists():
                    shutil.copy2(seed_parquet, gold_parquet)
                else:
                    try:
                        import pyarrow.parquet as pq
                        existing_cols = set(pq.read_schema(gold_parquet).names)
                        missing_cols = required_pq_cols - existing_cols
                    except Exception:
                        missing_cols = required_pq_cols
                    if missing_cols:
                        if last_gold_source == "seed_parquet":
                            shutil.copy2(seed_parquet, gold_parquet)
                        else:
                            try:
                                from .weekly_aggregator import upgrade_parquet_weekly_in_place
                                upgrade_parquet_weekly_in_place(gold_parquet, source_label=last_gold_source)
                            except Exception:
                                shutil.copy2(seed_parquet, gold_parquet)

            # Auto-upgrade any other custom profile Parquet files in datasets_dir missing WEEKLY columns
            for pq_file in self.datasets_dir.glob("*.parquet"):
                if pq_file.name == "gold.parquet":
                    continue
                try:
                    import pyarrow.parquet as pq
                    cols_set = set(pq.read_schema(pq_file).names)
                    if required_pq_cols - cols_set:
                        from .weekly_aggregator import upgrade_parquet_weekly_in_place
                        upgrade_parquet_weekly_in_place(pq_file, source_label="weekly_upgrade")
                except Exception:
                    continue

            # Seed profiles.json
            if not self.profiles_file.exists():
                self._write_json_atomic(
                    self.profiles_file,
                    {
                        "active_profile_id": "gold",
                        "profiles": [DEFAULT_GOLD_PROFILE],
                    },
                )

            # Seed saved_formulas.json
            if not self.formulas_file.exists():
                seed_formulas_path = SEEDS_DIR / "saved_formulas.json"
                if seed_formulas_path.exists():
                    shutil.copy2(seed_formulas_path, self.formulas_file)
                else:
                    self._write_json_atomic(self.formulas_file, DEFAULT_SAVED_FORMULAS)

            # Seed or auto-upgrade priority_chains.json (preserving 100% of discovery slots, ensembles & user custom-* chains!)
            from .smart_narrowing import (
                ALL_DISCOVERY_SLOT_IDS,
                DEFAULT_PRIORITY_CHAINS,
                DEFAULT_WEEKLY_PRIORITY_CHAINS,
                ENSEMBLE_SPECS_BY_ID,
                PRIORITY_CHAINS_SCHEMA_VERSION,
            )

            valid_daily_ens = {
                eid for eid, esp in ENSEMBLE_SPECS_BY_ID.items() if esp["timeframe"] == "daily"
            }
            valid_weekly_ens = {
                eid for eid, esp in ENSEMBLE_SPECS_BY_ID.items() if esp["timeframe"] == "weekly"
            }

            if not self.chains_file.exists() or self.chains_file.stat().st_size == 0:
                seeded = self._normalize_and_order_chains([])
                self._write_json_atomic(
                    self.chains_file,
                    {
                        "schema_version": PRIORITY_CHAINS_SCHEMA_VERSION,
                        "active_chain_id": DEFAULT_PRIORITY_CHAINS[0]["id"],
                        "active_weekly_chain_id": DEFAULT_WEEKLY_PRIORITY_CHAINS[0]["id"],
                        "chains": seeded,
                    },
                )
            else:
                try:
                    with open(self.chains_file, "r", encoding="utf-8") as f:
                        c_state = json.load(f)
                    cur_ver = int(c_state.get("schema_version") or 1)
                    raw_chains = c_state.get("chains") or []
                    existing_ids = {str(c.get("id") or "") for c in raw_chains if isinstance(c, dict)}
                    missing_disc = set(ALL_DISCOVERY_SLOT_IDS.keys()) - existing_ids
                    if cur_ver < PRIORITY_CHAINS_SCHEMA_VERSION or missing_disc:
                        merged = self._normalize_and_order_chains(raw_chains)
                        valid_daily_ids = {
                            c["id"] for c in merged if c.get("timeframe") == "daily"
                        } | valid_daily_ens
                        valid_weekly_ids = {
                            c["id"] for c in merged if c.get("timeframe") == "weekly"
                        } | valid_weekly_ens

                        prev_daily_active = str(c_state.get("active_chain_id") or "")
                        if prev_daily_active not in valid_daily_ids:
                            prev_daily_active = DEFAULT_PRIORITY_CHAINS[0]["id"]
                        prev_weekly_active = str(c_state.get("active_weekly_chain_id") or "")
                        if prev_weekly_active not in valid_weekly_ids:
                            prev_weekly_active = DEFAULT_WEEKLY_PRIORITY_CHAINS[0]["id"]

                        self._write_json_atomic(
                            self.chains_file,
                            {
                                "schema_version": PRIORITY_CHAINS_SCHEMA_VERSION,
                                "active_chain_id": prev_daily_active,
                                "active_weekly_chain_id": prev_weekly_active,
                                "chains": merged,
                            },
                        )
                except json.JSONDecodeError:
                    try:
                        bak = self.chains_file.with_suffix(".json.corrupt.bak")
                        shutil.copy2(self.chains_file, bak)
                    except Exception:
                        pass
                    seeded = self._normalize_and_order_chains([])
                    self._write_json_atomic(
                        self.chains_file,
                        {
                            "schema_version": PRIORITY_CHAINS_SCHEMA_VERSION,
                            "active_chain_id": DEFAULT_PRIORITY_CHAINS[0]["id"],
                            "active_weekly_chain_id": DEFAULT_WEEKLY_PRIORITY_CHAINS[0]["id"],
                            "chains": seeded,
                        },
                    )

    @staticmethod
    def _write_json_atomic(target: Path, data: Any) -> None:
        with _STORAGE_IO_LOCK:
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.parent / (
                f".{target.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp"
            )
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, target)
                try:
                    dir_fd = os.open(str(target.parent), os.O_RDONLY)
                    try:
                        os.fsync(dir_fd)
                    finally:
                        os.close(dir_fd)
                except OSError:
                    pass
            except Exception:
                try:
                    if tmp.exists():
                        tmp.unlink()
                except OSError:
                    pass
                raise

    def parquet_path(self, profile_id: str) -> Path:
        safe_id = re.sub(r"[^a-zA-Z0-9_-]", "_", profile_id.strip().lower())
        return self.datasets_dir / f"{safe_id}.parquet"

    # ---- Profiles ----
    def load_profiles_state(self) -> Dict[str, Any]:
        self.ensure_initialized()
        with open(self.profiles_file, "r", encoding="utf-8") as f:
            state = json.load(f)
        profiles = state.get("profiles") or [DEFAULT_GOLD_PROFILE]
        active_id = state.get("active_profile_id") or profiles[0]["id"]
        if not any(p["id"] == active_id for p in profiles):
            active_id = profiles[0]["id"]
        for p in profiles:
            p["has_parquet"] = self.parquet_path(p["id"]).exists()
            sym_up = str(p.get("symbol") or p.get("id") or "").upper()
            if "kalshi_daily_series" not in p or p["kalshi_daily_series"] is None:
                if p.get("id") == "gold" or "XAU" in sym_up or "GOLD" in sym_up:
                    p["kalshi_daily_series"] = "KXGOLDD"
                elif "BTC" in sym_up:
                    p["kalshi_daily_series"] = "KXBTCD"
                else:
                    p["kalshi_daily_series"] = "KXGOLDD"
            if "kalshi_weekly_series" not in p or p["kalshi_weekly_series"] is None:
                if p.get("id") == "gold" or "XAU" in sym_up or "GOLD" in sym_up:
                    p["kalshi_weekly_series"] = "KXGOLDW"
                elif "BTC" in sym_up:
                    p["kalshi_weekly_series"] = "KXBTC"
                else:
                    p["kalshi_weekly_series"] = "KXGOLDW"
        return {"active_profile_id": active_id, "profiles": profiles}

    def get_profile(self, profile_id: Optional[str] = None) -> Dict[str, Any]:
        state = self.load_profiles_state()
        pid = profile_id or state["active_profile_id"]
        for p in state["profiles"]:
            if p["id"] == pid:
                return p
        raise KeyError(f"پروفایل داده '{pid}' یافت نشد.")

    def set_active_profile(self, profile_id: str) -> Dict[str, Any]:
        state = self.load_profiles_state()
        if not any(p["id"] == profile_id for p in state["profiles"]):
            raise KeyError(f"پروفایل داده '{profile_id}' وجود ندارد.")
        state["active_profile_id"] = profile_id
        self._write_json_atomic(self.profiles_file, state)
        return self.load_profiles_state()

    def upsert_profile(
        self,
        name: str,
        spreadsheet_url: str,
        sheet_tab: str,
        profile_id: Optional[str] = None,
        symbol: Optional[str] = None,
        gid: Optional[str] = None,
        kalshi_daily_series: Optional[str] = None,
        kalshi_weekly_series: Optional[str] = None,
    ) -> Dict[str, Any]:
        from .ingestion import parse_spreadsheet_id_and_gid

        spreadsheet_id, resolved_gid = parse_spreadsheet_id_and_gid(spreadsheet_url, gid)
        state = self.load_profiles_state()
        profiles = state["profiles"]

        if profile_id:
            slug = re.sub(r"[^a-zA-Z0-9_-]", "_", profile_id.strip().lower())
        else:
            base = re.sub(r"[^a-zA-Z0-9]+", "_", (symbol or name).strip().lower()).strip("_") or "dataset"
            slug = base
            counter = 2
            while any(p["id"] == slug for p in profiles):
                slug = f"{base}_{counter}"
                counter += 1

        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        existing = next((p for p in profiles if p["id"] == slug), None)
        sym_clean = (symbol or (existing.get("symbol") if existing else None) or slug.upper()).strip()
        default_daily = "KXBTCD" if "BTC" in sym_clean.upper() else "KXGOLDD"
        default_weekly = "KXBTC" if "BTC" in sym_clean.upper() else "KXGOLDW"

        if existing:
            existing["name"] = name.strip()
            existing["symbol"] = sym_clean
            existing["spreadsheet_url"] = spreadsheet_url.strip()
            existing["spreadsheet_id"] = spreadsheet_id
            existing["sheet_tab"] = sheet_tab.strip()
            existing["gid"] = resolved_gid
            if kalshi_daily_series is not None:
                existing["kalshi_daily_series"] = kalshi_daily_series.strip().upper() or default_daily
            if kalshi_weekly_series is not None:
                existing["kalshi_weekly_series"] = kalshi_weekly_series.strip().upper() or default_weekly
        else:
            existing = {
                "id": slug,
                "name": name.strip(),
                "symbol": sym_clean,
                "spreadsheet_url": spreadsheet_url.strip(),
                "spreadsheet_id": spreadsheet_id,
                "sheet_tab": sheet_tab.strip(),
                "gid": resolved_gid,
                "kalshi_daily_series": (kalshi_daily_series or default_daily).strip().upper(),
                "kalshi_weekly_series": (kalshi_weekly_series or default_weekly).strip().upper(),
                "is_default": False,
                "created_at": now_iso,
                "last_synced_at": None,
                "last_sync_source": None,
            }
            profiles.append(existing)

        state["active_profile_id"] = slug
        self._write_json_atomic(self.profiles_file, state)
        existing["has_parquet"] = self.parquet_path(slug).exists()
        return existing

    def update_profile_sync_meta(self, profile_id: str, source: str) -> None:
        state = self.load_profiles_state()
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        for p in state["profiles"]:
            if p["id"] == profile_id:
                p["last_synced_at"] = now_iso
                p["last_sync_source"] = source
                break
        self._write_json_atomic(self.profiles_file, state)

    def delete_profile(self, profile_id: str) -> Dict[str, Any]:
        if profile_id == "gold":
            raise ValueError("پروفایل پیش‌فرض GOLD قابل حذف نیست.")
        state = self.load_profiles_state()
        state["profiles"] = [p for p in state["profiles"] if p["id"] != profile_id]
        if state["active_profile_id"] == profile_id:
            state["active_profile_id"] = "gold"
        self._write_json_atomic(self.profiles_file, state)
        pq_path = self.parquet_path(profile_id)
        if pq_path.exists():
            pq_path.unlink()
        return self.load_profiles_state()

    # ---- Priority Formula Bank ----
    def load_formulas(self) -> List[Dict[str, Any]]:
        self.ensure_initialized()
        with open(self.formulas_file, "r", encoding="utf-8") as f:
            items = json.load(f)
        items.sort(key=lambda x: int(x.get("priority", 999)))
        for idx, item in enumerate(items, start=1):
            item["priority"] = idx
        return items

    def save_formulas(self, formulas: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        for idx, item in enumerate(formulas, start=1):
            item["priority"] = idx
        self._write_json_atomic(self.formulas_file, formulas)
        return formulas

    def add_formula(
        self,
        name: str,
        filters: List[Dict[str, Any]],
        description: str = "",
        expected_dir: Optional[str] = None,
    ) -> Dict[str, Any]:
        formulas = self.load_formulas()
        new_item = {
            "id": f"formula-{uuid.uuid4().hex[:8]}",
            "priority": len(formulas) + 1,
            "name": name.strip() or f"فرمول اولویت {len(formulas) + 1}",
            "description": description.strip(),
            "enabled": True,
            "expected_dir": expected_dir,
            "filters": filters,
            "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        }
        formulas.append(new_item)
        self.save_formulas(formulas)
        return new_item

    def update_formula(self, formula_id: str, patch: Dict[str, Any]) -> Dict[str, Any]:
        formulas = self.load_formulas()
        target = next((f for f in formulas if f["id"] == formula_id), None)
        if not target:
            raise KeyError(f"فرمول '{formula_id}' یافت نشد.")
        for k in ("name", "description", "enabled", "expected_dir", "filters"):
            if k in patch and patch[k] is not None:
                target[k] = patch[k]
        self.save_formulas(formulas)
        return target

    def delete_formula(self, formula_id: str) -> List[Dict[str, Any]]:
        formulas = [f for f in self.load_formulas() if f["id"] != formula_id]
        return self.save_formulas(formulas)

    def reorder_formulas(self, ordered_ids: List[str]) -> List[Dict[str, Any]]:
        formulas = self.load_formulas()
        by_id = {f["id"]: f for f in formulas}
        reordered: List[Dict[str, Any]] = []
        for fid in ordered_ids:
            if fid in by_id:
                reordered.append(by_id.pop(fid))
        for remaining in formulas:
            if remaining["id"] in by_id:
                reordered.append(remaining)
        return self.save_formulas(reordered)

    def reset_default_formulas(self) -> List[Dict[str, Any]]:
        import copy
        return self.save_formulas(copy.deepcopy(DEFAULT_SAVED_FORMULAS))

    # ---- Smart Priority Chains (Isolated by timeframe: 'daily' | 'weekly', with Locked Built-ins & Discovery Slots 1 & 2) ----
    @staticmethod
    def _sanitize_chain_steps(raw_steps: Optional[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
        import math

        cleaned: List[Dict[str, Any]] = []
        for s in raw_steps or []:
            if not isinstance(s, dict):
                continue
            col_key = str(s.get("col_key") or "").strip()
            if not col_key:
                continue
            try:
                parsed_tol = float(s.get("tolerance") or 0.0)
                if not math.isfinite(parsed_tol) or parsed_tol < 0.0:
                    parsed_tol = 0.0
            except (TypeError, ValueError):
                parsed_tol = 0.0

            tol = float(parsed_tol) if parsed_tol > 0.0 else 0.0
            mode = "range" if tol > 0.0 else "exact"
            step_item: Dict[str, Any] = {
                "col_key": col_key,
                "mode": mode,
                "tolerance": tol,
                "enabled": bool(s.get("enabled", True)),
            }
            if "label" in s:
                raw_lbl = s.get("label")
                step_item["label"] = (
                    raw_lbl.strip() if (isinstance(raw_lbl, str) and raw_lbl.strip()) else None
                )
            cleaned.append(step_item)
        return cleaned

    @staticmethod
    def _resolve_min_rows_value(
        source: Optional[Dict[str, Any]],
        min_rows: Optional[int] = None,
        min_samples: Optional[int] = None,
        timeframe: str = "daily",
    ) -> int:
        fallback = 4 if str(timeframe or "daily").strip().lower() == "weekly" else 5
        for candidate in (
            min_rows,
            min_samples,
            (source or {}).get("min_rows"),
            (source or {}).get("min_samples"),
        ):
            if candidate is not None:
                try:
                    parsed = int(candidate)
                    if parsed >= 1:
                        return parsed
                except (TypeError, ValueError):
                    continue
        return fallback

    @staticmethod
    def _normalize_and_order_chains(raw_chains: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        import copy
        from .smart_narrowing import (
            ALL_BUILTIN_CHAIN_IDS,
            ALL_DISCOVERY_SLOT_IDS,
            ALL_ENSEMBLE_CHAIN_IDS,
            DEFAULT_PRIORITY_CHAINS,
            DEFAULT_WEEKLY_PRIORITY_CHAINS,
            DISCOVERY_SLOT_SPECS,
            build_discovery_slot_title,
            build_empty_discovery_slot,
        )

        disc_by_id: Dict[str, Dict[str, Any]] = {}
        custom_daily: List[Dict[str, Any]] = []
        custom_weekly: List[Dict[str, Any]] = []
        seen_custom: set[str] = set()

        for ch in raw_chains or []:
            if not isinstance(ch, dict):
                continue
            c_copy = copy.deepcopy(ch)
            cid = str(c_copy.get("id") or "").strip()
            if not cid or cid in ALL_BUILTIN_CHAIN_IDS or cid in ALL_ENSEMBLE_CHAIN_IDS or c_copy.get("is_ensemble"):
                # Built-ins and virtual ensembles are never stored as custom chains in priority_chains.json
                continue
            if cid in ALL_DISCOVERY_SLOT_IDS:
                tf_key, slot_num, _, badge_code = ALL_DISCOVERY_SLOT_IDS[cid]
                steps_list = StorageManager._sanitize_chain_steps(c_copy.get("steps"))
                is_emp = bool(c_copy.get("is_empty", False)) or len(steps_list) == 0
                if is_emp:
                    emp_slot = build_empty_discovery_slot(cid)
                    emp_slot["min_rows"] = int(emp_slot["min_samples"])
                    disc_by_id[cid] = emp_slot
                else:
                    slot_min = StorageManager._resolve_min_rows_value(
                        c_copy, timeframe=tf_key
                    )
                    ord_mode = (
                        "largest_freq"
                        if str(c_copy.get("order_mode") or "").strip() == "largest_freq"
                        else "priority"
                    )
                    raw_cap = c_copy.get("max_cap")
                    clean_cap = int(raw_cap) if (raw_cap is not None and int(raw_cap) > 0) else None
                    slot_obj: Dict[str, Any] = {
                        "id": cid,
                        "timeframe": tf_key,
                        "locked_builtin": False,
                        "is_discovery_slot": True,
                        "discovery_slot": slot_num,
                        "is_empty": False,
                        "slot_type": f"discovery_{slot_num}",
                        "name": build_discovery_slot_title(cid, steps_list, c_copy.get("name")),
                        "method_badge": str(c_copy.get("method_badge") or badge_code),
                        "order_mode": ord_mode,
                        "min_samples": slot_min,
                        "min_rows": slot_min,
                        "max_cap": clean_cap,
                        "steps": steps_list,
                    }
                    if c_copy.get("updated_at"):
                        slot_obj["updated_at"] = str(c_copy["updated_at"])
                    disc_by_id[cid] = slot_obj
                continue

            if cid in seen_custom:
                continue
            seen_custom.add(cid)
            ch_tf = "weekly" if str(c_copy.get("timeframe") or "daily").strip().lower() == "weekly" else "daily"
            cust_min = StorageManager._resolve_min_rows_value(c_copy, timeframe=ch_tf)
            c_copy["timeframe"] = ch_tf
            c_copy["locked_builtin"] = False
            c_copy["is_discovery_slot"] = False
            c_copy["is_empty"] = False
            c_copy["slot_type"] = "custom"
            c_copy["order_mode"] = (
                "largest_freq"
                if str(c_copy.get("order_mode") or "").strip() == "largest_freq"
                else "priority"
            )
            c_copy["min_samples"] = cust_min
            c_copy["min_rows"] = cust_min
            c_copy["steps"] = StorageManager._sanitize_chain_steps(c_copy.get("steps"))
            if ch_tf == "weekly":
                custom_weekly.append(c_copy)
            else:
                custom_daily.append(c_copy)

        daily_out: List[Dict[str, Any]] = copy.deepcopy(DEFAULT_PRIORITY_CHAINS)
        for b_item in daily_out:
            b_item["min_rows"] = int(b_item["min_samples"])
        for slot_id, _, _, _ in DISCOVERY_SLOT_SPECS["daily"]:
            slot_item = disc_by_id.get(slot_id) or build_empty_discovery_slot(slot_id)
            slot_item["min_rows"] = int(slot_item["min_samples"])
            daily_out.append(slot_item)
        daily_out.extend(custom_daily)

        weekly_out: List[Dict[str, Any]] = copy.deepcopy(DEFAULT_WEEKLY_PRIORITY_CHAINS)
        for b_item in weekly_out:
            b_item["min_rows"] = int(b_item["min_samples"])
        for slot_id, _, _, _ in DISCOVERY_SLOT_SPECS["weekly"]:
            slot_item = disc_by_id.get(slot_id) or build_empty_discovery_slot(slot_id)
            slot_item["min_rows"] = int(slot_item["min_samples"])
            weekly_out.append(slot_item)
        weekly_out.extend(custom_weekly)

        return daily_out + weekly_out

    def load_chains_state(self, timeframe: str = "daily") -> Dict[str, Any]:
        from .smart_narrowing import build_virtual_ensemble_chains

        with _STORAGE_IO_LOCK:
            self.ensure_initialized()
            tf = "weekly" if str(timeframe or "daily").strip().lower() == "weekly" else "daily"
            with open(self.chains_file, "r", encoding="utf-8") as f:
                state = json.load(f)

            persisted_chains = self._normalize_and_order_chains(state.get("chains") or [])
            daily_ens = build_virtual_ensemble_chains("daily")
            for ec in daily_ens:
                ec["min_rows"] = int(ec["min_samples"])
            weekly_ens = build_virtual_ensemble_chains("weekly")
            for ec in weekly_ens:
                ec["min_rows"] = int(ec["min_samples"])

            daily_chains = [c for c in persisted_chains if c["timeframe"] == "daily"] + daily_ens
            weekly_chains = [c for c in persisted_chains if c["timeframe"] == "weekly"] + weekly_ens
            all_chains = daily_chains + weekly_chains

            daily_active_id = str(state.get("active_chain_id") or daily_chains[0]["id"])
            daily_active = next((c for c in daily_chains if c["id"] == daily_active_id), daily_chains[0])

            weekly_active_id = str(state.get("active_weekly_chain_id") or weekly_chains[0]["id"])
            weekly_active = next((c for c in weekly_chains if c["id"] == weekly_active_id), weekly_chains[0])

            tf_chains = weekly_chains if tf == "weekly" else daily_chains
            tf_active = weekly_active if tf == "weekly" else daily_active

            return {
                "timeframe": tf,
                "active_chain_id": tf_active["id"],
                "active_daily_chain_id": daily_active["id"],
                "active_weekly_chain_id": weekly_active["id"],
                "active_chain": tf_active,
                "chains": tf_chains,
                "daily_chains": daily_chains,
                "weekly_chains": weekly_chains,
                "all_chains": all_chains,
                "chains_file": str(self.chains_file),
            }

    def _verify_persisted_chains_on_disk(
        self,
        expected_daily_active: str,
        expected_weekly_active: str,
        persisted_at: str,
        expected_saved_id: Optional[str] = None,
        expected_min_rows: Optional[int] = None,
        expected_steps_count: Optional[int] = None,
        expected_order_mode: Optional[str] = None,
    ) -> Dict[str, Any]:
        if not self.chains_file.exists():
            raise IOError(f"فایل {self.chains_file} پس از ذخیره روی دیسک یافت نشد.")
        size_bytes = int(self.chains_file.stat().st_size)
        if size_bytes <= 0:
            raise IOError(f"فایل {self.chains_file} روی دیسک خالی نوشته شد.")

        with open(self.chains_file, "r", encoding="utf-8") as vf:
            disk_state = json.load(vf)

        if str(disk_state.get("active_chain_id") or "") != expected_daily_active:
            raise IOError("عدم تطابق active_chain_id روزانه هنگام بازخوانی اتمیک از دیسک.")
        if str(disk_state.get("active_weekly_chain_id") or "") != expected_weekly_active:
            raise IOError("عدم تطابق active_weekly_chain_id هفتگی هنگام بازخوانی اتمیک از دیسک.")

        verified_slot: Optional[Dict[str, Any]] = None
        if expected_saved_id:
            verified_slot = next(
                (
                    c
                    for c in (disk_state.get("chains") or [])
                    if isinstance(c, dict) and c.get("id") == expected_saved_id
                ),
                None,
            )
            if verified_slot is None:
                raise IOError(f"اسلات '{expected_saved_id}' پس از ذخیره در فایل دیسک یافت نشد.")
            if expected_min_rows is not None and not verified_slot.get("is_empty"):
                disk_min = self._resolve_min_rows_value(
                    verified_slot, timeframe=str(verified_slot.get("timeframe") or "daily")
                )
                if disk_min != int(expected_min_rows):
                    raise IOError(
                        f"عدم تطابق min_rows اسلات '{expected_saved_id}' روی دیسک ({disk_min} != {expected_min_rows})."
                    )
            if expected_steps_count is not None and not verified_slot.get("is_empty"):
                disk_steps_n = len(verified_slot.get("steps") or [])
                if disk_steps_n != int(expected_steps_count):
                    raise IOError(
                        f"عدم تطابق تعداد پله‌های اسلات '{expected_saved_id}' روی دیسک ({disk_steps_n} != {expected_steps_count})."
                    )
            if expected_order_mode is not None and not verified_slot.get("is_empty"):
                disk_ord = str(verified_slot.get("order_mode") or "priority")
                if disk_ord != expected_order_mode:
                    raise IOError(
                        f"عدم تطابق order_mode اسلات '{expected_saved_id}' روی دیسک ({disk_ord} != {expected_order_mode})."
                    )

        return {
            "persisted": True,
            "chains_file": str(self.chains_file),
            "chains_file_size_bytes": size_bytes,
            "persisted_at": persisted_at,
            "saved_chain_id": expected_saved_id,
            "saved_chain": verified_slot,
        }

    def save_chain_or_activate(
        self,
        chain_id: Optional[str] = None,
        name: Optional[str] = None,
        method_badge: Optional[str] = None,
        order_mode: Optional[str] = None,
        min_samples: Optional[int] = None,
        min_rows: Optional[int] = None,
        active_chain_id: Optional[str] = None,
        max_cap: Optional[int] = None,
        steps: Optional[List[Dict[str, Any]]] = None,
        reset_defaults: bool = False,
        delete_chain_id: Optional[str] = None,
        timeframe: str = "daily",
    ) -> Dict[str, Any]:
        from .smart_narrowing import (
            ALL_BUILTIN_CHAIN_IDS,
            ALL_DISCOVERY_SLOT_IDS,
            ALL_ENSEMBLE_CHAIN_IDS,
            DEFAULT_PRIORITY_CHAINS,
            DEFAULT_WEEKLY_PRIORITY_CHAINS,
            ENSEMBLE_SPECS_BY_ID,
            PRIORITY_CHAINS_SCHEMA_VERSION,
            build_discovery_slot_title,
            build_empty_discovery_slot,
        )

        with _STORAGE_IO_LOCK:
            tf = "weekly" if str(timeframe or "daily").strip().lower() == "weekly" else "daily"
            full_state = self.load_chains_state(timeframe=tf)
            all_chains: List[Dict[str, Any]] = list(full_state["all_chains"])
            daily_active_id = full_state["active_daily_chain_id"]
            weekly_active_id = full_state["active_weekly_chain_id"]
            now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

            def _valid_ids_for_tf(target_tf: str, norm_chains: List[Dict[str, Any]]) -> set[str]:
                return {
                    c["id"] for c in norm_chains if c.get("timeframe") == target_tf
                } | {
                    eid for eid, esp in ENSEMBLE_SPECS_BY_ID.items() if esp["timeframe"] == target_tf
                }

            if reset_defaults:
                other_tf_chains = [c for c in all_chains if c.get("timeframe") != tf and not c.get("is_ensemble")]
                normalized = self._normalize_and_order_chains(other_tf_chains)
                if tf == "weekly":
                    weekly_active_id = DEFAULT_WEEKLY_PRIORITY_CHAINS[0]["id"]
                else:
                    daily_active_id = DEFAULT_PRIORITY_CHAINS[0]["id"]
                self._write_json_atomic(
                    self.chains_file,
                    {
                        "schema_version": PRIORITY_CHAINS_SCHEMA_VERSION,
                        "active_chain_id": daily_active_id,
                        "active_weekly_chain_id": weekly_active_id,
                        "updated_at": now_iso,
                        "chains": normalized,
                    },
                )
                verify_meta = self._verify_persisted_chains_on_disk(
                    expected_daily_active=daily_active_id,
                    expected_weekly_active=weekly_active_id,
                    persisted_at=now_iso,
                )
                return {**self.load_chains_state(timeframe=tf), **verify_meta}

            if delete_chain_id:
                del_id = str(delete_chain_id).strip()
                if del_id in ALL_BUILTIN_CHAIN_IDS or del_id in ALL_ENSEMBLE_CHAIN_IDS:
                    raise ValueError("فرمول‌های پایه و توافقی قفل هستند و قابل حذف نمی‌باشند.")

                if del_id in ALL_DISCOVERY_SLOT_IDS:
                    slot_tf, _, _, _ = ALL_DISCOVERY_SLOT_IDS[del_id]
                    emp_slot = build_empty_discovery_slot(del_id)
                    emp_slot["min_rows"] = int(emp_slot["min_samples"])
                    all_chains = [
                        emp_slot if c["id"] == del_id else c
                        for c in all_chains
                    ]
                    if slot_tf == "weekly" and weekly_active_id == del_id:
                        weekly_active_id = DEFAULT_WEEKLY_PRIORITY_CHAINS[0]["id"]
                    elif slot_tf == "daily" and daily_active_id == del_id:
                        daily_active_id = DEFAULT_PRIORITY_CHAINS[0]["id"]
                    eff_tf = slot_tf
                else:
                    target_del = next((c for c in all_chains if c["id"] == del_id), None)
                    if target_del and (target_del.get("locked_builtin") or target_del.get("is_ensemble")):
                        raise ValueError("فرمول قفل‌شده قابل حذف نمی‌باشد.")
                    eff_tf = str(target_del.get("timeframe") if target_del else tf).lower()
                    all_chains = [c for c in all_chains if c["id"] != del_id]

                normalized = self._normalize_and_order_chains(all_chains)
                rem_daily_ids = _valid_ids_for_tf("daily", normalized)
                rem_weekly_ids = _valid_ids_for_tf("weekly", normalized)
                if daily_active_id not in rem_daily_ids:
                    daily_active_id = DEFAULT_PRIORITY_CHAINS[0]["id"]
                if weekly_active_id not in rem_weekly_ids:
                    weekly_active_id = DEFAULT_WEEKLY_PRIORITY_CHAINS[0]["id"]

                self._write_json_atomic(
                    self.chains_file,
                    {
                        "schema_version": PRIORITY_CHAINS_SCHEMA_VERSION,
                        "active_chain_id": daily_active_id,
                        "active_weekly_chain_id": weekly_active_id,
                        "updated_at": now_iso,
                        "chains": normalized,
                    },
                )
                out_tf = eff_tf if eff_tf in ("daily", "weekly") else tf
                verify_meta = self._verify_persisted_chains_on_disk(
                    expected_daily_active=daily_active_id,
                    expected_weekly_active=weekly_active_id,
                    persisted_at=now_iso,
                )
                return {**self.load_chains_state(timeframe=out_tf), **verify_meta}

            eff_min_input = min_rows if min_rows is not None else min_samples
            has_mutation = any(
                v is not None for v in (steps, name, method_badge, eff_min_input, order_mode, max_cap)
            )
            eff_chain_id = str(chain_id).strip() if chain_id else None
            req_active_id = str(active_chain_id).strip() if active_chain_id else None
            if not eff_chain_id and req_active_id and not has_mutation:
                eff_chain_id = req_active_id

            # Pure activation request (no mutation fields passed)
            if eff_chain_id and not has_mutation:
                target_ch = next((c for c in all_chains if c["id"] == eff_chain_id), None)
                if target_ch is None:
                    raise KeyError(f"فرمول اولویت '{eff_chain_id}' یافت نشد.")
                eff_tf = "weekly" if str(target_ch.get("timeframe") or tf).lower() == "weekly" else "daily"
                if eff_tf == "weekly":
                    weekly_active_id = eff_chain_id
                else:
                    daily_active_id = eff_chain_id
                normalized = self._normalize_and_order_chains(all_chains)
                self._write_json_atomic(
                    self.chains_file,
                    {
                        "schema_version": PRIORITY_CHAINS_SCHEMA_VERSION,
                        "active_chain_id": daily_active_id,
                        "active_weekly_chain_id": weekly_active_id,
                        "updated_at": now_iso,
                        "chains": normalized,
                    },
                )
                verify_meta = self._verify_persisted_chains_on_disk(
                    expected_daily_active=daily_active_id,
                    expected_weekly_active=weekly_active_id,
                    persisted_at=now_iso,
                )
                return {**self.load_chains_state(timeframe=eff_tf), **verify_meta}

            # Strict lock guard: built-in base formulas & virtual ensembles can NEVER be overwritten!
            if eff_chain_id and (
                eff_chain_id in ALL_BUILTIN_CHAIN_IDS or eff_chain_id in ALL_ENSEMBLE_CHAIN_IDS
            ):
                raise ValueError(
                    "فرمول‌های پایه و توافقی قفل هستند و قابل بازنویسی نمی‌باشند؛ تغییرات را در «فرمول کشف ۱»، «فرمول کشف ۲» یا «فرمول جدید» ذخیره کنید."
                )

            # Saving into permanent Discovery Slot 1 or Discovery Slot 2
            if eff_chain_id and eff_chain_id in ALL_DISCOVERY_SLOT_IDS:
                slot_tf, slot_num, _, badge_code = ALL_DISCOVERY_SLOT_IDS[eff_chain_id]
                existing_slot = (
                    next((c for c in all_chains if c["id"] == eff_chain_id), None)
                    or build_empty_discovery_slot(eff_chain_id)
                )
                raw_steps = steps if steps is not None else list(existing_slot.get("steps") or [])
                clean_steps = self._sanitize_chain_steps(raw_steps)
                is_emp = len(clean_steps) == 0
                if is_emp:
                    updated_slot = build_empty_discovery_slot(eff_chain_id)
                    updated_slot["min_rows"] = int(updated_slot["min_samples"])
                    slot_min_val = int(updated_slot["min_rows"])
                    slot_ord_mode = "priority"
                else:
                    slot_min_val = self._resolve_min_rows_value(
                        existing_slot,
                        min_rows=min_rows,
                        min_samples=min_samples,
                        timeframe=slot_tf,
                    )
                    slot_ord_mode = (
                        "largest_freq"
                        if str(order_mode or existing_slot.get("order_mode") or "priority").strip()
                        == "largest_freq"
                        else "priority"
                    )
                    updated_slot = {
                        "id": eff_chain_id,
                        "timeframe": slot_tf,
                        "locked_builtin": False,
                        "is_discovery_slot": True,
                        "discovery_slot": slot_num,
                        "is_empty": False,
                        "slot_type": f"discovery_{slot_num}",
                        "name": build_discovery_slot_title(eff_chain_id, clean_steps, name),
                        "method_badge": method_badge or existing_slot.get("method_badge") or badge_code,
                        "order_mode": slot_ord_mode,
                        "min_samples": slot_min_val,
                        "min_rows": slot_min_val,
                        "max_cap": (
                            (int(max_cap) if int(max_cap) > 0 else None)
                            if max_cap is not None
                            else existing_slot.get("max_cap")
                        ),
                        "steps": clean_steps,
                        "updated_at": now_iso,
                    }
                all_chains = [updated_slot if c["id"] == eff_chain_id else c for c in all_chains]
                normalized = self._normalize_and_order_chains(all_chains)
                valid_tf_ids = _valid_ids_for_tf(slot_tf, normalized)
                chosen_active = (
                    req_active_id
                    if (req_active_id and req_active_id in valid_tf_ids)
                    else eff_chain_id
                )
                if slot_tf == "weekly":
                    weekly_active_id = chosen_active
                else:
                    daily_active_id = chosen_active

                self._write_json_atomic(
                    self.chains_file,
                    {
                        "schema_version": PRIORITY_CHAINS_SCHEMA_VERSION,
                        "active_chain_id": daily_active_id,
                        "active_weekly_chain_id": weekly_active_id,
                        "updated_at": now_iso,
                        "chains": normalized,
                    },
                )
                verify_meta = self._verify_persisted_chains_on_disk(
                    expected_daily_active=daily_active_id,
                    expected_weekly_active=weekly_active_id,
                    persisted_at=now_iso,
                    expected_saved_id=eff_chain_id,
                    expected_min_rows=None if is_emp else slot_min_val,
                    expected_steps_count=None if is_emp else len(clean_steps),
                    expected_order_mode=None if is_emp else slot_ord_mode,
                )
                return {**self.load_chains_state(timeframe=slot_tf), **verify_meta}

            # Updating an existing custom chain or appending a brand-new custom chain (+ فرمول جدید)
            prefix = "custom-w" if tf == "weekly" else "custom"
            cid = eff_chain_id or f"{prefix}-{uuid.uuid4().hex[:6]}"
            existing = next((c for c in all_chains if c["id"] == cid), None)
            if existing:
                if existing.get("locked_builtin"):
                    raise ValueError("فرمول پایه قفل است و قابل بازنویسی نمی‌باشد.")
                eff_tf = "weekly" if str(existing.get("timeframe") or tf).lower() == "weekly" else "daily"
                if name is not None:
                    existing["name"] = name
                if method_badge is not None:
                    existing["method_badge"] = method_badge
                if order_mode is not None:
                    existing["order_mode"] = (
                        "largest_freq" if str(order_mode).strip() == "largest_freq" else "priority"
                    )
                if eff_min_input is not None:
                    resolved_m = self._resolve_min_rows_value(
                        existing,
                        min_rows=min_rows,
                        min_samples=min_samples,
                        timeframe=eff_tf,
                    )
                    existing["min_samples"] = resolved_m
                    existing["min_rows"] = resolved_m
                if max_cap is not None:
                    existing["max_cap"] = int(max_cap) if int(max_cap) > 0 else None
                if steps is not None:
                    existing["steps"] = self._sanitize_chain_steps(steps)
                existing["updated_at"] = now_iso
                tf = eff_tf
                expected_min = self._resolve_min_rows_value(existing, timeframe=tf)
                expected_steps_n = len(existing.get("steps") or [])
                expected_ord = str(existing.get("order_mode") or "priority")
            else:
                same_tf_custom_count = sum(
                    1
                    for c in all_chains
                    if c.get("timeframe") == tf
                    and not c.get("locked_builtin")
                    and not c.get("is_discovery_slot")
                )
                next_disc_num = 3 + same_tf_custom_count
                clean_steps = self._sanitize_chain_steps(steps)
                preview_cols = [
                    str(s.get("col_key") or "").replace("ELE-", "")
                    for s in clean_steps
                    if s.get("col_key")
                ][:4]
                preview_str = (" · " + " ← ".join(preview_cols)) if preview_cols else ""
                default_name = f"➕ فرمول کشف {next_disc_num}{preview_str}"
                default_badge = f"W-DISC-{next_disc_num}" if tf == "weekly" else f"DISC-{next_disc_num}"
                expected_min = self._resolve_min_rows_value(
                    None,
                    min_rows=min_rows,
                    min_samples=min_samples,
                    timeframe=tf,
                )
                expected_ord = (
                    "largest_freq"
                    if str(order_mode or "priority").strip() == "largest_freq"
                    else "priority"
                )
                expected_steps_n = len(clean_steps)
                all_chains.append(
                    {
                        "id": cid,
                        "timeframe": tf,
                        "locked_builtin": False,
                        "is_discovery_slot": False,
                        "is_empty": False,
                        "slot_type": "custom",
                        "name": name or default_name,
                        "method_badge": method_badge or default_badge,
                        "order_mode": expected_ord,
                        "min_samples": expected_min,
                        "min_rows": expected_min,
                        "max_cap": int(max_cap) if max_cap else None,
                        "steps": clean_steps,
                        "updated_at": now_iso,
                    }
                )

            normalized = self._normalize_and_order_chains(all_chains)
            valid_tf_ids = _valid_ids_for_tf(tf, normalized)
            chosen_active = (
                req_active_id if (req_active_id and req_active_id in valid_tf_ids) else cid
            )
            if tf == "weekly":
                weekly_active_id = chosen_active
            else:
                daily_active_id = chosen_active

            self._write_json_atomic(
                self.chains_file,
                {
                    "schema_version": PRIORITY_CHAINS_SCHEMA_VERSION,
                    "active_chain_id": daily_active_id,
                    "active_weekly_chain_id": weekly_active_id,
                    "updated_at": now_iso,
                    "chains": normalized,
                },
            )
            verify_meta = self._verify_persisted_chains_on_disk(
                expected_daily_active=daily_active_id,
                expected_weekly_active=weekly_active_id,
                persisted_at=now_iso,
                expected_saved_id=cid,
                expected_min_rows=expected_min,
                expected_steps_count=expected_steps_n,
                expected_order_mode=expected_ord,
            )
            return {**self.load_chains_state(timeframe=tf), **verify_meta}



