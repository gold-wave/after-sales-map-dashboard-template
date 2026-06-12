# Reuse Checklist

Before running this template for a new country:

1. Copy `.env.example` to `.env`.
2. Fill CRM URL, login, country search, country option, country name, and timezone.
3. Prepare `data/active_shops.xlsx`.
4. Set map center and coordinate bounds.
5. Run `npm install` and `npx playwright install chromium`.
6. Run `python download_update_database.py --days 3 --status all`.
7. Review `data/network_map.json` for coordinate issues.
8. Open `network_map_dashboard.html` locally.
9. Configure Nginx and cron only after local validation.

Before publishing:

1. Remove `.env`.
2. Remove `db/`, `downloads/`, `data/archive/`, `data/network_map.json`, and `shop_metrics.json`.
3. Run `git status --ignored`.
4. Run a secret scan over tracked files.
