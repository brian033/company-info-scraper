import json
import os
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.error import URLError, HTTPError
from typing import Optional, Tuple
import time
import csv
from urllib.parse import quote
import random


DATA_DIR = os.path.join(os.path.dirname(__file__), "data")
EXECUTION_FILE = os.path.join(os.path.dirname(__file__), "execution.json")
SETTINGS_DEFAULTS = {
    "httpTimeoutSeconds": 10,
    "httpMaxRetries": 3,
    "httpRetryBackoffSeconds": 1.5,
    "enableColors": True,
    "gcisCacheTime": 86400,  # seconds
}
SETTINGS = {}


def ensure_data_dir_exists() -> None:
    if not os.path.isdir(DATA_DIR):
        os.makedirs(DATA_DIR, exist_ok=True)


RESET = "\033[0m"
COLOR_MAP = {
    "header": "\033[96m",     # bright cyan
    "title": "\033[1m\033[36m",  # bold cyan
    "sep": "\033[90m",        # dim gray
    "menu": "\033[94m",       # blue
    "success": "\033[92m",    # green
    "warn": "\033[93m",       # yellow
    "error": "\033[91m",      # red
}


def colorize(text: str, kind: str) -> str:
    if not SETTINGS.get("enableColors", True):
        return text
    code = COLOR_MAP.get(kind)
    if not code:
        return text
    return f"{code}{text}{RESET}"


def fetch_json(url: str,
               timeout: Optional[float] = None,
               retries: Optional[int] = None,
               backoff: Optional[float] = None) -> object:
    headers = {
        "accept": "application/json",
        "If-Modified-Since": "Mon, 26 Jul 1997 05:00:00 GMT",
        "Cache-Control": "no-cache",
        "Pragma": "no-cache",
    }
    effective_timeout = float(timeout if timeout is not None else SETTINGS.get(
        "httpTimeoutSeconds", SETTINGS_DEFAULTS["httpTimeoutSeconds"]))
    max_retries = int(retries if retries is not None else SETTINGS.get(
        "httpMaxRetries", SETTINGS_DEFAULTS["httpMaxRetries"]))
    backoff_base = float(backoff if backoff is not None else SETTINGS.get(
        "httpRetryBackoffSeconds", SETTINGS_DEFAULTS["httpRetryBackoffSeconds"]))

    last_error: Optional[Exception] = None
    for attempt in range(1, max_retries + 1):
        try:
            req = Request(url=url, headers=headers, method="GET")
            with urlopen(req, timeout=effective_timeout) as resp:
                charset = resp.headers.get_content_charset() or "utf-8"
                text = resp.read().decode(charset)
            return json.loads(text)
        except (HTTPError, URLError, TimeoutError, ValueError) as e:
            last_error = e
            if attempt < max_retries:
                sleep_seconds = backoff_base * (2 ** (attempt - 1))
                time.sleep(sleep_seconds)
            else:
                break
    if last_error is not None:
        raise last_error
    raise RuntimeError("Unknown error during fetch")


def write_json_file(path: str, data: object) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def read_json_file(path: str) -> Optional[object]:
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def atomic_write_json(path: str, data: object) -> None:
    temp_path = f"{path}.tmp"
    with open(temp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
        f.flush()
        os.fsync(f.fileno())
    os.replace(temp_path, path)


def update_execution_time() -> None:
    now_iso = datetime.now(timezone.utc).isoformat()
    execution = {}
    if os.path.isfile(EXECUTION_FILE):
        try:
            with open(EXECUTION_FILE, "r", encoding="utf-8") as f:
                execution = json.load(f)
        except Exception:
            execution = {}
    execution["lastTWSEdataUpdateTime"] = now_iso
    with open(EXECUTION_FILE, "w", encoding="utf-8") as f:
        json.dump(execution, f, ensure_ascii=False, indent=2)


def get_last_update_time_iso() -> Optional[str]:
    data = read_json_file(EXECUTION_FILE)
    if isinstance(data, dict) and "lastTWSEdataUpdateTime" in data:
        value = data.get("lastTWSEdataUpdateTime")
        if isinstance(value, str) and value:
            return value
    return None


def format_iso_to_local(iso_value: str) -> str:
    try:
        dt = datetime.fromisoformat(iso_value)
    except Exception:
        return iso_value
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    local_dt = dt.astimezone()
    return local_dt.strftime("%Y-%m-%d %H:%M:%S")


def get_data_counts() -> Tuple[int, int]:
    listed_path = os.path.join(DATA_DIR, "listed.json")
    public_path = os.path.join(DATA_DIR, "public.json")
    listed_obj = read_json_file(listed_path)
    public_obj = read_json_file(public_path)
    listed_count = len(listed_obj) if isinstance(listed_obj, list) else 0
    public_count = len(public_obj) if isinstance(public_obj, list) else 0
    return listed_count, public_count


def _read_execution_dict() -> dict:
    data: dict = {}
    if os.path.isfile(EXECUTION_FILE):
        try:
            with open(EXECUTION_FILE, "r", encoding="utf-8") as f:
                obj = json.load(f)
                if isinstance(obj, dict):
                    data = obj
        except Exception:
            data = {}
    return data


def _write_execution_dict(data: dict) -> None:
    with open(EXECUTION_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def _now_iso_utc() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_name(value: str) -> str:
    return value.replace(" ", "").replace("　", "").lower()


def get_cached_gcis_results(query_name: str) -> Optional[list]:
    key = _normalize_name(query_name)
    exec_obj = _read_execution_dict()
    cache = exec_obj.get("gcisCache")
    if not isinstance(cache, dict):
        return None
    entry = cache.get(key)
    if not isinstance(entry, dict):
        return None
    fetched_iso = entry.get("fetchedTime")
    results = entry.get("results")
    if not isinstance(results, list) or not isinstance(fetched_iso, str):
        return None
    # TTL check
    try:
        fetched_dt = datetime.fromisoformat(fetched_iso)
        if fetched_dt.tzinfo is None:
            fetched_dt = fetched_dt.replace(tzinfo=timezone.utc)
        age_seconds = (datetime.now(timezone.utc) - fetched_dt).total_seconds()
    except Exception:
        return None
    ttl = float(SETTINGS.get("gcisCacheTime",
                SETTINGS_DEFAULTS["gcisCacheTime"]))
    if age_seconds <= ttl:
        return results
    return None


def get_cached_gcis_results_with_time(query_name: str) -> Optional[Tuple[list, str]]:
    key = _normalize_name(query_name)
    exec_obj = _read_execution_dict()
    cache = exec_obj.get("gcisCache")
    if not isinstance(cache, dict):
        return None
    entry = cache.get(key)
    if not isinstance(entry, dict):
        return None
    fetched_iso = entry.get("fetchedTime")
    results = entry.get("results")
    if not isinstance(results, list) or not isinstance(fetched_iso, str):
        return None
    try:
        fetched_dt = datetime.fromisoformat(fetched_iso)
        if fetched_dt.tzinfo is None:
            fetched_dt = fetched_dt.replace(tzinfo=timezone.utc)
        age_seconds = (datetime.now(timezone.utc) - fetched_dt).total_seconds()
    except Exception:
        return None
    ttl = float(SETTINGS.get("gcisCacheTime",
                SETTINGS_DEFAULTS["gcisCacheTime"]))
    if age_seconds <= ttl:
        return results, fetched_iso
    return None


def set_cached_gcis_results(query_name: str, results: list) -> None:
    key = _normalize_name(query_name)
    exec_obj = _read_execution_dict()
    cache = exec_obj.get("gcisCache")
    if not isinstance(cache, dict):
        cache = {}
    cache[key] = {
        "fetchedTime": _now_iso_utc(),
        "results": results,
    }
    exec_obj["gcisCache"] = cache
    _write_execution_dict(exec_obj)


def fetch_gcis_by_name_with_meta(name: str) -> Tuple[list, bool, Optional[str]]:
    cached = get_cached_gcis_results_with_time(name)
    if cached is not None:
        results, fetched_iso = cached
        return results, True, fetched_iso

    base = "https://data.gcis.nat.gov.tw/od/data/api/6BBA2268-1367-4B42-9CCA-BC17499EBE8C"
    filter_str = f"Company_Name like {name} and Company_Status eq 01"
    url = (
        f"{base}?$format=json&$filter={quote(filter_str)}&$skip=0&$top=3"
    )
    # Random polite delay 3~9 seconds before live request
    wait_s = random.randint(3, 9)
    print(colorize(f"\t- 正在查詢 GCIS（隨機延遲 {wait_s} 秒）...", "menu"))
    time.sleep(wait_s)
    try:
        data = fetch_json(url)
        if not isinstance(data, list):
            data = []
        set_cached_gcis_results(name, data)
        return data, False, None
    except Exception as e:
        # Cache negative result on error to avoid repeated queries within TTL
        print(colorize(f"\t- GCIS 查詢異常：{e}（已將空結果寫入快取）", "warn"))
        data = []
        set_cached_gcis_results(name, data)
        return data, False, None


def fetch_gcis_by_name(name: str) -> list:
    results, _used_cache, _ts = fetch_gcis_by_name_with_meta(name)
    return results


def print_dashboard() -> None:
    now_local = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    last_iso = get_last_update_time_iso()
    last_update_local = format_iso_to_local(last_iso) if last_iso else "未下載"
    listed_count, public_count = get_data_counts()
    print(colorize("==============================================================", "sep"))
    print(colorize("[公司行號登記資訊查詢系統]", "title"))
    print(colorize("--------------------------------------------------------------", "sep"))
    print(f"現在時間\t\t: {now_local}")
    print(f"上次內建資料更新\t: {last_update_local}")
    print("目前內建資料\t:")
    print(f"\t- 上市公司\t: {listed_count} 筆")
    print(f"\t- 公開發行公司\t: {public_count} 筆")
    print(colorize("==============================================================", "sep"))


def load_settings() -> None:
    global SETTINGS
    execution = {}
    changed = False
    if os.path.isfile(EXECUTION_FILE):
        try:
            with open(EXECUTION_FILE, "r", encoding="utf-8") as f:
                execution = json.load(f) or {}
        except Exception:
            execution = {}
    settings = execution.get("settings")
    if not isinstance(settings, dict):
        settings = {}
        changed = True

    merged = dict(SETTINGS_DEFAULTS)
    for k, v in settings.items():
        merged[k] = v

    # Detect if defaults filled any missing entries
    if merged != settings:
        changed = True

    execution["settings"] = merged
    SETTINGS = merged

    if changed:
        # Preserve other fields like lastTWSEdataUpdateTime
        with open(EXECUTION_FILE, "w", encoding="utf-8") as f:
            json.dump(execution, f, ensure_ascii=False, indent=2)


def run_function_1() -> None:
    print("")
    print(colorize("[功能1] 更新證交所上市/公開發行公司基本資料", "header"))
    ensure_data_dir_exists()

    public_data = None
    listed_data = None
    errors = []

    try:
        public_data = fetch_json(
            "https://openapi.twse.com.tw/v1/opendata/t187ap03_P")
    except Exception as e:
        errors.append(f"public.json 下載失敗: {e}")

    try:
        listed_data = fetch_json(
            "https://openapi.twse.com.tw/v1/opendata/t187ap03_L")
    except Exception as e:
        errors.append(f"listed.json 下載失敗: {e}")

    if errors:
        print(colorize("\t! 更新失敗，沿用舊版資料。請檢查網路連線或稍後再試。", "error"))
        for msg in errors:
            print(colorize(f"\t  - {msg}", "error"))
        existing_public = os.path.isfile(os.path.join(DATA_DIR, "public.json"))
        existing_listed = os.path.isfile(os.path.join(DATA_DIR, "listed.json"))
        if not (existing_public or existing_listed):
            print(colorize("\t  - 目前沒有舊資料可沿用（缺少: public.json, listed.json）", "warn"))
        else:
            missing = []
            if not existing_public:
                missing.append("public.json")
            if not existing_listed:
                missing.append("listed.json")
            if missing:
                print(
                    colorize(f"\t  - 部分舊資料缺失（缺少: {', '.join(missing)}）", "warn"))
            else:
                print(colorize("\t  - 已保留現有舊資料", "warn"))
        return

    try:
        atomic_write_json(os.path.join(DATA_DIR, "public.json"), public_data)
        print(colorize("\t- 已寫入 ./data/public.json", "success"))
        atomic_write_json(os.path.join(DATA_DIR, "listed.json"), listed_data)
        print(colorize("\t- 已寫入 ./data/listed.json", "success"))
    except Exception as e:
        print(colorize("\t! 寫入檔案失敗，沿用舊版資料。請確認磁碟權限/空間。", "error"))
        print(colorize(f"\t  - {e}", "error"))
        existing_public = os.path.isfile(os.path.join(DATA_DIR, "public.json"))
        existing_listed = os.path.isfile(os.path.join(DATA_DIR, "listed.json"))
        if not (existing_public or existing_listed):
            print(colorize("\t  - 目前沒有舊資料可沿用（缺少: public.json, listed.json）", "warn"))
        else:
            missing = []
            if not existing_public:
                missing.append("public.json")
            if not existing_listed:
                missing.append("listed.json")
            if missing:
                print(
                    colorize(f"\t  - 部分舊資料缺失（缺少: {', '.join(missing)}）", "warn"))
            else:
                print(colorize("\t  - 已保留現有舊資料", "warn"))
        return

    update_execution_time()
    print(colorize("\t- 已更新 execution.json 的 lastTWSEdataUpdateTime", "success"))
    print("")


def run_function_2() -> None:
    print("")
    print(colorize("[功能2] 輸出公司資料表", "header"))
    listed_path = os.path.join(DATA_DIR, "listed.json")
    public_path = os.path.join(DATA_DIR, "public.json")
    listed = read_json_file(listed_path)
    public = read_json_file(public_path)

    if not isinstance(listed, list) and not isinstance(public, list):
        print(colorize("\t! 尚未下載或無法讀取資料。請先執行功能 1。", "warn"))
        print("")
        return

    print("請輸入要查詢的公司名稱（每行一個），輸入空行結束並開始輸出：")
    inputs: list[str] = []
    while True:
        line = input().strip()
        if line == "":
            break
        inputs.append(line)

    if not inputs:
        print(colorize("\t! 未輸入任何公司名稱，已取消。", "warn"))
        print("")
        return

    def normalize(s: str) -> str:
        return _normalize_name(s)

    def normalize_merged_row(row: dict, source_label: str) -> dict:
        # Create a copy and normalize fields so CSV columns align across sources
        out = dict(row) if isinstance(row, dict) else {}
        # Unify company name to '公司名稱'
        name_tw = out.get("公司名稱")
        name_en = out.get("Company_Name")
        if not name_tw and name_en:
            out["公司名稱"] = name_en
        # Remove duplicate english key if exists to avoid two columns for same field
        if "Company_Name" in out:
            try:
                del out["Company_Name"]
            except Exception:
                pass
        # Attach source label
        out["資料來源"] = source_label
        return out

    def normalize_keys_only(row: dict) -> dict:
        out = dict(row) if isinstance(row, dict) else {}
        name_tw = out.get("公司名稱")
        name_en = out.get("Company_Name")
        if not name_tw and name_en:
            out["公司名稱"] = name_en
        if "Company_Name" in out:
            try:
                del out["Company_Name"]
            except Exception:
                pass
        return out

    listed_index_name = {}
    listed_index_short = {}
    if isinstance(listed, list):
        for row in listed:
            if isinstance(row, dict):
                name = str(row.get("公司名稱", ""))
                short = str(row.get("公司簡稱", ""))
                if name:
                    listed_index_name.setdefault(normalize(name), row)
                if short:
                    listed_index_short.setdefault(normalize(short), row)

    public_index_name = {}
    public_index_short = {}
    if isinstance(public, list):
        for row in public:
            if isinstance(row, dict):
                name = str(row.get("公司名稱", ""))
                short = str(row.get("公司簡稱", ""))
                if name:
                    public_index_name.setdefault(normalize(name), row)
                if short:
                    public_index_short.setdefault(normalize(short), row)

    found_rows: list[dict] = []
    not_found_queries: list[str] = []
    for query in inputs:
        key = normalize(query)
        local_hits: list[Tuple[str, dict]] = []
        row = listed_index_name.get(key) or listed_index_short.get(key)
        if row is not None:
            print(colorize(f"\t[ {query} ] 於證交所[上市]發現此公司", "success"))
            local_hits.append(("上市", row))
        row2 = public_index_name.get(key) or public_index_short.get(key)
        if row2 is not None:
            print(colorize(f"\t[ {query} ] 於證交所[公開發行]發現此公司", "success"))
            local_hits.append(("公開發行", row2))

        # 延後合併，與 GCIS 結果一起輸出成同一行
        pass

        # GCIS API union logic
        gcis_list, used_cache, fetched_iso = fetch_gcis_by_name_with_meta(
            query)

        filtered_gcis: list[dict] = []
        if local_hits:
            # filter by uniform id mapping
            ids = set()
            for _, r in local_hits:
                uid = str(r.get("營利事業統一編號", "")).strip()
                if uid:
                    ids.add(uid)
            for g in gcis_list:
                try:
                    bid = str(g.get("Business_Accounting_NO", "")).strip()
                except Exception:
                    bid = ""
                if bid and bid in ids:
                    filtered_gcis.append(g)
        else:
            # no local data; require exact Company_Name match
            key_query = normalize(query)
            for g in gcis_list:
                name = str(g.get("Company_Name", ""))
                if normalize(name) == key_query:
                    filtered_gcis.append(g)

        if filtered_gcis:
            print(colorize(f"\t[ {query} ] 於經濟部公司登記資料發現此公司", "success"))

        # 合併本地與 GCIS 結果為同一行
        sources_labels = []
        rows_to_merge: list[dict] = []
        for src, r in local_hits:
            sources_labels.append(src)
            rows_to_merge.append(r)
        if filtered_gcis:
            sources_labels.append("公司登記")
            rows_to_merge.extend(filtered_gcis)

        if rows_to_merge:
            merged_row: dict = {}
            for r in rows_to_merge:
                nr = normalize_keys_only(r)
                for k, v in nr.items():
                    if k == "資料來源":
                        continue
                    if k not in merged_row or merged_row.get(k) in (None, ""):
                        merged_row[k] = v
            unique_sources: list[str] = []
            for src in sources_labels:
                if src not in unique_sources:
                    unique_sources.append(src)
            merged_row["資料來源"] = "+".join(unique_sources)
            found_rows.append(merged_row)

        if used_cache and fetched_iso:
            ts_local = format_iso_to_local(fetched_iso)
            print(colorize(f"\t- 命中 GCIS 快取（上次查詢時間: {ts_local}）", "menu"))

        if not local_hits and not filtered_gcis:
            if used_cache and fetched_iso:
                ts_local = format_iso_to_local(fetched_iso)
                print(
                    colorize(f"\t[ {query} ] 上次查詢時間: {ts_local}，沒找到（使用快取，不重查）", "warn"))
            else:
                print(colorize(f"\t[ 找不到此公司 ]: {query}", "error"))
            not_found_queries.append(query)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_path = os.path.join(os.path.dirname(__file__),
                            f"output_{timestamp}.csv")

    # Decide CSV headers from a union of keys in found rows for completeness
    fieldnames: list[str] = []
    for row in found_rows:
        for k in row.keys():
            if k not in fieldnames:
                fieldnames.append(k)

    if not fieldnames:
        # Minimal headers when nothing found
        fieldnames = ["查詢關鍵字", "備註"]
        with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for query in inputs:
                writer.writerow({"查詢關鍵字": query, "備註": "查無資料"})
    else:
        with open(out_path, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for row in found_rows:
                writer.writerow(row)

    print(colorize(f"\n\t- 已輸出到 {os.path.basename(out_path)}，請查看", "success"))
    if not_found_queries:
        print(colorize("\t- 沒查到的公司名稱:", "error"))
        for q in not_found_queries:
            print(colorize(f"\t  - {q}", "error"))
    print("")


def save_settings(new_settings: dict) -> None:
    global SETTINGS
    execution = {}
    if os.path.isfile(EXECUTION_FILE):
        try:
            with open(EXECUTION_FILE, "r", encoding="utf-8") as f:
                execution = json.load(f) or {}
        except Exception:
            execution = {}
    execution["settings"] = new_settings
    with open(EXECUTION_FILE, "w", encoding="utf-8") as f:
        json.dump(execution, f, ensure_ascii=False, indent=2)
    SETTINGS = dict(new_settings)


def run_settings_menu() -> None:
    while True:
        print("")
        print(colorize("[設定] 系統參數", "header"))
        print(colorize("--------------------------------", "sep"))
        current = dict(SETTINGS)
        print(f"目前 enableColors\t\t: {current.get('enableColors')}")
        print(
            f"目前 httpTimeoutSeconds\t\t: {current.get('httpTimeoutSeconds')}")
        print(f"目前 httpMaxRetries\t\t: {current.get('httpMaxRetries')}")
        print(
            f"目前 httpRetryBackoffSeconds\t: {current.get('httpRetryBackoffSeconds')}")
        print(f"目前 gcisCacheTime\t\t: {current.get('gcisCacheTime')} 秒")
        print(colorize("--------------------------------", "sep"))
        print("1) 切換 enableColors")
        print("2) 設定 httpTimeoutSeconds")
        print("3) 設定 httpMaxRetries")
        print("4) 設定 httpRetryBackoffSeconds")
        print("5) 設定 gcisCacheTime（秒）")
        print("")
        print("c) 清除 GCIS 快取")
        print("r) 重設為預設值")
        print("q) 返回主選單")
        choice = input(colorize("請輸入選項: ", "menu")).strip().lower()

        if choice == "1":
            current["enableColors"] = not bool(
                current.get("enableColors", True))
            save_settings(current)
            print(colorize("\t- enableColors 已切換", "success"))
        elif choice == "2":
            raw = input("請輸入 httpTimeoutSeconds（秒，> 0）: ").strip()
            try:
                val = float(raw)
                if val > 0:
                    current["httpTimeoutSeconds"] = val
                    save_settings(current)
                    print(colorize("\t- 已更新 httpTimeoutSeconds", "success"))
                else:
                    print(colorize("\t! 無效值，必須 > 0", "warn"))
            except Exception:
                print(colorize("\t! 解析失敗", "warn"))
        elif choice == "3":
            raw = input("請輸入 httpMaxRetries（整數 ≥ 1）: ").strip()
            try:
                val = int(raw)
                if val >= 1:
                    current["httpMaxRetries"] = val
                    save_settings(current)
                    print(colorize("\t- 已更新 httpMaxRetries", "success"))
                else:
                    print(colorize("\t! 無效值，必須 ≥ 1", "warn"))
            except Exception:
                print(colorize("\t! 解析失敗", "warn"))
        elif choice == "4":
            raw = input("請輸入 httpRetryBackoffSeconds（秒，> 0）: ").strip()
            try:
                val = float(raw)
                if val > 0:
                    current["httpRetryBackoffSeconds"] = val
                    save_settings(current)
                    print(colorize("\t- 已更新 httpRetryBackoffSeconds", "success"))
                else:
                    print(colorize("\t! 無效值，必須 > 0", "warn"))
            except Exception:
                print(colorize("\t! 解析失敗", "warn"))
        elif choice == "5":
            raw = input("請輸入 gcisCacheTime（秒，≥ 0）: ").strip()
            try:
                val = int(raw)
                if val >= 0:
                    current["gcisCacheTime"] = val
                    save_settings(current)
                    print(colorize("\t- 已更新 gcisCacheTime", "success"))
                else:
                    print(colorize("\t! 無效值，必須 ≥ 0", "warn"))
            except Exception:
                print(colorize("\t! 解析失敗", "warn"))
        elif choice == "r":
            save_settings(dict(SETTINGS_DEFAULTS))
            print(colorize("\t- 已重設為預設值", "success"))
        elif choice == "c":
            exec_obj = _read_execution_dict()
            if isinstance(exec_obj, dict) and "gcisCache" in exec_obj:
                exec_obj["gcisCache"] = {}
                _write_execution_dict(exec_obj)
                print(colorize("\t- 已清除 GCIS 快取", "success"))
            else:
                print(colorize("\t- 無 GCIS 快取可清除", "warn"))
        elif choice == "q":
            print(colorize("返回主畫面", "menu"))
            break
        else:
            print(colorize("\t! 無效選項", "warn"))


def main():
    load_settings()
    while True:
        print_dashboard()
        menu = (
            "\n"
            + colorize("請選擇要執行的功能:", "menu")
            + "\n1) 更新內建資料庫\n"
            + "2) 輸出公司資料表（內建+GCIS 聯集）\n"
            + "s) 設定\n"
            + "q) 離開\n"
            + colorize("請輸入 1、2、s 或 q: ", "menu")
        )

        choice = input(menu).strip().lower()

        if choice == "1":
            run_function_1()
        elif choice == "2":
            run_function_2()
        elif choice == "s":
            run_settings_menu()
        elif choice in {"q", "quit", "exit"}:
            print("Bye!")
            break
        else:
            print("輸入無效，請輸入 1、2、s 或 q。")


if __name__ == "__main__":
    main()
