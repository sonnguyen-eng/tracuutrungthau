import os
import sys
import json
from datetime import datetime, timedelta, timezone
import gspread
from google.oauth2.service_account import Credentials

TZ_VN = timezone(timedelta(hours=7))
SYNC_TIME_STR = datetime.now(TZ_VN).strftime("%H:%M %d/%m/%Y")

GSHEET_ID = os.environ.get("GSHEET_ID", "").strip()
GCP_SA_JSON = os.environ.get("GCP_SERVICE_ACCOUNT_JSON", "").strip()
INPUT_FILE = "latest_results.json"

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive"
]

SHEET_HEADERS_BY_TAB = {
    "KQLCNT": [
        "Mã TBMT (Key)", "Số QĐ KQLCNT", "Ngày Công Bố KQ", "Tỉnh / TP",
        "Chủ Đầu Tư", "Tên Gói Thầu", "Model / Hãng Trúng Thầu",
        "Nhà Thầu Trúng Thầu", "Giá Gói Thầu (VND)", "Giá Trúng Thầu (VND)",
        "Từ Khóa / Hãng Khớp", "BU Gợi Ý", "Tóm Tắt Chi Tiết AI",
        "Link KQLCNT", "Ghi Chú Kinh Doanh"
    ]
}

COLUMN_WIDTHS_BY_TAB = {
    "KQLCNT": [155, 135, 130, 145, 220, 300, 260, 230, 145, 145, 150, 155, 340, 110, 180]
}

COMMA_LOCALE_PREFIXES = ("en_", "ja_", "ko_", "zh_", "th_", "ms_", "fil_", "hi_", "ar_", "he_")

def get_formula_separator(spreadsheet):
    try:
        locale = str(getattr(spreadsheet, "locale", "") or "").strip()
        return "," if locale.lower().startswith(COMMA_LOCALE_PREFIXES) else ";"
    except Exception:
        return ";"

def connect_gsheet():
    if not GSHEET_ID or not GCP_SA_JSON:
        return None
    try:
        creds_dict = json.loads(GCP_SA_JSON)
        creds = Credentials.from_service_account_info(creds_dict, scopes=SCOPES)
        return gspread.authorize(creds).open_by_key(GSHEET_ID)
    except Exception as e:
        print(f"[LỖI KẾT NỐI GSHEET] {e}")
        return None

def get_or_create_tab(spreadsheet, tab_name, headers):
    try:
        ws = spreadsheet.worksheet(tab_name)
    except gspread.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(title=tab_name, rows=2000, cols=len(headers) + 2)

    if not ws.row_values(1):
        ws.append_row(headers, value_input_option="USER_ENTERED")
        ws.format("1:1", {
            "textFormat": {"bold": True},
            "backgroundColor": {"red": 0.85, "green": 0.95, "blue": 0.88},
            "wrapStrategy": "WRAP"
        })
        ws.freeze(rows=1, cols=1)
    return ws

def sync_data(source_type="KQLCNT"):
    if not os.path.exists(INPUT_FILE):
        return
    with open(INPUT_FILE, "r", encoding="utf-8") as f:
        records = json.load(f)
    if not records or not isinstance(records, list):
        print("[INFO] Không có bản ghi KQLCNT mới.")
        return

    spreadsheet = connect_gsheet()
    if not spreadsheet:
        return

    sep = get_formula_separator(spreadsheet)
    headers = SHEET_HEADERS_BY_TAB[source_type]
    ws = get_or_create_tab(spreadsheet, source_type, headers)
    existing_keys = set(k.strip() for k in ws.col_values(1)[1:] if k.strip())

    new_rows = []
    for item in records:
        u_key = f"{item.get('code', '').strip()}-{item.get('notify_ver', '00').strip()}"
        if not u_key or u_key in existing_keys:
            continue
        existing_keys.add(u_key)

        clean_url = str(item.get("detail_url") or "").strip().replace('"', '%22')
        link_cell = f'=HYPERLINK("{clean_url}"{sep} "Xem KQLCNT")' if clean_url else ""

        new_rows.append([
            u_key,
            f"'{item.get('decision_no', '')}" if item.get("decision_no") else "",
            item.get("result_date") or SYNC_TIME_STR,
            item.get("province", ""),
            item.get("investor", ""),
            item.get("title", ""),
            item.get("models_preview", ""),
            item.get("winner_name", ""),
            item.get("pkg_price", ""),
            item.get("win_price", ""),
            item.get("brands_detected", ""),
            item.get("bu_group", "Chưa phân nhóm BU"),
            item.get("reason", ""),
            link_cell,
            ""
        ])

    if new_rows:
        ws.append_rows(new_rows, value_input_option="USER_ENTERED")
        ws.format("A2:O2000", {"wrapStrategy": "WRAP", "verticalAlignment": "TOP"})
        print(f"[SUCCESS GSHEET] Đã ghi thêm {len(new_rows)} dòng KQLCNT mới vào tab '{source_type}'.")

if __name__ == "__main__":
    src = sys.argv[1].upper() if len(sys.argv) > 1 else "KQLCNT"
    sync_data(src)
