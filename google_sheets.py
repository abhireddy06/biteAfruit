import json
import os
from datetime import datetime, timezone

from config import load_app_config

load_app_config()

SHEET_HEADERS = [
    "Order ID",
    "Receipt",
    "Payment ID",
    "Payment Status",
    "Customer Name",
    "Mobile",
    "Address",
    "Maps Link",
    "Item Name",
    "Plan",
    "Quantity",
    "Price",
    "Line Total",
    "Order Total",
    "Created At",
    "Paid At",
]

GOOGLE_SHEET_ID = os.getenv("GOOGLE_SHEET_ID", "")
GOOGLE_SHEET_NAME = os.getenv("GOOGLE_SHEET_NAME", "Orders")
GOOGLE_SERVICE_ACCOUNT_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "")
GOOGLE_SERVICE_ACCOUNT_JSON = os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON", "")


def is_google_sheets_configured() -> bool:
    return bool(
        GOOGLE_SHEET_ID
        and (GOOGLE_SERVICE_ACCOUNT_FILE or GOOGLE_SERVICE_ACCOUNT_JSON)
    )


def get_sheets_service():
    from google.oauth2 import service_account
    from googleapiclient.discovery import build

    scopes = ["https://www.googleapis.com/auth/spreadsheets"]

    if GOOGLE_SERVICE_ACCOUNT_JSON:
        credentials_info = json.loads(GOOGLE_SERVICE_ACCOUNT_JSON)
        credentials = service_account.Credentials.from_service_account_info(
            credentials_info,
            scopes=scopes
        )
    else:
        credentials = service_account.Credentials.from_service_account_file(
            GOOGLE_SERVICE_ACCOUNT_FILE,
            scopes=scopes
        )

    return build("sheets", "v4", credentials=credentials, cache_discovery=False)


def ensure_orders_sheet(service) -> None:
    spreadsheet = service.spreadsheets().get(
        spreadsheetId=GOOGLE_SHEET_ID,
        fields="sheets.properties.title"
    ).execute()

    sheet_names = [
        sheet["properties"]["title"]
        for sheet in spreadsheet.get("sheets", [])
    ]

    if GOOGLE_SHEET_NAME in sheet_names:
        return

    service.spreadsheets().batchUpdate(
        spreadsheetId=GOOGLE_SHEET_ID,
        body={
            "requests": [
                {
                    "addSheet": {
                        "properties": {
                            "title": GOOGLE_SHEET_NAME
                        }
                    }
                }
            ]
        }
    ).execute()


def ensure_orders_header(service) -> None:
    ensure_orders_sheet(service)

    result = service.spreadsheets().values().get(
        spreadsheetId=GOOGLE_SHEET_ID,
        range=f"{GOOGLE_SHEET_NAME}!A1:P1"
    ).execute()

    values = result.get("values", [])

    if values and values[0] == SHEET_HEADERS:
        return

    service.spreadsheets().values().update(
        spreadsheetId=GOOGLE_SHEET_ID,
        range=f"{GOOGLE_SHEET_NAME}!A1:P1",
        valueInputOption="RAW",
        body={"values": [SHEET_HEADERS]}
    ).execute()


def get_sheet_row_count(service) -> int:
    result = service.spreadsheets().values().get(
        spreadsheetId=GOOGLE_SHEET_ID,
        range=f"{GOOGLE_SHEET_NAME}!A:A"
    ).execute()

    return len(result.get("values", []))


def build_order_rows(order: dict, status: str, payment_id: str = "") -> list[list]:
    created_at = order.get("created_at") or datetime.now(timezone.utc)

    if isinstance(created_at, datetime):
        created_at = created_at.isoformat()

    paid_at = order.get("paid_at") if status == "paid" else ""

    if isinstance(paid_at, datetime):
        paid_at = paid_at.isoformat()

    if status == "paid" and not paid_at:
        paid_at = datetime.now(timezone.utc).isoformat()

    rows = []

    for item in order["items"]:
        rows.append([
            order["razorpay_order_id"],
            order["receipt"],
            payment_id,
            status,
            order["name"],
            order["mobile"],
            order["address"],
            order.get("maps_link", ""),
            item["name"],
            item["plan"],
            item["quantity"],
            item["price"],
            item["price"] * item["quantity"],
            order["total"],
            created_at,
            paid_at,
        ])

    return rows


def append_pending_order(order: dict) -> list[int]:
    if not is_google_sheets_configured():
        return []

    service = get_sheets_service()
    ensure_orders_header(service)

    start_row = get_sheet_row_count(service) + 1
    rows = build_order_rows(order, "pending")

    service.spreadsheets().values().append(
        spreadsheetId=GOOGLE_SHEET_ID,
        range=f"{GOOGLE_SHEET_NAME}!A:P",
        valueInputOption="USER_ENTERED",
        insertDataOption="INSERT_ROWS",
        body={"values": rows}
    ).execute()

    return list(range(start_row, start_row + len(rows)))


def update_order_rows(row_numbers: list[int], order: dict, payment_id: str) -> None:
    if not row_numbers or not is_google_sheets_configured():
        return

    service = get_sheets_service()
    rows = build_order_rows(order, "paid", payment_id)

    data = [
        {
            "range": f"{GOOGLE_SHEET_NAME}!A{row_number}:P{row_number}",
            "values": [row]
        }
        for row_number, row in zip(row_numbers, rows)
    ]

    service.spreadsheets().values().batchUpdate(
        spreadsheetId=GOOGLE_SHEET_ID,
        body={
            "valueInputOption": "USER_ENTERED",
            "data": data
        }
    ).execute()
