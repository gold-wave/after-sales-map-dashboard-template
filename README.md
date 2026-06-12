# After-Sales Map Dashboard Template

A reusable after-sales operations dashboard template for country-level ASC / OSC / OSRP network management.

This repository is a **clean architecture shell**. It keeps the automation, ETL, risk-scoring, and static dashboard code, but does **not** include real CRM credentials, databases, downloaded reports, customer records, or production JSON exports.

## What It Does

The project turns after-sales CRM reports into a map-based operations dashboard:

```text
CRM Service Report / optional Shortage Report
-> automated download
-> Excel cleanup
-> SQLite deduplication
-> metric calculation
-> risk rule evaluation
-> shop_metrics.json + data/network_map.json
-> static HTML dashboard
```

Main outputs:

- `shop_metrics.json`: aggregated shop-level KPI metrics.
- `data/network_map.json`: active shops, closed/history shops, risk recommendations, map metadata, and coordinate issue lists.
- `network_map_dashboard.html`: map diagnosis dashboard.
- `asc_osc_dashboard.html`: KPI dashboard.

## What Is Not Included

For safety and reusability, this template intentionally excludes:

- `.env` with real credentials.
- SQLite databases under `db/`.
- CRM-downloaded Excel files under `downloads/` or `data/archive/`.
- Generated production JSON such as `shop_metrics.json` and `data/network_map.json`.
- Customer-level details such as names, phone numbers, IMEI, SN, JS numbers, and order-level raw records.
- `node_modules/`, logs, screenshots, local cache, and Playwright reports.

## Main Files

- `crm-download.spec.js`: Playwright CRM report downloader. Reads all sensitive values from environment variables.
- `ASC-data-auto_download.py`: Python wrapper around the CRM download flow.
- `download_update_database.py`: orchestrates download + database update + JSON regeneration.
- `asc_osc_etl.py`: reads source reports, deduplicates into SQLite, and generates `shop_metrics.json`.
- `generate_network_map.py`: combines shop master data and metrics into `data/network_map.json`.
- `project_config.py`: country configuration loaded from `.env` / environment variables.
- `network_map_dashboard.html`: static map dashboard.
- `asc_osc_dashboard.html`: static KPI dashboard.
- `server_daily_update.sh`: Linux cron entrypoint.

## Requirements

- Python 3.10+
- Node.js / npm
- Playwright Chromium

Install:

```bash
pip install pandas openpyxl numpy
npm install
npx playwright install chromium
```

## Configuration

Copy the example file and fill values locally:

```bash
cp .env.example .env
```

Never commit `.env`.

Example:

```bash
CRM_LOGIN_URL="https://your-crm.example.com/#/dashboard"
CRM_LOGIN_ID=
CRM_LOGIN_PASSWORD=
CRM_COUNTRY_SEARCH="KE"
CRM_COUNTRY_OPTION="KE-Kenya"
COUNTRY_NAME="Kenya"
COUNTRY_CODE="KE"
TIMEZONE="Africa/Nairobi"
ACTIVE_SHOPS_FILE="data/active_shops.xlsx"
ACTIVE_SHOPS_SHEET="information"
ASC_DOWNLOAD_DAYS="3"
ASC_DOWNLOAD_STATUS="all"
MAP_CENTER_LAT="-0.0236"
MAP_CENTER_LNG="37.9062"
MAP_CENTER_ZOOM="6"
COORD_MIN_LAT="-5"
COORD_MAX_LAT="6"
COORD_MIN_LNG="33"
COORD_MAX_LNG="42"
```

## Shop Master Data

Place your active shop master workbook at:

```text
data/active_shops.xlsx
```

Recommended sheet name:

```text
information
```

Typical columns:

- shop code
- shop name
- shop type
- state / province
- city
- address
- latitude
- longitude
- active status
- open date
- service level

Column names can vary, but the ETL/mapping code may need adjustment for your CRM export format.

## Local Usage

Run a full update:

```bash
python run_workflow.py
```

Run without downloading, using existing local generated JSON:

```bash
python run_workflow.py --skip-download
```

Download/update only:

```bash
python download_update_database.py --days 3 --status all
```

Regenerate map JSON only:

```bash
python generate_network_map.py
```

Open locally:

```text
http://localhost:8080/network_map_dashboard.html
```

## Server Deployment

Suggested server layout:

```text
/opt/after-sales-map-dashboard
```

Nginx example:

```nginx
location /after-sales/ {
    alias /opt/after-sales-map-dashboard/;
    index network_map_dashboard.html;
    try_files $uri $uri/ /after-sales/network_map_dashboard.html;
}
```

Cron example:

```cron
TZ=Africa/Nairobi
0 22 * * * cd /opt/after-sales-map-dashboard && ./server_daily_update.sh >> logs/daily_update.log 2>&1
```

## Data Safety Rules

Before publishing or sharing:

1. Delete `.env`.
2. Delete `db/*.db`, `db/*.sqlite`, `db/*.sqlite3`.
3. Delete `downloads/`.
4. Delete `data/archive/`.
5. Delete generated `shop_metrics.json`.
6. Delete generated `data/network_map.json`.
7. Delete generated Excel/CSV/PDF/log files.
8. Run `git status --ignored` and confirm only code/templates are tracked.

## GitHub Reuse Flow

For a new country:

1. Clone this repository.
2. Copy `.env.example` to `.env`.
3. Set country-specific CRM and map variables.
4. Add `data/active_shops.xlsx`.
5. Run `python run_workflow.py` or `python download_update_database.py`.
6. Check coordinate issues in `data/network_map.json`.
7. Deploy the static dashboard through Nginx.

## Notes

This template is intentionally generic. The CRM selectors and exported Excel columns may need adjustment for another CRM system or another export layout.
