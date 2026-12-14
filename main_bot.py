import os
import re
import time
import json
import random
import smtplib
from datetime import datetime, timedelta, timezone
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText

from selenium import webdriver
from selenium.webdriver.chrome.service import Service
from selenium.webdriver.chrome.options import Options
from selenium.webdriver.common.by import By
from selenium.webdriver.common.keys import Keys
from webdriver_manager.chrome import ChromeDriverManager

# ==============================================================================
# 1. CẤU HÌNH NHÓM SẢN PHẨM (BẠN TỰ THÊM/SỬA NHÓM & TỪ KHÓA TẠI ĐÂY)
# ==============================================================================
PRODUCT_GROUPS = {
    "Nội soi": [
        "hệ thống nội soi",
        "nội soi tiêu hóa",
        "nội soi dạ dày",
        "nội soi đại tràng",
        "nội soi khí phế quản",
        "nội soi tai mũi họng",
        "nội soi phẫu thuật",
        "ống soi mềm",
        "ống soi cứng",
        "bộ xử lý hình ảnh nội soi",
    ],
    "Cộng hưởng từ MRI": [
        "máy chụp cộng hưởng từ",
        "hệ thống chụp cộng hưởng từ",
        "cộng hưởng từ",
        "máy mri",
        "hệ thống mri",
    ],
    "Cắt lớp vi tính CT": [
        "máy chụp cắt lớp vi tính",
        "hệ thống chụp cắt lớp vi tính",
        "cắt lớp vi tính",
        "ct scanner",
    ],
}

# True = Gom các từ khóa cùng 1 nhóm vào 1 tab Google Sheet (VD: "Nội Soi", "Cộng Hưởng Từ Mri")
# False = Mỗi từ khóa tạo 1 tab Google Sheet riêng
SHEET_PER_GROUP = True

# True = Trong danh mục hàng hóa của gói thầu nhiều thiết bị, chỉ giữ mặt hàng khớp đúng kw_low
# False = Chấp nhận mặt hàng khớp kw_low hoặc các từ khóa khác trong cùng PRODUCT_GROUPS[group]
ONLY_EXACT_KW_IN_ITEM = False

# Cho phép bổ sung thêm từ khóa qua GitHub Secret TARGET_BRANDS_DEVICES (cách nhau dấu phẩy)
CUSTOM_KEYWORDS_ENV = os.environ.get("TARGET_BRANDS_DEVICES", "").strip()
if CUSTOM_KEYWORDS_ENV:
    extra_kws = [x.strip().lower() for x in CUSTOM_KEYWORDS_ENV.split(",") if x.strip()]
    if extra_kws:
        PRODUCT_GROUPS.setdefault("Tùy chỉnh", [])
        for ek in extra_kws:
            if ek not in PRODUCT_GROUPS["Tùy chỉnh"]:
                PRODUCT_GROUPS["Tùy chỉnh"].append(ek)

NON_NEW_DEVICE_KEYWORDS = [
    "sửa chữa", "thay thế", "linh kiện", "phụ kiện",
    "bảo trì", "bảo dưỡng", "hiệu chuẩn", "kiểm định",
    "cải tạo", "nâng cấp phòng", "khắc phục sự cố",
    "coldhead", "đầu phát tia", "bóng x-quang", "bóng ct",
    "thuê máy", "cho thuê", "thuê thiết bị", "thuê hệ thống",
    "vật tư tiêu hao", "hóa chất", "sinh phẩm"
]

EXCLUDE_NON_MEDICAL_PATTERNS = [
    "thẩm định giá đất", "thi hành bản án", "tuần tra, kiểm tra rừng",
    "dây chuyền kiểm định phương tiện", "cầu đi bộ", "tái định cư",
    "công viên", "nhà văn hóa", "trường tiểu học", "trường thcs", "trường thpt",
    "trụ sở văn phòng", "hệ thống chiếu sáng", "khám sức khỏe",
    "dịch vụ chụp x-quang", "xe lưu động", "ốp gạch", "sơn tường",
    "vệ sinh công nghiệp", "giặt là", "cây xanh"
]

# Mốc bắt đầu thu thập lịch sử: 01/01/2024
HISTORICAL_START_ISO = "2024-01-01T00:00:00.000"
SERVER_MAX_PAGE_SIZE = 50
# Đặt 2 trang / từ khóa / lần chạy để chạy nhanh gọn trong giới hạn 30 phút của GitHub Actions
MAX_PAGES_PER_KW_PER_RUN = 2

RAW_GEMINI_KEYS = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_API_KEYS = [k.strip() for k in RAW_GEMINI_KEYS.split(",") if k.strip()]
current_key_index = 0

SENDER_EMAIL = os.environ.get("SENDER_EMAIL", "").strip()
SENDER_PASSWORD = os.environ.get("SENDER_PASSWORD", "").strip()
RECEIVER_EMAIL = os.environ.get("RECEIVER_EMAIL", "").strip() or SENDER_EMAIL

TZ_VN = timezone(timedelta(hours=7))
NOW_VN = datetime.now(TZ_VN)
TODAY_STR = NOW_VN.strftime("%H:%M %d/%m/%Y")
NOW_ISO = NOW_VN.strftime("%Y-%m-%dT%H:%M:%S.999")
BASE_DOMAIN = "muasamcong.mof.gov.vn"

KQLCNT_HEADERS = [
    "Mã TBMT (Key)", "Nhóm Sản Phẩm", "Từ Khóa Khớp", "Số QĐ KQLCNT",
    "Ngày Công Bố KQ", "Tỉnh / TP", "Chủ Đầu Tư", "Tên Gói Thầu",
    "Chi Tiết Thiết Bị / Model / Hãng / Xuất Xứ",
    "Nhà Thầu Trúng Thầu", "Giá Gói Thầu (VND)", "Giá Trúng Thầu (VND)",
    "Tóm Tắt AI", "Link KQLCNT", "Ghi Chú"
]

COMMA_LOCALE_PREFIXES = ("en_", "ja_", "ko_", "zh_", "th_", "ms_", "fil_", "hi_", "ar_", "he_")

# ==============================================================================
# 2. TÊN TAB, GOOGLE SHEET & QUẢN LÝ TRẠNG THÁI LƯU VẾT (TỪ 01/01/2024)
# ==============================================================================
def sanitize_tab_name(raw_name: str) -> str:
    clean = re.sub(r'[\\/*?:\[\]]', " ", str(raw_name).strip())
    clean = re.sub(r"\s+", " ", clean).strip()
    return clean.title()[:90] if clean else "KQLCNT"

def get_target_tab_for_keyword(group_name: str, kw: str) -> str:
    return sanitize_tab_name(group_name if SHEET_PER_GROUP else kw)

def connect_gsheet_client():
    gsheet_id = os.environ.get("GSHEET_ID", "").strip()
    sa_json = os.environ.get("GCP_SERVICE_ACCOUNT_JSON", "").strip()
    if not gsheet_id or not sa_json:
        return None
    try:
        import gspread
        from google.oauth2.service_account import Credentials
        creds_dict = json.loads(sa_json)
        scopes = [
            "https://www.googleapis.com/auth/spreadsheets",
            "https://www.googleapis.com/auth/drive"
        ]
        creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
        return gspread.authorize(creds).open_by_key(gsheet_id)
    except Exception as e:
        print(f"[CẢNH BÁO KẾT NỐI GSHEET] {e}")
        return None

def get_formula_separator_bot(spreadsheet):
    try:
        locale = str(getattr(spreadsheet, "locale", "") or "").strip()
        return "," if locale.lower().startswith(COMMA_LOCALE_PREFIXES) else ";"
    except Exception:
        return ";"

def get_or_create_tab_bot(spreadsheet, tab_name):
    import gspread
    try:
        ws = spreadsheet.worksheet(tab_name)
    except gspread.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(title=tab_name, rows=3000, cols=len(KQLCNT_HEADERS) + 2)

    if not ws.row_values(1):
        ws.append_row(KQLCNT_HEADERS, value_input_option="USER_ENTERED")
        ws.format("1:1", {
            "textFormat": {"bold": True},
            "backgroundColor": {"red": 0.85, "green": 0.95, "blue": 0.88},
            "wrapStrategy": "WRAP"
        })
        ws.freeze(rows=1, cols=1)
    return ws

def sync_single_tab_to_gsheet(sh, tab_name, records):
    if not sh or not records:
        return 0

    ws = get_or_create_tab_bot(sh, tab_name)
    sep = get_formula_separator_bot(sh)
    sync_time_str = datetime.now(TZ_VN).strftime("%H:%M %d/%m/%Y")

    existing = set(k.strip() for k in ws.col_values(1)[1:] if k.strip())
    new_rows = []

    for r in records:
        u_key = f"{r.get('code', '').strip()}-{r.get('notify_ver', '00').strip()}"
        if not u_key or u_key in existing:
            continue
        existing.add(u_key)

        clean_url = str(r.get("detail_url") or "").strip().replace('"', '%22')
        link_formula = f'=HYPERLINK("{clean_url}"{sep} "Xem KQ")' if clean_url else ""

        new_rows.append([
            u_key,
            r.get("group", ""),
            r.get("keyword", ""),
            f"'{r.get('decision_no', '')}" if r.get("decision_no") else "",
            r.get("result_date") or sync_time_str,
            r.get("province", ""),
            r.get("investor", ""),
            r.get("title", ""),
            r.get("models_detail", ""),
            r.get("winner_name", ""),
            r.get("pkg_price", ""),
            r.get("win_price", ""),
            r.get("reason", ""),
            link_formula,
            ""
        ])

    if new_rows:
        ws.append_rows(new_rows, value_input_option="USER_ENTERED")
        ws.format("A2:O3000", {"wrapStrategy": "WRAP", "verticalAlignment": "TOP"})
        print(f"   => [GSHEET] Đã ghi ngay +{len(new_rows)} dòng mới vào tab '{tab_name}'.")
    return len(new_rows)

def load_state_and_existing_keys(sh):
    state_map = {}
    existing_keys_by_tab = {}

    all_pairs = []
    for grp, kws in PRODUCT_GROUPS.items():
        for kw in kws:
            all_pairs.append((kw.strip().lower(), grp, get_target_tab_for_keyword(grp, kw)))

    if not sh:
        return state_map, existing_keys_by_tab, all_pairs

    try:
        ws_titles = {w.title: w for w in sh.worksheets()}

        if "_CRAWL_STATE" in ws_titles:
            rows = ws_titles["_CRAWL_STATE"].get_all_values()
            for r in rows[1:]:
                if r and r[0].strip():
                    kw_l = r[0].strip().lower()
                    state_map[kw_l] = {
                        "keyword": kw_l,
                        "group": r[1].strip() if len(r) > 1 else "",
                        "tab_name": r[2].strip() if len(r) > 2 else sanitize_tab_name(kw_l),
                        "backfill_done": (r[3].strip().upper() == "YES") if len(r) > 3 else False,
                        "next_page": int(r[4]) if len(r) > 4 and r[4].strip().isdigit() else 0,
                        "to_date_cursor": r[5].strip() if len(r) > 5 and r[5].strip() else NOW_ISO,
                        "last_sync": r[6].strip() if len(r) > 6 else "",
                        "total_saved": int(r[7]) if len(r) > 7 and r[7].strip().isdigit() else 0,
                    }
        else:
            ws_state = sh.add_worksheet(title="_CRAWL_STATE", rows=300, cols=9)
            ws_state.append_row([
                "Keyword", "GroupName", "TabName", "BackfillDone",
                "NextPage", "ToDateCursor", "LastSync", "TotalSaved"
            ], value_input_option="USER_ENTERED")

        for _, _, t_name in all_pairs:
            if t_name in ws_titles:
                col1 = ws_titles[t_name].col_values(1)[1:]
                existing_keys_by_tab[t_name] = set(x.strip() for x in col1 if x.strip())
            else:
                existing_keys_by_tab[t_name] = set()

    except Exception as e:
        print(f"[CẢNH BÁO ĐỌC STATE] {e}")

    return state_map, existing_keys_by_tab, all_pairs

def save_state(sh, state_map):
    if not sh or not state_map:
        return
    try:
        try:
            ws_state = sh.worksheet("_CRAWL_STATE")
        except Exception:
            ws_state = sh.add_worksheet(title="_CRAWL_STATE", rows=300, cols=9)

        matrix = [[
            "Keyword", "GroupName", "TabName", "BackfillDone",
            "NextPage", "ToDateCursor", "LastSync", "TotalSaved"
        ]]
        for kw_l, st in state_map.items():
            matrix.append([
                kw_l,
                st.get("group", ""),
                st.get("tab_name", ""),
                "YES" if st.get("backfill_done") else "NO",
                st.get("next_page", 0),
                st.get("to_date_cursor", NOW_ISO),
                st.get("last_sync", ""),
                st.get("total_saved", 0)
            ])
        ws_state.clear()
        ws_state.update(values=matrix, range_name="A1", value_input_option="USER_ENTERED")
        print("   => [STATE] Đã lưu trạng thái phân trang vào tab '_CRAWL_STATE'.")
    except Exception as e:
        print(f"[CẢNH BÁO LƯU STATE] {e}")

# ==============================================================================
# 3. KHỞI TẠO CHROME & XỬ LÝ DỮ LIỆU KQLCNT
# ==============================================================================
def init_driver():
    chrome_options = Options()
    chrome_options.add_argument("--headless=new")
    chrome_options.add_argument("--no-sandbox")
    chrome_options.add_argument("--disable-dev-shm-usage")
    chrome_options.add_argument("--disable-gpu")
    chrome_options.add_argument("--window-size=1920,1080")
    chrome_options.add_argument("--disable-blink-features=AutomationControlled")
    chrome_options.add_argument(
        "user-agent=Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
    )
    return webdriver.Chrome(service=Service(ChromeDriverManager().install()), options=chrome_options)

def format_currency(val):
    if val is None or val == "":
        return "Chưa công khai"
    try:
        if isinstance(val, list) and len(val) > 0:
            val = val[0]
        num = float(val)
        if num <= 0:
            return "Chưa công khai"
        return f"{int(num):,} VND".replace(",", ".")
    except Exception:
        return str(val)

def format_date_str(date_str):
    if not date_str:
        return "Chưa xác định"
    try:
        clean_str = str(date_str).split(".")[0].replace("Z", "")
        dt_obj = datetime.strptime(clean_str, "%Y-%m-%dT%H:%M:%S")
        return dt_obj.strftime("%H:%M %d/%m/%Y")
    except Exception:
        return str(date_str)

def extract_province_nationwide(item):
    locs = item.get("locations") or item.get("bidLocation") or []
    provs = []
    if isinstance(locs, list):
        for loc in locs:
            if isinstance(loc, dict):
                p = str(loc.get("provName") or "").strip()
                if p:
                    provs.append(p)
    return ", ".join(list(dict.fromkeys(provs))) if provs else "Toàn quốc"

def is_pure_new_equipment_purchase(title: str, bid_field: str, target_goods_items: list) -> bool:
    t_low = (title or "").lower().strip()
    bf = (bid_field or "").strip().upper()

    if any(excl in t_low for excl in EXCLUDE_NON_MEDICAL_PATTERNS):
        return False
    if bf == "PTV" and any(k in t_low for k in ["sửa chữa", "bảo trì", "bảo dưỡng", "thay thế", "cải tạo"]):
        return False
    if any(k in t_low for k in NON_NEW_DEVICE_KEYWORDS):
        return False
    if target_goods_items:
        goods_names = " ".join((g.get("ten_thiet_bi") or "").lower() for g in target_goods_items)
        if any(k in goods_names for k in ["sửa chữa", "thay thế linh kiện", "phụ kiện thay thế", "bảo trì", "bảo dưỡng"]):
            return False
    return True

def get_kqlcnt_detail_and_items(driver, input_result_id, notify_id, notify_no, notify_ver="00"):
    js_get_result = """
    var callback = arguments[arguments.length - 1];
    var inputResultId = arguments[0];
    var notifyId = arguments[1];

    async function fetchResult() {
        let targetId = inputResultId || notifyId;
        if (!targetId) { callback(null); return; }
        try {
            let r = await fetch('/o/egp-portal-contractor-selection-v2/services/expose/contractor-input-result/get', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'Accept': 'application/json, text/plain, */*' },
                body: JSON.stringify({ id: targetId })
            });
            if (r.ok) {
                callback(await r.json());
                return;
            }
        } catch (e) {}
        callback(null);
    }
    fetchResult();
    """
    winners = []
    win_prices = []
    decision_no = ""
    goods_items = []

    try:
        data = driver.execute_async_script(js_get_result, input_result_id, notify_id)
        if not isinstance(data, dict):
            return winners, win_prices, decision_no, goods_items

        dto = data.get("bideContractorInputResultDTO") or data
        if isinstance(dto, dict):
            decision_no = str(dto.get("decisionNo") or "").strip()

            for lot in (dto.get("lotResultDTO") or []):
                if not isinstance(lot, dict):
                    continue

                for c in (lot.get("contractorList") or []):
                    if not isinstance(c, dict):
                        continue
                    if c.get("bidResult") in [1, "1", None]:
                        v_name = str(c.get("ventureName") or "").strip()
                        o_name = str(c.get("orgFullname") or "").strip()
                        display_c = f"{v_name} ({o_name})" if (v_name and o_name and v_name != o_name) else (v_name or o_name)
                        if display_c:
                            winners.append(display_c)
                        w_p = c.get("bidWiningPrice") or c.get("lotFinalPrice") or c.get("lotPrice")
                        if w_p:
                            win_prices.append(format_currency(w_p))

                raw_goods = lot.get("goodsList")
                if raw_goods:
                    try:
                        g_arr = json.loads(raw_goods) if isinstance(raw_goods, str) else raw_goods
                        if isinstance(g_arr, list):
                            for g_entry in g_arr:
                                fv = (g_entry or {}).get("formValue")
                                if isinstance(fv, str):
                                    fv = json.loads(fv)
                                tbl = (((fv or {}).get("lotContent") or {}).get("Table")) or []
                                for row in tbl:
                                    if isinstance(row, dict):
                                        g_name = str(row.get("name") or "").strip()
                                        if g_name:
                                            goods_items.append({
                                                "ten_thiet_bi": g_name,
                                                "model": str(row.get("codeGood") or row.get("code") or "").strip(),
                                                "hang_sx": str(row.get("labelGood") or row.get("manufacturer") or "").strip(),
                                                "xuat_xu": str(row.get("origin") or "").strip(),
                                                "so_luong": row.get("qty", ""),
                                                "don_vi": str(row.get("uom") or "").strip(),
                                            })
                    except Exception:
                        pass
    except Exception as e:
        print(f"[CẢNH BÁO BÓC TÁCH KQLCNT {notify_no}] {e}")

    return list(dict.fromkeys(winners)), list(dict.fromkeys(win_prices)), decision_no, goods_items

def build_kqlcnt_url(item, code, notify_ver):
    notify_id = str(item.get("id") or item.get("notifyId") or "")
    input_res_id = str(item.get("inputResultId") or "")
    bid_open_id = str(item.get("bidOpenId") or "")
    plan_no = str(item.get("planNo") or "")
    bid_form = str(item.get("bidForm") or "DTRR")
    return (
        f"https://{BASE_DOMAIN}/vi/web/guest/contractor-selection?"
        f"p_p_id=egpportalcontractorselectionv2_WAR_egpportalcontractorselectionv2"
        f"&p_p_lifecycle=0&p_p_state=normal&p_p_mode=view"
        f"&_egpportalcontractorselectionv2_WAR_egpportalcontractorselectionv2_render=detail-v2"
        f"&type=es-notify-contractor&stepCode=notify-contractor-step-4-kqlcnt"
        f"&id={notify_id}&notifyId={notify_id}&inputResultId={input_res_id}&bidOpenId={bid_open_id}"
        f"&processApply=LDT&bidMode=1_MTHS&notifyNo={code}&notifyVersion={notify_ver}"
        f"&planNo={plan_no}&step=kqlcnt&isInternet=1&bidForm={bid_form}"
    )

def get_latest_token_from_perf(driver):
    js_tok = """
    let token = '';
    let entries = window.performance.getEntriesByType('resource');
    for (let i = entries.length - 1; i >= 0; i--) {
        let e = entries[i];
        if (e.name && e.name.includes('token=')) {
            let m = e.name.match(/token=([^&]+)/);
            if (m) { token = m[1]; break; }
        }
    }
    return token;
    """
    return driver.execute_script(js_tok) or ""

def refresh_session_token(driver, kw_hint="nội soi"):
    driver.execute_script("window.performance.clearResourceTimings();")
    try:
        inputs = driver.find_elements(By.CSS_SELECTOR, "input[type='text'], input[placeholder*='tìm'], input[placeholder*='Tìm']")
        for inp in inputs:
            if inp.is_displayed():
                inp.click()
                inp.send_keys(Keys.CONTROL, "a")
                inp.send_keys(Keys.BACKSPACE)
                inp.send_keys(kw_hint)
                inp.send_keys(Keys.RETURN)
                time.sleep(5)
                tok = get_latest_token_from_perf(driver)
                if tok:
                    return tok
                break
    except Exception:
        pass
    driver.get(f"https://{BASE_DOMAIN}/web/guest/contractor-selection?render=index")
    time.sleep(8)
    return get_latest_token_from_perf(driver)

# ==============================================================================
# 4. PHÂN TÍCH AI & GỬI EMAIL
# ==============================================================================
_CACHED_GEMINI_MODELS = None

def get_prioritized_gemini_models(client):
    global _CACHED_GEMINI_MODELS
    if _CACHED_GEMINI_MODELS:
        return _CACHED_GEMINI_MODELS

    preferred = [
        "gemini-3.5-flash-lite",
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-3.5-flash",
        "gemini-3.8-flash",
    ]
    try:
        avail = set()
        for m in client.models.list():
            mid = (getattr(m, "name", "") or "").replace("models/", "").strip()
            sup = getattr(m, "supported_actions", []) or []
            if sup and "generateContent" not in sup:
                continue
            if "flash" in mid.lower() and not any(x in mid.lower() for x in ["embedding", "imagen", "veo", "tts", "audio", "live"]):
                avail.add(mid)
        ordered = [m for m in preferred if m in avail] + [m for m in sorted(avail, reverse=True) if m not in preferred]
        if ordered:
            _CACHED_GEMINI_MODELS = ordered[:5]
            return _CACHED_GEMINI_MODELS
    except Exception:
        pass
    _CACHED_GEMINI_MODELS = preferred
    return _CACHED_GEMINI_MODELS

def analyze_items_with_ai(items):
    global current_key_index
    if not items or not GEMINI_API_KEYS:
        return items

    from google import genai
    from google.genai import types

    init_client = genai.Client(api_key=GEMINI_API_KEYS[current_key_index])
    models_to_try = get_prioritized_gemini_models(init_client)
    out = []

    for i in range(0, len(items), 8):
        batch = items[i:i + 8]
        prompt = f"""
Bạn là chuyên gia thẩm định kết quả trúng thầu thiết bị y tế mua mới.
Hãy kiểm tra từng gói thầu trong danh sách:
1. Giữ nguyên mọi trường gốc.
2. Thêm trường boolean "is_new_equipment": đặt false nếu là sửa chữa, thay thế linh kiện, bảo trì, bảo dưỡng, phụ kiện, vật tư tiêu hao hoặc ngoài y tế; đặt true nếu là mua sắm/cung cấp thiết bị y tế mới.
3. Thêm trường "reason": CHỈ tóm tắt các thiết bị nằm trong "matched_goods_items" (khớp từ khóa/nhóm), bỏ qua các mặt hàng khác không liên quan trong cùng gói thầu. Nêu rõ tên thiết bị, model/hãng/xuất xứ/số lượng, nhà thầu trúng và giá trúng thầu.
4. Trả về đúng mảng JSON thuần túy (không markdown).

Danh sách:
{json.dumps(batch, ensure_ascii=False, indent=2)}
"""
        done_batch = None
        for model_name in models_to_try:
            k_idx = current_key_index
            while k_idx < len(GEMINI_API_KEYS):
                client = genai.Client(api_key=GEMINI_API_KEYS[k_idx])
                for attempt in range(2):
                    try:
                        resp = client.models.generate_content(
                            model=model_name,
                            contents=prompt,
                            config=types.GenerateContentConfig(response_mime_type="application/json")
                        )
                        if resp and resp.text:
                            current_key_index = k_idx
                            parsed = json.loads(resp.text.strip())
                            if isinstance(parsed, list):
                                done_batch = [x for x in parsed if x.get("is_new_equipment", True) is not False]
                                break
                    except Exception as e:
                        err = str(e)
                        if any(q in err.lower() for q in ["429", "resource_exhausted", "quota"]):
                            k_idx += 1
                            break
                        if "503" in err or "unavailable" in err.lower():
                            if attempt == 0:
                                time.sleep(2 + random.uniform(0.5, 2.0))
                                continue
                            k_idx = len(GEMINI_API_KEYS)
                            break
                        k_idx = len(GEMINI_API_KEYS)
                        break
                if done_batch is not None:
                    break
            if done_batch is not None:
                break
        out.extend(done_batch if done_batch is not None else batch)
        time.sleep(0.6)
    return out

def send_email_report(results_by_tab, state_map):
    if not RECEIVER_EMAIL or not SENDER_EMAIL or not SENDER_PASSWORD:
        return
    receivers = [e.strip() for e in RECEIVER_EMAIL.replace("\n", "").split(",") if e.strip()]
    total_new = sum(len(v) for v in results_by_tab.values())

    state_rows = ""
    for kw_l, st in state_map.items():
        status_txt = (
            "<span style='color:#2e7d32;font-weight:bold;'>Xong lịch sử (Đang theo dõi mới)</span>"
            if st.get("backfill_done")
            else f"<span style='color:#d9534f;'>Đang quét tiếp (Trang {st.get('next_page', 0)} | Mốc {st.get('to_date_cursor', '')[:10]})</span>"
        )
        state_rows += f"""
        <tr>
            <td>{kw_l}</td>
            <td><b>{st.get('tab_name')}</b></td>
            <td align="center"><b>{st.get('total_saved', 0)}</b></td>
            <td>{status_txt}</td>
        </tr>
        """

    sections = ""
    for tab_name, rows_data in results_by_tab.items():
        if not rows_data:
            continue
        tr_html = ""
        for idx, r in enumerate(rows_data[:25], 1):
            tr_html += f"""
            <tr>
                <td align="center">{idx}</td>
                <td><b>{r.get('code')}</b><br><small>{r.get('result_date')}</small></td>
                <td><b>{r.get('title')}</b><br><small style="color:#0275d8;white-space:pre-line;">{r.get('models_detail')}</small></td>
                <td>{r.get('investor')}<br><b>({r.get('province')})</b></td>
                <td><b style="color:#2e7d32;">{r.get('winner_name')}</b></td>
                <td align="right"><b style="color:#d9534f;">{r.get('win_price')}</b></td>
                <td><small>{r.get('reason') or ''}</small></td>
                <td align="center"><a href="{r.get('detail_url')}" target="_blank">Xem</a></td>
            </tr>
            """
        sections += f"""
        <h3 style="color:#0275d8;">Tab: {tab_name} (+{len(rows_data)} gói thiết bị mới)</h3>
        <table border="1" cellpadding="6" cellspacing="0" style="border-collapse:collapse;width:100%;font-size:12px;">
            <tr style="background:#eef6ff;">
                <th>STT</th><th>Mã TBMT</th><th>Tên Gói & Thiết Bị Khớp</th><th>Chủ Đầu Tư</th>
                <th>Nhà Thầu Trúng</th><th>Giá Trúng</th><th>Tóm Tắt</th><th>Link</th>
            </tr>
            {tr_html}
        </table>
        """

    html = f"""
    <div style="font-family:Arial,sans-serif;padding:18px;">
        <h2 style="color:#2e7d32;">BÁO CÁO KQLCNT THIẾT BỊ MỚI TOÀN QUỐC (+{total_new} GÓI)</h2>
        <p>Thời gian chạy: <b>{TODAY_STR}</b></p>
        <h4>Tiến độ lưu vết (từ 01/01/2024):</h4>
        <table border="1" cellpadding="5" cellspacing="0" style="border-collapse:collapse;font-size:12px;">
            <tr style="background:#e8f5e9;"><th>Từ Khóa</th><th>Tab GS</th><th>Đã Lưu</th><th>Trạng Thái</th></tr>
            {state_rows}
        </table>
        {sections}
    </div>
    """

    msg = MIMEMultipart("alternative")
    msg["Subject"] = f"[KQLCNT Thiết Bị Mới] +{total_new} gói ({TODAY_STR})"
    msg["From"] = SENDER_EMAIL
    msg["To"] = ", ".join(receivers)
    msg.attach(MIMEText(html, "html"))
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as srv:
            srv.login(SENDER_EMAIL, SENDER_PASSWORD)
            srv.sendmail(SENDER_EMAIL, receivers, msg.as_string())
        print("[SUCCESS] Đã gửi email báo cáo.")
    except Exception as e:
        print(f"[LỖI GỬI EMAIL] {e}")

# ==============================================================================
# 5. MAIN: LƯU _CRAWL_STATE VÀ GHI GOOGLE SHEET NGAY SAU MỖI TỪ KHÓA
# ==============================================================================
def main():
    sh = connect_gsheet_client()
    state_map, existing_keys_by_tab, all_pairs = load_state_and_existing_keys(sh)

    driver = init_driver()
    final_by_tab = {t_name: [] for _, _, t_name in all_pairs}

    js_search = """
    var callback = arguments[arguments.length - 1];
    var kw = arguments[0];
    var pageNum = arguments[1];
    var pageSize = arguments[2];
    var token = arguments[3];
    var fromDate = arguments[4];
    var toDate = arguments[5];

    let url = '/o/egp-portal-contractor-selection-v2/services/smart/search';
    if (token) url += '?token=' + token;

    const payload = [{
        pageSize: pageSize,
        pageNumber: String(pageNum),
        query: [{
            index: "es-contractor-selection",
            keyWord: kw,
            matchType: "all-1",
            matchFields: ["notifyNo", "bidName"],
            filters: [
                { fieldName: "type", searchType: "in", fieldValues: ["es-notify-contractor"] },
                { fieldName: "stepCode", searchType: "in", fieldValues: ["notify-contractor-step-4-kqlcnt"] },
                { fieldName: "publicDateKqlcnt", searchType: "range", from: fromDate, to: toDate }
            ]
        }]
    }];

    fetch(url, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
        body: JSON.stringify(payload)
    })
    .then(async r => {
        const txt = await r.text();
        try { callback({ status: r.status, body: JSON.parse(txt) }); }
        catch (e) { callback({ status: r.status, raw: txt.substring(0, 200) }); }
    })
    .catch(err => callback({ error: err.toString() }));
    """

    try:
        print(f"-> Mở phiên Mua Sắm Công quét KQLCNT toàn quốc (từ 01/01/2024 -> {TODAY_STR})...")
        driver.get(f"https://{BASE_DOMAIN}/web/guest/contractor-selection?render=index")
        time.sleep(9)

        token_val = get_latest_token_from_perf(driver) or refresh_session_token(driver, "nội soi")
        api_calls = 0

        for kw_low, grp_name, tab_name in all_pairs:
            tab_existing = existing_keys_by_tab.setdefault(tab_name, set())
            st = state_map.setdefault(kw_low, {
                "keyword": kw_low,
                "group": grp_name,
                "tab_name": tab_name,
                "backfill_done": False,
                "next_page": 0,
                "to_date_cursor": NOW_ISO,
                "last_sync": "",
                "total_saved": len(tab_existing)
            })
            st["group"] = grp_name
            st["tab_name"] = tab_name

            if not st["backfill_done"]:
                from_iso = HISTORICAL_START_ISO
                to_iso = st["to_date_cursor"]
                page_num = st["next_page"]
                max_pages = MAX_PAGES_PER_KW_PER_RUN
                print(f"\n-> [{grp_name} | Tab: {tab_name}] Từ khóa '{kw_low}' | LỊCH SỬ (01/01/2024 -> {to_iso[:10]}, trang {page_num})")
            else:
                last_dt = None
                if st.get("last_sync"):
                    try:
                        last_dt = datetime.fromisoformat(st["last_sync"]) - timedelta(minutes=30)
                    except Exception:
                        last_dt = None
                if not last_dt:
                    last_dt = NOW_VN - timedelta(hours=48)
                from_iso = last_dt.strftime("%Y-%m-%dT%H:%M:%S.000")
                to_iso = NOW_ISO
                page_num = 0
                max_pages = 3
                print(f"\n-> [{grp_name} | Tab: {tab_name}] Từ khóa '{kw_low}' | CẬP NHẬT MỚI ({from_iso[:16]} -> {to_iso[:16]})")

            group_kws = [k.strip().lower() for k in PRODUCT_GROUPS.get(grp_name, [])] if SHEET_PER_GROUP else []
            active_item_kws = [kw_low] if ONLY_EXACT_KW_IN_ITEM else list(dict.fromkeys([kw_low] + group_kws))

            pages_done = 0
            reached_end = False
            oldest_kqlcnt_date = None
            kw_matched_items = []

            while pages_done < max_pages:
                if api_calls >= 12:
                    new_t = refresh_session_token(driver, kw_low)
                    if new_t:
                        token_val = new_t
                    api_calls = 0

                raw_res = driver.execute_async_script(
                    js_search, kw_low, page_num, SERVER_MAX_PAGE_SIZE, token_val, from_iso, to_iso
                )
                api_calls += 1
                res = raw_res.get("body") if isinstance(raw_res, dict) else raw_res
                data_list = []

                if isinstance(res, list) and res and isinstance(res[0], dict):
                    data_list = res[0].get("page", {}).get("content", [])
                elif isinstance(res, dict):
                    data_list = res.get("page", {}).get("content", [])

                if not data_list:
                    reached_end = True
                    break

                pages_done += 1

                for item in data_list:
                    if not isinstance(item, dict):
                        continue

                    kqlcnt_dt = str(item.get("publicDateKqlcnt") or item.get("decisionDate") or item.get("publicDate") or "").strip()
                    if kqlcnt_dt and (oldest_kqlcnt_date is None or kqlcnt_dt < oldest_kqlcnt_date):
                        oldest_kqlcnt_date = kqlcnt_dt

                    notify_id = str(item.get("id") or item.get("notifyId") or "").strip()
                    code = str(item.get("notifyNo") or item.get("bidNo") or notify_id).strip()
                    notify_ver = str(item.get("notifyVersion") or "00").strip()
                    u_key = f"{code}-{notify_ver}"

                    if not code or u_key in tab_existing:
                        continue

                    bid_name_raw = item.get("bidName")
                    title = str(bid_name_raw[0] if isinstance(bid_name_raw, list) and bid_name_raw else (bid_name_raw or "")).replace("\n", " ").strip()
                    investor = str(item.get("investorName") or item.get("procuringEntityName") or "").strip()
                    bid_field = str(item.get("bidField") or "").strip()
                    input_res_id = str(item.get("inputResultId") or "").strip()

                    search_winners = item.get("winningContractorName") or item.get("contractorName") or []
                    if isinstance(search_winners, str):
                        search_winners = [search_winners]
                    search_win_price = format_currency(item.get("bidWinningPrice"))
                    pkg_price = format_currency(item.get("bidPrice") or item.get("priceInit"))

                    deep_winners, deep_prices, decision_no, goods_items = get_kqlcnt_detail_and_items(
                        driver, input_res_id, notify_id, code, notify_ver
                    )

                    matched_goods_items = []
                    for g in goods_items:
                        item_text = f"{g.get('ten_thiet_bi', '')} {g.get('model', '')} {g.get('hang_sx', '')}".lower()
                        if any(k in item_text for k in active_item_kws):
                            matched_goods_items.append(g)

                    if goods_items:
                        if not matched_goods_items:
                            continue
                    else:
                        if not any(k in title.lower() for k in active_item_kws):
                            continue

                    if not is_pure_new_equipment_purchase(title, bid_field, matched_goods_items):
                        continue

                    tab_existing.add(u_key)

                    final_winners = deep_winners or [str(x).strip() for x in search_winners if str(x).strip()]
                    final_win_prices = deep_prices or ([search_win_price] if search_win_price != "Chưa công khai" else [])

                    brands = list(dict.fromkeys([g["hang_sx"] for g in matched_goods_items if g.get("hang_sx")]))
                    models_info = list(dict.fromkeys([
                        f"{g['ten_thiet_bi']} | Model: {g['model'] or '-'} | Hãng: {g['hang_sx'] or '-'} | XX: {g['xuat_xu'] or '-'} | SL: {g['so_luong'] or '-'}"
                        for g in matched_goods_items
                    ]))

                    kw_matched_items.append({
                        "code": code,
                        "notify_ver": notify_ver,
                        "group": grp_name,
                        "tab_name": tab_name,
                        "keyword": kw_low,
                        "decision_no": decision_no,
                        "result_date": format_date_str(kqlcnt_dt),
                        "province": extract_province_nationwide(item),
                        "investor": investor,
                        "title": title,
                        "pkg_price": pkg_price,
                        "winner_name": "; ".join(final_winners) if final_winners else "Xem chi tiết",
                        "win_price": "; ".join(final_win_prices) if final_win_prices else pkg_price,
                        "brands_detected": ", ".join(brands) if brands else kw_low.upper(),
                        "models_detail": "\n".join(models_info),
                        "matched_goods_items": matched_goods_items[:15],
                        "detail_url": build_kqlcnt_url(item, code, notify_ver)
                    })

                if len(data_list) < SERVER_MAX_PAGE_SIZE:
                    reached_end = True
                    break
                page_num += 1
                time.sleep(0.3)

            analyzed_kw_items = analyze_items_with_ai(kw_matched_items) if kw_matched_items else []
            final_by_tab.setdefault(tab_name, []).extend(analyzed_kw_items)

            # Ghi ngay dữ liệu của từ khóa này vào tab Google Sheet
            sync_single_tab_to_gsheet(sh, tab_name, analyzed_kw_items)

            # Cập nhật con trỏ phân trang và lưu ngay vào _CRAWL_STATE sau mỗi từ khóa
            if not st["backfill_done"]:
                if reached_end:
                    st["backfill_done"] = True
                    st["next_page"] = 0
                    st["last_sync"] = NOW_VN.isoformat()
                    print(f"   => [HOÀN TẤT LỊCH SỬ] Từ khóa '{kw_low}' đã quét xong từ 01/01/2024 đến nay.")
                else:
                    if page_num >= 180 and oldest_kqlcnt_date:
                        st["to_date_cursor"] = oldest_kqlcnt_date
                        st["next_page"] = 0
                    else:
                        st["next_page"] = page_num
                    print(f"   => [ĐÃ LƯU VẾT] Từ khóa '{kw_low}' dừng ở trang {st['next_page']}, lần sau chạy tiếp.")
            else:
                st["last_sync"] = NOW_VN.isoformat()

            st["total_saved"] = len(tab_existing)
            save_state(sh, state_map)

        with open("latest_results.json", "w", encoding="utf-8") as f:
            json.dump(final_by_tab, f, ensure_ascii=False, indent=2)

        send_email_report(final_by_tab, state_map)
    finally:
        driver.quit()

if __name__ == "__main__":
    main()
