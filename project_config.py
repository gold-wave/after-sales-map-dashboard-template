from __future__ import annotations

import os
from pathlib import Path


PROJECT_DIR = Path(__file__).resolve().parent


def load_env_file(path: Path | None = None) -> None:
    env_path = path or PROJECT_DIR / ".env"
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


load_env_file()


def env_text(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def env_int(name: str, default: int) -> int:
    try:
        return int(env_text(name, str(default)))
    except ValueError:
        return default


COUNTRY_NAME = env_text("COUNTRY_NAME", "Kenya")
COUNTRY_CODE = env_text("COUNTRY_CODE", "KE")
COUNTRY_SEARCH = env_text("CRM_COUNTRY_SEARCH", COUNTRY_CODE)
COUNTRY_OPTION = env_text("CRM_COUNTRY_OPTION", f"{COUNTRY_CODE}-{COUNTRY_NAME}")
TIMEZONE = env_text("TIMEZONE", "Africa/Nairobi")
ACTIVE_SHOPS_SHEET = env_text("ACTIVE_SHOPS_SHEET", "information")
ACTIVE_SHOPS_FILE = env_text("ACTIVE_SHOPS_FILE", "data/active_shops.xlsx")
MAP_CENTER_LAT = float(env_text("MAP_CENTER_LAT", "-0.0236"))
MAP_CENTER_LNG = float(env_text("MAP_CENTER_LNG", "37.9062"))
MAP_CENTER_ZOOM = env_int("MAP_CENTER_ZOOM", 6)

COORD_MIN_LAT = float(env_text("COORD_MIN_LAT", "-5"))
COORD_MAX_LAT = float(env_text("COORD_MAX_LAT", "6"))
COORD_MIN_LNG = float(env_text("COORD_MIN_LNG", "33"))
COORD_MAX_LNG = float(env_text("COORD_MAX_LNG", "42"))

CONFIRMED_CLOSED_CODES = {
    code.strip()
    for code in env_text("CONFIRMED_CLOSED_CODES", "").split(",")
    if code.strip()
}

INDONESIA_HOLIDAYS_2024_2026 = [
    "2024-01-01", "2024-02-08", "2024-02-09", "2024-02-10", "2024-03-11",
    "2024-03-12", "2024-03-29", "2024-03-31", "2024-04-08", "2024-04-09",
    "2024-04-10", "2024-04-11", "2024-04-12", "2024-04-15", "2024-05-01",
    "2024-05-09", "2024-05-10", "2024-05-23", "2024-05-24", "2024-06-01",
    "2024-06-17", "2024-06-18", "2024-07-07", "2024-08-17", "2024-09-16",
    "2024-12-25", "2024-12-26",
    "2025-01-01", "2025-01-27", "2025-01-28", "2025-01-29", "2025-03-28",
    "2025-03-29", "2025-03-31", "2025-04-01", "2025-04-02", "2025-04-03",
    "2025-04-04", "2025-04-07", "2025-04-18", "2025-04-20", "2025-05-01",
    "2025-05-12", "2025-05-13", "2025-05-29", "2025-05-30", "2025-06-01",
    "2025-06-06", "2025-06-09", "2025-06-27", "2025-08-17", "2025-09-05",
    "2025-12-25", "2025-12-26",
    "2026-01-01", "2026-01-16", "2026-01-17", "2026-02-16", "2026-02-17",
    "2026-03-19", "2026-03-20", "2026-03-21", "2026-03-23", "2026-03-24",
    "2026-03-25", "2026-03-26", "2026-03-27", "2026-04-03", "2026-04-05",
    "2026-05-01", "2026-05-14", "2026-05-15", "2026-05-27", "2026-05-28",
    "2026-05-31", "2026-06-01", "2026-06-16", "2026-08-17", "2026-08-25",
    "2026-12-25", "2026-12-26",
]
