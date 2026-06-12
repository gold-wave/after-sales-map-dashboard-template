#!/usr/bin/env python3
"""
Generate the ASC / OSC / OSRP network map dataset.

Output:
  data/network_map.json

Rules:
  - Current active map shops come from the configured Active Shops workbook.
  - Target shop types are ASC-E, ASC-M, OSRP, and OSC only.
  - Historical metric-only shops and explicitly confirmed closed shops are
    treated as closed/history for this v1 map.
  - Invalid active-shop coordinates remain in summaries and coordinate_issues,
    but are not rendered as map markers by the dashboard.
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from project_config import (
    ACTIVE_SHOPS_FILE,
    ACTIVE_SHOPS_SHEET,
    CONFIRMED_CLOSED_CODES,
    COORD_MAX_LAT,
    COORD_MAX_LNG,
    COORD_MIN_LAT,
    COORD_MIN_LNG,
    COUNTRY_CODE,
    COUNTRY_NAME,
    MAP_CENTER_LAT,
    MAP_CENTER_LNG,
    MAP_CENTER_ZOOM,
)

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


SCRIPT_DIR = Path(__file__).resolve().parent
DATA_DIR = SCRIPT_DIR / "data"
DB_PATH = SCRIPT_DIR / "db" / "asc_data.db"
SHOP_METRICS_PATH = SCRIPT_DIR / "shop_metrics.json"
OUTPUT_PATH = DATA_DIR / "network_map.json"
LOCATION_ALIASES_PATH = DATA_DIR / "location_aliases.json"

DEFAULT_ACTIVE_SHOPS_FILE = Path(
    ACTIVE_SHOPS_FILE if Path(ACTIVE_SHOPS_FILE).is_absolute() else SCRIPT_DIR / ACTIVE_SHOPS_FILE
)
TARGET_TYPES = {"ASC-E", "ASC-M", "OSRP", "OSC"}
TYPE_RISK_RULES = {
    "ASC-E": {
        "category": "ASC",
        "no_order_high_days": 60,
        "no_order_medium_days": 30,
        "low_recent_30d": 5,
        "low_activity_min_total": 100,
        "low_avg_monthly_js": 30,
        "service_target_hours": 24,
        "service_high_hours": 72,
        "repair_target_hours": 48,
        "shortage_target": 25,
        "po_same_day_watch": 95,
        "po_same_day_high": 90,
        "trend_sample_min_js": 5,
        "service_trend_multiplier": 1.2,
        "repair_trend_multiplier": 1.3,
        "repair_trend_min_hours": 24,
        "shortage_trend_multiplier": 1.3,
        "order_drop_ratio": 0.7,
        "order_drop_min_prev": 15,
    },
    "ASC-M": {
        "category": "ASC",
        "no_order_high_days": 60,
        "no_order_medium_days": 30,
        "low_recent_30d": 3,
        "low_activity_min_total": 50,
        "low_avg_monthly_js": 30,
        "service_target_hours": 24,
        "service_high_hours": 72,
        "repair_target_hours": 48,
        "shortage_target": 25,
        "po_same_day_watch": 95,
        "po_same_day_high": 90,
        "trend_sample_min_js": 5,
        "service_trend_multiplier": 1.2,
        "repair_trend_multiplier": 1.3,
        "repair_trend_min_hours": 24,
        "shortage_trend_multiplier": 1.3,
        "order_drop_ratio": 0.7,
        "order_drop_min_prev": 15,
    },
    "OSC": {
        "category": "OSC",
        "no_order_high_days": 30,
        "no_order_medium_days": 14,
        "low_recent_30d": 100,
        "low_activity_min_total": 500,
        "low_avg_monthly_js": 30,
        "service_target_hours": 48,
        "service_high_hours": 72,
        "repair_target_hours": 48,
        "shortage_target": 10,
        "po_same_day_watch": 95,
        "po_same_day_high": 90,
        "trend_sample_min_js": 5,
        "service_trend_multiplier": 1.2,
        "repair_trend_multiplier": 1.3,
        "repair_trend_min_hours": 24,
        "shortage_trend_multiplier": 1.3,
        "order_drop_ratio": 0.7,
        "order_drop_min_prev": 15,
    },
    "OSRP": {
        "category": "OSRP",
        "no_order_high_days": 45,
        "no_order_medium_days": 21,
        "low_recent_30d": 8,
        "low_activity_min_total": 50,
        "low_avg_monthly_js": 30,
        "service_target_hours": 48,
        "service_high_hours": 72,
        "repair_target_hours": 48,
        "shortage_target": 10,
        "po_same_day_watch": 95,
        "po_same_day_high": 90,
        "trend_sample_min_js": 5,
        "service_trend_multiplier": 1.2,
        "repair_trend_multiplier": 1.3,
        "repair_trend_min_hours": 24,
        "shortage_trend_multiplier": 1.3,
        "order_drop_ratio": 0.7,
        "order_drop_min_prev": 15,
    },
}
SENSITIVE_FIELDS = {
    "Payment Company",
    "Rent Period(month)",
    "Beginning",
    "Ending",
    "Monthly Rent Amount",
    "Deposit paid",
    "Currency",
    "Contract scanning",
}
ASC_TYPES = {"ASC-E", "ASC-M"}
PEER_MIN_SAMPLE = 3
ASC_NEW_SHOP_PROTECTION_DAYS = 60
HIGH_VALUE_MATERIAL_KEYWORDS = (
    "LCM",
    "LCD",
    "DISPLAY",
    "CTP+LCM",
    "TP+LCM",
    "MAINBOARD",
    "MAIN BOARD",
    "PCBA MB",
    "PF MB",
    "MB+LABEL",
    "MOTHERBOARD",
)
LOW_VALUE_MATERIAL_KEYWORDS = (
    "PCBA SUB",
    "SUB",
    "FPC",
    "USB",
    "TAIL",
    "MOTOR",
    "VIBR",
    "RECEIVER",
    "SPEAKER",
    "MIC",
    "KEY",
    "CAMERA",
    "CHARGE",
    "CHARGING",
    "CONNECTOR",
    "FINGER",
    "FLEX",
    "COAXIAL",
    "ANTENNA",
)
HIGH_VALUE_PROBLEM_KEYWORDS = (
    "LCM",
    "LCD",
    "DISPLAY",
    "SCREEN",
    "TOUCH",
    "MAINBOARD",
    "MAIN BOARD",
    "PCBA MB",
    "PF MB",
    "MB+LABEL",
    "MOTHERBOARD",
    "BOARD",
)
RECENCY_WINDOWS_DAYS = sorted(
    {
        14,
        7,
        21,
        30,
        45,
        60,
        90,
        180,
        *[int(rules["no_order_high_days"]) for rules in TYPE_RISK_RULES.values()],
        *[int(rules["no_order_medium_days"]) for rules in TYPE_RISK_RULES.values()],
    }
)


def clean_scalar(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, float) and pd.isna(value):
        return None
    if pd.isna(value):
        return None
    if isinstance(value, pd.Timestamp):
        return value.isoformat()
    if hasattr(value, "item"):
        try:
            return value.item()
        except Exception:
            pass
    return value


def clean_text(value: Any) -> str:
    value = clean_scalar(value)
    if value is None:
        return ""
    return str(value).strip()


def clean_number(value: Any, default: float | None = None) -> float | None:
    value = pd.to_numeric(value, errors="coerce")
    if pd.isna(value):
        return default
    return float(value)


def round_num(value: Any, digits: int = 2, default: float | None = None) -> float | None:
    number = clean_number(value, default=default)
    if number is None:
        return None
    return round(number, digits)


def alias_key(value: Any) -> str:
    return " ".join(clean_text(value).split()).casefold()


def load_location_aliases() -> dict[str, dict[str, str]]:
    if not LOCATION_ALIASES_PATH.is_file():
        return {"state": {}, "city": {}}
    with LOCATION_ALIASES_PATH.open("r", encoding="utf-8") as f:
        payload = json.load(f)
    aliases: dict[str, dict[str, str]] = {"state": {}, "city": {}}
    for group in aliases:
        source = payload.get(group) or {}
        if isinstance(source, dict):
            aliases[group] = {
                alias_key(key): clean_text(value)
                for key, value in source.items()
                if alias_key(key) and clean_text(value)
            }
    return aliases


LOCATION_ALIASES = load_location_aliases()


def normalize_location(value: Any, group: str) -> str:
    text = clean_text(value)
    if not text:
        return ""
    compact = " ".join(text.split())
    return LOCATION_ALIASES.get(group, {}).get(alias_key(compact), compact)


def read_shop_master(path: Path) -> pd.DataFrame:
    if not path.is_file():
        raise FileNotFoundError(f"Active shops workbook not found: {path}")
    df = pd.read_excel(path, sheet_name=ACTIVE_SHOPS_SHEET)
    required = {"Shop Code", "ShopName", "Shop Type(Internal Use)", "lat", "lng"}
    missing = required - set(df.columns)
    if missing:
        raise ValueError(f"Active shops workbook is missing columns: {sorted(missing)}")
    df = df.copy()
    df["Shop Code"] = df["Shop Code"].map(clean_text)
    df["Shop Type(Internal Use)"] = df["Shop Type(Internal Use)"].map(clean_text)
    df = df[df["Shop Type(Internal Use)"].isin(TARGET_TYPES)]
    if "Active/Deactivated" in df.columns:
        df = df[df["Active/Deactivated"].map(clean_text).str.casefold() == "active"]
    df = df.drop_duplicates(subset=["Shop Code"], keep="last")
    return df


def read_shop_metrics(path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, Any]]:
    if not path.is_file():
        return {}, {"total_tickets": 0, "shortage_data_available": False}
    with path.open("r", encoding="utf-8") as f:
        payload = json.load(f)
    metrics = {}
    for shop in payload.get("shops", []):
        code = clean_text(shop.get("ShopCode"))
        if code:
            metrics[code] = shop
    return metrics, payload.get("summary", {})


def read_order_recency() -> tuple[dict[str, dict[str, Any]], str, str]:
    if not DB_PATH.is_file():
        return {}, "", ""

    with sqlite3.connect(DB_PATH) as conn:
        tables = pd.read_sql_query(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='raw_js_data'",
            conn,
        )
        if tables.empty:
            return {}, "", ""
        raw = pd.read_sql_query(
            """
            SELECT "ShopCode", "Created On"
            FROM raw_js_data
            WHERE "ShopCode" IS NOT NULL AND TRIM("ShopCode") <> ''
            """,
            conn,
        )

    if raw.empty:
        return {}, "", ""

    raw["ShopCode"] = raw["ShopCode"].map(clean_text)
    raw["CreatedDt"] = pd.to_datetime(raw["Created On"], errors="coerce")
    raw = raw.dropna(subset=["CreatedDt"])
    if raw.empty:
        return {}, "", ""

    latest_dt = raw["CreatedDt"].max()
    earliest_dt = raw["CreatedDt"].min()
    recency: dict[str, dict[str, Any]] = {}

    for code, group in raw.groupby("ShopCode"):
        first = group["CreatedDt"].min()
        last = group["CreatedDt"].max()
        monthly = group.groupby(group["CreatedDt"].dt.strftime("%Y-%m")).size().sort_index()
        recency[code] = {
            "first_order_date": first.date().isoformat(),
            "last_order_date": last.date().isoformat(),
            "days_since_last_order": int((latest_dt - last).days),
            "monthly_orders": {str(k): int(v) for k, v in monthly.items()},
        }
        for days in RECENCY_WINDOWS_DAYS:
            recency[code][f"orders_last_{days}d"] = int((group["CreatedDt"] >= latest_dt - pd.Timedelta(days=days)).sum())

    return recency, earliest_dt.date().isoformat(), latest_dt.date().isoformat()


def metric_type(shop: dict[str, Any]) -> str:
    value = clean_text(shop.get("ShopType")).upper()
    if value in TARGET_TYPES:
        return value
    return value


def shop_category(shop_type: str) -> str:
    if shop_type in {"ASC-E", "ASC-M"}:
        return "ASC"
    if shop_type in {"OSRP", "OSC"}:
        return "OSC"
    return "Other"


def build_master_record(row: pd.Series) -> dict[str, Any]:
    state_raw = clean_text(row.get("State"))
    city_raw = clean_text(row.get("City"))
    return {
        "shop_code": clean_text(row.get("Shop Code")),
        "shop_name": clean_text(row.get("ShopName")),
        "external_name": clean_text(row.get("ShopName(exteral)")),
        "shop_type": clean_text(row.get("Shop Type(Internal Use)")),
        "state": normalize_location(state_raw, "state"),
        "city": normalize_location(city_raw, "city"),
        "state_raw": state_raw,
        "city_raw": city_raw,
        "address": clean_text(row.get("addr.")),
        "lat": round_num(row.get("lat"), 7),
        "lng": round_num(row.get("lng"), 7),
        "supplier_name": clean_text(row.get("Supplier Name")),
        "brand_served": clean_text(row.get("BrandServed")),
        "service_item": clean_text(row.get("service Item")),
        "service_level": clean_text(row.get("service level")),
        "open_date": clean_text(row.get("Open Date")),
        "active_status": clean_text(row.get("Active/Deactivated")),
        "displayed_to_consumers": clean_text(row.get("Displayed To Consumers")),
        "level": clean_text(row.get("Level")),
        "tier_city": clean_text(row.get("Tier City")),
    }


def coordinate_issue(shop: dict[str, Any]) -> str:
    lat = clean_number(shop.get("lat"))
    lng = clean_number(shop.get("lng"))
    if lat is None or lng is None:
        return "missing_coordinate"
    if lat < COORD_MIN_LAT or lat > COORD_MAX_LAT or lng < COORD_MIN_LNG or lng > COORD_MAX_LNG:
        return "coordinate_outside_indonesia_bounds"
    return ""


def append_coordinate_status(shop: dict[str, Any]) -> dict[str, Any]:
    issue = coordinate_issue(shop)
    shop["coord_status"] = "invalid" if issue else "valid"
    shop["coord_issue"] = issue
    return shop


def coordinate_issue_record(shop: dict[str, Any]) -> dict[str, Any]:
    return {
        "shop_code": clean_text(shop.get("shop_code")),
        "shop_name": clean_text(shop.get("shop_name")),
        "shop_type": clean_text(shop.get("shop_type")),
        "state": clean_text(shop.get("state")),
        "city": clean_text(shop.get("city")),
        "lat": shop.get("lat"),
        "lng": shop.get("lng"),
        "issue": clean_text(shop.get("coord_issue")),
    }


def build_period_metric_record(period: dict[str, Any]) -> dict[str, Any]:
    return {
        "total_js": int(clean_number(period.get("Total_JS"), 0) or 0),
        "uw_qty": int(clean_number(period.get("UW_Qty"), 0) or 0),
        "ow_qty": int(clean_number(period.get("OW_Qty"), 0) or 0),
        "avg_service_tat": round_num(period.get("Avg_Service_TAT")),
        "avg_repair_tat": round_num(period.get("Avg_Repair_TAT")),
        "service_72h_rate": round_num(period.get("Service_72H_Rate")),
        "shortage_rate": round_num(period.get("Shortage_Rate")),
        "po_target_rate": round_num(period.get("PO_Target_Rate"), default=0),
        "po_same_day_rate": round_num(period.get("PO_Same_Day_Rate")),
        "multi_apply_rate": round_num(period.get("Multi_Apply_Rate")),
        "sto_satisfy_rate": round_num(period.get("STO_Satisfy_Rate")),
        "logistics_48h_rate": round_num(period.get("Logistics_48H_Rate")),
        "date_start": clean_text(period.get("Date_Start")),
        "date_end": clean_text(period.get("Date_End")),
        "monthly_trend": period.get("Monthly_Trend") or [],
        "daily_trend": period.get("Daily_Trend") or [],
    }


def build_period_metrics(shop: dict[str, Any]) -> dict[str, Any]:
    source = shop.get("Period_Metrics") or {}
    if not isinstance(source, dict):
        return {}
    return {
        key: build_period_metric_record(source[key])
        for key in ("7d", "30d", "90d", "180d", "all")
        if isinstance(source.get(key), dict)
    }


def build_metrics_record(shop: dict[str, Any] | None, recency: dict[str, Any]) -> dict[str, Any]:
    shop = shop or {}
    return {
        "total_js": int(clean_number(shop.get("Total_JS"), 0) or 0),
        "uw_qty": int(clean_number(shop.get("UW_Qty"), 0) or 0),
        "ow_qty": int(clean_number(shop.get("OW_Qty"), 0) or 0),
        "avg_service_tat": round_num(shop.get("Avg_Service_TAT")),
        "avg_repair_tat": round_num(shop.get("Avg_Repair_TAT")),
        "service_72h_rate": round_num(shop.get("Service_72H_Rate")),
        "shortage_rate": round_num(shop.get("Shortage_Rate"), default=0),
        "po_target_rate": round_num(shop.get("PO_Target_Rate"), default=0),
        "po_same_day_rate": round_num(shop.get("PO_Same_Day_Rate"), default=0),
        "multi_apply_rate": round_num(shop.get("Multi_Apply_Rate"), default=0),
        "sto_satisfy_rate": round_num(shop.get("STO_Satisfy_Rate"), default=0),
        "logistics_48h_rate": round_num(shop.get("Logistics_48H_Rate"), default=0),
        "monthly_trend": shop.get("Monthly_Trend") or [],
        "period_metrics": build_period_metrics(shop),
        "first_order_date": recency.get("first_order_date", ""),
        "last_order_date": recency.get("last_order_date", ""),
        "days_since_last_order": recency.get("days_since_last_order"),
        "orders_last_14d": recency.get("orders_last_14d", 0),
        "orders_last_7d": recency.get("orders_last_7d", 0),
        "orders_last_21d": recency.get("orders_last_21d", 0),
        "orders_last_30d": recency.get("orders_last_30d", 0),
        "orders_last_45d": recency.get("orders_last_45d", 0),
        "orders_last_60d": recency.get("orders_last_60d", 0),
        "orders_last_90d": recency.get("orders_last_90d", 0),
        "orders_last_180d": recency.get("orders_last_180d", 0),
    }


def has_metric_history(shop: dict[str, Any]) -> bool:
    return int(shop.get("metrics", {}).get("total_js") or 0) > 0


def metrics_available(metrics: dict[str, Any]) -> bool:
    return int(metrics.get("total_js") or 0) > 0


def orders_in_window(metrics: dict[str, Any], days: int | None) -> int:
    if not days:
        return 0
    key = f"orders_last_{days}d"
    if key in metrics:
        return int(metrics.get(key) or 0)
    wider_windows = [
        int(name.removeprefix("orders_last_").removesuffix("d"))
        for name in metrics
        if name.startswith("orders_last_") and name.endswith("d")
    ]
    wider_windows = sorted(window for window in wider_windows if window >= days)
    if wider_windows:
        return int(metrics.get(f"orders_last_{wider_windows[0]}d") or 0)
    return 0


def trend_value(row: dict[str, Any], key: str, default: float = 0) -> float:
    return float(clean_number(row.get(key), default=default) or default)


def average_monthly_orders(metrics: dict[str, Any]) -> float | None:
    monthly = metrics.get("monthly_trend") or []
    values = [
        trend_value(row, "Total_JS")
        for row in monthly
        if trend_value(row, "Total_JS") > 0
    ]
    if not values:
        return None
    return sum(values) / len(values)


def evaluate_shop_risk(shop: dict[str, Any]) -> tuple[int, list[str], list[str]]:
    metrics = shop["metrics"]
    shop_type = shop["shop_type"]
    rules = TYPE_RISK_RULES.get(shop_type, TYPE_RISK_RULES["ASC-M"])
    reasons: list[str] = []
    evidence: list[str] = []
    critical_count = 0
    watch_count = 0

    def flag(reason: str, severity: str, message: str) -> None:
        nonlocal critical_count, watch_count
        reasons.append(reason)
        evidence.append(message)
        if severity == "high":
            critical_count += 1
        else:
            watch_count += 1

    total_js = metrics["total_js"]
    recent_30 = metrics["orders_last_30d"]
    avg_service = metrics["avg_service_tat"]
    avg_repair = metrics["avg_repair_tat"]
    shortage_rate = metrics["shortage_rate"] or 0
    same_day = metrics["po_same_day_rate"] or 0
    no_order_high_days = int(rules["no_order_high_days"])
    no_order_medium_days = int(rules["no_order_medium_days"])
    low_recent_limit = int(rules["low_recent_30d"])
    low_activity_min_total = int(rules["low_activity_min_total"])
    low_avg_monthly = float(rules["low_avg_monthly_js"])
    service_target = float(rules["service_target_hours"])
    service_high = float(rules["service_high_hours"])
    repair_target = float(rules["repair_target_hours"])
    shortage_target = float(metrics.get("po_target_rate") or rules["shortage_target"])
    po_watch = float(rules["po_same_day_watch"])
    po_high = float(rules["po_same_day_high"])

    if total_js > 0 and orders_in_window(metrics, no_order_high_days) == 0:
        flag(
            "no_recent_orders",
            "high",
            f"{shop_type}: no orders in the latest {no_order_high_days} days",
        )
    elif total_js > 0 and orders_in_window(metrics, no_order_medium_days) == 0:
        flag(
            "no_orders_medium_window",
            "medium",
            f"{shop_type}: no orders in the latest {no_order_medium_days} days",
        )
    elif recent_30 <= low_recent_limit and total_js >= low_activity_min_total:
        flag(
            "low_recent_activity",
            "medium",
            f"{shop_type}: only {recent_30} orders in the latest 30 days; "
            f"low-activity limit is {low_recent_limit}",
        )

    avg_monthly = average_monthly_orders(metrics)
    if avg_monthly is not None and avg_monthly < low_avg_monthly:
        flag(
            "low_monthly_volume",
            "medium",
            f"{shop_type}: average monthly orders {avg_monthly:.1f} is below {low_avg_monthly:g}",
        )

    if avg_service is not None and avg_service > service_high:
        flag(
            "high_service_tat",
            "high",
            f"{shop_type}: average Service TAT {avg_service}h exceeds high-risk line {service_high:g}h",
        )
    elif avg_service is not None and avg_service > service_target:
        flag(
            "service_tat_above_skill_baseline",
            "medium",
            f"{shop_type}: average Service TAT {avg_service}h exceeds SKILL baseline {service_target:g}h",
        )

    if avg_repair is not None and avg_repair > repair_target:
        flag(
            "high_repair_tat",
            "medium",
            f"{shop_type}: average Repair TAT {avg_repair}h exceeds {repair_target:g}h",
        )

    if shortage_rate > shortage_target:
        flag(
            "high_shortage_rate",
            "high",
            f"{shop_type}: shortage rate {shortage_rate}% exceeds SKILL target {shortage_target:g}%",
        )

    if shortage_rate > 0 and same_day and same_day < po_watch:
        same_day_line = po_high if same_day < po_high else po_watch
        severity_text = "red line" if same_day < po_high else "watch line"
        flag(
            "po_same_day_low",
            "medium",
            f"{shop_type}: PO same-day rate {same_day}% is below {severity_text} {same_day_line:g}%",
        )

    monthly = sorted(metrics.get("monthly_trend") or [], key=lambda row: str(row.get("YearMonth", "")))
    if len(monthly) >= 2:
        cur = monthly[-1]
        prev = monthly[-2]
        cur_js = trend_value(cur, "Total_JS")
        prev_js = trend_value(prev, "Total_JS")
        sample_min = float(rules["trend_sample_min_js"])
        if cur_js > sample_min and prev_js > sample_min:
            cur_service = trend_value(cur, "Avg_Service_TAT")
            prev_service = trend_value(prev, "Avg_Service_TAT")
            cur_repair = trend_value(cur, "Avg_Repair_TAT")
            prev_repair = trend_value(prev, "Avg_Repair_TAT")
            cur_shortage = trend_value(cur, "Shortage_Rate")
            prev_shortage = trend_value(prev, "Shortage_Rate")

            if prev_service > 0 and cur_service > prev_service * float(rules["service_trend_multiplier"]) and cur_service > service_target:
                flag(
                    "service_tat_trend_worse",
                    "high",
                    f"{shop_type}: latest month Service TAT worsened from {prev_service:g}h to {cur_service:g}h",
                )
            if prev_repair > 0 and cur_repair > prev_repair * float(rules["repair_trend_multiplier"]) and cur_repair > float(rules["repair_trend_min_hours"]):
                flag(
                    "repair_tat_trend_worse",
                    "high",
                    f"{shop_type}: latest month Repair TAT worsened from {prev_repair:g}h to {cur_repair:g}h",
                )
            if prev_shortage > 0 and cur_shortage > prev_shortage * float(rules["shortage_trend_multiplier"]) and cur_shortage > shortage_target:
                flag(
                    "shortage_trend_worse",
                    "high",
                    f"{shop_type}: latest month shortage rate worsened from {prev_shortage:g}% to {cur_shortage:g}%",
                )

        if prev_js > float(rules["order_drop_min_prev"]) and cur_js < prev_js * float(rules["order_drop_ratio"]):
            flag(
                "order_drop_mom",
                "medium",
                f"{shop_type}: latest month orders dropped from {prev_js:g} to {cur_js:g}",
            )

    if critical_count:
        score = 60 + (critical_count - 1) * 5 + watch_count * 2
    elif watch_count:
        score = 30 + (watch_count - 1) * 3
    else:
        score = 0

    return score, reasons, evidence


def priority_from_score(score: int) -> str:
    if score >= 45:
        return "High"
    if score >= 25:
        return "Medium"
    if score > 0:
        return "Low"
    return "Normal"


TAT_REASON_CODES = {
    "high_service_tat",
    "service_tat_above_skill_baseline",
    "high_repair_tat",
    "service_tat_trend_worse",
    "repair_tat_trend_worse",
}
SHORTAGE_REASON_CODES = {"high_shortage_rate", "po_same_day_low", "shortage_trend_worse"}
OUTPUT_REASON_CODES = {
    "no_recent_orders",
    "no_orders_medium_window",
    "low_recent_activity",
    "low_monthly_volume",
    "order_drop_mom",
}
HIGH_REASON_CODES = {
    "no_recent_orders",
    "high_service_tat",
    "high_shortage_rate",
    "service_tat_trend_worse",
    "repair_tat_trend_worse",
    "shortage_trend_worse",
}


def display_number(value: Any, digits: int = 2) -> str:
    number = clean_number(value)
    if number is None:
        return "-"
    rounded = round(number, digits)
    if rounded == int(rounded):
        return str(int(rounded))
    return f"{rounded:.{digits}f}".rstrip("0").rstrip(".")


def display_one_decimal(value: Any) -> str:
    number = clean_number(value)
    if number is None:
        return "-"
    return f"{number:.1f}"


def display_hours(value: Any) -> str:
    text = display_number(value)
    return "-" if text == "-" else f"{text}h"


def display_pct(value: Any) -> str:
    text = display_one_decimal(value)
    return "-" if text == "-" else f"{text}%"


def rule_value(shop: dict[str, Any], key: str, default: float) -> float:
    rules = TYPE_RISK_RULES.get(shop.get("shop_type"), TYPE_RISK_RULES["ASC-M"])
    return float(rules.get(key, default))


def latest_two_month_rows(metrics: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    monthly = sorted(metrics.get("monthly_trend") or [], key=lambda row: str(row.get("YearMonth", "")))
    if len(monthly) < 2:
        return None, None
    return monthly[-2], monthly[-1]


def owner_roles_for_reasons(reasons: list[str]) -> list[str]:
    owners: list[str] = []
    if any(reason in OUTPUT_REASON_CODES for reason in reasons):
        owners.extend(["区域负责人", "网点负责人"])
    if any(reason in TAT_REASON_CODES for reason in reasons):
        owners.extend(["网点负责人", "技术负责人", "区域负责人"])
    if any(reason in SHORTAGE_REASON_CODES for reason in reasons):
        owners.extend(["备件负责人", "网点负责人"])
    return list(dict.fromkeys(owners or ["区域负责人"]))


def operational_primary_title(reasons: list[str]) -> str:
    reason_set = set(reasons)
    has_tat = bool(reason_set & TAT_REASON_CODES)
    has_shortage = bool(reason_set & SHORTAGE_REASON_CODES)
    has_output = bool(reason_set & OUTPUT_REASON_CODES)
    if reason_set & {"no_recent_orders", "no_orders_medium_window"}:
        return "网点活跃度中断风险"
    if has_shortage and has_tat:
        return "备件缺料主导的服务时效风险"
    if reason_set & {"high_shortage_rate", "po_same_day_low"}:
        return "备件准备与PO纪律风险"
    if has_tat:
        return "服务/维修时效风险"
    if has_output and "order_drop_mom" in reason_set:
        return "产出持续下滑风险"
    if reason_set & {"service_tat_trend_worse", "repair_tat_trend_worse", "shortage_trend_worse"}:
        return "最新月运营恶化风险"
    if has_output:
        return "网点产出偏低风险"
    return "运营异常风险"


def operational_actions(reasons: list[str]) -> list[str]:
    reason_set = set(reasons)
    actions: list[str] = []
    has_tat = bool(reason_set & TAT_REASON_CODES)
    has_shortage = bool(reason_set & SHORTAGE_REASON_CODES)
    has_output = bool(reason_set & OUTPUT_REASON_CODES)

    if reason_set & {"no_recent_orders", "no_orders_medium_window"}:
        actions.append("区域负责人先确认网点是否仍正常营业；如已停摆，更新网点状态并明确客户需求由哪个邻近网点承接。")
        actions.append("如网点仍营业，抽查近期开单、拒修、转修和系统建单记录，确认是否存在未建单处理。")
    if has_shortage and has_tat:
        actions.append("网点负责人当天抽查缺料未完结工单，确认是否在缺料当天提交PO。")
        actions.append("备件负责人核查Top缺料物料、安全库存和补货周期。")
        actions.append("区域负责人3个工作日后复盘Service TAT是否回落。")
    elif has_shortage:
        actions.append("备件负责人核查Top缺料物料、安全库存和补货周期。")
        actions.append("网点负责人每日关闭缺料清单，重点检查PO是否当天提交。")
    elif has_tat:
        actions.append("网点负责人抽查超期工单，按等待备件、等待客户、维修中、待交付分层清理。")
        actions.append("技术负责人复盘维修耗时Top工单，判断是否需要技术支持或疑难机升级。")
    if has_output:
        actions.append("区域负责人核查客流、人员状态、系统建单完整性和周边网点分流情况。")
    if reason_set & {"service_tat_trend_worse", "repair_tat_trend_worse", "shortage_trend_worse", "order_drop_mom"}:
        actions.append("对比最近两个完整月的订单、TAT和缺料变化，确认恶化驱动而不是只看全量均值。")
    return list(dict.fromkeys(actions or ["区域负责人复核该网点近期运营数据，并给出跟进动作。"]))[:5]


def build_operational_risk_item(shop: dict[str, Any], reason: str, raw_evidence: str = "") -> dict[str, Any]:
    metrics = shop.get("metrics", {})
    shop_type = shop.get("shop_type") or "该类型"
    prev_month, cur_month = latest_two_month_rows(metrics)
    item = {
        "code": reason,
        "category": "运营异常",
        "title": "运营异常信号",
        "priority": "High" if reason in HIGH_REASON_CODES else "Medium",
        "explanation": clean_text(raw_evidence) or f"命中规则 {reason}，建议结合证据复核。",
        "evidence": [clean_text(raw_evidence)] if clean_text(raw_evidence) else [],
        "owner_roles": owner_roles_for_reasons([reason]),
        "suggested_actions": operational_actions([reason])[:2],
    }

    if reason == "no_recent_orders":
        days = int(rule_value(shop, "no_order_high_days", 60))
        item.update(
            title="网点疑似停摆风险",
            explanation=f"历史有订单，但最近{days}天没有系统建单，可能已停业、半停业、客流转移，或存在系统外处理。",
            evidence=[
                f"最近{days}天订单为0",
                f"历史总工单 {display_number(metrics.get('total_js'))}，最后订单 {metrics.get('last_order_date') or '-'}",
            ],
        )
    elif reason == "no_orders_medium_window":
        days = int(rule_value(shop, "no_order_medium_days", 30))
        item.update(
            title="网点活跃度中断观察",
            explanation=f"最近{days}天没有系统建单，暂未达到停摆红线，但需要确认是否为季节波动或实际停业。",
            evidence=[
                f"最近{days}天订单为0",
                f"历史总工单 {display_number(metrics.get('total_js'))}，最后订单 {metrics.get('last_order_date') or '-'}",
            ],
        )
    elif reason == "low_recent_activity":
        item.update(
            title="近期产出偏低风险",
            explanation=(
                f"最近30天只有 {display_number(metrics.get('orders_last_30d'))} 单，低于{shop_type}"
                f"低产出线 {display_number(rule_value(shop, 'low_recent_30d', 0))} 单，需确认客流、人员或建单完整性。"
            ),
            evidence=[
                f"近30天订单 {display_number(metrics.get('orders_last_30d'))} / 低产出线 {display_number(rule_value(shop, 'low_recent_30d', 0))} 单",
                f"历史总工单 {display_number(metrics.get('total_js'))} / 样本门槛 {display_number(rule_value(shop, 'low_activity_min_total', 0))} 单",
            ],
        )
    elif reason == "low_monthly_volume":
        avg_monthly = average_monthly_orders(metrics)
        item.update(
            title="长期产出偏低风险",
            explanation=(
                f"历史有单月份月均 {display_one_decimal(avg_monthly)} 单，低于 "
                f"{display_number(rule_value(shop, 'low_avg_monthly_js', 30))} 单/月基线，说明长期承接量偏弱。"
            ),
            evidence=[
                f"历史有单月份月均 {display_one_decimal(avg_monthly)} 单 / 基线 {display_number(rule_value(shop, 'low_avg_monthly_js', 30))} 单",
                f"近90天 {display_number(metrics.get('orders_last_90d'))} 单，近180天 {display_number(metrics.get('orders_last_180d'))} 单",
            ],
        )
    elif reason == "high_service_tat":
        item.update(
            title="服务时效严重超线",
            explanation=(
                f"平均 Service TAT {display_hours(metrics.get('avg_service_tat'))}，超过严重线 "
                f"{display_number(rule_value(shop, 'service_high_hours', 72))}h，客户等待和履约风险较高。"
            ),
            evidence=[
                f"平均 Service TAT {display_hours(metrics.get('avg_service_tat'))} / 严重线 {display_number(rule_value(shop, 'service_high_hours', 72))}h",
                f"Repair TAT {display_hours(metrics.get('avg_repair_tat'))}，缺料率 {display_pct(metrics.get('shortage_rate'))}",
            ],
        )
    elif reason == "service_tat_above_skill_baseline":
        item.update(
            title="服务时效偏慢",
            explanation=(
                f"平均 Service TAT {display_hours(metrics.get('avg_service_tat'))}，高于{shop_type}目标 "
                f"{display_number(rule_value(shop, 'service_target_hours', 24))}h，需要判断是备件、排班、维修流程还是交付环节导致。"
            ),
            evidence=[
                f"平均 Service TAT {display_hours(metrics.get('avg_service_tat'))} / 目标 {display_number(rule_value(shop, 'service_target_hours', 24))}h",
                f"同期缺料率 {display_pct(metrics.get('shortage_rate'))}，PO当日率 {display_pct(metrics.get('po_same_day_rate'))}",
            ],
        )
    elif reason == "high_repair_tat":
        item.update(
            title="维修处理时效偏慢",
            explanation=(
                f"平均 Repair TAT {display_hours(metrics.get('avg_repair_tat'))}，高于目标 "
                f"{display_number(rule_value(shop, 'repair_target_hours', 48))}h，可能与技术能力、排班或疑难机处理有关。"
            ),
            evidence=[
                f"平均 Repair TAT {display_hours(metrics.get('avg_repair_tat'))} / 目标 {display_number(rule_value(shop, 'repair_target_hours', 48))}h",
                f"Service TAT {display_hours(metrics.get('avg_service_tat'))}",
            ],
        )
    elif reason == "high_shortage_rate":
        target = metrics.get("po_target_rate") or rule_value(shop, "shortage_target", 25)
        item.update(
            title="缺料率超目标风险",
            explanation=f"缺料率 {display_pct(metrics.get('shortage_rate'))}，高于目标 {display_number(target)}%，可能直接推高TAT，也可能反映安全库存或备件预测问题。",
            evidence=[
                f"缺料率 {display_pct(metrics.get('shortage_rate'))} / 目标 {display_number(target)}%",
                f"PO当日率 {display_pct(metrics.get('po_same_day_rate'))}",
            ],
        )
    elif reason == "po_same_day_low":
        item.update(
            title="PO 当日申请纪律风险",
            explanation=(
                f"存在缺料时，PO当日率 {display_pct(metrics.get('po_same_day_rate'))} 低于观察线 "
                f"{display_number(rule_value(shop, 'po_same_day_watch', 95))}%，说明缺料处理链路可能拖慢。"
            ),
            evidence=[
                f"PO当日率 {display_pct(metrics.get('po_same_day_rate'))} / 观察线 {display_number(rule_value(shop, 'po_same_day_watch', 95))}%",
                f"缺料率 {display_pct(metrics.get('shortage_rate'))}",
            ],
        )
    elif reason == "service_tat_trend_worse":
        if prev_month and cur_month:
            item.update(
                title="Service TAT 环比恶化",
                explanation=(
                    f"最新月 {cur_month.get('YearMonth')} Service TAT {display_hours(cur_month.get('Avg_Service_TAT'))}，"
                    f"高于上月 {prev_month.get('YearMonth')} 的 {display_hours(prev_month.get('Avg_Service_TAT'))}，且超过目标线。"
                ),
                evidence=[
                    f"{prev_month.get('YearMonth')} Service TAT {display_hours(prev_month.get('Avg_Service_TAT'))} -> {cur_month.get('YearMonth')} {display_hours(cur_month.get('Avg_Service_TAT'))}",
                    f"最新月订单 {display_number(cur_month.get('Total_JS'))} 单",
                ],
            )
    elif reason == "repair_tat_trend_worse":
        if prev_month and cur_month:
            item.update(
                title="Repair TAT 环比恶化",
                explanation=(
                    f"最新月 {cur_month.get('YearMonth')} Repair TAT {display_hours(cur_month.get('Avg_Repair_TAT'))}，"
                    f"高于上月 {prev_month.get('YearMonth')} 的 {display_hours(prev_month.get('Avg_Repair_TAT'))}。"
                ),
                evidence=[
                    f"{prev_month.get('YearMonth')} Repair TAT {display_hours(prev_month.get('Avg_Repair_TAT'))} -> {cur_month.get('YearMonth')} {display_hours(cur_month.get('Avg_Repair_TAT'))}",
                    f"最新月订单 {display_number(cur_month.get('Total_JS'))} 单",
                ],
            )
    elif reason == "shortage_trend_worse":
        if prev_month and cur_month:
            item.update(
                title="缺料率环比恶化",
                explanation=(
                    f"最新月 {cur_month.get('YearMonth')} 缺料率 {display_pct(cur_month.get('Shortage_Rate'))}，"
                    f"高于上月 {prev_month.get('YearMonth')} 的 {display_pct(prev_month.get('Shortage_Rate'))}，且超过目标线。"
                ),
                evidence=[
                    f"{prev_month.get('YearMonth')} 缺料率 {display_pct(prev_month.get('Shortage_Rate'))} -> {cur_month.get('YearMonth')} {display_pct(cur_month.get('Shortage_Rate'))}",
                    f"最新月PO当日率 {display_pct(cur_month.get('PO_Same_Day_Rate'))}",
                ],
            )
    elif reason == "order_drop_mom":
        if prev_month and cur_month:
            prev_orders = trend_value(prev_month, "Total_JS")
            cur_orders = trend_value(cur_month, "Total_JS")
            drop_pct = (1 - cur_orders / prev_orders) * 100 if prev_orders else 0
            item.update(
                title="订单环比下滑风险",
                explanation=(
                    f"最新月 {cur_month.get('YearMonth')} 订单 {display_number(cur_orders)} 单，"
                    f"较上月 {prev_month.get('YearMonth')} 的 {display_number(prev_orders)} 单下降 {display_pct(drop_pct)}。"
                ),
                evidence=[
                    f"{prev_month.get('YearMonth')} 订单 {display_number(prev_orders)} -> {cur_month.get('YearMonth')} {display_number(cur_orders)}",
                    f"近30天订单 {display_number(metrics.get('orders_last_30d'))}",
                ],
            )
    return item


def build_operational_risk_view(shop: dict[str, Any], reasons: list[str], evidence: list[str]) -> dict[str, Any]:
    risk_items = [
        build_operational_risk_item(shop, reason, evidence[index] if index < len(evidence) else "")
        for index, reason in enumerate(reasons)
    ]
    actions = operational_actions(reasons)
    owner_roles = owner_roles_for_reasons(reasons)
    primary_title = operational_primary_title(reasons) if reasons else ""
    summary_evidence = list(dict.fromkeys(
        item_evidence
        for item in risk_items
        for item_evidence in item.get("evidence", [])
        if item_evidence
    ))[:4]
    return {
        "primary_risk_title": primary_title,
        "display_title": f"{shop.get('shop_name')} {primary_title}".strip() if primary_title else clean_text(shop.get("shop_name")),
        "risk_items": risk_items,
        "suggested_actions": actions,
        "owner_roles": owner_roles,
        "summary_evidence": summary_evidence,
    }


def recommendation_inspection_key(rec_type: str, *parts: Any) -> str:
    clean_parts = [clean_text(part).replace("|", "/") for part in parts if clean_text(part)]
    return "|".join([rec_type, *clean_parts])


def make_shop_recommendation(shop: dict[str, Any], score: int, reasons: list[str], evidence: list[str]) -> dict[str, Any] | None:
    if score <= 0:
        return None
    view = build_operational_risk_view(shop, reasons, evidence)

    return {
        "type": "operational_anomaly",
        "priority": priority_from_score(score),
        "score": score,
        "shop_code": shop["shop_code"],
        "shop_name": shop["shop_name"],
        "shop_type": shop["shop_type"],
        "state": shop["state"],
        "city": shop["city"],
        "reason_codes": reasons,
        "evidence": evidence,
        "suggested_action": view["suggested_actions"][0],
        "display_title": view["display_title"],
        "primary_risk_title": view["primary_risk_title"],
        "risk_items": view["risk_items"],
        "suggested_actions": view["suggested_actions"],
        "owner_roles": view["owner_roles"],
        "inspection_key": recommendation_inspection_key("operational", shop["shop_code"], ",".join(reasons)),
    }


def parse_date(value: Any) -> pd.Timestamp | None:
    text = clean_text(value)
    if not text:
        return None
    parsed = pd.to_datetime(text, errors="coerce")
    if pd.isna(parsed):
        return None
    return parsed


def percentile(values: list[float], pct: float) -> float:
    clean = sorted(v for v in values if v is not None)
    if not clean:
        return 0.0
    if len(clean) == 1:
        return float(clean[0])
    pos = (len(clean) - 1) * pct
    lo = int(pos)
    hi = min(lo + 1, len(clean) - 1)
    weight = pos - lo
    return float(clean[lo] * (1 - weight) + clean[hi] * weight)


def recent_complete_months(metrics: dict[str, Any], data_end: str, count: int = 3) -> list[dict[str, Any]]:
    monthly = sorted(metrics.get("monthly_trend") or [], key=lambda row: str(row.get("YearMonth", "")))
    latest_month = clean_text(data_end)[:7]
    complete = [row for row in monthly if clean_text(row.get("YearMonth")) and clean_text(row.get("YearMonth")) < latest_month]
    if len(complete) < count:
        complete = monthly
    return complete[-count:]


def average_recent_complete_month_orders(metrics: dict[str, Any], data_end: str, count: int = 3) -> float:
    months = recent_complete_months(metrics, data_end, count)
    if not months:
        return 0.0
    return sum(trend_value(row, "Total_JS") for row in months) / len(months)


def latest_two_complete_months(metrics: dict[str, Any], data_end: str) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    months = recent_complete_months(metrics, data_end, 2)
    if len(months) < 2:
        return None, None
    return months[-2], months[-1]


def is_new_shop(shop: dict[str, Any], data_end: str) -> bool:
    latest = parse_date(data_end)
    if latest is None:
        return False
    candidates = [parse_date(shop.get("open_date")), parse_date(shop.get("metrics", {}).get("first_order_date"))]
    dates = [d for d in candidates if d is not None]
    if not dates:
        return False
    first_seen = min(dates)
    return int((latest - first_seen).days) < ASC_NEW_SHOP_PROTECTION_DAYS


def material_class(desc: Any, price: Any) -> str:
    text = clean_text(desc).upper()
    value = clean_number(price, 0) or 0
    if not text or text in {"NONE", "NAN", "NULL"}:
        return "none"
    if any(keyword in text for keyword in HIGH_VALUE_MATERIAL_KEYWORDS) or value >= 1500:
        return "high_value"
    if any(keyword in text for keyword in LOW_VALUE_MATERIAL_KEYWORDS) or 0 < value <= 500:
        return "low_value"
    return "other"


def has_high_value_problem(row: pd.Series) -> bool:
    fields = ["CallSymptom"]
    fields.extend([f"Quote Material Desc_{idx}" for idx in range(1, 4)])
    fields.extend([f"Service_{idx}" for idx in range(1, 4)])
    fields.extend([f"Fault_{idx}" for idx in range(1, 4)])
    text = " ".join(clean_text(row.get(field)).upper() for field in fields)
    return any(keyword in text for keyword in HIGH_VALUE_PROBLEM_KEYWORDS)


def read_asc_order_signals(asc_codes: set[str]) -> dict[str, dict[str, Any]]:
    if not asc_codes or not DB_PATH.is_file():
        return {}

    columns = [
        "JS No",
        "ShopCode",
        "Warranty Status",
        "Total Amt",
        "TotalReceiveAmount",
        "CallSymptom",
    ]
    for idx in range(1, 4):
        columns.extend(
            [
                f"Quote Material Desc_{idx}",
                f"Service_{idx}",
                f"Fault_{idx}",
                f"Consume Material Desc_{idx}",
                f"Consume QTY_{idx}",
                f"Consume Material Price_{idx}",
            ]
        )

    placeholders = ",".join("?" for _ in asc_codes)
    query = (
        "SELECT "
        + ",".join(f'"{column}"' for column in columns)
        + f' FROM raw_js_data WHERE "ShopCode" IN ({placeholders}) AND "Warranty Status" = "Out Warranty"'
    )
    with sqlite3.connect(DB_PATH) as conn:
        tables = pd.read_sql_query(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='raw_js_data'",
            conn,
        )
        if tables.empty:
            return {}
        raw = pd.read_sql_query(query, conn, params=sorted(asc_codes))

    base: dict[str, dict[str, Any]] = {}
    for code in asc_codes:
        base[code] = {
            "ow_orders": 0,
            "zero_payment_orders": 0,
            "zero_payment_with_parts": 0,
            "part_orders": set(),
            "part_lines": 0,
            "low_value_lines": 0,
            "high_value_lines": 0,
            "other_value_lines": 0,
            "top_low_value_materials": Counter(),
            "high_problem_low_value_orders": 0,
        }

    if raw.empty:
        return {
            code: finalize_asc_order_signal(signal)
            for code, signal in base.items()
        }

    raw["ShopCode"] = raw["ShopCode"].map(clean_text)
    raw["JS No"] = raw["JS No"].map(clean_text)
    raw = raw.drop_duplicates(subset=["JS No"], keep="last")

    for _, row in raw.iterrows():
        code = clean_text(row.get("ShopCode"))
        if code not in base:
            continue
        signal = base[code]
        signal["ow_orders"] += 1
        materials: list[dict[str, Any]] = []
        for idx in range(1, 4):
            desc = clean_text(row.get(f"Consume Material Desc_{idx}"))
            qty = clean_number(row.get(f"Consume QTY_{idx}"), 0) or 0
            price = clean_number(row.get(f"Consume Material Price_{idx}"), 0) or 0
            if not desc or desc.upper() in {"NONE", "NAN", "NULL"} or qty <= 0:
                continue
            cls = material_class(desc, price)
            if cls == "none":
                continue
            materials.append({"desc": desc, "class": cls, "price": price, "qty": qty})

        if materials:
            signal["part_orders"].add(clean_text(row.get("JS No")))
        for item in materials:
            signal["part_lines"] += 1
            if item["class"] == "low_value":
                signal["low_value_lines"] += 1
                signal["top_low_value_materials"][item["desc"]] += 1
            elif item["class"] == "high_value":
                signal["high_value_lines"] += 1
            else:
                signal["other_value_lines"] += 1

        total_amt = clean_number(row.get("Total Amt"), 0) or 0
        received_amt = clean_number(row.get("TotalReceiveAmount"), 0) or 0
        if total_amt <= 0 or received_amt <= 0:
            signal["zero_payment_orders"] += 1
            if materials:
                signal["zero_payment_with_parts"] += 1

        if materials and has_high_value_problem(row) and all(item["class"] == "low_value" for item in materials):
            signal["high_problem_low_value_orders"] += 1

    return {
        code: finalize_asc_order_signal(signal)
        for code, signal in base.items()
    }


def finalize_asc_order_signal(signal: dict[str, Any]) -> dict[str, Any]:
    part_lines = int(signal["part_lines"])
    low_lines = int(signal["low_value_lines"])
    high_lines = int(signal["high_value_lines"])
    other_lines = int(signal["other_value_lines"])
    ow_orders = int(signal["ow_orders"])
    zero_orders = int(signal["zero_payment_orders"])
    top_low = [
        {"desc": desc, "count": int(count), "share": round(count / part_lines * 100, 1) if part_lines else 0}
        for desc, count in signal["top_low_value_materials"].most_common(3)
    ]
    return {
        "ow_orders": ow_orders,
        "zero_payment_orders": zero_orders,
        "zero_payment_rate": round(zero_orders / ow_orders * 100, 1) if ow_orders else 0,
        "zero_payment_with_parts": int(signal["zero_payment_with_parts"]),
        "part_orders": len(signal["part_orders"]),
        "part_lines": part_lines,
        "low_value_lines": low_lines,
        "high_value_lines": high_lines,
        "other_value_lines": other_lines,
        "low_value_share": round(low_lines / part_lines * 100, 1) if part_lines else 0,
        "high_value_share": round(high_lines / part_lines * 100, 1) if part_lines else 0,
        "other_value_share": round(other_lines / part_lines * 100, 1) if part_lines else 0,
        "top_low_value_materials": top_low,
        "top_low_value_share": top_low[0]["share"] if top_low else 0,
        "high_problem_low_value_orders": int(signal["high_problem_low_value_orders"]),
        "high_problem_low_value_rate": round(
            int(signal["high_problem_low_value_orders"]) / len(signal["part_orders"]) * 100,
            1,
        )
        if signal["part_orders"]
        else 0,
    }


def peer_values_for_shop(shop: dict[str, Any], shops: list[dict[str, Any]], value_fn) -> tuple[str, list[float]]:
    state = shop.get("state") or "Unknown"
    shop_type = shop["shop_type"]
    candidates = [
        (
            f"{state} + {shop_type}",
            [
                value_fn(other)
                for other in shops
                if other["shop_code"] != shop["shop_code"]
                and other["shop_type"] == shop_type
                and (other.get("state") or "Unknown") == state
            ],
        ),
        (
            f"{state} + ASC",
            [
                value_fn(other)
                for other in shops
                if other["shop_code"] != shop["shop_code"]
                and other["shop_type"] in ASC_TYPES
                and (other.get("state") or "Unknown") == state
            ],
        ),
        (
            f"{COUNTRY_NAME} + {shop_type}",
            [
                value_fn(other)
                for other in shops
                if other["shop_code"] != shop["shop_code"] and other["shop_type"] == shop_type
            ],
        ),
    ]
    for label, values in candidates:
        clean_values = [float(v) for v in values if v is not None]
        if len(clean_values) >= PEER_MIN_SAMPLE:
            return label, clean_values
    return candidates[-1][0], [float(v) for v in candidates[-1][1] if v is not None]


def build_peer_stats(shop: dict[str, Any], asc_shops: list[dict[str, Any]], data_end: str) -> dict[str, Any]:
    volume_group, volume_values = peer_values_for_shop(
        shop,
        asc_shops,
        lambda item: item["metrics"].get("orders_last_90d", 0),
    )
    ow_group, ow_values = peer_values_for_shop(
        shop,
        asc_shops,
        lambda item: (
            item["metrics"].get("ow_qty", 0) / item["metrics"].get("total_js", 1) * 100
            if item["metrics"].get("total_js", 0)
            else None
        ),
    )
    return {
        "volume_peer_group": volume_group,
        "volume_peer_sample": len(volume_values),
        "volume_peer_median_90d": round(percentile(volume_values, 0.5), 1) if volume_values else 0,
        "volume_peer_p10_90d": round(percentile(volume_values, 0.1), 1) if volume_values else 0,
        "ow_peer_group": ow_group,
        "ow_peer_sample": len(ow_values),
        "ow_peer_median": round(percentile(ow_values, 0.5), 1) if ow_values else 0,
    }


def asc_owner_roles(code: str) -> list[str]:
    if code == "output_capacity":
        return ["区域负责人", "网点负责人"]
    if code in {"low_oow_ratio", "high_oow_ratio"}:
        return ["区域负责人", "网点负责人"]
    if code == "oow_material_logic":
        return ["区域负责人", "网点负责人", "备件负责人"]
    if code == "oow_payment_gap":
        return ["区域负责人", "网点负责人", "财务/收款负责人"]
    return ["区域负责人"]


def make_asc_risk(code: str, title: str, category: str, priority: str, evidence: list[str], action: str) -> dict[str, Any]:
    owner_roles = asc_owner_roles(code)
    return {
        "risk_code": code,
        "title": title,
        "category": category,
        "priority": priority,
        "score": 65 if priority == "High" else 35,
        "evidence": evidence,
        "suggested_action": action,
        "suggested_actions": [action],
        "owner_roles": owner_roles,
        "risk_items": [
            {
                "code": code,
                "category": category,
                "title": title,
                "priority": priority,
                "explanation": f"{title}，需结合聚合证据和现场巡检复核。",
                "evidence": evidence,
                "owner_roles": owner_roles,
                "suggested_actions": [action],
            }
        ],
    }


def evaluate_asc_integrity(shop: dict[str, Any], asc_shops: list[dict[str, Any]], order_signals: dict[str, dict[str, Any]], data_end: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    metrics = shop["metrics"]
    signal = order_signals.get(shop["shop_code"], {})
    peer = build_peer_stats(shop, asc_shops, data_end)
    total_js = int(metrics.get("total_js") or 0)
    uw_qty = int(metrics.get("uw_qty") or 0)
    ow_qty = int(metrics.get("ow_qty") or 0)
    ow_ratio = round(ow_qty / total_js * 100, 1) if total_js else 0
    recent_90 = int(metrics.get("orders_last_90d") or 0)
    recent_3m_avg = round(average_recent_complete_month_orders(metrics, data_end, 3), 1)
    prev_month, latest_month = latest_two_complete_months(metrics, data_end)
    prev_month_orders = trend_value(prev_month, "Total_JS") if prev_month else 0
    latest_month_orders = trend_value(latest_month, "Total_JS") if latest_month else 0
    monthly_drop_pct = round((1 - latest_month_orders / prev_month_orders) * 100, 1) if prev_month_orders else 0
    complete_months = recent_complete_months(metrics, data_end, 3)
    complete_orders = [trend_value(row, "Total_JS") for row in complete_months]
    monthly_ow_ratio_trend = []
    for row in complete_months:
        month_total = trend_value(row, "Total_JS")
        month_ow = trend_value(row, "OW_Qty")
        monthly_ow_ratio_trend.append(
            {
                "month": clean_text(row.get("YearMonth")),
                "ow_ratio": round(month_ow / month_total * 100, 1) if month_total else 0,
            }
        )
    consecutive_decline = len(complete_orders) >= 3 and complete_orders[0] > complete_orders[1] > complete_orders[2]
    protected = is_new_shop(shop, data_end)

    asc_metrics = {
        "orders_last_7d": int(metrics.get("orders_last_7d") or 0),
        "orders_last_30d": int(metrics.get("orders_last_30d") or 0),
        "orders_last_90d": recent_90,
        "orders_last_180d": int(metrics.get("orders_last_180d") or 0),
        "recent_3m_avg_orders": recent_3m_avg,
        "latest_complete_month": clean_text(latest_month.get("YearMonth")) if latest_month else "",
        "latest_complete_month_orders": int(latest_month_orders),
        "previous_complete_month": clean_text(prev_month.get("YearMonth")) if prev_month else "",
        "previous_complete_month_orders": int(prev_month_orders),
        "monthly_drop_pct": monthly_drop_pct,
        "uw_qty": uw_qty,
        "ow_qty": ow_qty,
        "ow_ratio": ow_ratio,
        "monthly_ow_ratio_trend": monthly_ow_ratio_trend,
        "new_shop_protected": protected,
        **peer,
        **signal,
    }

    risks: list[dict[str, Any]] = []

    low_output = recent_90 < 20 or recent_3m_avg < 20
    severe_low_output = recent_90 < 10 or recent_3m_avg < 10
    peer_low = False
    if peer["volume_peer_sample"] >= PEER_MIN_SAMPLE:
        peer_low = recent_90 < peer["volume_peer_median_90d"] * 0.35 or recent_90 < peer["volume_peer_p10_90d"]
    cliff_drop = prev_month_orders >= 15 and latest_month_orders < prev_month_orders * 0.7
    if severe_low_output or low_output or peer_low or cliff_drop or consecutive_decline:
        priority = "High" if severe_low_output or (low_output and (peer_low or cliff_drop)) else "Medium"
        if protected and priority == "High":
            priority = "Medium"
        evidence = [
            f"近90天 {recent_90} 单，近3个完整月月均 {recent_3m_avg} 单",
            f"Peer {peer['volume_peer_group']} median {peer['volume_peer_median_90d']} / P10 {peer['volume_peer_p10_90d']}",
        ]
        if prev_month and latest_month:
            evidence.append(
                f"{clean_text(prev_month.get('YearMonth'))} {int(prev_month_orders)} 单 -> {clean_text(latest_month.get('YearMonth'))} {int(latest_month_orders)} 单"
            )
        if protected:
            evidence.append("新开/首单不足60天，High已降级为Medium观察")
        risks.append(
            make_asc_risk(
                "output_capacity",
                "产出能力风险",
                "产出能力",
                priority,
                evidence,
                "核查是否存在未建单私修、客流流失、人员流失或半停业状态；建议区域负责人实地巡检。",
            )
        )

    if total_js >= 50:
        ow_peer_gap = peer["ow_peer_sample"] >= PEER_MIN_SAMPLE and ow_ratio <= peer["ow_peer_median"] - 25
        if ow_ratio < 30 or ow_ratio > 90 or ow_peer_gap:
            if ow_ratio < 20 or (ow_ratio < 30 and ow_peer_gap):
                priority = "High"
            else:
                priority = "Medium"
            is_high_oow_observation = ow_ratio > 90 and not ow_peer_gap
            risk_code = "high_oow_ratio" if is_high_oow_observation else "low_oow_ratio"
            title = "业务结构观察：保外占比偏高" if is_high_oow_observation else "业务结构风险：保外占比偏低"
            action = (
                "核查保修状态判定是否偏移，避免将保内错误转为保外。"
                if is_high_oow_observation
                else "核查保外客户是否被线下截流，抽查报价、收款与系统建单一致性。"
            )
            ow_trend_text = ", ".join(f"{row['month']} {row['ow_ratio']}%" for row in monthly_ow_ratio_trend if row["month"]) or "-"
            risks.append(
                make_asc_risk(
                    risk_code,
                    title,
                    "业务结构",
                    priority,
                    [
                        f"UW {uw_qty} / OW {ow_qty}，OW占比 {ow_ratio}%",
                        f"Peer {peer['ow_peer_group']} OW median {peer['ow_peer_median']}%",
                        f"最近月度OW占比: {ow_trend_text}",
                    ],
                    action,
                )
            )

    part_lines = int(signal.get("part_lines") or 0)
    part_orders = int(signal.get("part_orders") or 0)
    low_share = float(signal.get("low_value_share") or 0)
    high_share = float(signal.get("high_value_share") or 0)
    top_low_share = float(signal.get("top_low_value_share") or 0)
    mismatch_count = int(signal.get("high_problem_low_value_orders") or 0)
    mismatch_rate = float(signal.get("high_problem_low_value_rate") or 0)
    if part_orders >= 20 or part_lines >= 20:
        severe_concentration = low_share >= 70 and high_share <= 10
        low_concentration = low_share >= 60 and high_share <= 15
        top_concentration = top_low_share >= 35
        high_problem_mismatch = mismatch_count >= 10 and mismatch_rate >= 30
        if severe_concentration or low_concentration or top_concentration or high_problem_mismatch:
            priority = "High" if severe_concentration or high_problem_mismatch else "Medium"
            top_low = signal.get("top_low_value_materials") or []
            top_text = "; ".join(f"{item['desc']} ({item['share']}%)" for item in top_low[:3]) or "-"
            risks.append(
                make_asc_risk(
                    "oow_material_logic",
                    "耗料逻辑风险：保外物料消耗异常",
                    "耗料逻辑",
                    priority,
                    [
                        f"保外耗料订单 {part_orders}，耗料行 {part_lines}",
                        f"低价值 {low_share}% / 高价值 {high_share}% / 其他 {signal.get('other_value_share', 0)}%",
                        f"Top低价值物料: {top_text}",
                        f"高问题低耗料错配 {mismatch_count} 单，占 {mismatch_rate}%",
                    ],
                    "抽查保外维修单、实物旧件、报价与收款；重点核查低价小件是否被用于平账或刷单。",
                )
            )

    ow_orders = int(signal.get("ow_orders") or 0)
    zero_rate = float(signal.get("zero_payment_rate") or 0)
    zero_with_parts = int(signal.get("zero_payment_with_parts") or 0)
    if ow_orders >= 20 and zero_rate >= 15:
        priority = "High" if zero_rate >= 25 and zero_with_parts >= 10 else "Medium"
        risks.append(
            make_asc_risk(
                "oow_payment_gap",
                "保外收款风险：零收款/低收款异常",
                "保外收款",
                priority,
                [
                    f"保外订单 {ow_orders}，零/低收款 {signal.get('zero_payment_orders', 0)} 单，占 {zero_rate}%",
                    f"其中有耗料的零/低收款订单 {zero_with_parts} 单",
                ],
                "核查保外收款凭证、折扣审批和系统实收金额，确认是否存在线下收款未入系统。",
            )
        )

    return asc_metrics, risks


def make_asc_integrity_recommendation(shop: dict[str, Any], risk: dict[str, Any]) -> dict[str, Any]:
    actions = risk.get("suggested_actions") or [risk["suggested_action"]]
    owner_roles = risk.get("owner_roles") or asc_owner_roles(risk["risk_code"])
    return {
        "type": "asc_integrity_risk",
        "priority": risk["priority"],
        "score": risk["score"],
        "shop_code": shop["shop_code"],
        "shop_name": shop["shop_name"],
        "shop_type": shop["shop_type"],
        "state": shop["state"],
        "city": shop["city"],
        "risk_code": risk["risk_code"],
        "risk_category": risk["category"],
        "risk_title": risk["title"],
        "evidence": risk["evidence"],
        "suggested_action": risk["suggested_action"],
        "display_title": f"{shop['shop_name']} {risk['title']}",
        "primary_risk_title": risk["title"],
        "risk_items": risk.get("risk_items") or [],
        "suggested_actions": actions,
        "owner_roles": owner_roles,
        "inspection_key": recommendation_inspection_key("asc_integrity", shop["shop_code"], risk["risk_code"]),
    }


def build_closed_record(
    code: str,
    reason: str,
    master_by_code: dict[str, dict[str, Any]],
    metrics_by_code: dict[str, dict[str, Any]],
    recency_by_code: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    master = master_by_code.get(code, {})
    metric = metrics_by_code.get(code, {})
    recency = recency_by_code.get(code, {})
    shop_type = master.get("shop_type") or metric_type(metric)
    return {
        "shop_code": code,
        "shop_name": master.get("shop_name") or clean_text(metric.get("ShopName")),
        "shop_type": shop_type,
        "category": shop_category(shop_type),
        "state": master.get("state", ""),
        "city": master.get("city", ""),
        "state_raw": master.get("state_raw", master.get("state", "")),
        "city_raw": master.get("city_raw", master.get("city", "")),
        "address": master.get("address", ""),
        "lat": master.get("lat"),
        "lng": master.get("lng"),
        "closure_reason": reason,
        "last_order_date": recency.get("last_order_date", ""),
        "days_since_last_order": recency.get("days_since_last_order"),
        "orders_last_90d": recency.get("orders_last_90d", 0),
        "historical_total_js": int(clean_number(metric.get("Total_JS"), 0) or 0),
    }


def build_coverage_recommendations(active_shops: list[dict[str, Any]], closed_shops: list[dict[str, Any]]) -> list[dict[str, Any]]:
    active_by_city: Counter[str] = Counter()
    active_orders_by_city: Counter[str] = Counter()
    active_by_state: Counter[str] = Counter()

    for shop in active_shops:
        city = shop.get("city") or "Unknown"
        state = shop.get("state") or "Unknown"
        active_by_city[city] += 1
        active_by_state[state] += 1
        active_orders_by_city[city] += int(shop["metrics"].get("orders_last_180d") or 0)

    closed_by_city: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for shop in closed_shops:
        city = shop.get("city")
        if city:
            closed_by_city[city].append(shop)

    recommendations: list[dict[str, Any]] = []
    for city, closed in closed_by_city.items():
        active_count = active_by_city.get(city, 0)
        closed_names = [s["shop_name"] for s in closed[:4]]
        if active_count == 0:
            score = 70
            priority = "High"
            title = "城市覆盖空白风险"
            action = "区域负责人评估是否需要补设 ASC/OSRP、移动接机点或指定邻近网点承接。"
            evidence = [f"{city} 有 {len(closed)} 个关闭/历史点，当前没有 active 服务点"]
            explanation = "该城市历史上有服务需求或网点布局，但当前没有 active 服务点。"
        elif active_count == 1 and len(closed) >= 1:
            score = 35
            priority = "Medium"
            title = "城市单点覆盖风险"
            action = "区域负责人监控剩余网点负载、TAT和客户距离；必要时安排备选覆盖点。"
            evidence = [f"{city} 有 {len(closed)} 个关闭/历史点，当前只剩 1 个 active 服务点"]
            explanation = "关闭后城市只剩一个 active 点，可能造成客户触达变差或单点承压。"
        else:
            continue
        risk_items = [
            {
                "code": "coverage_gap",
                "category": "覆盖风险",
                "title": title,
                "priority": priority,
                "explanation": explanation,
                "evidence": evidence,
                "owner_roles": ["区域负责人"],
                "suggested_actions": [action],
            }
        ]

        recommendations.append(
            {
                "type": "coverage_gap",
                "priority": priority,
                "score": score,
                "city": city,
                "active_shop_count": active_count,
                "closed_shop_count": len(closed),
                "closed_shops": closed_names,
                "evidence": evidence,
                "suggested_action": action,
                "display_title": f"{city} {title}",
                "primary_risk_title": title,
                "risk_items": risk_items,
                "suggested_actions": [action],
                "owner_roles": ["区域负责人"],
                "inspection_key": recommendation_inspection_key("coverage", city, str(active_count), str(len(closed))),
            }
        )

    # State-level expansion watchlist for sparse regions with meaningful demand.
    for state, count in active_by_state.items():
        state_orders = sum(
            int(shop["metrics"].get("orders_last_180d") or 0)
            for shop in active_shops
            if (shop.get("state") or "Unknown") == state
        )
        if count <= 1 and state_orders >= 80:
            title = "州级扩展观察"
            action = "区域负责人评估新增接机点、授权网点或物流承接方案。"
            evidence = [f"{state} 当前 active 点 {count} 个，近180天处理 {state_orders} 单"]
            recommendations.append(
                {
                    "type": "expansion_watch",
                    "priority": "Medium",
                    "score": 30,
                    "state": state,
                    "active_shop_count": count,
                    "orders_last_180d": state_orders,
                    "evidence": evidence,
                    "suggested_action": action,
                    "display_title": f"{state} {title}",
                    "primary_risk_title": title,
                    "risk_items": [
                        {
                            "code": "expansion_watch",
                            "category": "覆盖风险",
                            "title": title,
                            "priority": "Medium",
                            "explanation": "区域服务需求不低，但服务点很少，可能需要卫星接机点或新增网点。",
                            "evidence": evidence,
                            "owner_roles": ["区域负责人"],
                            "suggested_actions": [action],
                        }
                    ],
                    "suggested_actions": [action],
                    "owner_roles": ["区域负责人"],
                    "inspection_key": recommendation_inspection_key("expansion", state),
                }
            )

    return sorted(recommendations, key=lambda item: item["score"], reverse=True)


def build_dataset(active_shops_file: Path) -> dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    master_df = read_shop_master(active_shops_file)
    metrics_by_code, metrics_summary = read_shop_metrics(SHOP_METRICS_PATH)
    recency_by_code, data_start, data_end = read_order_recency()

    master_by_code = {
        row["shop_code"]: row
        for row in (build_master_record(r) for _, r in master_df.iterrows())
        if row["shop_code"] and row["shop_type"] in TARGET_TYPES
    }
    master_codes = set(master_by_code)
    metric_target_codes = {
        code
        for code, shop in metrics_by_code.items()
        if metric_type(shop) in TARGET_TYPES
    }

    active_codes = sorted(master_codes - CONFIRMED_CLOSED_CODES)
    metrics_only_codes = sorted(metric_target_codes - master_codes)
    confirmed_closed_codes = sorted(CONFIRMED_CLOSED_CODES & (master_codes | metric_target_codes))
    closed_codes = sorted((set(metrics_only_codes) | set(confirmed_closed_codes)) - set(active_codes))

    active_shops: list[dict[str, Any]] = []
    recommendations: list[dict[str, Any]] = []

    for code in active_codes:
        master = master_by_code[code]
        metric = metrics_by_code.get(code, {})
        recency = recency_by_code.get(code, {})
        metrics = build_metrics_record(metric, recency)
        has_metrics = metrics_available(metrics)
        shop = {
            **master,
            "category": shop_category(master["shop_type"]),
            "status": "Active",
            "metrics": metrics,
            "metrics_available": has_metrics,
            "risk_score": 0,
            "risk_level": "Normal",
            "risk_reasons": [],
            "risk_evidence": [],
            "primary_risk_title": "",
            "operational_risk_items": [],
            "operational_suggested_actions": [],
            "operational_owner_roles": [],
        }
        append_coordinate_status(shop)

        if has_metrics:
            score, reasons, evidence = evaluate_shop_risk(shop)
            operational_view = build_operational_risk_view(shop, reasons, evidence)
            shop["risk_score"] = score
            shop["risk_level"] = priority_from_score(score)
            shop["risk_reasons"] = reasons
            shop["risk_evidence"] = evidence
            shop["primary_risk_title"] = operational_view["primary_risk_title"]
            shop["operational_risk_items"] = operational_view["risk_items"]
            shop["operational_suggested_actions"] = operational_view["suggested_actions"]
            shop["operational_owner_roles"] = operational_view["owner_roles"]
        active_shops.append(shop)

        if has_metrics:
            recommendation = make_shop_recommendation(shop, shop["risk_score"], shop["risk_reasons"], shop["risk_evidence"])
            if recommendation:
                recommendations.append(recommendation)

    asc_shops = [shop for shop in active_shops if shop["shop_type"] in ASC_TYPES and has_metric_history(shop)]
    asc_order_signals = read_asc_order_signals({shop["shop_code"] for shop in asc_shops})
    for shop in asc_shops:
        asc_metrics, asc_risks = evaluate_asc_integrity(shop, asc_shops, asc_order_signals, data_end)
        shop["asc_risk_metrics"] = asc_metrics
        shop["asc_risks"] = asc_risks
        if asc_risks:
            top_asc_score = max(int(risk.get("score") or 0) for risk in asc_risks)
            if top_asc_score > int(shop.get("risk_score") or 0):
                shop["risk_score"] = top_asc_score
                shop["risk_level"] = priority_from_score(top_asc_score)
            for risk in asc_risks:
                recommendations.append(make_asc_integrity_recommendation(shop, risk))

    closed_shops: list[dict[str, Any]] = []
    for code in closed_codes:
        if code in active_codes:
            continue
        metric_type_value = metric_type(metrics_by_code.get(code, {}))
        master_type_value = master_by_code.get(code, {}).get("shop_type")
        if (master_type_value or metric_type_value) not in TARGET_TYPES:
            continue
        if code in CONFIRMED_CLOSED_CODES:
            reason = "confirmed_closed"
        elif code in metrics_only_codes:
            reason = "historical_metric_only_closed"
        else:
            reason = "closed"
        closed_shop = build_closed_record(code, reason, master_by_code, metrics_by_code, recency_by_code)
        append_coordinate_status(closed_shop)
        closed_shops.append(closed_shop)

    coverage_recommendations = build_coverage_recommendations(active_shops, closed_shops)
    recommendations.extend(coverage_recommendations)
    recommendations = sorted(recommendations, key=lambda item: item.get("score", 0), reverse=True)

    type_counts = Counter(shop["shop_type"] for shop in active_shops)
    state_counts = Counter(shop["state"] or "Unknown" for shop in active_shops)
    city_counts = Counter(shop["city"] or "Unknown" for shop in active_shops)
    risk_counts = Counter(shop["risk_level"] for shop in active_shops)
    asc_risk_counts = Counter(
        risk["priority"]
        for shop in active_shops
        for risk in shop.get("asc_risks", [])
    )
    total_orders = sum(int(shop["metrics"]["total_js"]) for shop in active_shops)
    coordinate_issues = [
        coordinate_issue_record(shop)
        for shop in active_shops
        if shop.get("coord_status") == "invalid"
    ]
    mapped_shop_count = sum(1 for shop in active_shops if shop.get("coord_status") == "valid")
    metrics_available_shop_count = sum(1 for shop in active_shops if shop.get("metrics_available"))

    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "country": {
            "name": COUNTRY_NAME,
            "code": COUNTRY_CODE,
        },
        "map_center": {
            "lat": MAP_CENTER_LAT,
            "lng": MAP_CENTER_LNG,
            "zoom": MAP_CENTER_ZOOM,
        },
        "source_files": {
            "active_shops": str(active_shops_file),
            "shop_metrics": str(SHOP_METRICS_PATH),
            "sqlite_db": str(DB_PATH),
        },
        "assumptions": {
            "active_rule": f"{COUNTRY_NAME} v1 active map shops come from the configured shop master workbook.",
            "closed_rule": "Only metric-only historical shops and configured confirmed closed shops are treated as closed/history in v1.",
            "target_types": sorted(TARGET_TYPES),
            "excluded_types": ["ACP", "OHLRC", "VSML", "AHLRC"],
        },
        "risk_rules": TYPE_RISK_RULES,
        "summary": {
            "country": COUNTRY_NAME,
            "country_code": COUNTRY_CODE,
            "active_shop_count": len(active_shops),
            "mapped_shop_count": mapped_shop_count,
            "invalid_coord_count": len(coordinate_issues),
            "metrics_available_shop_count": metrics_available_shop_count,
            "closed_shop_count": len(closed_shops),
            "total_orders": total_orders,
            "type_counts": dict(sorted(type_counts.items())),
            "state_counts": dict(state_counts.most_common()),
            "city_counts": dict(city_counts.most_common()),
            "risk_counts": dict(sorted(risk_counts.items())),
            "asc_risk_counts": dict(sorted(asc_risk_counts.items())),
            "asc_risk_shop_count": sum(1 for shop in active_shops if shop.get("asc_risks")),
            "source_metric_total_tickets": metrics_summary.get("total_tickets"),
            "shortage_data_available": bool(metrics_summary.get("shortage_data_available", False)),
            "raw_order_date_start": data_start,
            "raw_order_date_end": data_end,
            "excel_target_shop_count": len(master_codes),
            "metric_target_shop_count": len(metric_target_codes),
            "intersection_shop_count": len(master_codes & metric_target_codes),
        },
        "active_shops": sorted(active_shops, key=lambda item: (item["shop_type"], item["state"], item["city"], item["shop_name"])),
        "closed_shops": sorted(closed_shops, key=lambda item: (item["closure_reason"], item["shop_type"], item["shop_name"])),
        "coordinate_issues": sorted(coordinate_issues, key=lambda item: (item["shop_type"], item["state"], item["city"], item["shop_code"])),
        "recommendations": recommendations,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=f"Generate network_map.json for the {COUNTRY_NAME} ASC/OSC map dashboard")
    parser.add_argument(
        "--active-shops-file",
        default=str(DEFAULT_ACTIVE_SHOPS_FILE),
        help=f"Path to the active shops workbook. Default: {DEFAULT_ACTIVE_SHOPS_FILE}",
    )
    parser.add_argument(
        "--output",
        default=str(OUTPUT_PATH),
        help="Output JSON path",
    )
    args = parser.parse_args()

    active_shops_file = Path(args.active_shops_file)
    output_path = Path(args.output)
    dataset = build_dataset(active_shops_file)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with output_path.open("w", encoding="utf-8") as f:
        json.dump(dataset, f, ensure_ascii=False, indent=2)

    summary = dataset["summary"]
    print(f"Network map data written: {output_path}")
    print(f"Active shops: {summary['active_shop_count']}")
    print(f"Mapped shops: {summary['mapped_shop_count']}")
    print(f"Invalid coordinates: {summary['invalid_coord_count']}")
    print(f"Closed/history shops: {summary['closed_shop_count']}")
    print(f"Recommendations: {len(dataset['recommendations'])}")


if __name__ == "__main__":
    main()
