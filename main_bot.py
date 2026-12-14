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
# 1. CẤU HÌNH BIẾN MÔI TRƯỜNG & DANH MỤC THIẾT BỊ / HÃNG MỤC TIÊU CẦN SĂN KQLCNT
# ==============================================================================
RAW_GEMINI_KEYS = os.environ.get("GEMINI_API_KEY", "").strip()
GEMINI_API_KEYS = [k.strip() for k in RAW_GEMINI_KEYS.split(",") if k.strip()]
current_key_index = 0

SENDER_EMAIL = os.environ.get("SENDER_EMAIL", "").strip()
SENDER_PASSWORD = os.environ.get("SENDER_PASSWORD", "").strip()
RECEIVER_EMAIL = os.environ.get("RECEIVER_EMAIL", "").strip() or SENDER_EMAIL

LAST_RUN_ENV = os.environ.get("LAST_RUN_TIMESTAMP", "").strip()
EVENT_NAME_ENV = os.environ.get("GITHUB_EVENT_NAME", "").strip()
CUSTOM_TARGETS_ENV = os.environ.get("TARGET_BRANDS_DEVICES", "").strip()

# Danh sách Hãng sản xuất & Thiết bị y tế chuyên sâu cần theo dõi kết quả trúng thầu
DEFAULT_TARGET_BRANDS = [
    "fujifilm", "olympus", "karl storz", "pentax", "richard wolf", "stryker",
    "siemens", "ge", "general electric", "philips", "canon", "toshiba", "united imaging",
    "mindray", "drager", "maquet", "getinge", "baxter", "fresenius", "nihon kohden",
    "medtronic", "steris", "belimed", "lumenis", "ems", "sonosite", "samsung medison"
]

DEFAULT_TARGET_DEVICES = [
    # Nội soi - Ống soi - Phẫu thuật
    "nội soi", "ống soi", "optic nội soi", "dụng cụ nội soi", "ercp",
    "tán sỏi laser", "máy tán sỏi", "dao mổ", "robot phẫu thuật",
    # Chẩn đoán hình ảnh (CT, MRI, X-quang, Siêu âm, C-Arm)
    "cắt lớp vi tính", "máy chụp ct", "ct scanner", "cộng hưởng từ", "máy mri",
    "x-quang", "c-arm", "c arm", "máy siêu âm", "siêu âm màu", "siêu âm chẩn đoán",
    "pacs", "ris/pacs",
    # Phòng mổ - Gây mê - Hồi sức - Tiệt trùng - Thận nhân tạo
    "bàn mổ", "đèn mổ", "máy gây mê", "máy thở", "monitor theo dõi bệnh nhân",
    "máy hấp tiệt trùng", "nồi hấp", "thận nhân tạo", "máy chạy thận", "hdf online"
]

if CUSTOM_TARGETS_ENV:
    USER_TARGET_LIST = [x.strip().lower() for x in CUSTOM_TARGETS_ENV.split(",") if x.strip()]
else:
    USER_TARGET_LIST = []

ALL_SEARCH_KEYWORDS = list(dict.fromkeys(
    USER_TARGET_LIST if USER_TARGET_LIST else (DEFAULT_TARGET_BRANDS[:12] + DEFAULT_TARGET_DEVICES[:18])
))

MATCH_FILTER_KEYWORDS = list(dict.fromkeys(
    USER_TARGET_LIST if USER_TARGET_LIST else (DEFAULT_TARGET_BRANDS + DEFAULT_TARGET_DEVICES)
))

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

# ==============================================================================
# 2. DANH SÁCH 14 TỈNH / THÀNH PHỐ MỤC TIÊU (CÓ THỂ MỞ RỘNG TOÀN QUỐC NẾU CẦN)
# ==============================================================================
# Đặt FILTER_14_PROVINCES_ONLY = False nếu bạn muốn quét KQLCNT thiết bị/hãng trên TOÀN QUỐC
FILTER_14_PROVINCES_ONLY = True

PROV_NAME_NORMALIZE_MAP = {
    "thành phố đà nẵng": "Thành phố Đà Nẵng",
    "tỉnh quảng nam": "Thành phố Đà Nẵng",
    "tỉnh quảng ngãi": "Tỉnh Quảng Ngãi",
    "tỉnh kon tum": "Tỉnh Quảng Ngãi",
    "tỉnh đắk lắk": "Tỉnh Đắk Lắk",
    "tỉnh phú yên": "Tỉnh Đắk Lắk",
    "tỉnh gia lai": "Tỉnh Gia Lai",
    "tỉnh bình định": "Tỉnh Gia Lai",
    "tỉnh khánh hòa": "Tỉnh Khánh Hòa",
    "tỉnh ninh thuận": "Tỉnh Khánh Hòa",
    "tỉnh lâm đồng": "Tỉnh Lâm Đồng",
    "tỉnh đắk nông": "Tỉnh Lâm Đồng",
    "tỉnh bình thuận": "Tỉnh Lâm Đồng",
    "thành phố hồ chí minh": "Thành phố Hồ Chí Minh",
    "tỉnh bình dương": "Thành phố Hồ Chí Minh",
    "tỉnh bà rịa - vũng tàu": "Thành phố Hồ Chí Minh",
    "tỉnh bà rịa vũng tàu": "Thành phố Hồ Chí Minh",
    "tỉnh đồng nai": "Thành phố Đồng Nai",
    "tỉnh bình phước": "Thành phố Đồng Nai",
    "tỉnh tây ninh": "Tỉnh Tây Ninh",
    "tỉnh long an": "Tỉnh Tây Ninh",
    "tỉnh đồng tháp": "Tỉnh Đồng Tháp",
    "tỉnh tiền giang": "Tỉnh Đồng Tháp",
    "tỉnh vĩnh long": "Tỉnh Vĩnh Long",
    "tỉnh bến tre": "Tỉnh Vĩnh Long",
    "tỉnh trà vinh": "Tỉnh Vĩnh Long",
    "tỉnh an giang": "Tỉnh An Giang",
    "tỉnh kiên giang": "Tỉnh An Giang",
    "thành phố cần thơ": "Thành phố Cần Thơ",
    "tỉnh hậu giang": "Thành phố Cần Thơ",
    "tỉnh sóc trăng": "Thành phố Cần Thơ",
    "tỉnh cà mau": "Tỉnh Cà Mau",
    "tỉnh bạc liêu": "Tỉnh Cà Mau",
}

LOCATION_ALIASES = {
    "Thành phố Đà Nẵng": ["đà nẵng", "quảng nam", "tam kỳ", "hội an"],
    "Tỉnh Quảng Ngãi": ["quảng ngãi", "kon tum"],
    "Tỉnh Đắk Lắk": ["đắk lắk", "đắc lắc", "buôn ma thuột", "phú yên", "tuy hòa"],
    "Tỉnh Gia Lai": ["gia lai", "pleiku", "bình định", "quy nhơn"],
    "Tỉnh Khánh Hòa": ["khánh hòa", "nha trang", "ninh thuận", "phan rang"],
    "Tỉnh Lâm Đồng": ["lâm đồng", "đà lạt", "bảo lộc", "đắk nông", "bình thuận", "phan thiết"],
    "Thành phố Hồ Chí Minh": ["hồ chí minh", "tp.hcm", "tphcm", "tp hcm", "bình dương", "bà rịa", "vũng tàu"],
    "Thành phố Đồng Nai": ["đồng nai", "biên hòa", "long khánh", "bình phước", "đồng xoài"],
    "Tỉnh Tây Ninh": ["tây ninh", "long an", "tân an"],
    "Tỉnh Đồng Tháp": ["đồng tháp", "cao lãnh", "sa đéc", "tiền giang", "mỹ tho"],
    "Tỉnh Vĩnh Long": ["vĩnh long", "bến tre", "trà vinh"],
    "Tỉnh An Giang": ["an giang", "long xuyên", "châu đốc", "kiên giang", "rạch giá", "phú quốc"],
    "Thành phố Cần Thơ": ["cần thơ", "hậu giang", "sóc trăng"],
    "Tỉnh Cà Mau": ["cà mau", "bạc liêu"]
}

TZ_VN = timezone(timedelta(hours=7))
NOW_VN = datetime.now(TZ_VN)
TODAY_STR = NOW_VN.strftime("%H:%M %d/%m/%Y")

if LAST_RUN_ENV:
    try:
        parsed_last_run = datetime.fromisoformat(LAST_RUN_ENV.replace("Z", "+00:00")).astimezone(TZ_VN)
        START_TIME = parsed_last_run - timedelta(minutes=15)
    except Exception:
        START_TIME = NOW_VN - timedelta(hours=72)
else:
    # Mặc định quét 72 giờ gần nhất khi chạy thủ công để bắt trọn các KQLCNT mới công bố
    START_TIME = NOW_VN - timedelta(hours=72)

BASE_DOMAIN = "muasamcong.mof.gov.vn"
SERVER_MAX_PAGE_SIZE = 50
MAX_RECORDS_PER_KW = 150

# ==============================================================================
# 3. KHỞI TẠO CHROME & ĐỌC LỊCH SỬ CHỐNG TRÙNG TỪ GOOGLE SHEET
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

def get_existing_keys_from_gsheet():
    gsheet_id = os.environ.get("GSHEET_ID", "").strip()
    sa_json = os.environ.get("GCP_SERVICE_ACCOUNT_JSON", "").strip()
    if not gsheet_id or not sa_json:
        return set()
    try:
        import gspread
        from google.oauth2.service_account import Credentials

        creds_dict = json.loads(sa_json)
        scopes = ["https://www.googleapis.com/auth/spreadsheets.readonly"]
        creds = Credentials.from_service_account_info(creds_dict, scopes=scopes)
        gc = gspread.authorize(creds)
        sh = gc.open_by_key(gsheet_id)

        existing_keys = set()
        if "KQLCNT" in [w.title for w in sh.worksheets()]:
            ws = sh.worksheet("KQLCNT")
            for row in ws.get_all_values()[1:]:
                if row and str(row[0]).strip():
                    existing_keys.add(str(row[0]).strip())
        print(f"-> Đã tải {len(existing_keys)} mã KQLCNT lịch sử từ Google Sheet để chống trùng.")
        return existing_keys
    except Exception as e:
        print(f"[CẢNH BÁO ĐỌC LỊCH SỬ GSHEET] {e}")
        return set()

# ==============================================================================
# 4. ĐỊNH DẠNG TIỀN TỆ, THỜI GIAN & KIỂM TRA ĐỊA PHƯƠNG CHUẨN XÁC
# ==============================================================================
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

def check_location(item):
    locations_arr = item.get("locations") or item.get("bidLocation") or []
    raw_provs = []
    normalized_provs = []

    if isinstance(locations_arr, list):
        for loc in locations_arr:
            if isinstance(loc, dict):
                p_orig = str(loc.get("provName") or "").strip()
                if p_orig:
                    raw_provs.append(p_orig)
                    p_low = p_orig.lower()
                    if p_low in PROV_NAME_NORMALIZE_MAP:
                        normalized_provs.append(PROV_NAME_NORMALIZE_MAP[p_low])

    if not FILTER_14_PROVINCES_ONLY:
        if normalized_provs:
            return list(dict.fromkeys(normalized_provs))
        if raw_provs:
            return list(dict.fromkeys(raw_provs))
        return ["Toàn quốc"]

    if raw_provs:
        return list(dict.fromkeys(normalized_provs))

    investor = str(item.get("investorName") or item.get("procuringEntityName") or "").lower()
    title_raw = item.get("bidName")
    title = str(title_raw[0] if isinstance(title_raw, list) and title_raw else (title_raw or "")).lower()
    header_text = f"{investor} {title}"

    for canonical_name, aliases in LOCATION_ALIASES.items():
        if any(alias in header_text for alias in aliases):
            normalized_provs.append(canonical_name)

    return list(dict.fromkeys(normalized_provs))

# ==============================================================================
# 5. DEEP-SCAN CHI TIẾT KQLCNT: NHÀ THẦU TRÚNG, GIÁ TRÚNG & HÀNG HÓA (MODEL/HÃNG)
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

        // 1. Lấy chi tiết Kết quả LCNT (Nhà thầu trúng, Giá trúng thầu, Số QĐ)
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

        // 2. Lấy danh mục hàng hóa chi tiết từ HSMT / Biểu mẫu mời thầu (tên máy, model, hãng, xuất xứ)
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

        # Bóc tách kết quả trúng thầu từ resultDetail
        res_det = raw.get("resultDetail") or {}
        if isinstance(res_det, dict):
            res_str = json.dumps(res_det, ensure_ascii=False)
            # Tìm số quyết định phê duyệt KQLCNT
            for k in ["decisionNo", "decisionNoPass", "approvalDecisionNo"]:
                if res_det.get(k):
                    decision_no = str(res_det[k]).strip()
                    break
            for k in ["publicDate", "decisionDate", "approvalDate"]:
                if res_det.get(k):
                    result_date = format_date_str(res_det[k])
                    break

            # Quét đệ quy tìm danh sách nhà thầu trúng thầu (contractorName, winPrice / bidWinPrice)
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

        # Bóc tách danh mục hàng hóa (Tên máy, Model, Hãng, Xuất xứ, Số lượng, Đơn giá)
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
# 6. TRÍCH XUẤT TOKEN SESSION & QUÉT KQLCNT TỪ CỔNG MUA SẮM CÔNG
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

def fetch_kqlcnt_results(driver):
    print(f"-> Khung thời gian quét KQLCNT: {START_TIME.strftime('%H:%M %d/%m/%Y')} -> {TODAY_STR}")
    driver.get(f"https://{BASE_DOMAIN}/web/guest/contractor-selection?render=index")
    time.sleep(9)

    token_val = get_latest_token_from_perf(driver) or refresh_session_token(driver, "nội soi")
    unique_matches = {}
    scanned_keys = set()
    api_calls = 0

    from_date_str = START_TIME.strftime("%Y-%m-%dT%H:%M:%S.000")
    to_date_str = NOW_VN.strftime("%Y-%m-%dT%H:%M:%S.999")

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

    // Lọc các thông báo đã có KQLCNT (caseKHKQ = 1)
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

    for kw in ALL_SEARCH_KEYWORDS:
        if api_calls >= 12:
            new_tok = refresh_session_token(driver, kw)
            if new_tok:
                token_val = new_tok
            api_calls = 0

        print(f"-> Quét KQLCNT cho từ khóa thiết bị/hãng: '{kw}'...")
        page_num = 0
        fetched = 0

        while fetched < MAX_RECORDS_PER_KW:
            raw_res = driver.execute_async_script(
                js_search_kqlcnt, kw, page_num, SERVER_MAX_PAGE_SIZE, token_val, from_date_str, to_date_str
            )
            api_calls += 1
            res = raw_res.get("body") if isinstance(raw_res, dict) else raw_res
            data_list = []

            if isinstance(res, list) and res and isinstance(res[0], dict):
                data_list = res[0].get("page", {}).get("content", [])
            elif isinstance(res, dict):
                data_list = res.get("page", {}).get("content", [])

            if not data_list:
                break

            fetched += len(data_list)

            for item in data_list:
                if not isinstance(item, dict):
                    continue

                notify_id = str(item.get("id") or item.get("notifyId") or "").strip()
                code = str(item.get("notifyNo") or item.get("bidNo") or notify_id).strip()
                notify_ver = str(item.get("notifyVersion") or "00").strip()
                u_key = f"{code}-{notify_ver}"

                if not code or u_key in unique_matches or u_key in scanned_keys:
                    continue
                scanned_keys.add(u_key)

                matched_provs = check_location(item)
                if not matched_provs:
                    continue

                bid_name_raw = item.get("bidName")
                title = str(bid_name_raw[0] if isinstance(bid_name_raw, list) and bid_name_raw else (bid_name_raw or "")).replace("\n", " ").strip()
                investor = str(item.get("investorName") or item.get("procuringEntityName") or "").strip()

                if any(excl in f"{title} {investor}".lower() for excl in EXCLUDE_NON_MEDICAL_PATTERNS):
                    continue
                if any(c in title.lower() for c in CONSUMABLE_MEDICAL_TERMS) and not any(d in title.lower() for d in ["máy ", "hệ thống ", "ống soi", "nội soi"]):
                    continue

                bid_field = str(item.get("bidField") or "HH").strip() or "HH"
                bid_form = str(item.get("bidForm") or "DTRR").strip()
                pkg_price = format_currency(item.get("bidPrice") or item.get("estAmount") or item.get("priceInit"))

                winners, win_prices, decision_no, res_date, goods_items = get_kqlcnt_detail_and_items(
                    driver, notify_id, code, notify_ver, bid_field, bid_form
                )

                goods_text_lower = json.dumps(goods_items, ensure_ascii=False).lower()
                full_check_text = f"{title} {goods_text_lower}".lower()

                matched_targets = [t for t in MATCH_FILTER_KEYWORDS if t in full_check_text]
                if not matched_targets:
                    continue

                # Trích xuất danh sách Hãng & Model nổi bật từ bảng hàng hóa
                brands_found = list(dict.fromkeys([g["hang_sx"] for g in goods_items if g.get("hang_sx")]))
                models_found = list(dict.fromkeys([f"{g['ten_thiet_bi']} (Model: {g['model']} - Hãng: {g['hang_sx']})" for g in goods_items if g.get("model") or g.get("hang_sx")]))

                unique_matches[u_key] = {
                    "code": code,
                    "notify_ver": notify_ver,
                    "decision_no": decision_no,
                    "result_date": res_date or format_date_str(item.get("publicDate")),
                    "stage": "KQLCNT (Đã có kết quả trúng thầu)",
                    "title": title,
                    "investor": investor,
                    "province": ", ".join(matched_provs),
                    "pkg_price": pkg_price,
                    "winner_name": "; ".join(winners) if winners else "Xem chi tiết trên Cổng MSC",
                    "win_price": "; ".join(win_prices) if win_prices else pkg_price,
                    "brands_detected": ", ".join(brands_found) if brands_found else ", ".join(matched_targets),
                    "matched_kw": ", ".join(list(dict.fromkeys(matched_targets))),
                    "goods_items": goods_items[:20],
                    "models_preview": "; ".join(models_found[:6]),
                    "detail_url": build_kqlcnt_url(item, code, notify_ver)
                }

            if len(data_list) < SERVER_MAX_PAGE_SIZE:
                break
            page_num += 1
            time.sleep(0.35)

    print(f"=== TỔNG KẾT QUÉT KQLCNT: {len(unique_matches)} GÓI TRÚNG THẦU KHỚP THIẾT BỊ / HÃNG ===")
    return list(unique_matches.values())

# ==============================================================================
# 7. TỰ ĐỘNG XẾP HẠNG MODEL GEMINI CHỐNG 503 & PHÂN TÍCH DỮ LIỆU TRÚNG THẦU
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

def analyze_with_gemini(candidates):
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
Bạn là chuyên gia phân tích dữ liệu tình báo thị trường Thiết bị Y tế (Market Intelligence).
Hãy phân tích danh sách Kết quả lựa chọn nhà thầu (KQLCNT) dưới đây:
1. Giữ nguyên toàn bộ các trường dữ liệu gốc của từng gói thầu.
2. Thêm trường boolean "is_medical_relevant": đặt true nếu đây là gói mua sắm/sửa chữa thiết bị y tế thật sự; đặt false nếu là vật tư tiêu hao thuần túy hoặc ngoài ngành y tế.
3. Trong trường "reason", tóm tắt súc tích theo cấu trúc:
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
        time.sleep(0.8)

    return analyzed

# ==============================================================================
# 8. GỬI EMAIL BÁO CÁO KQLCNT THIẾT BỊ & HÃNG SẢN XUẤT
# ==============================================================================
def send_email_report(matched_list):
    if not RECEIVER_EMAIL or not SENDER_EMAIL or not SENDER_PASSWORD:
        return

    receiver_list = [e.strip() for e in RECEIVER_EMAIL.replace("\n", "").split(",") if e.strip()]
    matched_sorted = sorted(matched_list, key=lambda x: x.get("province", ""))
    subject = f"[KQLCNT Thiết Bị & Hãng SX] Phát hiện {len(matched_sorted)} gói trúng thầu ({START_TIME.strftime('%d/%m')} - {TODAY_STR})"

    if not matched_sorted:
        html_body = f"""
        <div style="font-family: Arial, sans-serif; padding: 20px;">
            <h3 style="color: #0275d8;">BÁO CÁO KẾT QUẢ TRÚNG THẦU THIẾT BỊ Y TẾ</h3>
            <p>Từ <b>{START_TIME.strftime('%H:%M %d/%m/%Y')}</b> đến <b>{TODAY_STR}</b> chưa ghi nhận KQLCNT mới khớp danh mục thiết bị/hãng theo dõi.</p>
        </div>
        """
    else:
        rows = ""
        for idx, item in enumerate(matched_sorted, 1):
            reason = item.get("reason") or item.get("models_preview") or "Xem chi tiết trên Cổng MSC"
            rows += f"""
            <tr>
                <td align="center">{idx}</td>
                <td><b>{item.get('code')}</b><br><small>QĐ: {item.get('decision_no') or 'N/A'}</small><br><small style="color:#666;">{item.get('result_date')}</small></td>
                <td><b>{item.get('title')}</b><br><small style="color:#0275d8;">{item.get('models_preview')}</small></td>
                <td><b>{item.get('investor')}</b><br><span style="color:#d9534f;">({item.get('province')})</span></td>
                <td><b style="color:#2e7d32;">{item.get('winner_name')}</b></td>
                <td align="right"><b style="color:#d9534f;">{item.get('win_price')}</b><br><small>Giá gói: {item.get('pkg_price')}</small></td>
                <td align="center"><span style="background:#ffffcc; padding:3px 6px;">{item.get('brands_detected')}</span></td>
                <td><small>{reason}</small></td>
                <td align="center"><a href="{item.get('detail_url')}" target="_blank">Xem KQ</a></td>
            </tr>
            """
        html_body = f"""
        <div style="font-family: Arial, sans-serif; padding: 20px;">
            <h2 style="color: #2e7d32;">BÁO CÁO KẾT QUẢ LỰA CHỌN NHÀ THẦU (THEO THIẾT BỊ & HÃNG)</h2>
            <p>Khung thời gian quét: <b>{START_TIME.strftime('%H:%M %d/%m/%Y')}</b> &rarr; <b>{TODAY_STR}</b> | Tổng số: <b>{len(matched_sorted)}</b> gói trúng thầu.</p>
            <table border="1" cellpadding="8" cellspacing="0" style="border-collapse: collapse; width: 100%; border-color: #ddd; font-size: 13px;">
                <tr style="background-color: #e8f5e9;">
                    <th>STT</th>
                    <th>Mã TBMT / Số QĐ</th>
                    <th>Tên Gói Thầu & Model/Hãng</th>
                    <th>Chủ Đầu Tư & Tỉnh</th>
                    <th>Nhà Thầu Trúng Thầu</th>
                    <th>Giá Trúng Thầu</th>
                    <th>Hãng / Từ Khóa</th>
                    <th>Phân Tích AI</th>
                    <th>Link</th>
                </tr>
                {rows}
            </table>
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
        print(f"[SUCCESS] Đã gửi báo cáo KQLCNT ({len(matched_sorted)} gói) tới: {', '.join(receiver_list)}")
    except Exception as e:
        print(f"[LỖI GỬI EMAIL] {e}")

def main():
    print(f"=== CRAWL & DEEP-SCAN KQLCNT THIẾT BỊ & HÃNG SX ({START_TIME.strftime('%H:%M %d/%m/%Y')} -> {TODAY_STR}) ===")
    driver = init_driver()
    try:
        matched_list = fetch_kqlcnt_results(driver)
        existing_keys = get_existing_keys_from_gsheet()
        if existing_keys:
            matched_list = [
                m for m in matched_list
                if f"{m.get('code', '')}-{m.get('notify_ver', '00')}" not in existing_keys
            ]
            print(f"-> Sau khi đối chiếu chống trùng với Google Sheet: còn {len(matched_list)} KQLCNT mới.")

        final_matches = analyze_with_gemini(matched_list)
        with open("latest_results.json", "w", encoding="utf-8") as f:
            json.dump(final_matches, f, ensure_ascii=False, indent=2)
        send_email_report(final_matches)
    finally:
        driver.quit()

if __name__ == "__main__":
    main()
