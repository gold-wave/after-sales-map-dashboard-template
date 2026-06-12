"""
CRM 数据自动下载工具 / CRM Auto Downloader (Standalone)

用法 / Usage:
  python ASC-data-auto_download.py                          # 交互式菜单
  python ASC-data-auto_download.py --days 14                # 快速：下载近14天
  python ASC-data-auto_download.py --preset today           # 快速：今天的数据
  python ASC-data-auto_download.py --silent                 # 仅打印下载的最新文件绝对路径（供其它程序调用）
"""

import os
import sys
import glob
import shutil
import json
import subprocess
import argparse
from datetime import datetime

from project_config import COUNTRY_NAME, load_env_file

# ========== 修复 Windows 控制台编码 ==========
if sys.platform == "win32":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PROJECT_DIR = os.path.dirname(os.path.abspath(__file__))
DOWNLOAD_DIR = os.path.join(PROJECT_DIR, "downloads")
DATA_DIR = os.path.join(PROJECT_DIR, "data")
DATA_FILE = os.path.join(DATA_DIR, "latest.xlsx")
META_FILE = os.path.join(DATA_DIR, "meta.json")
DOWNLOAD_STATUS_FILE = os.path.join(DOWNLOAD_DIR, "crm_download_status.json")


class NoDataForSelection(RuntimeError):
    """CRM search succeeded, but the selected range returned zero rows."""


class ExportFailed(RuntimeError):
    """CRM had rows to export, but no downloadable file was produced."""

SHOPS = {
    "1": {"code": "",           "alias": f"{COUNTRY_NAME}-all-shops", "name": f"{COUNTRY_NAME} all shops", "filter": ""},
    "2": {"code": "",           "alias": f"{COUNTRY_NAME}-Carlcare",  "name": "All Carlcare shops",       "filter": "Carlcare"},
    "3": {"code": "",           "alias": f"{COUNTRY_NAME}-ASC",       "name": "All ASC shops",            "filter": "ASC"},
    "4": {"code": "#DYN_OSRP#",  "alias": f"{COUNTRY_NAME}-OSRP",      "name": "All OSRP shops",           "filter": "OSRP"}
}

STATUS_PRESETS = {
    "unfinished": "未完结订单 (不含 Return/Cancelled)",
    "all":        "全部状态",
    "completed":  "仅已完成 (Return)",
    "cancelled":  "仅已取消 (Cancelled)",
}

WARRANTY_OPTIONS = {
    "": "不限 (全部)",
    "Under Warranty": "保内 (Under Warranty)",
    "Out Warranty": "保外 (Out Warranty)",
}

SHORTAGE_OPTIONS = {
    "": "不限 (全部)",
    "Yes": "缺料 (Yes)",
    "No": "不缺料 (No)",
}

TIME_PRESETS = {
    "today":  {"days": 1,  "label": "今天"},
    "3days":  {"days": 3,  "label": "近3天"},
    "week":   {"days": 7,  "label": "近7天"},
    "2weeks": {"days": 14, "label": "近14天"},
    "month":  {"days": 30, "label": "近30天"},
    "quarter":{"days": 90, "label": "近3个月"},
}

def pick_one(title, options, default_key=None):
    """通用单选菜单"""
    keys = list(options.keys())
    print(f"\n{'─' * 45}")
    print(f"  {title}")
    print(f"{'─' * 45}")
    for i, k in enumerate(keys, 1):
        marker = " ← 默认" if k == default_key else ""
        if isinstance(options[k], dict):
            label = options[k].get("name", options[k].get("label", k))
        else:
            label = options[k]
        print(f"  {i}. {label}{marker}")
    
    while True:
        prompt = f"  请选择 [1-{len(keys)}]"
        if default_key is not None:
            default_idx = keys.index(default_key) + 1
            prompt += f" (回车={default_idx})"
        prompt += ": "
        
        raw = input(prompt).strip()
        if not raw and default_key is not None:
            return default_key
        try:
            idx = int(raw)
            if 1 <= idx <= len(keys):
                return keys[idx - 1]
        except ValueError:
            pass
        print("  ⚠️ 输入无效，请重新选择")

def interactive_menu():
    """交互式菜单，返回环境变量 dict"""
    print("\n" + "=" * 55)
    print("  📥 CRM 数据快速下载器 / Quick Downloader")
    print("=" * 55)
    env = {}

    time_opts = {k: v["label"] for k, v in TIME_PRESETS.items()}
    time_opts["custom"] = "自定义天数"
    time_choice = pick_one("📅 选择时间范围", time_opts, default_key="week")
    
    if time_choice == "custom":
        while True:
            raw = input("  请输入天数: ").strip()
            try:
                days = int(raw)
                if days > 0:
                    break
            except ValueError:
                pass
            print("  ⚠️ 请输入正整数")
    else:
        days = TIME_PRESETS[time_choice]["days"]
    env["DL_DAYS"] = str(days)

    shop_opts = {}
    for k, v in SHOPS.items():
        shop_opts[k] = v["name"]
    shop_opts["99"] = "🔍 搜索特定门店 (手动输入关键词如 'Wote')"
    shop_choice = pick_one("🏪 选择店铺或分类", shop_opts, default_key="1")
    
    if shop_choice == "99":
        while True:
            custom_shop = input("  ✏️ 请输入要搜索的店铺关键字: ").strip()
            if custom_shop:
                env["DL_SHOP_CODE"] = custom_shop
                env["DL_SHOP_ALIAS"] = custom_shop
                env["DL_SHOP_FILTER"] = ""
                break
    else:
        shop = SHOPS[shop_choice]
        env["DL_SHOP_CODE"] = shop["code"]
        env["DL_SHOP_ALIAS"] = shop["alias"]
        env["DL_SHOP_FILTER"] = shop.get("filter", "")

    status_choice = pick_one("📄 选择订单状态", STATUS_PRESETS, default_key="unfinished")
    env["DL_STATUS_PRESET"] = status_choice
    alias_map = {"unfinished": "未完结订单", "all": "全部状态", "completed": "已完成", "cancelled": "已取消"}
    env["DL_STATUS_ALIAS"] = alias_map.get(status_choice, status_choice)

    warranty_choice = pick_one("🛡️ 保修状态", WARRANTY_OPTIONS, default_key="")
    env["DL_WARRANTY"] = warranty_choice

    shortage_choice = pick_one("📦 缺料筛选", SHORTAGE_OPTIONS, default_key="")
    env["DL_SHORTAGE"] = shortage_choice

    print(f"\n{'═' * 55}")
    print("  📋 下载配置确认:")
    print(f"{'─' * 55}")
    print(f"  时间范围:  近 {env['DL_DAYS']} 天")
    print(f"  店铺:      {env['DL_SHOP_ALIAS']}")
    print(f"  订单状态:  {env['DL_STATUS_ALIAS']}")
    print(f"  保修状态:  {WARRANTY_OPTIONS.get(env['DL_WARRANTY'], env['DL_WARRANTY'])}")
    print(f"  缺料筛选:  {SHORTAGE_OPTIONS.get(env['DL_SHORTAGE'], env['DL_SHORTAGE'])}")
    print(f"{'═' * 55}")
    
    confirm = input("\n  确认开始下载？[Y/n]: ").strip().lower()
    if confirm in ('n', 'no'):
        print("  ❌ 已取消")
        sys.exit(0)

    return env

def quick_env(args):
    """从命令行参数构建环境变量"""
    env = {}
    if args.preset:
        p = TIME_PRESETS.get(args.preset)
        if not p:
            print(f"❌ 未知预设: {args.preset}")
            sys.exit(1)
        env["DL_DAYS"] = str(p["days"])
    if args.days:
        env["DL_DAYS"] = str(args.days)
    if args.all_shops:
        env["DL_SHOP_CODE"] = ""
        env["DL_SHOP_ALIAS"] = f"{COUNTRY_NAME}-all-shops"
        env["DL_SHOP_FILTER"] = ""
    elif args.shop:
        if args.shop in SHOPS:
            shop = SHOPS[args.shop]
            env["DL_SHOP_CODE"] = shop["code"]
            env["DL_SHOP_ALIAS"] = shop["alias"]
            env["DL_SHOP_FILTER"] = shop.get("filter", "")
        else:
            env["DL_SHOP_CODE"] = args.shop
            env["DL_SHOP_ALIAS"] = args.shop
            env["DL_SHOP_FILTER"] = ""
    if args.status:
        env["DL_STATUS_PRESET"] = args.status
        alias_map = {"unfinished": "未完结订单", "all": "全部状态", "completed": "已完成", "cancelled": "已取消"}
        env["DL_STATUS_ALIAS"] = alias_map.get(args.status, args.status)
    if args.warranty == "in":
        env["DL_WARRANTY"] = "Under Warranty"
    elif args.warranty == "out":
        env["DL_WARRANTY"] = "Out Warranty"
    if args.shortage == "yes":
        env["DL_SHORTAGE"] = "Yes"
    elif args.shortage == "no":
        env["DL_SHORTAGE"] = "No"
    return env

def get_latest_download_file(before_files=None):
    """查找最新下载的 Excel 文件"""
    search_pattern = os.path.join(DOWNLOAD_DIR, "*.xlsx")
    list_of_files = glob.glob(search_pattern)
    if not list_of_files:
        return None
        
    if before_files is not None:
        new_files = set(list_of_files) - set(before_files)
        if new_files:
            return max(new_files, key=os.path.getmtime)
            
    return max(list_of_files, key=os.path.getmtime)

def deploy_file(src_path, silent=False):
    """将下载的最新文件复制到 data/ 目录，并写入元信息"""
    if not os.path.isfile(src_path):
        if not silent:
            print(f"❌ 文件不存在 / File not found: {src_path}")
        return False

    os.makedirs(DATA_DIR, exist_ok=True)

    shutil.copy2(src_path, DATA_FILE)
    file_size = os.path.getsize(DATA_FILE)
    original_name = os.path.basename(src_path)

    meta = {
        "originalName": original_name,
        "deployTime": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "fileSize": file_size,
        "sourcePath": os.path.abspath(src_path),
    }
    with open(META_FILE, "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)

    if not silent:
        size_mb = file_size / (1024 * 1024)
        print(f"✅ 数据文件已部署 / Data file deployed: {original_name} ({size_mb:.2f} MB)")
        print(f"   → {DATA_FILE}")
    return True

def run_download(extra_env, silent=False):
    """执行 Playwright 下载，并支持超大型时间段的自动分块与合并"""
    
    load_env_file()
    os.makedirs(DOWNLOAD_DIR, exist_ok=True)
    if os.path.exists(DOWNLOAD_STATUS_FILE):
        try:
            os.remove(DOWNLOAD_STATUS_FILE)
        except OSError:
            pass
    before_files = glob.glob(os.path.join(DOWNLOAD_DIR, "*.xlsx"))
    
    total_days = int(extra_env.get("DL_DAYS", 3))
    chunks = []
    current = 0
    while current < total_days:
        chunk_start = min(total_days, current + 88)
        chunks.append((chunk_start, current))
        current = chunk_start
        
    downloaded_files = []
    
    if not silent and len(chunks) > 1:
        print(f"\n🕒 请求下载 {total_days} 天的数据，超过 90 天限制！已自动拆分为 {len(chunks)} 个任务段。")
        print(f"🚀 单会话循环导出模式：登录一次，在同一个浏览器内连续导出 {len(chunks)} 段数据！\n")

    # 构建 chunks JSON 传给 Playwright（单进程内循环处理）
    import json as _json
    chunks_json = _json.dumps([
        {"start": c_start, "end": c_end, "index": f"[分段{i}]" if len(chunks) > 1 else ""}
        for i, (c_start, c_end) in enumerate(chunks, 1)
    ])
    
    run_env = os.environ.copy()
    run_env.update(extra_env)
    run_env["DL_CHUNKS"] = chunks_json
    
    headed_flag = " --headed" if run_env.get("DL_HEADED") == "1" else ""
    cmd = f"npx playwright test crm-download.spec.js --reporter=list{headed_flag}"
    stdout_dest = subprocess.DEVNULL if silent else None
    
    if not silent:
        print(f"🌐 启动浏览器...\n")
    
    result = subprocess.run(cmd, cwd=PROJECT_DIR, shell=True, env=run_env, stdout=stdout_dest, stderr=stdout_dest)
    
    if result.returncode != 0 and not silent:
        print("\n⚠️ Playwright 执行过程中出现异常，部分分段可能缺失。")
    
    # 获取所有产生的文件（利用差集排除旧文件）
    after_files = glob.glob(os.path.join(DOWNLOAD_DIR, "*.xlsx"))
    downloaded_files = list(set(after_files) - set(before_files))
            
    if not downloaded_files:
        status = {}
        if os.path.exists(DOWNLOAD_STATUS_FILE):
            try:
                with open(DOWNLOAD_STATUS_FILE, "r", encoding="utf-8") as f:
                    status = json.load(f)
            except Exception:
                status = {}

        state = status.get("state")
        chunks_status = status.get("chunks") or []
        if state == "no_data" or (chunks_status and all(c.get("state") == "no_data" for c in chunks_status)):
            message = "CRM search completed, but selected range returned Total 0."
            if not silent:
                print(f"ℹ️ {message}")
            raise NoDataForSelection(message)
        if state == "search_only":
            message = "CRM search-only smoke completed; export intentionally skipped."
            if not silent:
                print(f"ℹ️ {message}")
            raise NoDataForSelection(message)

        last_chunk = status.get("last_chunk") or (chunks_status[-1] if chunks_status else {})
        message = (
            "CRM export did not produce an xlsx file. "
            f"state={state or 'unknown'}, "
            f"last_chunk_state={last_chunk.get('state') or '-'}, "
            f"total={last_chunk.get('total_text') or '-'}, "
            f"last_task={last_chunk.get('last_task_text') or last_chunk.get('task_text') or '-'}"
        )
        if not silent:
            print(f"❌ {message}")
        raise ExportFailed(message)
        
    # 如果有多个文件，排序一下，保证文件时间顺序大致正确（可选）
    downloaded_files.sort()
    latest_file = downloaded_files[-1]
    
    if len(downloaded_files) > 1:
        if not silent: print("\n🔗 所有分段拉取成功！正在无缝合并产生的分段数据...")
        import pandas as pd
        all_dfs = []
        for f in downloaded_files:
            try:
                all_dfs.append(pd.read_excel(f))
            except Exception:
                pass
        if all_dfs:
            df = pd.concat(all_dfs, ignore_index=True)
            df = df.drop_duplicates()
            if not silent: print(f"✅ 数据合并去重完毕，总计 {len(df)} 条记录。")
            
            for f in downloaded_files[:-1]:
                try: os.remove(f)
                except: pass
        else:
            if not silent: print("❌ 合并失败，无法读取分段文件数据。")
            sys.exit(1)
    else:
        import pandas as pd
        df = pd.read_excel(latest_file)
        
    if latest_file:
        # 1. 应用群组过滤 (如果存在)
        shop_filter = extra_env.get("DL_SHOP_FILTER", "")
        if shop_filter:
            if not silent: print(f"🧹 正在使用 Pandas 过滤包含 '{shop_filter}' 的店铺数据...")
            shop_col = None
            for col in df.columns:
                if 'shop' in str(col).lower():
                    shop_col = col
                    break
            if shop_col:
                df = df[df[shop_col].astype(str).str.contains(shop_filter, case=False, na=False)]
                if not silent: print(f"✅ 过滤完成：缩减至 {len(df)} 条！")
                
        # 2. 生成正确的文件名并美化保存
        import re
        old_name = os.path.basename(latest_file)
        
        # 修复单数
        new_name = re.sub(r'-\d+单-', f'-{len(df)}单-', old_name)
        
        # 如果是合并切片，修复名字里的分段后缀和时间
        if len(chunks) > 1:
            new_name = re.sub(r'\[分段\d+\]', '', new_name)
            new_name = re.sub(r'近期从\d+天到\d+天|近期\d+天', f'近期{total_days}天', new_name)
            
        new_latest_file = os.path.join(os.path.dirname(latest_file), new_name)
        
        # 美化并保存
        if not silent: print(f"✨ 正在美化并生成最终报表: {new_name}")
        try:
            from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
            with pd.ExcelWriter(new_latest_file, engine='openpyxl') as writer:
                df.to_excel(writer, index=False, sheet_name='ServiceData')
                worksheet = writer.sheets['ServiceData']
                
                header_fill = PatternFill(start_color='1F4E78', end_color='1F4E78', fill_type='solid')
                header_font = Font(name='微软雅黑', color='FFFFFF', bold=True)
                alignment = Alignment(horizontal='center', vertical='center')
                thin_border = Border(
                    left=Side(style='thin', color='D0D0D0'), right=Side(style='thin', color='D0D0D0'),
                    top=Side(style='thin', color='D0D0D0'), bottom=Side(style='thin', color='D0D0D0')
                )
                
                for cell in worksheet[1]:
                    cell.fill = header_fill
                    cell.font = header_font
                    cell.alignment = alignment
                    cell.border = thin_border
                    
                for col in worksheet.columns:
                    col_letter = col[0].column_letter
                    max_length = 0
                    for cell in col:
                        if cell.row > 1:
                            cell.border = thin_border
                            cell.alignment = alignment
                        try:
                            if len(str(cell.value)) > max_length:
                                max_length = len(str(cell.value))
                        except:
                            pass
                    worksheet.column_dimensions[col_letter].width = min(max_length + 2, 40)
        except Exception as excel_err:
            if not silent: print(f"⚠️ Excel 美化失败，退回普通保存: {excel_err}")
            df.to_excel(new_latest_file, index=False)
            
        # 删掉旧名文件
        if new_latest_file != latest_file and os.path.exists(latest_file):
            try: os.remove(latest_file)
            except: pass
            
        latest_file = new_latest_file
        
        # 执行部署
        deploy_file(latest_file, silent=silent)
        return latest_file

def main():
    parser = argparse.ArgumentParser(description="CRM 数据下载模块 / CRM Auto Downloader")
    parser.add_argument("--days", type=int, help="下载过去N天数据")
    parser.add_argument("--preset", choices=list(TIME_PRESETS.keys()), help="时间预设")
    parser.add_argument("--all-shops", action="store_true", help="去全部店铺")
    parser.add_argument("--shop", type=str, help="指定店铺编号或代码")
    parser.add_argument("--status", choices=["unfinished", "all", "completed", "cancelled"], help="订单状态预设")
    parser.add_argument("--warranty", choices=["in", "out"], help="保修状态: in=保内 out=保外")
    parser.add_argument("--shortage", choices=["yes", "no"], help="缺料筛选: yes=缺料 no=不缺料")
    parser.add_argument("--silent", action="store_true", help="静默模式，下载完成后仅输出文件绝对路径 (供其它脚本调用)")
    
    args = parser.parse_args()
    
    has_args = any([args.days, args.preset, args.all_shops, args.shop, args.status, args.warranty, args.shortage])
    
    if args.silent:
        # 如果是供其它脚本调用，必须提供默认参数，否则没法交互
        if not has_args:
            args.preset = "week" # 默认一周
            extra_env = quick_env(args)
        else:
            extra_env = quick_env(args)
        run_download(extra_env, silent=True)
    else:
        if has_args:
            extra_env = quick_env(args)
            if "DL_DAYS" in extra_env:
                print(f"  ⚡ 快速模式 - 时间范围: 近 {extra_env['DL_DAYS']} 天")
            run_download(extra_env)
        else:
            extra_env = interactive_menu()
            run_download(extra_env)

if __name__ == "__main__":
    main()
