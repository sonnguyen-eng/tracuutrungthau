import os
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

HEADERS = [
    "Mã TBMT (Key)", "Nhóm Sản Phẩm", "Từ Khóa Khớp", "Số QĐ KQLCNT",
    "Ngày Công Bố KQ", "Tỉnh / TP", "Chủ Đầu Tư", "Tên Gói Thầu",
    "Chi Tiết Thiết Bị / Model / Hãng / Xuất Xứ",
    "Nhà Thầu Trúng Thầu", "Giá Gói Thầu (VND)", "Giá Trúng Thầu (VND)",
    "Tóm Tắt AI", "Link KQLCNT", "Ghi Chú"
]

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

def get_or_create_tab(spreadsheet, tab_name):
    try:
        ws = spreadsheet.worksheet(tab_name)
    except gspread.WorksheetNotFound:
        ws = spreadsheet.add_worksheet(title=tab_name, rows=3000, cols=len(HEADERS) + 2)

    if not ws.row_values(1):
        ws.append_row(HEADERS, value_input_option="USER_ENTERED")
        ws.format("1:1", {
            "textFormat": {"bold": True},
            "backgroundColor": {"red": 0.85, "green": 0.95, "blue": 0.88},
            "wrapStrategy": "WRAP"
        })
        ws.freeze(rows=1, cols=1)
    return ws

def sync_all():
    if not os.path.exists(INPUT_FILE):
        return
    with open(INPUT_FILE, "r", encoding="utf-8") as f:
        data_by_tab = json.load(f)
    if not isinstance(data_by_tab, dict):
        return

    sh = connect_gsheet()
    if not sh:
        return

    sep = get_formula_separator(sh)
    for tab_name, records in data_by_tab.items():
        ws = get_or_create_tab(sh, tab_name)
        if not records:
            continue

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
                r.get("result_date") or SYNC_TIME_STR,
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
            print(f"[SUCCESS GSHEET] Tab '{tab_name}': +{len(new_rows)} dòng mới.")

if __name__ == "__main__":
    sync_all()
