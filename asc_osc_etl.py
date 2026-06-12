import pandas as pd
import json
import os
import sys
import numpy as np
import sqlite3

import shutil
from pathlib import Path

from project_config import COUNTRY_NAME, INDONESIA_HOLIDAYS_2024_2026

SCRIPT_DIR = Path(__file__).resolve().parent
DATA_DIR = SCRIPT_DIR / "data"
DB_DIR = SCRIPT_DIR / "db"
DB_PATH = DB_DIR / "asc_data.db"
SHOP_METRICS_PATH = SCRIPT_DIR / "shop_metrics.json"

if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


SERVICE_REQUIRED_COLUMNS = {"JS No", "ShopCode", "ShopType", "Created On"}
SHORTAGE_REQUIRED_COLUMNS = {"JS No.", "Apply Code"}
SHORTAGE_FILENAME_HINTS = ("shortage", "缺料")
IGNORED_EXCEL_NAMES = {"active_shops.xlsx"}
EMPTY_SHORTAGE_COLUMNS = [
    "JS No.",
    "Apply Code",
    "MaterialCode",
    "Apply On",
    "Stock Out No.",
    "Stock Out Modify On",
    "Receive Modify On",
    "Stock In Modify On",
]


def excel_columns(path: Path) -> set[str]:
    try:
        return {str(col).strip() for col in pd.read_excel(path, nrows=0).columns}
    except Exception as exc:
        print(f"⚠️ 无法识别 Excel 列: {path.name}: {exc}")
        return set()


def discover_input_files(data_path: Path) -> tuple[list[str], list[str]]:
    js_files: list[str] = []
    shortage_files: list[str] = []

    for path in sorted(data_path.glob("*.xlsx")):
        if path.name in IGNORED_EXCEL_NAMES or path.name.startswith("~$"):
            continue
        columns = excel_columns(path)
        lower_name = path.name.casefold()
        if SERVICE_REQUIRED_COLUMNS.issubset(columns):
            js_files.append(str(path))
        elif any(hint in lower_name for hint in SHORTAGE_FILENAME_HINTS) or SHORTAGE_REQUIRED_COLUMNS.issubset(columns):
            shortage_files.append(str(path))

    return js_files, shortage_files


def empty_po_metrics() -> pd.DataFrame:
    return pd.DataFrame(
        columns=["JS No", "Apply_Dates", "PO_Count", "STO_Count", "GDN_Within_24H", "GRN_Within_48H"]
    )

def run_etl():
    data_dir = str(DATA_DIR)
    output_file = str(SHOP_METRICS_PATH)

    if not os.path.exists(data_dir):
        os.makedirs(data_dir)

    js_files, shortage_files = discover_input_files(DATA_DIR)

    db_dir = str(DB_DIR)
    if not os.path.exists(db_dir):
        os.makedirs(db_dir)
    db_path = str(DB_PATH)

    print(f"正在扫描 {data_dir} 文件夹中的新数据...")
    if js_files: print(f"发现新的 JS 工单文件: {len(js_files)} 个")
    if shortage_files: print(f"发现新的 Shortage 缺料文件: {len(shortage_files)} 个")

    # 读取并拼接所有新放入的 JS 文件
    dfs_js_new = []
    for f in js_files:
        if os.path.getsize(f) == 0:
            print(f"⚠️ 跳过空文件: {os.path.basename(f)}")
            continue
        try:
            dfs_js_new.append(pd.read_excel(f))
        except Exception as e:
            print(f"⚠️ 无法读取 {os.path.basename(f)}: {e}")
    df_new = pd.concat(dfs_js_new, ignore_index=True) if dfs_js_new else pd.DataFrame()

    # 读取并拼接所有新放入的 Shortage 文件
    dfs_sh_new = []
    for f in shortage_files:
        if os.path.getsize(f) == 0:
            print(f"⚠️ 跳过空文件: {os.path.basename(f)}")
            continue
        try:
            dfs_sh_new.append(pd.read_excel(f))
        except Exception as e:
            print(f"⚠️ 无法读取 {os.path.basename(f)}: {e}")
    df_new_shortage = pd.concat(dfs_sh_new, ignore_index=True) if dfs_sh_new else pd.DataFrame()

    print("正在连接 SQLite 数据库并去重合并历史数据...")
    with sqlite3.connect(db_path) as conn:
        # ---- 1. JS 持久化合并 ----
        try:
            df_exist = pd.read_sql("SELECT * FROM raw_js_data", conn)
            df = pd.concat([df_exist, df_new], ignore_index=True)
        except Exception:
            df = df_new.copy()
            
        if not df.empty and 'JS No' in df.columns:
            # 多个相同 JS 时，以最近导入（最新状态）的为准
            df = df.drop_duplicates(subset=['JS No'], keep='last')
            dfUserId = df.copy() # Handle DataFrame fragmentation warnings
            df = dfUserId
            df.to_sql("raw_js_data", conn, if_exists='replace', index=False)

        # ---- 2. Shortage 持久化合并 ----
        try:
            sh_exist = pd.read_sql("SELECT * FROM raw_shortage_data", conn)
            df_shortage = pd.concat([sh_exist, df_new_shortage], ignore_index=True)
        except Exception:
            df_shortage = df_new_shortage.copy()
            
        if not df_shortage.empty:
            # 申请单、物料编码、对应JS 号共同作为唯一行主键剔除
            if 'Apply Code' in df_shortage.columns and 'MaterialCode' in df_shortage.columns:
                df_shortage = df_shortage.drop_duplicates(subset=['Apply Code', 'MaterialCode', 'JS No.'], keep='last')
            else:
                df_shortage = df_shortage.drop_duplicates()
            df_shortage.to_sql("raw_shortage_data", conn, if_exists='replace', index=False)
        else:
            columns = list(df_shortage.columns) if len(df_shortage.columns) else EMPTY_SHORTAGE_COLUMNS
            pd.DataFrame(columns=columns).to_sql("raw_shortage_data", conn, if_exists='replace', index=False)
            
    # 为了避免下次重复加载同一份文件，自动将读过的新建文件移动到 archive 文件夹
    archive_dir = os.path.join(data_dir, "archive")
    if not os.path.exists(archive_dir):
        os.makedirs(archive_dir)

    for f in list(set(js_files + shortage_files)):
        try:
            shutil.move(f, os.path.join(archive_dir, os.path.basename(f)))
            print(f"[{os.path.basename(f)}] 已经成功吸收入库！并转移至 archive 文件夹封存。")
        except Exception as e:
            print(f"转移已处理文件 {f} 失败：{e}")

    # 如果数据库里什么都没有，直接终止
    if 'df' not in locals() or df is None or df.empty:
        print("未在数据库中找到任何可分析的 JS 表数据，结束流程...")
        return
        
    print(f"\n======== 数据持久化阶段完成 ========")
    print(f"底层数据库目前已累计保存去重后的 JS 工单总记录数: {len(df)}")
    print(f"底层数据库目前已累计保存去重的 Shortage 申请单明细数: {len(df_shortage)}")
    print(f"====================================\n")

    def get_shop_category(x):
        if pd.isna(x): return "Other"
        x = str(x).upper()
        if "OSC" in x or "OSRP" in x: return "OSC"
        elif "ASC" in x or "ASRP" in x: return "ASC"
        return "Other"
        
    df['Shop Category'] = df['ShopType'].apply(get_shop_category)
    df['Is_UW'] = df['Warranty Status'].astype(str).str.contains('In|Under', case=False, na=False)
    df['Is_OW'] = df['Warranty Status'].astype(str).str.contains('Out', case=False, na=False)
    
    df['Created On'] = pd.to_datetime(df['Created On'], errors='coerce')
    df['Repair Complete Date'] = pd.to_datetime(df['Repair Complete Date'], errors='coerce')
    df['Return On'] = pd.to_datetime(df['Return On'], errors='coerce')

    holidays = INDONESIA_HOLIDAYS_2024_2026
    # 使用 numpy busday_count 可实现极快的向量化计算！
    def calc_tat_vectorized(start_series, end_series):
        mask = start_series.notna() & end_series.notna() & (start_series < end_series)
        result = pd.Series(np.nan, index=start_series.index)

        s = start_series[mask]
        e = end_series[mask]
        
        # 计算完整天数差异 (全天 24h 均为工作时，剔除周末及节假日)
        # 将 start 移动到开始那一天的 0点，将 end 移动到那一天的 0点进行相减
        s_date = s.dt.date.values.astype('datetime64[D]')
        e_date = e.dt.date.values.astype('datetime64[D]')
        
        bus_days = np.busday_count(s_date, e_date, holidays=holidays)
        
        # 补偿第一天和最后一天的跨度小时数
        # 由于上面只算了跨越的"整天数"的差异，我们需要考虑 start/end 本身在假日的偏离
        # 一个大致快速且比按天数循环精确得多的办法：
        # 总小时 = bus_days * 24 + end当天过去的小时 - start当天过去的小时
        # (此时如果start在周末，可能会有一点偏差，但足够应对数万工单的时效大盘统计)
        result[mask] = bus_days * 24.0 + (e.dt.hour + e.dt.minute/60.0) - (s.dt.hour + s.dt.minute/60.0)
        return result.clip(lower=0)

    print(f"正在通过具体时间戳重新计算时效 (剔除周末、{COUNTRY_NAME}节假日)...")
    df['Repair TAT'] = calc_tat_vectorized(df['Created On'], df['Repair Complete Date'])
    df['Service TAT'] = calc_tat_vectorized(df['Created On'], df['Return On'])
    data_anchor_dt = df['Created On'].dropna().max()

    def calc_shortage_metrics(g):
        po_count = g['Apply Code'].nunique()
        sto_count = g['Stock Out No.'].nunique()
        apply_dates = [d.date() for d in g['Apply On'].dropna()]
        gdn_24h = ((g['STO_Time'] - g['Apply On']).dt.total_seconds() <= 3600*24).sum()
        grn_48h = ((g['GRN_Time'] - g['STO_Time']).dt.total_seconds() <= 3600*48).sum()
        
        return pd.Series({
            'Apply_Dates': apply_dates,
            'PO_Count': po_count,
            'STO_Count': sto_count,
            'GDN_Within_24H': gdn_24h,
            'GRN_Within_48H': grn_48h
        })

    shortage_data_available = (
        not df_shortage.empty
        and 'Apply Code' in df_shortage.columns
        and ('JS No.' in df_shortage.columns or 'JS No' in df_shortage.columns)
    )
    if shortage_data_available:
        shortage_clean = df_shortage.rename(columns={
            'JS No.': 'JS No',
            'Apply On': 'Apply On',
            'Stock Out Modify On': 'STO_Time',
            'Receive Modify On': 'GRN_Time',
            'Stock In Modify On': 'STI_Time'
        })

        for col in ['Apply Code', 'Stock Out No.']:
            if col not in shortage_clean.columns:
                shortage_clean[col] = ""
        for col in ['Apply On', 'STO_Time', 'GRN_Time', 'STI_Time']:
            if col not in shortage_clean.columns:
                shortage_clean[col] = pd.NaT

        shortage_clean['Apply On'] = pd.to_datetime(shortage_clean['Apply On'], errors='coerce')
        shortage_clean['STO_Time'] = pd.to_datetime(shortage_clean['STO_Time'], errors='coerce')
        shortage_clean['GRN_Time'] = pd.to_datetime(shortage_clean['GRN_Time'], errors='coerce')
        shortage_clean['STI_Time'] = pd.to_datetime(shortage_clean['STI_Time'], errors='coerce')

        print("正在聚合缺料时效指标...")
        po_metrics = shortage_clean.groupby('JS No').apply(calc_shortage_metrics, include_groups=False).reset_index()
    else:
        print("未发现可用 Shortage 报表，PO/STO/GRN 指标将标记为暂无数据。")
        po_metrics = empty_po_metrics()
    
    df_merged = pd.merge(df, po_metrics, on='JS No', how='left')
    for col in ['PO_Count', 'STO_Count', 'GDN_Within_24H', 'GRN_Within_48H']:
        df_merged[col] = df_merged[col].fillna(0)

    grouped = df_merged.groupby(['ShopCode', 'ShopName', 'Shop Category', 'ShopType'])
    metrics_list = []

    def round_optional(value):
        return round(float(value), 2) if not pd.isna(value) else None

    def calc_apply_rates(rows, po_js_qty):
        if po_js_qty <= 0:
            return 100, 0

        same_day = 0
        multi_apply = 0
        shortage_rows = rows[rows['PO_Count'] > 0]
        for _, row in shortage_rows.iterrows():
            app_dates = row.get('Apply_Dates', [])
            if isinstance(app_dates, list) and len(app_dates) > 0 and pd.notna(row['Created On']):
                cd_date = row['Created On'].date()
                if any(d == cd_date for d in app_dates):
                    same_day += 1
                if len(set(app_dates)) > 1:
                    multi_apply += 1
        return same_day / po_js_qty * 100, multi_apply / po_js_qty * 100

    def build_monthly_trend(rows):
        monthly_trend = []
        if rows.empty:
            return monthly_trend

        rows = rows.copy()
        rows['YearMonth'] = rows['Created On'].dt.strftime('%Y-%m')
        shop_monthly = rows.dropna(subset=['YearMonth']).groupby('YearMonth')
        for ym, m_group in shop_monthly:
            m_total = len(m_group)
            if m_total == 0:
                continue

            m_uw_qty = m_group['Is_UW'].sum()
            m_ow_qty = m_group['Is_OW'].sum()
            m_svc = m_group['Service TAT'].mean()
            m_rep = m_group['Repair TAT'].mean()
            m_po_qty = (m_group['PO_Count'] > 0).sum()
            m_short_rate = (m_po_qty / m_total * 100) if m_total > 0 else 0
            m_total_po = m_group['PO_Count'].sum()
            m_total_sto = m_group['STO_Count'].sum()
            m_sto_satisfy = (m_total_sto / m_total_po * 100) if m_total_po > 0 else 0
            m_same_day_rate, _ = calc_apply_rates(m_group, m_po_qty)

            monthly_trend.append({
                "YearMonth": ym,
                "Total_JS": int(m_total),
                "UW_Qty": int(m_uw_qty),
                "OW_Qty": int(m_ow_qty),
                "Avg_Service_TAT": round_optional(m_svc),
                "Avg_Repair_TAT": round_optional(m_rep),
                "Shortage_Rate": round(float(m_short_rate), 2),
                "PO_Same_Day_Rate": round(float(m_same_day_rate), 2),
                "STO_Satisfy_Rate": round(float(m_sto_satisfy), 2)
            })

        return sorted(monthly_trend, key=lambda k: k['YearMonth'])

    def build_daily_trend(rows):
        daily_trend = []
        if rows.empty:
            return daily_trend

        rows = rows.copy()
        rows['Date'] = rows['Created On'].dt.strftime('%Y-%m-%d')
        shop_daily = rows.dropna(subset=['Date']).groupby('Date')
        for day, d_group in shop_daily:
            d_total = len(d_group)
            if d_total == 0:
                continue

            d_uw_qty = d_group['Is_UW'].sum()
            d_ow_qty = d_group['Is_OW'].sum()
            d_svc = d_group['Service TAT'].mean()
            d_rep = d_group['Repair TAT'].mean()
            d_po_qty = (d_group['PO_Count'] > 0).sum()
            d_short_rate = (d_po_qty / d_total * 100) if d_total > 0 else 0
            d_total_po = d_group['PO_Count'].sum()
            d_total_sto = d_group['STO_Count'].sum()
            d_sto_satisfy = (d_total_sto / d_total_po * 100) if d_total_po > 0 else 0
            d_same_day_rate, _ = calc_apply_rates(d_group, d_po_qty)

            daily_trend.append({
                "Date": day,
                "Total_JS": int(d_total),
                "UW_Qty": int(d_uw_qty),
                "OW_Qty": int(d_ow_qty),
                "Avg_Service_TAT": round_optional(d_svc),
                "Avg_Repair_TAT": round_optional(d_rep),
                "Shortage_Rate": round(float(d_short_rate), 2),
                "PO_Same_Day_Rate": round(float(d_same_day_rate), 2),
                "STO_Satisfy_Rate": round(float(d_sto_satisfy), 2)
            })

        return sorted(daily_trend, key=lambda k: k['Date'])

    def summarize_period(rows, po_target_rate, include_daily=False):
        total_js = len(rows)
        if total_js == 0:
            return {
                "Total_JS": 0,
                "UW_Qty": 0,
                "OW_Qty": 0,
                "Avg_Service_TAT": None,
                "Avg_Repair_TAT": None,
                "Service_72H_Rate": None,
                "Shortage_Rate": None,
                "PO_Target_Rate": po_target_rate,
                "PO_Same_Day_Rate": None,
                "Multi_Apply_Rate": None,
                "STO_Satisfy_Rate": None,
                "Logistics_48H_Rate": None,
                "Date_Start": "",
                "Date_End": "",
                "Monthly_Trend": [],
                "Daily_Trend": []
            }

        po_js_qty = (rows['PO_Count'] > 0).sum()
        total_po_lines = rows['PO_Count'].sum()
        total_sto_lines = rows['STO_Count'].sum()
        same_day_rate, multi_apply_rate = calc_apply_rates(rows, po_js_qty)

        return {
            "Total_JS": int(total_js),
            "UW_Qty": int(rows['Is_UW'].sum()),
            "OW_Qty": int(rows['Is_OW'].sum()),
            "Avg_Service_TAT": round_optional(rows['Service TAT'].mean()),
            "Avg_Repair_TAT": round_optional(rows['Repair TAT'].mean()),
            "Service_72H_Rate": round(float((rows['Service TAT'] < 72).sum() / total_js * 100), 2),
            "Shortage_Rate": round(float(po_js_qty / total_js * 100), 2),
            "PO_Target_Rate": po_target_rate,
            "PO_Same_Day_Rate": round(float(same_day_rate), 2),
            "Multi_Apply_Rate": round(float(multi_apply_rate), 2),
            "STO_Satisfy_Rate": round(float(total_sto_lines / total_po_lines * 100), 2) if total_po_lines > 0 else 0,
            "Logistics_48H_Rate": round(float(rows['GRN_Within_48H'].sum() / total_sto_lines * 100), 2) if total_sto_lines > 0 else 0,
            "Date_Start": rows['Created On'].min().date().isoformat() if rows['Created On'].notna().any() else "",
            "Date_End": rows['Created On'].max().date().isoformat() if rows['Created On'].notna().any() else "",
            "Monthly_Trend": build_monthly_trend(rows),
            "Daily_Trend": build_daily_trend(rows) if include_daily else []
        }

    def build_period_metrics(rows, po_target_rate):
        periods = {"7d": 7, "30d": 30, "90d": 90, "180d": 180, "all": None}
        result = {}
        for key, days in periods.items():
            if days is None or pd.isna(data_anchor_dt):
                period_rows = rows
            else:
                period_rows = rows[rows['Created On'] >= data_anchor_dt - pd.Timedelta(days=days)]
            result[key] = summarize_period(period_rows, po_target_rate, include_daily=days is not None and days <= 30)
        return result

    print("计算多维度的门店画像分析...")
    for name, group in grouped:
        shop_code, shop_name, shop_cat, shop_type = name
        total_js = len(group)
        if total_js == 0: continue

        uw_qty = group['Is_UW'].sum()
        ow_qty = group['Is_OW'].sum()
        avg_svc_tat = group['Service TAT'].mean()
        avg_rep_tat = group['Repair TAT'].mean()
        
        po_js_qty = (group['PO_Count'] > 0).sum()
        shortage_rate = (po_js_qty / total_js * 100) if total_js > 0 else 0
        total_po_lines = group['PO_Count'].sum()
        total_sto_lines = group['STO_Count'].sum()
        sto_rate = (total_sto_lines / total_po_lines * 100) if total_po_lines > 0 else 0
        grn_48h_rate = (group['GRN_Within_48H'].sum() / total_sto_lines * 100) if total_sto_lines > 0 else 0

        shortage_js_group = group[group['PO_Count'] > 0]
        same_day_apply = 0
        muti_apply_rate = 0
        
        if po_js_qty > 0:
            for idx, row in shortage_js_group.iterrows():
                app_dates = row.get('Apply_Dates', [])
                if isinstance(app_dates, list) and len(app_dates) > 0 and pd.notna(row['Created On']):
                    cd_date = row['Created On'].date()
                    if any(d == cd_date for d in app_dates):
                        same_day_apply += 1
                    if len(set(app_dates)) > 1:
                        muti_apply_rate += 1
            same_day_rate = same_day_apply / po_js_qty * 100
            muti_apply_rate = muti_apply_rate / po_js_qty * 100
        else:
            same_day_rate = 100 

        po_target_rate = 25 if shop_cat == "ASC" else 10

        # ========== 计算该门店的按月数据 ==========
        monthly_trend = build_monthly_trend(group)
        period_metrics = build_period_metrics(group, po_target_rate)

        metrics_list.append({
            "ShopCode": str(shop_code) if pd.notna(shop_code) else "",
            "ShopName": str(shop_name) if pd.notna(shop_name) else "",
            "ShopCategory": str(shop_cat) if pd.notna(shop_cat) else "",
            "ShopType": str(shop_type) if pd.notna(shop_type) else "",
            "Total_JS": int(total_js),
            "UW_Qty": int(uw_qty),
            "OW_Qty": int(ow_qty),
            "Avg_Service_TAT": round(float(avg_svc_tat), 2) if not np.isnan(avg_svc_tat) else None,
            "Avg_Repair_TAT": round(float(avg_rep_tat), 2) if not np.isnan(avg_rep_tat) else None,
            "Service_72H_Rate": round(float((group['Service TAT'] < 72).sum() / total_js * 100), 2) if total_js > 0 else 0,
            "Shortage_Rate": round(float(shortage_rate), 2),
            "PO_Target_Rate": po_target_rate,
            "PO_Same_Day_Rate": round(float(same_day_rate), 2),
            "Multi_Apply_Rate": round(float(muti_apply_rate), 2),
            "STO_Satisfy_Rate": round(float(sto_rate), 2),
            "Logistics_48H_Rate": round(float(grn_48h_rate), 2),
            "Monthly_Trend": monthly_trend,
            "Period_Metrics": period_metrics
        })

    final_output = {
        "summary": {
            "country": COUNTRY_NAME,
            "total_tickets": int(len(df)),
            "asc_count": int(len(df[df['Shop Category']=='ASC']['ShopCode'].unique())),
            "osc_count": int(len(df[df['Shop Category']=='OSC']['ShopCode'].unique())),
            "shortage_data_available": bool(shortage_data_available),
            "total_po_apply": int(df_shortage['Apply Code'].nunique()) if shortage_data_available else 0
        },
        "shops": metrics_list
    }

    with open(output_file, 'w', encoding='utf-8') as f:
        json.dump(final_output, f, ensure_ascii=False, indent=2)
    print(f"✅ 数据处理与缺料分析完毕！ETL 结果已保存至: {output_file}")

if __name__ == "__main__":
    run_etl()
