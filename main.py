import base64
import hashlib
import hmac
import json
import math
import os
import urllib.parse
import urllib.error
import urllib.request
from datetime import datetime, timezone
from uuid import uuid4

from fastapi import FastAPI, Request, Form, HTTPException, Header
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from config import load_app_config
from database import (
    carts_collection,
    orders_collection,
    pending_orders_collection,
)
from google_sheets import append_pending_order, update_order_rows

load_app_config()

app = FastAPI()
app.mount("/static", StaticFiles(directory="static"), name="static")
templates = Jinja2Templates(directory="templates")

RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "")
RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "")
RAZORPAY_WEBHOOK_SECRET = os.getenv("RAZORPAY_WEBHOOK_SECRET", "")
STORE_LATITUDE = float(os.getenv("STORE_LATITUDE", "17.4401"))
STORE_LONGITUDE = float(os.getenv("STORE_LONGITUDE", "78.3489"))
DELIVERY_RADIUS_KM = float(os.getenv("DELIVERY_RADIUS_KM", "8"))

products = [
    {
        "name": "Weight Loss Bowl",
        "image": "/static/weight-loss-bowl.png",
        "features": ["6 fresh fruits", "One boiled egg", "Light and balanced"],
        "plans": [
            {"name": "6 Days Trial Plan", "price": 799},
            {"name": "Monthly Plan", "price": 2999}
        ]
    },
    {
        "name": "Weight Gain Bowl",
        "image": "/static/weight-gain-bowl.png",
        "features": ["5 fresh fruits", "One boiled egg", "Dry fruits for healthy calories"],
        "plans": [
            {"name": "6 Days Trial Plan", "price": 799},
            {"name": "Monthly Plan", "price": 2999}
        ]
    },
    {
        "name": "Medium Bowl",
        "image": "https://images.unsplash.com/photo-1490474418585-ba9bad8fd0ea?q=80&w=600&auto=format&fit=crop",
        "features": ["Monday to Friday only", "Balanced nutrition", "Budget friendly"],
        "plans": [
            {"name": "Monthly Plan", "price": 2000}
        ]
    }
]


def get_session_id(request: Request) -> str:
    return request.cookies.get("session_id") or uuid4().hex


def set_session_cookie(response: HTMLResponse | RedirectResponse, session_id: str) -> None:
    response.set_cookie(
        key="session_id",
        value=session_id,
        httponly=True,
        samesite="lax",
        max_age=60 * 60 * 24 * 30
    )


def get_cart(session_id: str) -> list[dict]:
    cart = carts_collection.find_one({"session_id": session_id})
    return cart.get("items", []) if cart else []


def save_cart(session_id: str, items: list[dict]) -> None:
    carts_collection.update_one(
        {"session_id": session_id},
        {
            "$set": {
                "session_id": session_id,
                "items": items,
                "updated_at": datetime.now(timezone.utc)
            }
        },
        upsert=True
    )


def clear_cart(session_id: str) -> None:
    carts_collection.update_one(
        {"session_id": session_id},
        {
            "$set": {
                "items": [],
                "updated_at": datetime.now(timezone.utc)
            }
        },
        upsert=True
    )


def cart_total(cart: list[dict]) -> int:
    return sum(item["price"] * item["quantity"] for item in cart)


def calculate_distance_km(
    latitude_a: float,
    longitude_a: float,
    latitude_b: float,
    longitude_b: float
) -> float:
    earth_radius_km = 6371
    lat_delta = math.radians(latitude_b - latitude_a)
    lon_delta = math.radians(longitude_b - longitude_a)
    lat_a = math.radians(latitude_a)
    lat_b = math.radians(latitude_b)

    haversine = (
        math.sin(lat_delta / 2) ** 2
        + math.cos(lat_a) * math.cos(lat_b) * math.sin(lon_delta / 2) ** 2
    )

    return earth_radius_km * 2 * math.atan2(
        math.sqrt(haversine),
        math.sqrt(1 - haversine)
    )


def is_serviceable(latitude: float, longitude: float) -> tuple[bool, float]:
    distance_km = calculate_distance_km(
        STORE_LATITUDE,
        STORE_LONGITUDE,
        latitude,
        longitude
    )

    return distance_km <= DELIVERY_RADIUS_KM, distance_km


@app.get("/", response_class=HTMLResponse)
def login_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html"
    )


@app.post("/login")
def login(
    request: Request,
    username: str = Form(...),
    mobile: str = Form(...)
):
    session_id = get_session_id(request)
    response = RedirectResponse(
        url="/shop",
        status_code=303
    )
    set_session_cookie(response, session_id)
    response.set_cookie("username", username, max_age=60 * 60 * 24 * 30, samesite="lax")
    response.set_cookie("mobile", mobile, max_age=60 * 60 * 24 * 30, samesite="lax")
    return response


@app.get("/shop", response_class=HTMLResponse)
def shop_page(
    request: Request,
    username: str = "",
    mobile: str = "",
    delivery_error: str = "",
    payment_error: str = ""
):
    session_id = get_session_id(request)
    cart = get_cart(session_id)
    username = username or request.cookies.get("username", "")
    mobile = mobile or request.cookies.get("mobile", "")
    total = cart_total(cart)

    response = templates.TemplateResponse(
        request=request,
        name="shop.html",
        context={
            "products": products,
            "cart": cart,
            "total": total,
            "username": username,
            "mobile": mobile,
            "delivery_error": delivery_error,
            "payment_error": payment_error,
            "delivery_radius_km": DELIVERY_RADIUS_KM,
            "store_latitude": STORE_LATITUDE,
            "store_longitude": STORE_LONGITUDE
        }
    )
    set_session_cookie(response, session_id)
    return response


@app.get("/checkout", response_class=HTMLResponse)
def checkout_page(
    request: Request,
    delivery_error: str = "",
    payment_error: str = ""
):
    session_id = get_session_id(request)
    cart = get_cart(session_id)
    total = cart_total(cart)
    username = request.cookies.get("username", "")
    mobile = request.cookies.get("mobile", "")

    response = templates.TemplateResponse(
        request=request,
        name="checkout.html",
        context={
            "cart": cart,
            "total": total,
            "username": username,
            "mobile": mobile,
            "delivery_error": delivery_error,
            "payment_error": payment_error,
            "delivery_radius_km": DELIVERY_RADIUS_KM,
            "store_latitude": STORE_LATITUDE,
            "store_longitude": STORE_LONGITUDE
        }
    )
    set_session_cookie(response, session_id)
    return response


@app.post("/add-to-cart")
def add_to_cart(
    request: Request,
    plan_data: str = Form(...),
    quantity: int = Form(...)
):
    session_id = get_session_id(request)
    cart = get_cart(session_id)
    product_name, plan_name, price = plan_data.split("|")

    cart.append({
        "name": product_name,
        "plan": plan_name,
        "price": int(price),
        "quantity": quantity
    })

    save_cart(session_id, cart)

    response = RedirectResponse(url="/checkout", status_code=303)
    set_session_cookie(response, session_id)
    return response


@app.post("/remove-item")
def remove_item(request: Request, index: int = Form(...)):
    session_id = get_session_id(request)
    cart = get_cart(session_id)

    if 0 <= index < len(cart):
        cart.pop(index)
        save_cart(session_id, cart)

    response = RedirectResponse(url="/checkout", status_code=303)
    set_session_cookie(response, session_id)
    return response


def create_razorpay_order(amount_rupees: int, receipt: str) -> dict:
    if not RAZORPAY_KEY_ID or not RAZORPAY_KEY_SECRET:
        raise ValueError(
            "Razorpay keys are missing. Add RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET to your .env file."
        )

    payload = json.dumps({
        "amount": amount_rupees * 100,
        "currency": "INR",
        "receipt": receipt,
        "payment_capture": 1
    }).encode("utf-8")

    auth = base64.b64encode(
        f"{RAZORPAY_KEY_ID}:{RAZORPAY_KEY_SECRET}".encode("utf-8")
    ).decode("utf-8")

    request = urllib.request.Request(
        "https://api.razorpay.com/v1/orders",
        data=payload,
        headers={
            "Authorization": f"Basic {auth}",
            "Content-Type": "application/json"
        },
        method="POST"
    )

    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        message = error.read().decode("utf-8")
        raise HTTPException(status_code=502, detail=f"Razorpay error: {message}")
    except urllib.error.URLError as error:
        raise HTTPException(status_code=502, detail=f"Could not connect to Razorpay: {error.reason}")


def verify_razorpay_signature(order_id: str, payment_id: str, signature: str) -> bool:
    body = f"{order_id}|{payment_id}".encode("utf-8")
    expected_signature = hmac.new(
        RAZORPAY_KEY_SECRET.encode("utf-8"),
        body,
        hashlib.sha256
    ).hexdigest()

    return hmac.compare_digest(expected_signature, signature)


def verify_webhook_signature(body: bytes, signature: str) -> bool:
    if not RAZORPAY_WEBHOOK_SECRET:
        return False

    expected_signature = hmac.new(
        RAZORPAY_WEBHOOK_SECRET.encode("utf-8"),
        body,
        hashlib.sha256
    ).hexdigest()

    return hmac.compare_digest(expected_signature, signature)


def mark_order_paid(razorpay_order_id: str, payment_id: str) -> bool:
    existing_order = orders_collection.find_one(
        {"razorpay_order_id": razorpay_order_id}
    )

    if existing_order:
        return True

    pending_order = pending_orders_collection.find_one_and_delete(
        {"razorpay_order_id": razorpay_order_id}
    )

    if not pending_order:
        return False

    order = {
        "name": pending_order["name"],
        "mobile": pending_order["mobile"],
        "address": pending_order["address"],
        "maps_link": pending_order.get("maps_link", ""),
        "latitude": pending_order.get("latitude"),
        "longitude": pending_order.get("longitude"),
        "delivery_distance_km": pending_order.get("delivery_distance_km"),
        "items": pending_order["items"],
        "total": pending_order["total"],
        "receipt": pending_order["receipt"],
        "razorpay_order_id": razorpay_order_id,
        "payment_id": payment_id,
        "payment_status": "paid",
        "created_at": pending_order.get("created_at", datetime.now(timezone.utc)),
        "paid_at": datetime.now(timezone.utc)
    }

    try:
        update_order_rows(
            pending_order.get("google_sheet_rows", []),
            order,
            payment_id
        )
        order["google_sheet_status"] = "updated"
    except Exception as error:
        order["google_sheet_status"] = "update_failed"
        order["google_sheet_error"] = str(error)

    orders_collection.update_one(
        {"razorpay_order_id": razorpay_order_id},
        {"$setOnInsert": order},
        upsert=True
    )
    clear_cart(pending_order["session_id"])

    return True


@app.post("/place-order")
def place_order(
    request: Request,
    name: str = Form(...),
    mobile: str = Form(...),
    address: str = Form(...),
    maps_link: str = Form(""),
    latitude: float = Form(...),
    longitude: float = Form(...)
):
    session_id = get_session_id(request)
    cart = get_cart(session_id)

    total = cart_total(cart)

    if total <= 0:
        response = RedirectResponse(url="/shop", status_code=303)
        set_session_cookie(response, session_id)
        return response

    serviceable, delivery_distance_km = is_serviceable(latitude, longitude)

    if not serviceable:
        message = urllib.parse.quote(
            f"Sorry, this address is {delivery_distance_km:.1f} km away. "
            f"We deliver only within {DELIVERY_RADIUS_KM:g} km from Gachibowli."
        )
        response = RedirectResponse(
            url=f"/checkout?delivery_error={message}",
            status_code=303
        )
        set_session_cookie(response, session_id)
        return response

    receipt = f"biteafruit_{uuid4().hex[:20]}"
    try:
        razorpay_order = create_razorpay_order(total, receipt)
    except ValueError as error:
        message = urllib.parse.quote(str(error))
        response = RedirectResponse(
            url=f"/checkout?payment_error={message}",
            status_code=303
        )
        set_session_cookie(response, session_id)
        return response

    pending_order = {
        "session_id": session_id,
        "razorpay_order_id": razorpay_order["id"],
        "name": name,
        "mobile": mobile,
        "address": address,
        "maps_link": maps_link,
        "latitude": latitude,
        "longitude": longitude,
        "delivery_distance_km": round(delivery_distance_km, 2),
        "items": cart,
        "total": total,
        "receipt": receipt,
        "payment_status": "created",
        "created_at": datetime.now(timezone.utc)
    }
    try:
        google_sheet_rows = append_pending_order(pending_order)
        pending_order["google_sheet_status"] = "created" if google_sheet_rows else "not_configured"
    except Exception as error:
        google_sheet_rows = []
        pending_order["google_sheet_status"] = "create_failed"
        pending_order["google_sheet_error"] = str(error)

    pending_order["google_sheet_rows"] = google_sheet_rows

    pending_orders_collection.update_one(
        {"razorpay_order_id": razorpay_order["id"]},
        {
            "$set": pending_order
        },
        upsert=True
    )

    response = templates.TemplateResponse(
        request=request,
        name="payment.html",
        context={
            "key_id": RAZORPAY_KEY_ID,
            "order_id": razorpay_order["id"],
            "amount": razorpay_order["amount"],
            "amount_rupees": total,
            "name": name,
            "mobile": mobile
        }
    )
    set_session_cookie(response, session_id)
    return response


@app.post("/payment-success")
def payment_success(
    request: Request,
    razorpay_order_id: str = Form(...),
    razorpay_payment_id: str = Form(...),
    razorpay_signature: str = Form(...)
):
    if not verify_razorpay_signature(
        razorpay_order_id,
        razorpay_payment_id,
        razorpay_signature
    ):
        raise HTTPException(status_code=400, detail="Payment verification failed")

    if not mark_order_paid(razorpay_order_id, razorpay_payment_id):
        raise HTTPException(status_code=404, detail="Order not found")

    return RedirectResponse(
        url="/payment-success",
        status_code=303
    )


@app.post("/razorpay-webhook")
async def razorpay_webhook(
    request: Request,
    x_razorpay_signature: str = Header("")
):
    body = await request.body()

    if not verify_webhook_signature(body, x_razorpay_signature):
        raise HTTPException(status_code=400, detail="Invalid webhook signature")

    payload = json.loads(body.decode("utf-8"))

    if payload.get("event") == "payment.captured":
        payment = payload["payload"]["payment"]["entity"]
        mark_order_paid(
            razorpay_order_id=payment["order_id"],
            payment_id=payment["id"]
        )

    return {"status": "ok"}


@app.get("/payment-success", response_class=HTMLResponse)
def payment_success_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="payment_success.html"
    )


@app.get("/policies", response_class=HTMLResponse)
def policies_page(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="policies.html"
    )


@app.get("/admin", response_class=HTMLResponse)
def admin_page(request: Request):
    paid_orders = list(
        orders_collection.find(
            {},
            {"_id": 0}
        ).sort("created_at", -1)
    )
    pending_orders = list(
        pending_orders_collection.find(
            {},
            {"_id": 0}
        ).sort("created_at", -1)
    )
    all_orders = paid_orders + pending_orders
    all_orders.sort(
        key=lambda order: str(order.get("created_at", "")),
        reverse=True
    )

    return templates.TemplateResponse(
        request=request,
        name="templates/admin.html",
        context={
            "orders": all_orders,
            "paid_count": len(paid_orders),
            "pending_count": len(pending_orders),
            "total_revenue": sum(order.get("total", 0) for order in paid_orders)
        }
    )
