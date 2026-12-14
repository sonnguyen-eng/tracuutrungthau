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
# 1. CẤU HÌNH BIẾN MÔI TRƯỜNG & DANH SÁCH TỪ KHÓA (MỖI TỪ KHÓA = 1 TAB GSHEET)
# ==============================================================================
RAW_GEMINI_KEYS = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_API_KEYS = [k.strip() for k in RAW_GEMINI_KEYS.split(",") if k.strip()]
current_key_index = 0

SENDER_EMAIL = os.environ.get("SENDER_EMAIL", "").strip()
SENDER_PASSWORD = os.environ.get("SENDER_PASSWORD", "").strip()
RECEIVER_EMAIL = os.environ.get("RECEIVER_EMAIL", "").strip() or SENDER_EMAIL

EVENT_NAME_ENV = os.environ.get("GITHUB_EVENT_NAME", "").strip()
CUSTOM_TARGETS_ENV = os.environ.get("TARGET_BRANDS_DEVICES", "").strip()

# Danh sách từ khóa mặc định nếu chưa khai báo Secret TARGET_BRANDS_DEVICES
DEFAULT_KEYWORDS = [
    "fujifilm",
    "olympus",
    "karl storz",
    "siemens",
    "nội soi",
    "ống soi",
    "cắt lớp vi tính",
    "cộng hưởng từ",
    "máy siêu âm",
    "pacs"
]

if CUSTOM_TARGETS_ENV:
    TARGET_KEYWORDS = list(dict.fromkeys(
        [x.strip().lower() for x in CUSTOM_TARGETS_ENV.split(",") if x.strip()]
    ))
else:
    TARGET_KEYWORDS = DEFAULT_KEYWORDS

# Mốc bắt đầu thu thập dữ liệu lịch sử: 01/01/2024
HISTORICAL_START_ISO = "2024-01-01T00:00:00.000"

# Giới hạn số trang quét cho MỖI từ khóa trong 1 phiên chạy để chống Timeout & Quota Token
# (50 bản ghi/trang x 4 trang = tối đa 200 gói mới/từ khóa mỗi lần chạy; lần sau chạy tiếp trang kế tiếp)
SERVER_MAX_PAGE_SIZE = 50
MAX_PAGES_PER_KW_PER_RUN = 4

# Quét TOÀN QUỐC (63 tỉnh/thành)
FILTER_14_PROVINCES_ONLY = False

EXCLUDE_NON_MEDICAL_PATTERNS = [
    "thẩm định giá đất", "thi hành bản án", "tuần tra, kiểm tra rừng",
    "dây chuyền kiểm định phương tiện", "cầu đi bộ", "tái định cư",
    "công viên", "nhà văn hóa", "trường tiểu học", "trường thcs", "trường thpt",
    "trụ sở văn phòng", "hệ thống chiếu sáng", "khám sức khỏe",
    "dịch vụ chụp x-quang", "xe lưu động", "ốp gạch", "sơn tường",
    "vệ sinh công nghiệp", "giặt là", "cây xanh"
]

CONSUMABLE_MEDICAL_TERMS = [
    "phim x-quang", "phim chụp", "bơm, kim tiêm", "bơm kim tiêm",
    "dây truyền", "găng tay", "bông, dung dịch", "băng, gạc",
    "vật tư tiêu hao", "hóa chất xét nghiệm", "sinh phẩm"
]

TZ_VN = timezone(timedelta(hours=7))
NOW_VN = datetime.now(TZ_VN)
TODAY_STR = NOW_VN.strftime("%H:%M %d/%m/%Y")
NOW_ISO = NOW_VN.strftime("%Y-%m-%dT%H:%M:%S.999")
BASE_DOMAIN = "muasamcong.mof.gov.vn"

# ==============================================================================
# 2. CHUẨN HÓA TÊN TAB GOOGLE SHEET CHO TỪNG TỪ KHÓA & QUẢN LÝ TRẠNG THÁI (STATE)
# ==============================================================================
def make_sheet_tab_name(keyword):
    """Chuyển từ khóa thành tên tab Google Sheet hợp lệ (tối đa 90 ký tự, bỏ ký tự cấm)."""
    clean = re.sub(r'[\\/*?:\[\]]', ' ', str(keyword).strip())
    clean = re.sub(r'\s+', ' ', clean).strip()
    # Viết hoa chữ cái đầu mỗi từ cho đẹp mắt (VD: "fujifilm" -> "Fujifilm", "cắt lớp vi tính" -> "Cắt Lớp Vi Tính")
    return clean.title()[:90] if clean else "KQLCNT"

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

def load_crawl_state_and_existing_keys(sh):
    """
    Đọc trạng thái phân trang từ tab '_CRAWL_STATE' và danh sách khóa đã lưu ở từng tab từ khóa.
    Cấu trúc tab '_CRAWL_STATE':
    [Keyword, TabName, BackfillDone (YES/NO), NextPage, ToDateCursor, LastIncrementalSync, TotalSaved]
    """
    state_map = {}
    existing_keys_by_tab = {}

    if not sh:
        return state_map, existing_keys_by_tab

    try:
        all_ws = sh.worksheets()
        ws_titles = {w.title: w for w in all_ws}

        # 1. Đọc hoặc khởi tạo tab _CRAWL_STATE
        if "_CRAWL_STATE" in ws_titles:
            ws_state = ws_titles["_CRAWL_STATE"]
            rows = ws_state.get_all_values()
            for r in rows[1:]:
                if r and r[0].strip():
                    kw_low = r[0].strip().lower()
                    state_map[kw_low] = {
                        "keyword": kw_low,
                        "tab_name": r[1].strip() if len(r) > 1 else make_sheet_tab_name(kw_low),
                        "backfill_done": (r[2].strip().upper() == "YES") if len(r) > 2 else False,
                        "next_page": int(r[3]) if len(r) > 3 and r[3].strip().isdigit() else 0,
                        "to_date_cursor": r[4].strip() if len(r) > 4 and r[4].strip() else NOW_ISO,
                        "last_inc_sync": r[5].strip() if len(r) > 5 and r[5].strip() else "",
                        "total_saved": int(r[6]) if len(r) > 6 and r[6].strip().isdigit() else 0,
                    }
        else:
            ws_state = sh.add_worksheet(title="_CRAWL_STATE", rows=200, cols=8)
            ws_state.append_row([
                "Keyword", "TabName", "BackfillDone", "NextPage",
                "ToDateCursor", "LastIncrementalSync", "TotalSaved"
            ], value_input_option="USER_ENTERED")

        # 2. Đọc khóa đã có trên từng tab từ khóa để chống trùng tuyệt đối
        for kw in TARGET_KEYWORDS:
            tab_name = make_sheet_tab_name(kw)
            if tab_name in ws_titles:
                vals = ws_titles[tab_name].col_values(1)[1:]
                existing_keys_by_tab[tab_name] = set(v.strip() for v in vals if v.strip())
            else:
                existing_keys_by_tab[tab_name] = set()

    except Exception as e:
        print(f"[CẢNH BÁO ĐỌC STATE GSHEET] {e}")

    return state_map, existing_keys_by_tab

def save_crawl_state(sh, state_map):
    """Lưu lại tiến độ phân trang mới nhất vào tab '_CRAWL_STATE' ngay sau khi quét."""
    if not sh or not state_map:
        return
    try:
        try:
            ws_state = sh.worksheet("_CRAWL_STATE")
        except Exception:
            ws_state = sh.add_worksheet(title="_CRAWL_STATE", rows=200, cols=8)

        rows_to_write = [[
            "Keyword", "TabName", "BackfillDone", "NextPage",
            "ToDateCursor", "LastIncrementalSync", "TotalSaved"
        ]]
        for kw_low, st in state_map.items():
            rows_to_write.append([
                kw_low,
                st.get("tab_name", make_sheet_tab_name(kw_low)),
                "YES" if st.get("backfill_done") else "NO",
                st.get("next_page", 0),
                st.get("to_date_cursor", NOW_ISO),
                st.get("last_inc_sync", ""),
                st.get("total_saved", 0)
            ])

        ws_state.clear()
        ws_state.update(values=rows_to_write, range_name="A1", value_input_option="USER_ENTERED")
        print("-> Đã cập nhật con trỏ tiến độ vào tab '_CRAWL_STATE'.")
    except Exception as e:
        print(f"[CẢNH BÁO LƯU STATE GSHEET] {e}")

# ==============================================================================
# 3. KHỞI TẠO CHROME HEADLESS & CÁC HÀM ĐỊNH DẠNG CHUẨN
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
    """Lấy chính xác tên Tỉnh/Thành phố trên toàn quốc (63 tỉnh/thành)."""
    locations_arr = item.get("locations") or item.get("bidLocation") or []
    provs = []
    if isinstance(locations_arr, list):
        for loc in locations_arr:
            if isinstance(loc, dict):
                p_name = str(loc.get("provName") or "").strip()
                if p_name:
                    provs.append(p_name)
    if provs:
        return ", ".join(list(dict.fromkeys(provs)))
    return "Toàn quốc / Chưa rõ tỉnh"

# ==============================================================================
# 4. DEEP-SCAN CHI TIẾT KQLCNT: NHÀ THẦU TRÚNG, GIÁ TRÚNG & HÀNG HÓA (MODEL/HÃNG)
# ==============================================================================
def get_kqlcnt_detail_and_items(driver, notify_id, notify_no, notify_ver="00", bid_field="HH", bid_form="DTRR"):
    js_deep_scan_kqlcnt = """
    var callback = arguments[arguments.length - 1];
    var notifyId = arguments[0];
    var notifyNo = arguments[1];
    var notifyVer = arguments[2];
    var bidField = arguments[3];
    var bidForm = arguments[4];

    async function runScan() {
        let out = { resultDetail: null, goodsTables: [] };

        let resultEndpoints = [
            '/o/egp-portal-contractor-selection-v2/services/expose/lcnt/bid-result-view/get-by-notify-id',
            '/o/egp-portal-contractor-selection-v2/services/expose/lcnt/bid-result-view/get-by-id'
        ];
        for (let ep of resultEndpoints) {
            try {
                let r = await fetch(ep, {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
                    body: JSON.stringify({ id: notifyId, notifyId: notifyId, notifyNo: notifyNo })
                });
                if (r.ok) {
                    let d = await r.json();
                    if (d && typeof d === 'object' && Object.keys(d).length > 0) {
                        out.resultDetail = d;
                        break;
                    }
                }
            } catch (e) {}
        }

        if (bidForm === 'CGTTRG' || bidForm === 'CGTT') {
            try {
                let r2 = await fetch('/o/egp-portal-contractor-selection-v2/services/lcnt_tbmcgtt_hsmt', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
                    body: JSON.stringify({ id: notifyId, processApply: "LDT" })
                });
                if (r2.ok) out.goodsTables.push(await r2.json());
            } catch (e) {}
        }

        try {
            let r3 = await fetch('/api/unau/portal/ebidinv/get-all-hsmt', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json', 'Accept': 'application/json' },
                body: JSON.stringify({
                    body: {
                        notifyNo: notifyNo,
                        notifyVersion: notifyVer,
                        bidField: bidField || "HH",
                        processType: "LDT"
                    }
                })
            });
            if (r3.ok) out.goodsTables.push(await r3.json());
        } catch (e) {}

        callback(out);
    }

    runScan();
    """
    winners = []
    winning_prices = []
    decision_no = ""
    result_date = ""
    goods_items = []

    try:
        raw = driver.execute_async_script(
            js_deep_scan_kqlcnt,
            notify_id,
            notify_no,
            notify_ver,
            bid_field,
            bid_form
        )
        if not isinstance(raw, dict):
            return winners, winning_prices, decision_no, result_date, goods_items

        res_det = raw.get("resultDetail") or {}
        if isinstance(res_det, dict):
            for k in ["decisionNo", "decisionNoPass", "approvalDecisionNo"]:
                if res_det.get(k):
                    decision_no = str(res_det[k]).strip()
                    break
            for k in ["publicDate", "decisionDate", "approvalDate"]:
                if res_det.get(k):
                    result_date = format_date_str(res_det[k])
                    break

            def extract_winners_recursive(obj):
                if isinstance(obj, dict):
                    c_name = obj.get("contractorName") or obj.get("bidderName") or obj.get("winnerName")
                    w_price = obj.get("winPrice") or obj.get("bidWinPrice") or obj.get("winningPrice") or obj.get("contractPrice")
                    is_win = obj.get("isWin") or obj.get("status") in ["WIN", "TRUNG_THAU", "01"]
                    if c_name and (w_price or is_win):
                        winners.append(str(c_name).strip())
                        if w_price:
                            winning_prices.append(format_currency(w_price))
                    for v in obj.values():
                        extract_winners_recursive(v)
                elif isinstance(obj, list):
                    for el in obj:
                        extract_winners_recursive(el)

            extract_winners_recursive(res_det)

        for tbl_block in (raw.get("goodsTables") or []):
            if not isinstance(tbl_block, dict):
                continue
            for dto in (tbl_block.get("bidInvBiddingDTO") or []):
                if isinstance(dto, dict) and dto.get("formValue"):
                    try:
                        fv = json.loads(dto["formValue"])
                        for row in (fv.get("Table") or []):
                            if isinstance(row, dict):
                                g_name = str(row.get("name") or "").strip()
                                if g_name:
                                    goods_items.append({
                                        "ten_thiet_bi": g_name,
                                        "model": str(row.get("code") or "").strip(),
                                        "hang_sx": str(row.get("manufacture") or row.get("brand") or "").strip(),
                                        "xuat_xu": str(row.get("goodsOrigin") or "").strip(),
                                        "so_luong": row.get("qty", ""),
                                        "don_vi": str(row.get("uom") or "").strip(),
                                        "don_gia": format_currency(row.get("unitPrice") or row.get("price"))
                                    })
                    except Exception:
                        pass
    except Exception as e:
        print(f"[CẢNH BÁO DEEP-SCAN KQLCNT {notify_no}] {e}")

    return (
        list(dict.fromkeys(winners)),
        list(dict.fromkeys(winning_prices)),
        decision_no,
        result_date,
        goods_items
    )

def build_kqlcnt_url(item, code, notify_ver):
    notify_id = str(item.get("id") or item.get("notifyId") or "")
    plan_no = str(item.get("planNo") or "")
    bid_form = str(item.get("bidForm") or "DTRR")
    return (
        f"https://{BASE_DOMAIN}/web/guest/contractor-selection?"
        f"p_p_id=egpportalcontractorselectionv2_WAR_egpportalcontractorselectionv2"
        f"&p_p_lifecycle=0&p_p_state=normal&p_p_mode=view"
        f"&_egpportalcontractorselectionv2_WAR_egpportalcontractorselectionv2_render=detail-v2"
        f"&type=es-notify-contractor"
        f"&stepCode=notify-contractor-step-2-kqlcnt"
        f"&notifyNo={code}&notifyVersion={notify_ver}"
        f"&id={notify_id}&notifyId={notify_id}&planNo={plan_no}&bidForm={bid_form}"
        f"&step=kqlcnt&caseKHKQ=1"
    )

# ==============================================================================
# 5. TRÍCH XUẤT TOKEN SESSION & QUÉT LỊCH SỬ / CẬP NHẬT MỚI THEO TỪNG TỪ KHÓA
# ==============================================================================
def get_latest_token_from_perf(driver):
    js_get_token = """
    let token = '';
    let entries = window.performance.getEntriesByType('resource');
    for (let i = entries.length - 1; i >= 0; i--) {
        let e = entries[i];
        if (e.name && e.name.includes('token=')) {
            let match = e.name.match(/token=([^&]+)/);
            if (match) { token = match[1]; break; }
        }
    }
    return token;
    """
    return driver.execute_script(js_get_token) or ""

def refresh_session_token(driver, kw_hint="y tế"):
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
                new_tok = get_latest_token_from_perf(driver)
                if new_tok:
                    return new_tok
                break
    except Exception:
        pass
    driver.get(f"https://{BASE_DOMAIN}/web/guest/contractor-selection?render=index")
    time.sleep(8)
    return get_latest_token_from_perf(driver)

def fetch_kqlcnt_by_keyword_with_checkpoint(driver, state_map, existing_keys_by_tab):
    print(f"=== BẮT ĐẦU QUÉT KQLCNT TOÀN QUỐC ({len(TARGET_KEYWORDS)} TỪ KHÓA -> {len(TARGET_KEYWORDS)} TAB GSHEET) ===")
    driver.get(f"https://{BASE_DOMAIN}/web/guest/contractor-selection?render=index")
    time.sleep(9)

    token_val = get_latest_token_from_perf(driver) or refresh_session_token(driver, "nội soi")
    api_calls = 0
    results_by_tab = {}

    js_search_kqlcnt = """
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
            matchFields: ["notifyNo", "bidName", "generalTasks"],
            filters: [
                { fieldName: "type", searchType: "in", fieldValues: ["es-notify-contractor"] },
                { fieldName: "caseKHKQ", searchType: "in", fieldValues: ["1"] },
                { fieldName: "publicDate", searchType: "range", from: fromDate, to: toDate }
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

    for kw in TARGET_KEYWORDS:
        kw_low = kw.strip().lower()
        tab_name = make_sheet_tab_name(kw_low)
        results_by_tab.setdefault(tab_name, [])
        tab_existing_keys = existing_keys_by_tab.setdefault(tab_name, set())

        # Khởi tạo state nếu từ khóa này lần đầu được thêm
        st = state_map.setdefault(kw_low, {
            "keyword": kw_low,
            "tab_name": tab_name,
            "backfill_done": False,
            "next_page": 0,
            "to_date_cursor": NOW_ISO,
            "last_inc_sync": "",
            "total_saved": len(tab_existing_keys)
        })
        st["tab_name"] = tab_name

        # Xác định chế độ chạy cho từ khóa này:
        # Chế độ A (Backfill lịch sử 01/01/2024 -> to_date_cursor): Nếu backfill_done == False
        # Chế độ B (Cập nhật mới hàng ngày): Nếu backfill_done == True
        if not st["backfill_done"]:
            mode_label = f"LỊCH SỬ (01/01/2024 -> {st['to_date_cursor'][:10]}, tiếp tục từ trang {st['next_page']})"
            from_date_str = HISTORICAL_START_ISO
            to_date_str = st["to_date_cursor"]
            page_num = st["next_page"]
            max_pages_this_run = MAX_PAGES_PER_KW_PER_RUN
        else:
            last_sync_dt = None
            if st.get("last_inc_sync"):
                try:
                    last_sync_dt = datetime.fromisoformat(st["last_inc_sync"]) - timedelta(minutes=30)
                except Exception:
                    last_sync_dt = None
            if not last_sync_dt:
                last_sync_dt = NOW_VN - timedelta(hours=48)
            from_date_str = last_sync_dt.strftime("%Y-%m-%dT%H:%M:%S.000")
            to_date_str = NOW_ISO
            page_num = 0
            max_pages_this_run = 6
            mode_label = f"CẬP NHẬT MỚI ({from_date_str[:16]} -> {to_date_str[:16]})"

        print(f"\n-> Từ khóa '{kw_low}' [Tab: {tab_name}] | Chế độ: {mode_label}")

        pages_scanned = 0
        reached_end_of_query = False
        total_elements = None
        oldest_pub_date_in_batch = None

        while pages_scanned < max_pages_this_run:
            if api_calls >= 12:
                new_tok = refresh_session_token(driver, kw_low)
                if new_tok:
                    token_val = new_tok
                api_calls = 0

            raw_res = driver.execute_async_script(
                js_search_kqlcnt, kw_low, page_num, SERVER_MAX_PAGE_SIZE, token_val, from_date_str, to_date_str
            )
            api_calls += 1
            res = raw_res.get("body") if isinstance(raw_res, dict) else raw_res
            data_list = []

            if isinstance(res, list) and res and isinstance(res[0], dict):
                page_obj = res[0].get("page", {})
                data_list = page_obj.get("content", [])
                total_elements = page_obj.get("totalElements")
            elif isinstance(res, dict):
                page_obj = res.get("page", {})
                data_list = page_obj.get("content", [])
                total_elements = page_obj.get("totalElements")

            if not data_list:
                reached_end_of_query = True
                break

            pages_scanned += 1
            print(f"   + Trang {page_num} (Tổng hệ thống: {total_elements or '?'}): tải {len(data_list)} bản ghi...")

            for item in data_list:
                if not isinstance(item, dict):
                    continue

                pub_raw = str(item.get("publicDate") or item.get("originalPublicDate") or "").strip()
                if pub_raw:
                    if oldest_pub_date_in_batch is None or pub_raw < oldest_pub_date_in_batch:
                        oldest_pub_date_in_batch = pub_raw

                notify_id = str(item.get("id") or item.get("notifyId") or "").strip()
                code = str(item.get("notifyNo") or item.get("bidNo") or notify_id).strip()
                notify_ver = str(item.get("notifyVersion") or "00").strip()
                u_key = f"{code}-{notify_ver}"

                if not code or u_key in tab_existing_keys:
                    continue

                bid_name_raw = item.get("bidName")
                title = str(bid_name_raw[0] if isinstance(bid_name_raw, list) and bid_name_raw else (bid_name_raw or "")).replace("\n", " ").strip()
                investor = str(item.get("investorName") or item.get("procuringEntityName") or "").strip()

                if any(excl in f"{title} {investor}".lower() for excl in EXCLUDE_NON_MEDICAL_PATTERNS):
                    continue
                if any(c in title.lower() for c in CONSUMABLE_MEDICAL_TERMS) and not any(d in title.lower() for d in ["máy ", "hệ thống ", "ống soi", "nội soi"]):
                    continue

                province_str = extract_province_nationwide(item)
                bid_field = str(item.get("bidField") or "HH").strip() or "HH"
                bid_form = str(item.get("bidForm") or "DTRR").strip()
                pkg_price = format_currency(item.get("bidPrice") or item.get("estAmount") or item.get("priceInit"))

                winners, win_prices, decision_no, res_date, goods_items = get_kqlcnt_detail_and_items(
                    driver, notify_id, code, notify_ver, bid_field, bid_form
                )

                goods_text_lower = json.dumps(goods_items, ensure_ascii=False).lower()
                full_check_text = f"{title} {goods_text_lower}".lower()

                # Kiểm tra từ khóa khớp trong tiêu đề hoặc trong bảng hàng hóa (hãng/model/tên máy)
                if kw_low not in full_check_text:
                    continue

                tab_existing_keys.add(u_key)

                brands_found = list(dict.fromkeys([g["hang_sx"] for g in goods_items if g.get("hang_sx")]))
                models_found = list(dict.fromkeys([
                    f"{g['ten_thiet_bi']} (Model: {g['model']} - Hãng: {g['hang_sx']})"
                    for g in goods_items if g.get("model") or g.get("hang_sx")
                ]))

                results_by_tab[tab_name].append({
                    "code": code,
                    "notify_ver": notify_ver,
                    "tab_name": tab_name,
                    "keyword": kw_low,
                    "decision_no": decision_no,
                    "result_date": res_date or format_date_str(pub_raw),
                    "stage": "KQLCNT (Đã có kết quả trúng thầu)",
                    "title": title,
                    "investor": investor,
                    "province": province_str,
                    "pkg_price": pkg_price,
                    "winner_name": "; ".join(winners) if winners else "Xem chi tiết trên Cổng MSC",
                    "win_price": "; ".join(win_prices) if win_prices else pkg_price,
                    "brands_detected": ", ".join(brands_found) if brands_found else kw_low.upper(),
                    "matched_kw": kw_low,
                    "goods_items": goods_items[:15],
                    "models_preview": "; ".join(models_found[:6]),
                    "detail_url": build_kqlcnt_url(item, code, notify_ver)
                })

            if len(data_list) < SERVER_MAX_PAGE_SIZE:
                reached_end_of_query = True
                break
            if isinstance(total_elements, int) and ((page_num + 1) * SERVER_MAX_PAGE_SIZE) >= total_elements:
                reached_end_of_query = True
                break

            page_num += 1
            time.sleep(0.3)

        # Cập nhật con trỏ phân trang cho từ khóa này
        if not st["backfill_done"]:
            if reached_end_of_query:
                st["backfill_done"] = True
                st["next_page"] = 0
                st["last_inc_sync"] = NOW_VN.isoformat()
                print(f"   [HOÀN TẤT LỊCH SỬ] Từ khóa '{kw_low}' đã quét xong toàn bộ dữ liệu từ 01/01/2024 đến nay!")
            else:
                # Lưu ý: Elasticsearch giới hạn deep pagination (tối đa ~10.000 bản ghi = 200 trang)
                # Nếu trang >= 180, tự động lùi mốc to_date_cursor về ngày cũ nhất vừa quét để reset page về 0
                if page_num >= 180 and oldest_pub_date_in_batch:
                    st["to_date_cursor"] = oldest_pub_date_in_batch
                    st["next_page"] = 0
                else:
                    st["next_page"] = page_num
                print(f"   [LƯU VẾT] Từ khóa '{kw_low}' tạm dừng ở trang {st['next_page']}, sẽ chạy tiếp ở lần sau.")
        else:
            st["last_inc_sync"] = NOW_VN.isoformat()

        st["total_saved"] = len(tab_existing_keys)
        print(f"   => Thu được {len(results_by_tab[tab_name])} bản ghi MỚI cho tab '{tab_name}'.")

    return results_by_tab

# ==============================================================================
# 6. TỰ ĐỘNG XẾP HẠNG MODEL GEMINI CHỐNG 503 & PHÂN TÍCH TỪNG TAB
# ==============================================================================
_CACHED_GEMINI_MODELS = None

def get_prioritized_gemini_models(client):
    global _CACHED_GEMINI_MODELS
    if _CACHED_GEMINI_MODELS:
        return _CACHED_GEMINI_MODELS

    preferred_order = [
        "gemini-3.5-flash-lite",
        "gemini-2.5-flash",
        "gemini-2.5-flash-lite",
        "gemini-3.5-flash",
        "gemini-3.8-flash",
    ]
    try:
        available_ids = set()
        for m in client.models.list():
            m_id = (getattr(m, "name", "") or "").replace("models/", "").strip()
            supported = getattr(m, "supported_actions", []) or []
            if supported and "generateContent" not in supported:
                continue
            if "flash" in m_id.lower() and not any(x in m_id.lower() for x in ["embedding", "imagen", "veo", "tts", "audio", "live"]):
                available_ids.add(m_id)
        ordered = [m for m in preferred_order if m in available_ids]
        for m in sorted(available_ids, reverse=True):
            if m not in ordered:
                ordered.append(m)
        if ordered:
            _CACHED_GEMINI_MODELS = ordered[:5]
            return _CACHED_GEMINI_MODELS
    except Exception:
        pass

    _CACHED_GEMINI_MODELS = preferred_order
    return _CACHED_GEMINI_MODELS

def analyze_batch_items(candidates):
    global current_key_index
    if not candidates or not GEMINI_API_KEYS:
        return candidates

    from google import genai
    from google.genai import types

    init_client = genai.Client(api_key=GEMINI_API_KEYS[current_key_index])
    models_to_try = get_prioritized_gemini_models(init_client)

    analyzed = []
    batch_size = 8

    for i in range(0, len(candidates), batch_size):
        batch = candidates[i:i + batch_size]
        prompt = f"""
Bạn là chuyên gia phân tích tình báo thị trường Thiết bị Y tế (Market Intelligence).
Hãy phân tích danh sách Kết quả lựa chọn nhà thầu (KQLCNT) dưới đây:
1. Giữ nguyên toàn bộ các trường dữ liệu gốc của từng gói thầu.
2. Thêm trường boolean "is_medical_relevant": đặt true nếu đây là gói mua sắm/sửa chữa thiết bị y tế thật sự; đặt false nếu là vật tư tiêu hao thuần túy hoặc ngoài ngành y tế.
3. Trong trường "reason", tóm tắt ngắn gọn theo cấu trúc:
   - Thiết bị chính & Số lượng: ...
   - Hãng / Model / Xuất xứ (nếu có trong goods_items): ...
   - Nhà thầu trúng thầu & Giá trúng thầu: ...
4. Thêm trường "bu_group": phân loại vào [Nội soi - Tiêu hóa, Chẩn đoán hình ảnh, Phòng mổ - Gây mê, Hồi sức - Giường bệnh, Tiệt trùng, Thận nhân tạo, Đa chuyên khoa / TBYT tổng hợp].
5. Trả về đúng mảng JSON thuần túy (không kèm markdown).

Dữ liệu:
{json.dumps(batch, ensure_ascii=False, indent=2)}
"""
        success_batch = None
        for model_name in models_to_try:
            key_idx = current_key_index
            while key_idx < len(GEMINI_API_KEYS):
                client = genai.Client(api_key=GEMINI_API_KEYS[key_idx])
                for attempt in range(2):
                    try:
                        resp = client.models.generate_content(
                            model=model_name,
                            contents=prompt,
                            config=types.GenerateContentConfig(response_mime_type="application/json")
                        )
                        if resp and resp.text:
                            current_key_index = key_idx
                            parsed = json.loads(resp.text.strip())
                            if isinstance(parsed, list):
                                success_batch = [x for x in parsed if x.get("is_medical_relevant", True) is not False]
                                break
                    except Exception as e:
                        err = str(e)
                        if any(k in err.lower() for k in ["429", "resource_exhausted", "quota"]):
                            key_idx += 1
                            break
                        if "503" in err or "unavailable" in err.lower():
                            if attempt == 0:
                                time.sleep(2 + random.uniform(0.5, 2.0))
                                continue
                            key_idx = len(GEMINI_API_KEYS)
                            break
                        key_idx = len(GEMINI_API_KEYS)
                        break
                if success_batch is not None:
                    break
            if success_batch is not None:
                break

        analyzed.extend(success_batch if success_batch is not None else batch)
        time.sleep(0.6)

    return analyzed

# ==============================================================================
# 7. GỬI EMAIL BÁO CÁO TỔNG HỢP THEO TỪNG TAB TỪ KHÓA & TIẾN ĐỘ LỊCH SỬ
# ==============================================================================
def send_email_report(results_by_tab, state_map):
    if not RECEIVER_EMAIL or not SENDER_EMAIL or not SENDER_PASSWORD:
        return

    receiver_list = [e.strip() for e in RECEIVER_EMAIL.replace("\n", "").split(",") if e.strip()]
    total_new = sum(len(v) for v in results_by_tab.values())

    # Bảng tiến độ quét lịch sử từ 01/01/2024
    progress_rows = ""
    for kw_low, st in state_map.items():
        status_badge = (
            "<span style='color:#2e7d32; font-weight:bold;'>Đã xong lịch sử (Cập nhật mới)</span>"
            if st.get("backfill_done")
            else f"<span style='color:#d9534f;'>Đang quét tiếp (Trang {st.get('next_page', 0)} | Mốc {st.get('to_date_cursor', '')[:10]})</span>"
        )
        new_cnt = len(results_by_tab.get(st.get("tab_name", ""), []))
        progress_rows += f"""
        <tr>
            <td><b>{st.get('tab_name')}</b></td>
            <td align="center">+{new_cnt}</td>
            <td align="center"><b>{st.get('total_saved', 0)}</b></td>
            <td>{status_badge}</td>
        </tr>
        """

    subject = f"[KQLCNT Toàn Quốc] +{total_new} gói trúng thầu mới ({TODAY_STR})"

    detail_sections = ""
    for tab_name, items in results_by_tab.items():
        if not items:
            continue
        rows = ""
        for idx, item in enumerate(items[:30], 1):
            reason = item.get("reason") or item.get("models_preview") or "Xem chi tiết trên Cổng MSC"
            rows += f"""
            <tr>
                <td align="center">{idx}</td>
                <td><b>{item.get('code')}</b><br><small>{item.get('result_date')}</small></td>
                <td><b>{item.get('title')}</b></td>
                <td>{item.get('investor')}<br><b style="color:#d9534f;">({item.get('province')})</b></td>
                <td><b style="color:#2e7d32;">{item.get('winner_name')}</b></td>
                <td align="right"><b style="color:#d9534f;">{item.get('win_price')}</b></td>
                <td><small>{reason}</small></td>
                <td align="center"><a href="{item.get('detail_url')}" target="_blank">Xem</a></td>
            </tr>
            """
        more_note = f"<p><i>... và {len(items) - 30} bản ghi khác đã được ghi đầy đủ vào tab <b>{tab_name}</b> trên Google Sheet.</i></p>" if len(items) > 30 else ""
        detail_sections += f"""
        <h3 style="color:#0275d8; margin-top:20px;">Tab Google Sheet: [{tab_name}] (+{len(items)} gói mới)</h3>
        <table border="1" cellpadding="6" cellspacing="0" style="border-collapse: collapse; width: 100%; border-color: #ddd; font-size: 12px;">
            <tr style="background-color: #f1f8ff;">
                <th>STT</th><th>Mã TBMT</th><th>Tên Gói Thầu</th><th>Chủ Đầu Tư & Tỉnh</th>
                <th>Nhà Thầu Trúng</th><th>Giá Trúng</th><th>Phân Tích AI</th><th>Link</th>
            </tr>
            {rows}
        </table>
        {more_note}
        """

    html_body = f"""
    <div style="font-family: Arial, sans-serif; padding: 20px;">
        <h2 style="color: #2e7d32;">BÁO CÁO QUÉT KQLCNT TOÀN QUỐC THEO TỪ KHÓA</h2>
        <p>Thời điểm chạy: <b>{TODAY_STR}</b> | Tổng bản ghi mới thu thập trong phiên: <b>{total_new}</b></p>
        <h4>Tiến độ thu thập dữ liệu lịch sử (01/01/2024 &rarr; nay) theo từng Tab:</h4>
        <table border="1" cellpadding="6" cellspacing="0" style="border-collapse: collapse; width: 100%; max-width: 750px; border-color: #ddd; font-size: 13px;">
            <tr style="background-color: #e8f5e9;">
                <th>Tên Tab (Từ Khóa)</th><th>Mới Phiên Này</th><th>Tổng Đã Lưu</th><th>Trạng Thái Thu Thập</th>
            </tr>
            {progress_rows}
        </table>
        {detail_sections}
    </div>
    """

    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"] = SENDER_EMAIL
    msg["To"] = ", ".join(receiver_list)
    msg.attach(MIMEText(html_body, "html"))
    try:
        with smtplib.SMTP_SSL("smtp.gmail.com", 465) as server:
            server.login(SENDER_EMAIL, SENDER_PASSWORD)
            server.sendmail(SENDER_EMAIL, receiver_list, msg.as_string())
        print(f"[SUCCESS] Đã gửi email báo cáo tiến độ & kết quả (+{total_new} gói).")
    except Exception as e:
        print(f"[LỖI GỬI EMAIL] {e}")

def main():
    sh = connect_gsheet_client()
    state_map, existing_keys_by_tab = load_crawl_state_and_existing_keys(sh)

    driver = init_driver()
    try:
        raw_results_by_tab = fetch_kqlcnt_by_keyword_with_checkpoint(driver, state_map, existing_keys_by_tab)

        final_results_by_tab = {}
        for tab_name, items in raw_results_by_tab.items():
            if items:
                print(f"-> Đang phân tích AI cho tab '{tab_name}' ({len(items)} gói mới)...")
                final_results_by_tab[tab_name] = analyze_batch_items(items)
            else:
                final_results_by_tab[tab_name] = []

        # Xuất dữ liệu ra JSON để Bước 2 ghi vào từng tab Google Sheet
        with open("latest_results.json", "w", encoding="utf-8") as f:
            json.dump(final_results_by_tab, f, ensure_ascii=False, indent=2)

        # Lưu con trỏ tiến độ vào tab _CRAWL_STATE
        save_crawl_state(sh, state_map)

        # Gửi email tổng hợp
        send_email_report(final_results_by_tab, state_map)
    finally:
        driver.quit()

if __name__ == "__main__":
    main()
