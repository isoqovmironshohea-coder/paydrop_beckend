import asyncio
import hashlib
import hmac
import html
import json
import logging
import sys
import math
import os
import re
from datetime import datetime
import secrets
import uuid
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qsl

import aiosqlite
import httpx
from aiogram import Bot, Dispatcher, F, types
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramNetworkError
from aiogram.filters import Command, CommandStart
from aiogram.types import CallbackQuery, FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup, Message, WebAppInfo
from fastapi import FastAPI, File, Header, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
try:
    from telethon import TelegramClient, events
    from telethon.errors import SessionPasswordNeededError
    from telethon.sessions import StringSession
except ImportError:
    TelegramClient = events = SessionPasswordNeededError = StringSession = None

# ================= CONFIG =================
BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = Path(os.getenv("DATA_DIR", str(BASE_DIR))).resolve()
DATA_DIR.mkdir(parents=True, exist_ok=True)
ASSETS_DIR = DATA_DIR / "assets"
ASSETS_DIR.mkdir(parents=True, exist_ok=True)

BOT_TOKEN = "8846510473:AAGQr4nCwN84pxpY9SU-LomEB8Qj5GbB0Uc"
ADMIN_IDS = {8355669630}
ADMIN_ID = next(iter(ADMIN_IDS))
ADMIN_SECRET = "paydrop_admin_secret"
MINI_APP_URL = "https://isoqovmironshohea-coder.github.io/payDrop/"

YUPAY_API_KEY = "ypk_w6yluce0AwZclMh4xuCiop0eVOwDtIgdcCCRiR9sGsGg7Xia3UILsn7q59qJRPPaQh5GsK9Fy38"
YUPAY_BASE_URL = "https://api.yupay.uz"
FREECURRENCY_API_KEY = os.getenv("FREECURRENCY_API_KEY", "fca_live_91JDw0Yvg2hQ4dx6ApHAkSv2MbyWmHKj849Yuq0P").strip()
FREECURRENCY_URL = "https://api.freecurrencyapi.com/v1/latest"
API_NINJAS_API_KEY = os.getenv("API_NINJAS_API_KEY", "OjzkwRoYMDK5jqx7RhEbsYJn0hwQ6Cc6k8aqTsBk").strip()
API_NINJAS_URL = "https://api.api-ninjas.com/v1/convertcurrency"
EXCHANGERATE_API_KEY = os.getenv("EXCHANGERATE_API_KEY", "183e053290cda427c3bf33c0").strip()
EXCHANGERATE_URL = "https://v6.exchangerate-api.com/v6/{key}/latest/USD"
FX_PROVIDER_LIMITS = {
    "freecurrency": 10000,
    "apininjas": 3000,
    "exchangerate": 1500,
}
FX_REFRESH_INTERVAL_SEC = 1800  # 30 min = 48 marta/kun (~1440/oy)

TG_API_ID = 0
TG_API_HASH = ""

# Windows / sekin tarmoqda WinError 121 (semaphore timeout) ni oldini olish uchun:
BOT_REQUEST_TIMEOUT = int(os.getenv("BOT_REQUEST_TIMEOUT", "60"))
TELEGRAM_PROXY = os.getenv("TELEGRAM_PROXY", "").strip()  # masalan: http://127.0.0.1:10809 yoki socks5://127.0.0.1:10808

# Windows ProactorEventLoop WinError 121 muammosini kamaytirish
if sys.platform.startswith("win"):
    try:
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
    except Exception:
        pass

DEFAULT_USD_RATE = 12900
DEFAULT_MARKUP_PERCENT = 5.0
DEFAULT_API_MARKUP_PERCENT = 3.0
DB_PATH = os.getenv("DB_PATH", str(DATA_DIR / "paydrop.db"))

# ================= DATABASE =================
SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    tg_id INTEGER PRIMARY KEY,
    username TEXT DEFAULT '',
    full_name TEXT DEFAULT '',
    balance_uzs INTEGER NOT NULL DEFAULT 0,
    total_spent_uzs INTEGER NOT NULL DEFAULT 0,
    referred_by INTEGER DEFAULT NULL,
    is_blocked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS admins (
    tg_id INTEGER PRIMARY KEY,
    username TEXT DEFAULT '',
    added_by INTEGER DEFAULT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS mandatory_channels (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    chat_id TEXT UNIQUE NOT NULL,
    title TEXT NOT NULL,
    invite_link TEXT NOT NULL,
    is_private INTEGER NOT NULL DEFAULT 0,
    check_join_request INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS join_requests (
    tg_id INTEGER NOT NULL,
    chat_id TEXT NOT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (tg_id, chat_id)
);
CREATE TABLE IF NOT EXISTS site_visits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id INTEGER DEFAULT 0,
    username TEXT DEFAULT '',
    lang TEXT DEFAULT 'uz',
    page TEXT DEFAULT 'mini_app',
    created_at TEXT DEFAULT (datetime('now'))
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id INTEGER DEFAULT NULL,
    event_type TEXT NOT NULL,
    meta TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS orders (
    merchant_order_id TEXT PRIMARY KEY,
    tg_id INTEGER NOT NULL,
    partner_api_id INTEGER DEFAULT NULL,
    sku_id TEXT NOT NULL,
    brand TEXT NOT NULL,
    title TEXT NOT NULL,
    cost_usd TEXT NOT NULL,
    price_usd TEXT NOT NULL,
    price_uzs INTEGER NOT NULL,
    profit_uzs INTEGER NOT NULL DEFAULT 0,
    fulfillment_data TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    delivery_json TEXT DEFAULT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS deposits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id INTEGER NOT NULL,
    base_amount_uzs INTEGER NOT NULL,
    exact_amount_uzs INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    source_msg TEXT DEFAULT '',
    bank_bot TEXT DEFAULT '',
    confirmed_at TEXT DEFAULT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS bank_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    bank_bot TEXT DEFAULT '',
    chat_id TEXT DEFAULT '',
    amount_uzs INTEGER NOT NULL DEFAULT 0,
    matched_deposit_id INTEGER DEFAULT NULL,
    status TEXT NOT NULL DEFAULT 'ignored',
    raw_text TEXT DEFAULT '',
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS partner_apis (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    owner_tg_id INTEGER NOT NULL,
    owner_username TEXT DEFAULT '',
    api_key TEXT UNIQUE NOT NULL,
    name TEXT DEFAULT 'PayDrop Partner',
    markup_percent REAL DEFAULT NULL,
    status TEXT NOT NULL DEFAULT 'active',
    warning_text TEXT DEFAULT '',
    total_requests INTEGER NOT NULL DEFAULT 0,
    error_requests INTEGER NOT NULL DEFAULT 0,
    total_orders INTEGER NOT NULL DEFAULT 0,
    total_profit_uzs INTEGER NOT NULL DEFAULT 0,
    last_used_at TEXT DEFAULT NULL,
    terms_accepted_at TEXT DEFAULT CURRENT_TIMESTAMP,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS product_overrides (
    sku_id TEXT PRIMARY KEY,
    markup_percent REAL DEFAULT NULL,
    fixed_uzs INTEGER DEFAULT NULL,
    is_hidden INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS promocodes (
    code TEXT PRIMARY KEY,
    bonus_uzs INTEGER NOT NULL DEFAULT 0,
    discount_percent REAL NOT NULL DEFAULT 0,
    max_uses INTEGER NOT NULL DEFAULT 100,
    used_count INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS promo_uses (
    code TEXT NOT NULL,
    tg_id INTEGER NOT NULL,
    PRIMARY KEY (code, tg_id)
);
CREATE TABLE IF NOT EXISTS saved_players (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id INTEGER NOT NULL,
    brand TEXT NOT NULL,
    player_id TEXT NOT NULL,
    server_id TEXT DEFAULT '',
    nickname TEXT DEFAULT '',
    UNIQUE(tg_id, brand, player_id)
);
CREATE TABLE IF NOT EXISTS balance_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tg_id INTEGER NOT NULL,
    delta_uzs INTEGER NOT NULL,
    reason TEXT NOT NULL,
    admin_id INTEGER DEFAULT NULL,
    created_at TEXT DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""

DEFAULT_SETTINGS = {
    "usd_rate": str(DEFAULT_USD_RATE),
    "markup_percent": "0.0",
    "fixed_add_uzs": "0",
    "yupay_api_key": YUPAY_API_KEY,
    "yupay_base_url": YUPAY_BASE_URL,
    "freecurrency_api_key": FREECURRENCY_API_KEY,
    "api_ninjas_api_key": API_NINJAS_API_KEY,
    "exchangerate_api_key": EXCHANGERATE_API_KEY,
    "fx_usage_json": "",
    "fx_last_sync": "",
    "fx_enabled": "1",
    "api_markup_percent": str(DEFAULT_API_MARKUP_PERCENT),
    "referral_percent": "2",
    "cashback_percent": "1",
    "maintenance_mode": "0",
    "maintenance_text": "Texnik ishlar olib borilmoqda. Tez orada qaytamiz!",
    "card_number": "8600 0000 0000 0000",
    "card_holder": "PAYDROP",
    "userbot_watch_chats": "@HUMOcardbot,@CardXabarBot,@Uzcard_bot,@UzcardBot,@IpakYuliBankBot,@TBCBankUzBot,@KapitalbankBot,@PaymeBot,@ClickUzBot,@UzumBankBot",
    "tg_api_id": str(TG_API_ID),
    "tg_api_hash": TG_API_HASH,
    "userbot_session": "",
    "support_url": "https://t.me/paydrop_support",
    "ad_url": "https://t.me/stars_oberin",
    "reviews_url": "https://t.me/paydrop_reviews",
    "news_url": "https://t.me/paydrop_news",
    "shop_url": MINI_APP_URL,
    "api_docs_url": f"{MINI_APP_URL}/partner-docs",
    "btn_shop_text": "🛍 Xaridni boshlash",
    "btn_news_text": "📰 Yangiliklar",
    "btn_reviews_text": "⭐ Отзывы",
    "btn_support_text": "🆘 Qo'llab-quvvatlash",
    "btn_api_text": "🔌 API",
    "welcome_image_path": "assets/welcome.png",
    "welcome_image_file_id": "",
    "welcome_text": (
        "💧 <b>Xush kelibsiz, {name}!</b>\n\n"
        "<i>Bu PayDrop — donatni kutmasdan olishning eng tez yo'li.</i>\n\n"
        "▪️ Qulay interfeys\n"
        "▪️ Qulay to'lov\n"
        "▪️ To'liq avtomatlashtirilgan xizmat\n\n"
        "🛍 Pastdagi tugmani bosing va hoziroq boshlang!"
    ),
}


async def init_db():
    async with aiosqlite.connect(DB_PATH) as conn:
        try:
            await conn.execute("PRAGMA journal_mode=WAL;")
            await conn.execute("PRAGMA synchronous=NORMAL;")
        except Exception:
            pass
        await conn.executescript(SCHEMA)
        for k, v in DEFAULT_SETTINGS.items():
            await conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)", (k, v))
        cur_d = await conn.execute("PRAGMA table_info(deposits)")
        d_cols = {r[1] for r in await cur_d.fetchall()}
        if "bank_bot" not in d_cols:
            await conn.execute("ALTER TABLE deposits ADD COLUMN bank_bot TEXT DEFAULT ''")
        if "confirmed_at" not in d_cols:
            await conn.execute("ALTER TABLE deposits ADD COLUMN confirmed_at TEXT DEFAULT NULL")
        for aid in ADMIN_IDS:
            await conn.execute("INSERT OR IGNORE INTO admins (tg_id) VALUES (?)", (aid,))
        await conn.commit()


async def get_setting(key: str, default: str = "") -> str:
    async with aiosqlite.connect(DB_PATH) as conn:
        cur = await conn.execute("SELECT value FROM settings WHERE key = ?", (key,))
        row = await cur.fetchone()
        return row[0] if row else default


async def set_setting(key: str, value: str):
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )
        await conn.commit()


async def get_all_settings() -> dict:
    async with aiosqlite.connect(DB_PATH) as conn:
        cur = await conn.execute("SELECT key, value FROM settings")
        data = {k: v for k, v in await cur.fetchall()}
        data["userbot_connected"] = bool(data.pop("userbot_session", ""))
        return data


async def is_admin(tg_id: int) -> bool:
    if tg_id in ADMIN_IDS:
        return True
    async with aiosqlite.connect(DB_PATH) as conn:
        cur = await conn.execute("SELECT 1 FROM admins WHERE tg_id = ?", (tg_id,))
        return bool(await cur.fetchone())


async def ensure_user(tg_id: int, username: str = "", full_name: str = "", referred_by: int | None = None) -> dict:
    clean_un = (username or "").lstrip("@").lower()
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "INSERT OR IGNORE INTO users (tg_id, username, full_name, referred_by) VALUES (?, ?, ?, ?)",
            (tg_id, clean_un, full_name or "", referred_by if referred_by != tg_id else None),
        )
        await conn.execute(
            "UPDATE users SET username = COALESCE(NULLIF(?, ''), username), "
            "full_name = COALESCE(NULLIF(?, ''), full_name), is_blocked = 0 WHERE tg_id = ?",
            (clean_un, full_name, tg_id),
        )
        await conn.commit()
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute("SELECT * FROM users WHERE tg_id = ?", (tg_id,))
        return dict(await cur.fetchone())


async def find_user(identifier: str) -> dict | None:
    clean = identifier.strip().lstrip("@").lower()
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        if clean.isdigit():
            cur = await conn.execute("SELECT * FROM users WHERE tg_id = ?", (int(clean),))
        else:
            cur = await conn.execute("SELECT * FROM users WHERE LOWER(username) = ?", (clean,))
        row = await cur.fetchone()
        return dict(row) if row else None


async def adjust_balance(tg_id: int, delta_uzs: int, reason: str = "system", admin_id: int | None = None) -> bool:
    async with aiosqlite.connect(DB_PATH) as conn:
        if delta_uzs < 0:
            cur = await conn.execute(
                "UPDATE users SET balance_uzs = balance_uzs + ? WHERE tg_id = ? AND balance_uzs >= ?",
                (delta_uzs, tg_id, abs(delta_uzs)),
            )
            if cur.rowcount == 0:
                await conn.commit()
                return False
        else:
            await conn.execute("UPDATE users SET balance_uzs = balance_uzs + ? WHERE tg_id = ?", (delta_uzs, tg_id))
        await conn.execute(
            "INSERT INTO balance_logs (tg_id, delta_uzs, reason, admin_id) VALUES (?, ?, ?, ?)",
            (tg_id, delta_uzs, reason, admin_id),
        )
        await conn.commit()
        return True


async def log_event(event_type: str, tg_id: int | None = None, meta: str = ""):
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("INSERT INTO events (tg_id, event_type, meta) VALUES (?, ?, ?)", (tg_id, event_type, meta[:200]))
        await conn.commit()


async def get_stats_window(hours: int | None = None) -> dict:
    w_ev = f"WHERE created_at >= datetime('now', '-{hours} hours')" if hours else ""
    w_ord = f"WHERE created_at >= datetime('now', '-{hours} hours')" if hours else ""
    w_dep = f"AND created_at >= datetime('now', '-{hours} hours')" if hours else ""
    async with aiosqlite.connect(DB_PATH) as conn:
        cur = await conn.execute(f"SELECT event_type, COUNT(*) FROM events {w_ev} GROUP BY event_type")
        ev = {r[0]: r[1] for r in await cur.fetchall()}
        cur = await conn.execute(f"SELECT COUNT(*), COALESCE(SUM(price_uzs),0), COALESCE(SUM(profit_uzs),0) FROM orders {w_ord}")
        ord_cnt, ord_sum, ord_profit = await cur.fetchone()
        cur = await conn.execute(f"SELECT COUNT(*), COALESCE(SUM(exact_amount_uzs),0) FROM deposits WHERE status='paid' {w_dep}")
        dep_cnt, dep_sum = await cur.fetchone()
        cur = await conn.execute("SELECT COUNT(*), SUM(CASE WHEN is_blocked=1 THEN 1 ELSE 0 END) FROM users")
        u_total, u_blocked = await cur.fetchone()
        return {
            "users_total": u_total or 0,
            "users_blocked": u_blocked or 0,
            "starts": ev.get("start", 0),
            "stars_clicks": ev.get("stars_click", 0),
            "buy_clicks": ev.get("buy_click", 0),
            "orders_count": ord_cnt or 0,
            "orders_uzs": ord_sum or 0,
            "profit_uzs": ord_profit or 0,
            "deposits_count": dep_cnt or 0,
            "deposits_uzs": dep_sum or 0,
        }


async def save_order(
    merchant_order_id: str, tg_id: int, sku_id: str, brand: str, title: str,
    cost_usd: str, price_usd: str, price_uzs: int, profit_uzs: int,
    fulfillment_data: dict, status: str, partner_api_id: int | None = None, delivery: dict | None = None,
):
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            """INSERT INTO orders
            (merchant_order_id, tg_id, partner_api_id, sku_id, brand, title, cost_usd,
             price_usd, price_uzs, profit_uzs, fulfillment_data, status, delivery_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(merchant_order_id) DO UPDATE SET
                status = excluded.status,
                delivery_json = COALESCE(excluded.delivery_json, orders.delivery_json)""",
            (
                merchant_order_id, tg_id, partner_api_id, sku_id, brand, title,
                cost_usd, price_usd, price_uzs, profit_uzs,
                json.dumps(fulfillment_data), status, json.dumps(delivery) if delivery else None,
            ),
        )
        await conn.commit()


# ================= YUPAY CLIENT =================
class YuPayClient:
    def __init__(self):
        self.base_url = YUPAY_BASE_URL
        self.headers = {"Authorization": f"Bearer {YUPAY_API_KEY}", "Content-Type": "application/json"}

    async def _req(self, method: str, path: str, **kwargs) -> dict:
        base_url = (await get_setting("yupay_base_url", self.base_url) or self.base_url).rstrip("/")
        api_key = (await get_setting("yupay_api_key", YUPAY_API_KEY) or YUPAY_API_KEY).strip()
        headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=20.0) as client:
            resp = await client.request(method, f"{base_url}{path}", headers=headers, **kwargs)
            data = resp.json() if resp.content else {}
            if resp.status_code >= 400:
                raise RuntimeError(f"YuPay {resp.status_code}: {data}")
            return data

    async def get_me(self) -> dict:
        return await self._req("GET", "/merchant/v1/me")

    async def get_catalog(self) -> dict:
        return await self._req("GET", "/merchant/v1/catalog")

    async def validate_player(self, brand: str, player_id: str, server_id: str | None = None) -> dict:
        payload = {"brand": brand, "player_id": player_id}
        if server_id:
            payload["server_id"] = server_id
        return await self._req("POST", "/merchant/v1/validate/player", json=payload)

    async def create_order(self, merchant_order_id: str, sku_id: str, expected_price: str, fulfillment_data: dict, quantity: int | None = None) -> dict:
        payload = {
            "merchant_order_id": merchant_order_id,
            "sku_id": sku_id,
            "expected_price": str(expected_price),
            "fulfillment_data": fulfillment_data,
        }
        if quantity is not None:
            payload["quantity"] = quantity
        return await self._req("POST", "/merchant/v1/orders", json=payload)

    async def get_order(self, merchant_order_id: str) -> dict:
        return await self._req("GET", f"/merchant/v1/orders/{merchant_order_id}")

    @staticmethod
    async def get_balance_usd() -> float | None:
        try:
            me = await yupay.get_me()
            for k in ("balance", "balance_usd", "available_balance", "wallet_balance"):
                if me.get(k) is not None:
                    return float(me[k])
            if isinstance(me.get("wallet"), dict):
                for k in ("balance", "available", "usd"):
                    if me["wallet"].get(k) is not None:
                        return float(me["wallet"][k])
        except Exception:
            return None
        return None

    @staticmethod
    def is_insufficient_balance_err(err_text: str) -> bool:
        t = (err_text or "").lower()
        return any(k in t for k in ("insufficient", "low balance", "not enough", "funds", "mablag", "balans", "402"))

    @staticmethod
    def verify_webhook(raw_body: bytes, sig_header: str, api_key: str | None = None) -> bool:
        key = (api_key or YUPAY_API_KEY or "").strip()
        if not key or not sig_header:
            return False
        expected = hmac.new(key.encode(), raw_body, hashlib.sha256).hexdigest()
        return any(hmac.compare_digest(expected, s.strip().removeprefix("sha256=")) for s in sig_header.split(",") if s.strip())


yupay = YuPayClient()


# ================= USERBOT (PAYMENT — 10 BANK BOTS LIVE LISTENER) =================
DEBIT_RE = re.compile(
    r"(?:^|\s)(?:chiqim|yechildi|sarflandi|to['ʻʼ]?lov\s+qilindi|xarid|списание|расход|покупка|снятие)\b|\-\s*[\d\s.,]+\s*(?:uzs|so['ʻʼ]?m|сум)",
    re.IGNORECASE,
)
INCOME_RE = re.compile(
    r"(?:\+|kirim|tushum|to['ʻʼ]?ldirish|qabul\s+qilindi|o['ʻʼ]?tkazma|пополнение|зачисление|приход|перевод|оплата\s+получена)[^\d]{0,20}([\d][\d\s.,]*)\s*(?:uzs|so['ʻʼ]?m|сум)",
    re.IGNORECASE,
)
FALLBACK_AMT_RE = re.compile(r"([\d][\d\s.,]*)\s*(?:uzs|so['ʻʼ]?m|сум)", re.IGNORECASE)


def parse_bank_deposit_amount(raw_text: str) -> int | None:
    """Parse incoming UZS deposit amount from 10+ Uzbek bank bots; returns None for debits/non-payment messages."""
    text = (raw_text or "").strip()
    if not text:
        return None
    if DEBIT_RE.search(text) and not re.search(r"(?:kirim|tushum|пополнение|зачисление|приход|\+\s*\d)", text, re.IGNORECASE):
        return None
    m = INCOME_RE.search(text)
    if not m:
        if re.search(r"(?:tush|kirim|to['ʻʼ]?ldir|qabul|пополн|зачисл|приход|\+)", text, re.IGNORECASE):
            m = FALLBACK_AMT_RE.search(text)
    if not m:
        return None
    raw_num = m.group(1).strip()
    # Handle decimals like "50 000.00" or "50.000,00" or "50,000.00"
    if re.search(r"[.,]\d{2}$", raw_num):
        raw_num = raw_num[:-3]
    digits = re.sub(r"[^\d]", "", raw_num)
    if not digits:
        return None
    amt = int(digits)
    return amt if 100 <= amt <= 500_000_000 else None


async def get_watched_banks() -> list[str]:
    raw = await get_setting("userbot_watch_chats", DEFAULT_SETTINGS["userbot_watch_chats"])
    return [w.strip() for w in raw.split(",") if w.strip()]


class PaymentUserbot:
    def __init__(self):
        self.client: TelegramClient | None = None
        self._pending_phone: str | None = None
        self._phone_code_hash: str | None = None
        self._task: asyncio.Task | None = None
        self._authorized: bool = False
        self._account_info: dict = {}
        self._last_msg_ts: str = ""
        self._last_error: str = ""

    def is_connected(self) -> bool:
        return bool(self.client and self.client.is_connected() and self._authorized)

    def status_dict(self) -> dict:
        return {
            "connected": self.is_connected(),
            "telethon_installed": bool(TelegramClient),
            "pending_phone": self._pending_phone or "",
            "account": self._account_info,
            "last_msg_ts": self._last_msg_ts,
            "last_error": self._last_error,
        }

    async def _get_creds(self) -> tuple[int, str]:
        api_id = int(await get_setting("tg_api_id", str(TG_API_ID)) or 0)
        api_hash = (await get_setting("tg_api_hash", TG_API_HASH) or "").strip()
        return api_id, api_hash

    async def start_from_db(self):
        api_id, api_hash = await self._get_creds()
        if TelegramClient and api_id and api_hash:
            s = (await get_setting("userbot_session", "") or "").strip()
            sess_file = DATA_DIR / "userbot.session.txt"
            if not s and sess_file.exists():
                try:
                    s = sess_file.read_text(encoding="utf-8").strip()
                    if s:
                        await set_setting("userbot_session", s)
                except Exception:
                    pass
            if not s and os.getenv("USERBOT_SESSION", "").strip():
                s = os.getenv("USERBOT_SESSION", "").strip()
                await set_setting("userbot_session", s)
                try:
                    (DATA_DIR / "userbot.session.txt").write_text(s, encoding="utf-8")
                except Exception:
                    pass
            if s:
                try:
                    await self._launch(s)
                except Exception as exc:
                    self._last_error = str(exc)
                    self._authorized = False
                    print(f"⚠️ Userbot avto-ulanishda xato: {exc}")

    async def _launch(self, session_str: str):
        if self.client:
            try:
                await self.client.disconnect()
            except Exception:
                pass
        api_id, api_hash = await self._get_creds()
        self.client = TelegramClient(StringSession(session_str), api_id, api_hash)
        await self.client.connect()
        if not await self.client.is_user_authorized():
            self._authorized = False
            self._last_error = "Sessiya yaroqsiz yoki chiqarilgan"
            return
        me = await self.client.get_me()
        self._authorized = True
        self._last_error = ""
        self._account_info = {
            "id": getattr(me, "id", 0),
            "phone": getattr(me, "phone", ""),
            "username": getattr(me, "username", "") or "",
            "name": (getattr(me, "first_name", "") or "").strip(),
        }

        @self.client.on(events.NewMessage())
        async def on_msg(event):
            try:
                watch_list = await get_watched_banks()
                watch = {w.strip().lower().lstrip("@") for w in watch_list if w.strip()}
                chat = await event.get_chat()
                uname = (getattr(chat, "username", "") or "").lower()
                title = (getattr(chat, "title", "") or getattr(chat, "first_name", "") or uname or str(event.chat_id))
                if watch and uname not in watch and str(event.chat_id) not in watch:
                    return
                raw_txt = event.raw_text or ""
                self._last_msg_ts = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                amount_uzs = parse_bank_deposit_amount(raw_txt)
                if not amount_uzs:
                    return
                bank_label = f"@{uname}" if uname else title
                matched_id = None
                st_label = "unmatched"
                dep_dict = None
                async with aiosqlite.connect(DB_PATH) as conn:
                    conn.row_factory = aiosqlite.Row
                    cur = await conn.execute(
                        "SELECT * FROM deposits WHERE status = 'pending' AND exact_amount_uzs = ? ORDER BY id DESC LIMIT 1",
                        (amount_uzs,),
                    )
                    dep = await cur.fetchone()
                    if dep:
                        dep_dict = dict(dep)
                        matched_id = dep_dict["id"]
                        st_label = "matched"
                        await conn.execute(
                            "UPDATE deposits SET status = 'paid', source_msg = ?, bank_bot = ?, confirmed_at = CURRENT_TIMESTAMP WHERE id = ?",
                            (raw_txt[:500], bank_label, matched_id),
                        )
                    await conn.execute(
                        "INSERT INTO bank_messages (bank_bot, chat_id, amount_uzs, matched_deposit_id, status, raw_text) VALUES (?, ?, ?, ?, ?, ?)",
                        (bank_label, str(event.chat_id), amount_uzs, matched_id, st_label, raw_txt[:500]),
                    )
                    await conn.commit()

                # Real-time SSE push for HTML frontend
                await publish_order_event("bank_message", {
                    "bank_bot": bank_label,
                    "amount_uzs": amount_uzs,
                    "status": st_label,
                    "matched_deposit_id": matched_id,
                    "text": raw_txt[:160],
                })

                if dep_dict:
                    await adjust_balance(dep_dict["tg_id"], dep_dict["exact_amount_uzs"], reason=f"userbot_deposit:{bank_label}")
                    await log_event("deposit_paid", dep_dict["tg_id"], f"{amount_uzs}:{bank_label}")
                    await publish_order_event("deposit_paid", {
                        "deposit_id": matched_id,
                        "tg_id": dep_dict["tg_id"],
                        "amount_uzs": amount_uzs,
                        "bank_bot": bank_label,
                    })
                    await notify_user(
                        dep_dict["tg_id"],
                        f"✅ <b>To'lov tasdiqlandi!</b>\n💰 Summa: <b>{amount_uzs:,} so'm</b>\n🏦 Bank: {html.escape(bank_label)}\nBalansingiz yangilandi!".replace(",", " "),
                    )
                    await notify_user(
                        ADMIN_ID,
                        f"💚 <b>Jonli to'lov tasdiqlandi #{matched_id}</b>\n👤 User: <code>{dep_dict['tg_id']}</code>\n💰 <b>{amount_uzs:,} so'm</b>\n🏦 {html.escape(bank_label)}".replace(",", " "),
                    )
            except Exception as exc:
                self._last_error = str(exc)

        if self._task and not self._task.done():
            self._task.cancel()
        self._task = asyncio.create_task(self.client.run_until_disconnected())
        print(f"🏦 Payment Userbot FAOL: {self._account_info.get('phone') or self._account_info.get('name')} ({len(await get_watched_banks())} ta bank kuzatilmoqda)")

    async def send_code(self, phone: str) -> str:
        api_id, api_hash = await self._get_creds()
        if not TelegramClient:
            raise RuntimeError("telethon kutubxonasi o'rnatilmagan (pip install telethon)")
        if not api_id or not api_hash:
            raise RuntimeError("Avval API ID va API Hash kiritilishi kerak!")
        clean_phone = re.sub(r"[^\d+]", "", phone.strip())
        if not clean_phone.startswith("+"):
            clean_phone = "+" + clean_phone
        if self.client:
            try:
                await self.client.disconnect()
            except Exception:
                pass
        self.client = TelegramClient(StringSession(), api_id, api_hash)
        await self.client.connect()
        sent = await self.client.send_code_request(clean_phone)
        self._pending_phone, self._phone_code_hash = clean_phone, sent.phone_code_hash
        self._last_error = ""
        return "Kod yuborildi"

    async def verify_code(self, code: str, password: str | None = None) -> str:
        if not self.client or not self._pending_phone:
            raise RuntimeError("Avval telefon raqam yuboring")
        clean_code = re.sub(r"[^\d]", "", (code or "").strip())
        try:
            if password and not clean_code:
                await self.client.sign_in(password=password)
            else:
                await self.client.sign_in(phone=self._pending_phone, code=clean_code, phone_code_hash=self._phone_code_hash)
        except SessionPasswordNeededError:
            if not password:
                return "2FA_REQUIRED"
            await self.client.sign_in(password=password)
        s = self.client.session.save()
        await set_setting("userbot_session", s)
        try:
            (DATA_DIR / "userbot.session.txt").write_text(s, encoding="utf-8")
        except Exception:
            pass
        self._pending_phone = None
        self._phone_code_hash = None
        await self._launch(s)
        return "CONNECTED"

    async def verify_2fa(self, password: str) -> str:
        if not self.client:
            raise RuntimeError("Avval telefon va kodni tasdiqlang")
        await self.client.sign_in(password=password)
        s = self.client.session.save()
        await set_setting("userbot_session", s)
        try:
            (DATA_DIR / "userbot.session.txt").write_text(s, encoding="utf-8")
        except Exception:
            pass
        self._pending_phone = None
        self._phone_code_hash = None
        await self._launch(s)
        return "CONNECTED"

    async def disconnect(self, clear_session: bool = False):
        self._authorized = False
        self._account_info = {}
        self._pending_phone = None
        self._phone_code_hash = None
        if self._task and not self._task.done():
            self._task.cancel()
        if self.client:
            try:
                await self.client.disconnect()
            except Exception:
                pass
            self.client = None
        if clear_session:
            await set_setting("userbot_session", "")
            try:
                (DATA_DIR / "userbot.session.txt").unlink(missing_ok=True)
            except Exception:
                pass


userbot = PaymentUserbot()


# ================= TELEGRAM BOT =================
def _create_bot() -> Bot | None:
    if not BOT_TOKEN:
        return None
    try:
        session_kwargs = {"timeout": BOT_REQUEST_TIMEOUT}
        if TELEGRAM_PROXY:
            session_kwargs["proxy"] = TELEGRAM_PROXY
        session = AiohttpSession(**session_kwargs)
        return Bot(token=BOT_TOKEN, session=session)
    except Exception as exc:
        logging.warning("AiohttpSession sozlashda xato (%s), standart sessiya ishlatiladi.", exc)
        return Bot(token=BOT_TOKEN)


bot = _create_bot()
dp = Dispatcher()

# Admin interaktiv kiritish holati: {admin_tg_id: action_name}
_ADMIN_PENDING_INPUT: dict[int, str] = {}


def _safe_url(url: str | None, fallback: str = "https://t.me/paydrop_support") -> str:
    val = (url or "").strip()
    if val.startswith(("https://", "http://", "tg://")):
        return val
    return fallback


def _resolve_welcome_image(img_path: str) -> Path | None:
    if img_path and not img_path.startswith(("http://", "https://")):
        p = Path(img_path) if Path(img_path).is_absolute() else BASE_DIR / img_path
        if p.exists():
            return p
    for cand in ("assets/welcome.png", "assets/welcome.jpeg", "assets/welcome.jpg", "assets/welcome.webp", "welcome.png"):
        cp = BASE_DIR / cand
        if cp.exists():
            return cp
    return None


async def tg_call_with_retry(coro_factory, retries: int = 3, base_delay: float = 1.5):
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            return await coro_factory()
        except (TelegramForbiddenError, TelegramBadRequest):
            raise
        except (TelegramNetworkError, TimeoutError, OSError) as exc:
            last_exc = exc
            if attempt >= retries:
                raise
            wait_s = base_delay * attempt
            print(f"⚠️ Telegram tarmoq xatosi (urinish {attempt}/{retries}): {exc} — {wait_s:.1f}s kutilmoqda...")
            await asyncio.sleep(wait_s)
    if last_exc:
        raise last_exc


@dp.error()
async def global_error_handler(event: types.ErrorEvent):
    exc = event.exception
    if isinstance(exc, (TelegramNetworkError, TimeoutError, OSError)):
        print(f"⚠️ Telegram tarmoq uzilishi (bot ishlashda davom etmoqda): {exc}")
        return True
    logging.exception("Telegram bot handler xatosi: %s", exc)
    return True


def _styled_btn(text: str, style: str | None = None, **kwargs) -> InlineKeyboardButton:
    if style:
        try:
            return InlineKeyboardButton(text=text, style=style, **kwargs)
        except Exception:
            pass
    return InlineKeyboardButton(text=text, **kwargs)


def _wa_btn(text: str, url: str, style: str | None = None) -> InlineKeyboardButton:
    clean = _safe_url(url, "https://example.com")
    if clean.startswith("https://"):
        return _styled_btn(text, style=style, web_app=WebAppInfo(url=clean))
    return _styled_btn(text, style=style, url=clean)


async def notify_user(tg_id: int, text: str):
    if not bot:
        return
    try:
        await tg_call_with_retry(lambda: bot.send_message(tg_id, text, parse_mode="HTML"), retries=2, base_delay=1.5)
    except TelegramForbiddenError:
        async with aiosqlite.connect(DB_PATH) as conn:
            await conn.execute("UPDATE users SET is_blocked = 1 WHERE tg_id = ?", (tg_id,))
            await conn.commit()
    except Exception:
        pass


async def check_subs(tg_id: int) -> list[dict]:
    if not bot:
        return []
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute("SELECT * FROM mandatory_channels WHERE is_active = 1")
        channels = [dict(r) for r in await cur.fetchall()]
    missing = []
    for ch in channels:
        cid = int(ch["chat_id"]) if ch["chat_id"].lstrip("-").isdigit() else ch["chat_id"]
        ok = False
        try:
            m = await bot.get_chat_member(cid, tg_id)
            ok = m.status in ("member", "administrator", "creator")
        except Exception:
            ok = False
        if not ok and ch["check_join_request"]:
            async with aiosqlite.connect(DB_PATH) as conn:
                cur = await conn.execute("SELECT 1 FROM join_requests WHERE tg_id = ? AND chat_id = ?", (tg_id, ch["chat_id"]))
                ok = bool(await cur.fetchone())
        if not ok:
            missing.append(ch)
    return missing


@dp.chat_join_request()
async def on_join_req(req: types.ChatJoinRequest):
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("INSERT OR IGNORE INTO join_requests (tg_id, chat_id) VALUES (?, ?)", (req.from_user.id, str(req.chat.id)))
        await conn.commit()


@dp.my_chat_member(F.chat.type == "private")
async def on_member_upd(upd: types.ChatMemberUpdated):
    blk = 1 if upd.new_chat_member.status in ("kicked", "left") else 0
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("UPDATE users SET is_blocked = ? WHERE tg_id = ?", (blk, upd.from_user.id))
        await conn.commit()


async def build_welcome_markup(tg_id: int, s: dict | None = None) -> InlineKeyboardMarkup:
    if s is None:
        s = await get_all_settings()
    rows = [
        [_wa_btn(s.get("btn_shop_text") or "🛍 Xaridni boshlash", s.get("shop_url") or MINI_APP_URL, style="primary")],
        [
            _styled_btn(s.get("btn_news_text") or "📰 Yangiliklar", style="success", url=_safe_url(s.get("news_url"), "https://t.me/paydrop_news")),
            _styled_btn(s.get("btn_reviews_text") or "⭐ Отзывы", style="success", url=_safe_url(s.get("reviews_url"), "https://t.me/paydrop_reviews")),
        ],
        [
            _styled_btn(s.get("btn_support_text") or "🆘 Qo'llab-quvvatlash", style="success", url=_safe_url(s.get("support_url"), "https://t.me/paydrop_support")),
        ],
    ]
    if await is_admin(tg_id):
        rows.append([_styled_btn("⚙️ Admin Panel", callback_data="adm_menu", style="danger")])
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def send_welcome(chat_id: int, tg_id: int, first_name: str):
    if not bot:
        return
    s = await get_all_settings()
    kb = await build_welcome_markup(tg_id, s)
    safe_name = html.escape(first_name or "Do'stim")
    raw_tpl = s.get("welcome_text") or DEFAULT_SETTINGS["welcome_text"]
    caption = raw_tpl.replace("{name}", safe_name)

    cached_fid = (s.get("welcome_image_file_id") or "").strip()
    img_path = (s.get("welcome_image_path") or "assets/welcome.png").strip()
    full_path = _resolve_welcome_image(img_path)

    # 1) Keshlangan file_id bo'lsa, rasm qayta yuklanmasdan tez yuboriladi (WinError 121 ni keskin kamaytiradi)
    if cached_fid:
        try:
            await tg_call_with_retry(
                lambda: bot.send_photo(chat_id, cached_fid, caption=caption, parse_mode="HTML", reply_markup=kb),
                retries=2,
            )
            return
        except TelegramBadRequest:
            await set_setting("welcome_image_file_id", "")
        except Exception:
            pass

    # 2) Lokal fayldan yuborish va file_id ni keshlash
    if full_path is not None:
        try:
            sent = await tg_call_with_retry(
                lambda: bot.send_photo(chat_id, FSInputFile(full_path), caption=caption, parse_mode="HTML", reply_markup=kb),
                retries=3,
            )
            if sent and sent.photo:
                await set_setting("welcome_image_file_id", sent.photo[-1].file_id)
            return
        except Exception as exc:
            print(f"⚠️ Start rasmini yuborishda xato ({exc}), matnli xabar yuboriladi...")
    elif img_path.startswith(("http://", "https://")):
        try:
            sent = await tg_call_with_retry(
                lambda: bot.send_photo(chat_id, img_path, caption=caption, parse_mode="HTML", reply_markup=kb),
                retries=3,
            )
            if sent and sent.photo:
                await set_setting("welcome_image_file_id", sent.photo[-1].file_id)
            return
        except Exception as exc:
            print(f"⚠️ URL rasmini yuborishda xato ({exc}), matnli xabar yuboriladi...")

    # 3) Fallback: faqat matn + tugmalar
    try:
        await tg_call_with_retry(
            lambda: bot.send_message(chat_id, caption, parse_mode="HTML", reply_markup=kb),
            retries=3,
        )
    except Exception as exc:
        print(f"⚠️ send_welcome yakuniy xatosi: {exc}")


@dp.message(CommandStart())
async def cmd_start(message: types.Message):
    u = message.from_user
    args = (message.text or "").split(maxsplit=1)
    ref = int(args[1]) if len(args) > 1 and args[1].isdigit() else None
    await ensure_user(u.id, u.username or "", u.full_name or "", referred_by=ref)
    await log_event("start", u.id)
    missing = await check_subs(u.id)
    if missing:
        btns = [[InlineKeyboardButton(text=f"➕ {c['title']}", url=c["invite_link"])] for c in missing]
        btns.append([InlineKeyboardButton(text="✅ Tekshirish", callback_data="check_subs")])
        await message.answer("Botdan foydalanish uchun kanallarga obuna bo'ling:", reply_markup=InlineKeyboardMarkup(inline_keyboard=btns))
        return
    await send_welcome(message.chat.id, u.id, u.first_name or "Do'stim")


@dp.callback_query(F.data == "check_subs")
async def cb_check_subs(cb: types.CallbackQuery):
    if await check_subs(cb.from_user.id):
        await cb.answer("Hali barcha kanallarga a'zo bo'lmadingiz!", show_alert=True)
        return
    await cb.message.delete()
    await send_welcome(cb.message.chat.id, cb.from_user.id, cb.from_user.first_name or "Do'stim")


async def get_or_create_bridge_key(regen: bool = False) -> str:
    cur = await get_setting("bridge_api_key", "")
    if not cur or regen or not cur.startswith("PayDrop_"):
        cur = "PayDrop_html_" + secrets.token_hex(16)
        await set_setting("bridge_api_key", cur)
    return cur


# ================= COMPREHENSIVE IN-BOT ADMIN PANEL (50+ FUNCTIONS) =================
def _adm_main_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            _styled_btn("🌐 HTML & API", callback_data="adm_html", style="primary"),
            _styled_btn("📊 Statistika", callback_data="adm_stats_menu", style="success"),
        ],
        [
            _styled_btn("📢 Broadcast", callback_data="adm_bc_menu", style="primary"),
            _styled_btn("💰 Tushumlar", callback_data="adm_fin_menu", style="success"),
        ],
        [
            _styled_btn("🎮 O'yinlar & Top 6", callback_data="adm_games_menu", style="primary"),
            _styled_btn("👥 Foydalanuvchilar", callback_data="adm_users_menu", style="primary"),
        ],
        [
            _styled_btn("💳 To'lov & Userbot", callback_data="adm_userbot_menu", style="danger"),
            _styled_btn("🔗 Havolalar & Start", callback_data="adm_links_menu", style="success"),
        ],
        [
            _styled_btn("📣 Majburiy kanallar", callback_data="adm_channels_menu", style="primary"),
            _styled_btn("🌐 HTML Panel", callback_data="adm_html_panel_link", style="primary"),
        ],
        [
            _styled_btn("🎁 Promokodlar", callback_data="adm_promo_menu", style="success"),
            _styled_btn("🔌 User API & Log", callback_data="adm_api_menu", style="primary"),
        ],
        [
            _styled_btn("🏦 YuPay Balans", callback_data="adm_yupay_bal", style="success"),
            _styled_btn("💱 FX / USD-UZS", callback_data="adm_fx_menu", style="primary"),
        ],
        [
            _styled_btn("⏳ Kutilayotgan to'lov", callback_data="adm_deps_pending", style="danger"),
            _styled_btn("🎫 Ticket & Dalil", callback_data="adm_tickets_menu", style="primary"),
        ],
        [
            _styled_btn("👑 Adminlar", callback_data="adm_admins_menu", style="success"),
            _styled_btn("⚙️ Tizim / Backup", callback_data="adm_sys_menu", style="danger"),
        ],
        [
            _styled_btn("🔙 Bosh menyu", callback_data="back_home", style="primary"),
        ],
    ])


@dp.message(Command("admin"))
async def cmd_admin(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    await message.answer(
        "⚙️ <b>PayDrop — To'liq Admin Panel (50+ funksiya)</b>\nKerakli bo'limni tanlang:",
        parse_mode="HTML",
        reply_markup=_adm_main_kb(),
    )


@dp.callback_query(F.data == "adm_menu")
async def cb_adm_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    await cb.message.answer(
        "⚙️ <b>PayDrop — To'liq Admin Panel (50+ funksiya)</b>\nKerakli bo'limni tanlang:",
        parse_mode="HTML",
        reply_markup=_adm_main_kb(),
    )
    await cb.answer()


@dp.callback_query(F.data == "adm_html")
async def cb_adm_html(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    key = await get_or_create_bridge_key(False)
    maint = await get_setting("maintenance_mode", "0") == "1"
    top6_mode = await get_setting("top6_mode", "auto")
    async with aiosqlite.connect(DB_PATH) as conn:
        v_cnt = (await (await conn.execute("SELECT COUNT(*) FROM site_visits")).fetchone())[0]
        v_today = (await (await conn.execute("SELECT COUNT(*) FROM site_visits WHERE created_at >= datetime('now', '-24 hours')")).fetchone())[0]
    text = (
        "🌐 <b>HTML Boshqaruvi & API</b>\n\n"
        f"🔑 <b>HTML API kalit:</b>\n<code>{key}</code>\n\n"
        f"👁 <b>Saytga kirishlar:</b> jami {v_cnt} · 24 soatda {v_today}\n"
        f"🛠 <b>Texnik rejim:</b> {'ON' if maint else 'OFF'}\n"
        f"🔥 <b>Top 6 rejimi:</b> {top6_mode}\n"
        f"💱 <b>USD kurs:</b> {await get_setting('usd_rate', str(DEFAULT_USD_RATE))} so'm\n"
        f"📈 <b>Ustama:</b> {await get_setting('markup_percent', str(DEFAULT_MARKUP_PERCENT))}%"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [_styled_btn("🔑 Yangi HTML API kalit", callback_data="adm_regen_key", style="primary")],
        [_styled_btn("👁 Oxirgi kirishlar", callback_data="adm_recent_visits", style="success"), _styled_btn("🛠 Texnik ON/OFF", callback_data="adm_toggle_maint", style="danger")],
        [_styled_btn("🩺 API Health", callback_data="adm_health", style="success"), _styled_btn("🔙 Admin menyu", callback_data="adm_menu", style="primary")],
    ])
    await cb.message.answer(text, parse_mode="HTML", reply_markup=kb)
    await cb.answer()


@dp.callback_query(F.data == "adm_regen_key")
async def cb_adm_regen_key(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    key = await get_or_create_bridge_key(True)
    await cb.message.answer(f"🔑 <b>Yangi HTML API kalit:</b>\n<code>{key}</code>\nEski kalit bekor qilindi.", parse_mode="HTML")
    await cb.answer("Yangilandi!")


@dp.callback_query(F.data == "adm_toggle_maint")
async def cb_adm_toggle_maint(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    cur = await get_setting("maintenance_mode", "0") == "1"
    await set_setting("maintenance_mode", "0" if cur else "1")
    await cb.answer("Texnik rejim: " + ("OFF" if cur else "ON"), show_alert=True)


@dp.callback_query(F.data == "adm_recent_visits")
async def cb_adm_recent_visits(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute("SELECT * FROM site_visits ORDER BY id DESC LIMIT 15")).fetchall()
    if not rows:
        return await cb.message.answer("Hozircha saytga kirishlar qayd etilmagan.")
    lines = [f"• {r['created_at']} | @{r['username'] or r['tg_id']} | {r['lang']}" for r in rows]
    await cb.message.answer("👁 <b>Oxirgi 15 ta saytga kirish:</b>\n" + "\n".join(lines), parse_mode="HTML")
    await cb.answer()


@dp.callback_query(F.data == "adm_health")
async def cb_adm_health(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    async with aiosqlite.connect(DB_PATH) as conn:
        u_cnt = (await (await conn.execute("SELECT COUNT(*) FROM users")).fetchone())[0]
        o_cnt = (await (await conn.execute("SELECT COUNT(*) FROM orders")).fetchone())[0]
        v_cnt = (await (await conn.execute("SELECT COUNT(*) FROM site_visits")).fetchone())[0]
    await cb.message.answer(
        f"🟢 <b>Python API Sog'lom</b>\n👥 Foydalanuvchilar: {u_cnt}\n📦 Buyurtmalar: {o_cnt}\n👁 Kirishlar: {v_cnt}\n💱 Kurs: {await get_setting('usd_rate', str(DEFAULT_USD_RATE))} so'm\n📈 Ustama: {await get_setting('markup_percent', str(DEFAULT_MARKUP_PERCENT))}%\n🔌 API loglar: {len(_api_logs)}",
        parse_mode="HTML",
    )
    await cb.answer("OK")


@dp.callback_query(F.data == "adm_stats_menu")
async def cb_adm_stats_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [_styled_btn("📅 24 soat", callback_data="adm_st_24", style="primary"), _styled_btn("📆 7 kun", callback_data="adm_st_168", style="primary")],
        [_styled_btn("🗓 30 kun", callback_data="adm_st_720", style="success"), _styled_btn("♾ Hammasi", callback_data="adm_st_all", style="success")],
        [_styled_btn("📦 Oxirgi zakazlar", callback_data="adm_recent_orders", style="primary")],
        [_styled_btn("🔙 Admin menyu", callback_data="adm_menu", style="primary")],
    ])
    await cb.message.answer("📊 <b>To'liq statistika:</b> davrni tanlang", parse_mode="HTML", reply_markup=kb)
    await cb.answer()


@dp.callback_query(F.data.startswith("adm_st_"))
async def cb_adm_st_window(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    raw = cb.data.replace("adm_st_", "")
    hours = None if raw == "all" else int(raw)
    st = await get_stats_window(hours)
    await cb.message.answer(
        f"📊 <b>Statistika ({'Hammasi' if hours is None else str(hours)+' soat'}):</b>\n"
        f"👥 Foydalanuvchilar: {st.get('users_total', 0)}\n"
        f"📦 Zakazlar: {st.get('orders_count', 0)}\n"
        f"💰 Umumiy savdo: {int(st.get('orders_uzs', 0)):,} so'm\n"
        f"📈 Sof foyda: {int(st.get('profit_uzs', 0)):,} so'm",
        parse_mode="HTML",
    )
    await cb.answer()


@dp.callback_query(F.data == "adm_recent_orders")
async def cb_adm_recent_orders(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute("SELECT * FROM orders ORDER BY rowid DESC LIMIT 12")).fetchall()
    if not rows:
        return await cb.message.answer("Hozircha buyurtmalar yo'q.")
    lines = [f"• <code>{r['merchant_order_id']}</code> | {r['brand']} | {int(r['price_uzs']):,} so'm | {r['status']}" for r in rows]
    await cb.message.answer("📦 <b>Oxirgi 12 ta buyurtma:</b>\n" + "\n".join(lines), parse_mode="HTML")
    await cb.answer()


@dp.callback_query(F.data == "adm_bc_menu")
async def cb_adm_bc_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    await cb.message.answer(
        "📢 <b>Tugmali Broadcast (Hamma foydalanuvchilarga):</b>\n\n"
        "Oddiy xabar:\n<code>/broadcast Yangi aksiya boshlandi!</code>\n\n"
        "Tugmali xabar:\n<code>/broadcast Tugma Nomi|https://t.me/paydrop_support || Aksiya haqida matn!</code>",
        parse_mode="HTML",
    )
    await cb.answer()


@dp.message(Command("broadcast"))
async def cmd_broadcast(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    body = (message.text or "").split(maxsplit=1)
    if len(body) < 2:
        return await message.answer("Misol: <code>/broadcast Kanal|https://t.me/paydrop_support || Salom hammaga!</code>", parse_mode="HTML")
    raw = body[1].strip()
    kb = None
    if "||" in raw:
        btn_part, text = [x.strip() for x in raw.split("||", 1)]
        btns = []
        for item in btn_part.split(","):
            if "|" in item:
                label, url = [x.strip() for x in item.split("|", 1)]
                if url.startswith("http"):
                    btns.append([_styled_btn(label, url=url, style="primary")])
        if btns:
            kb = InlineKeyboardMarkup(inline_keyboard=btns)
    else:
        text = raw
    async with aiosqlite.connect(DB_PATH) as conn:
        uids = [r[0] for r in await (await conn.execute("SELECT tg_id FROM users")).fetchall()]
    ok = fail = 0
    for uid in uids:
        try:
            await bot.send_message(uid, text, parse_mode="HTML", reply_markup=kb)
            ok += 1
        except Exception:
            fail += 1
    await message.answer(f"📢 Broadcast yakunlandi! ✅ {ok} · ❌ {fail}")


@dp.callback_query(F.data == "adm_fin_menu")
async def cb_adm_fin_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        deps = await (await conn.execute("SELECT * FROM deposits ORDER BY id DESC LIMIT 10")).fetchall()
    lines = [f"• #{r['id']} | {r['tg_id']} | {int(r['exact_amount_uzs']):,} so'm | {r['status']}" for r in deps] if deps else ["Hozircha tushumlar yo'q."]
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [_styled_btn("💱 Jonli FX kurslar", callback_data="adm_fx", style="success"), _styled_btn("🔙 Admin menyu", callback_data="adm_menu", style="primary")],
    ])
    await cb.message.answer(
        "💰 <b>Oxirgi tushumlar (Deposits):</b>\n" + "\n".join(lines) + "\n\nBalans o'zgartirish: <code>/bal TG_ID +10000</code> | <code>-5000</code> | <code>x2</code>",
        parse_mode="HTML",
        reply_markup=kb,
    )
    await cb.answer()


@dp.callback_query(F.data == "adm_fx")
async def cb_adm_fx(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    rates = await fetch_fx_rates(force=True)
    await cb.message.answer(
        f"💱 <b>FreecurrencyAPI (1 USD):</b>\nEUR: {rates.get('EUR')}\nRUB: {rates.get('RUB')}\nGBP: {rates.get('GBP')}\nTRY: {rates.get('TRY')}\nKZT: {rates.get('KZT')}\n\nUZS kursi: <b>{await get_setting('usd_rate', str(DEFAULT_USD_RATE))} so'm</b>",
        parse_mode="HTML",
    )
    await cb.answer("Yangilandi!")


@dp.message(Command("bal"))
async def cmd_bal_adjust(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 3 or not parts[1].lstrip("-").isdigit():
        return await message.answer("Misol: <code>/bal 8355669630 +50000</code> yoki <code>/bal 8355669630 x2</code>", parse_mode="HTML")
    tg_id = int(parts[1])
    op = parts[2]
    async with aiosqlite.connect(DB_PATH) as conn:
        row = await (await conn.execute("SELECT balance_uzs FROM users WHERE tg_id = ?", (tg_id,))).fetchone()
        if not row:
            return await message.answer("Foydalanuvchi topilmadi.")
        cur_bal = int(row[0])
        if op.lower().startswith("x"):
            new_bal = int(cur_bal * float(op[1:]))
        else:
            new_bal = max(0, cur_bal + int(op))
        await conn.execute("UPDATE users SET balance_uzs = ? WHERE tg_id = ?", (new_bal, tg_id))
        await conn.commit()
    await message.answer(f"✅ Balans yangilandi (<code>{tg_id}</code>): {cur_bal:,} → <b>{new_bal:,} so'm</b>", parse_mode="HTML")


@dp.callback_query(F.data == "adm_games_menu")
async def cb_adm_games_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    cur_m = float(await get_setting("markup_percent", "0") or 0)
    cur_add = int(float(await get_setting("fixed_add_uzs", "0") or 0))
    cur_rate = int(float(await get_setting("usd_rate", str(DEFAULT_USD_RATE)) or DEFAULT_USD_RATE))
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            _styled_btn("➕ Barchasi +100 so'm", callback_data="adm_all_add100", style="success"),
            _styled_btn("📈 Barchasi +1%", callback_data="adm_all_add1pct", style="primary"),
        ],
        [
            _styled_btn("♻️ Asl API narxi (0%)", callback_data="adm_all_reset", style="danger"),
            _styled_btn("💱 Kursni yangilash", callback_data="adm_fx", style="success"),
        ],
        [
            _styled_btn("🔑 API & URL sozlash", callback_data="adm_api_creds", style="primary"),
            _styled_btn("🔙 Admin menyu", callback_data="adm_menu", style="primary"),
        ],
    ])
    await cb.message.answer(
        "🎮 <b>O'yinlar, Narxlar va Top 6:</b>\n"
        f"• Joriy ustama: <b>+{cur_m}%</b> · Qo'shimcha: <b>+{cur_add:,} so'm</b>\n"
        f"• USD kursi: <b>{cur_rate:,} so'm</b> (har 10 daqiqada avto yangilanadi)\n\n"
        "• <code>/price_all +100</code> | <code>/price_all +1%</code> | <code>/price_all reset</code>\n"
        "• <code>/game pubg</code> — O'yin qidirish\n"
        "• <code>/price SKU_ID 15000</code> — Alohida narx\n"
        "• <code>/hide SKU_ID</code> / <code>/show SKU_ID</code>\n"
        "• <code>/rate 12950</code> — USD kursi\n"
        "• <code>/markup 7.5</code> — Global ustama %\n"
        "• <code>/top6 PUBG Mobile, Free Fire, ...</code> / <code>/top6 auto</code>",
        parse_mode="HTML",
        reply_markup=kb,
    )
    await cb.answer()


@dp.callback_query(F.data == "adm_all_add100")
async def cb_adm_all_add100(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    cur_add = int(float(await get_setting("fixed_add_uzs", "0") or 0)) + 100
    await set_setting("fixed_add_uzs", str(cur_add))
    await log_admin_action(str(cb.from_user.id), "price_all_add100", "all", f"fixed_add_uzs={cur_add}")
    await publish_order_event("prices_updated", {"fixed_add_uzs": cur_add})
    await cb.answer(f"✅ Barcha o'yinlarga +100 so'm qo'shildi! Jami: +{cur_add:,} so'm", show_alert=True)


@dp.callback_query(F.data == "adm_all_add1pct")
async def cb_adm_all_add1pct(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    cur_m = round(float(await get_setting("markup_percent", "0") or 0) + 1.0, 2)
    await set_setting("markup_percent", str(cur_m))
    await log_admin_action(str(cb.from_user.id), "price_all_add1pct", "all", f"markup_percent={cur_m}")
    await publish_order_event("prices_updated", {"markup_percent": cur_m})
    await cb.answer(f"✅ Barcha o'yinlarga +1% qo'shildi! Jami ustama: +{cur_m}%", show_alert=True)


@dp.callback_query(F.data == "adm_all_reset")
async def cb_adm_all_reset(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    await set_setting("markup_percent", "0")
    await set_setting("fixed_add_uzs", "0")
    await log_admin_action(str(cb.from_user.id), "price_all_reset", "all", "0% / 0 so'm")
    await publish_order_event("prices_updated", {"markup_percent": 0, "fixed_add_uzs": 0})
    await cb.answer("♻️ Barcha o'yinlar asl API narxiga (0% / +0 so'm) qaytarildi!", show_alert=True)


@dp.callback_query(F.data == "adm_api_creds")
async def cb_adm_api_creds(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    y_url = await get_setting("yupay_base_url", YUPAY_BASE_URL)
    s_url = await get_setting("shop_url", MINI_APP_URL)
    last_fx = await get_setting("fx_last_sync", "") or "Hali yangilanmagan"
    await cb.message.answer(
        "🔑 <b>Botdan turib API va URL sozlash:</b>\n\n"
        f"• YuPay URL: <code>{y_url}</code>\n"
        f"• Mini App URL: <code>{s_url}</code>\n"
        f"• Oxirgi FX yangilanish: <code>{last_fx}</code>\n\n"
        "<b>Buyruqlar:</b>\n"
        "• <code>/set_yupay_key YANGI_KALIT</code>\n"
        "• <code>/set_yupay_url https://api.yupay.uz</code>\n"
        "• <code>/set_shop_url https://sizning-saytingiz.uz</code>\n"
        "• <code>/set_fx_key fca_live_...</code>\n"
        "• <code>/price_all +100</code> | <code>+1%</code> | <code>reset</code>",
        parse_mode="HTML",
    )
    await cb.answer()


@dp.message(Command("price_all"))
async def cmd_price_all(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        return await message.answer("Misol: <code>/price_all +100</code> | <code>/price_all +1%</code> | <code>/price_all reset</code>", parse_mode="HTML")
    arg = parts[1].strip().lower().replace(",", ".")
    if arg in ("reset", "0", "0%", "api"):
        await set_setting("markup_percent", "0")
        await set_setting("fixed_add_uzs", "0")
        return await message.answer("♻️ Barcha o'yinlar <b>asl API narxiga (0% / +0 so'm)</b> qaytarildi!", parse_mode="HTML")
    if arg.endswith("%"):
        delta = float(arg[:-1])
        cur_m = round(float(await get_setting("markup_percent", "0") or 0) + delta, 2)
        await set_setting("markup_percent", str(cur_m))
        await publish_order_event("prices_updated", {"markup_percent": cur_m})
        return await message.answer(f"✅ Barcha o'yinlarga <b>{delta:+}%</b> qo'llandi. Jami ustama: <b>{cur_m}%</b>", parse_mode="HTML")
    delta_uzs = int(float(arg))
    cur_add = int(float(await get_setting("fixed_add_uzs", "0") or 0)) + delta_uzs
    await set_setting("fixed_add_uzs", str(cur_add))
    await publish_order_event("prices_updated", {"fixed_add_uzs": cur_add})
    await message.answer(f"✅ Barcha o'yinlarga <b>{delta_uzs:+,} so'm</b> qo'llandi. Jami qo'shimcha: <b>{cur_add:,} so'm</b>", parse_mode="HTML")


@dp.message(Command("set_yupay_key"))
async def cmd_set_yupay_key(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        return await message.answer("Misol: <code>/set_yupay_key ypk_...</code>", parse_mode="HTML")
    await set_setting("yupay_api_key", parts[1].strip())
    await log_admin_action(str(message.from_user.id), "set_yupay_key", "settings", "updated")
    await message.answer("✅ YuPay API kalit botdan yangilandi!")


@dp.message(Command("set_yupay_url"))
async def cmd_set_yupay_url(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip().startswith("http"):
        return await message.answer("Misol: <code>/set_yupay_url https://api.yupay.uz</code>", parse_mode="HTML")
    await set_setting("yupay_base_url", parts[1].strip().rstrip("/"))
    await log_admin_action(str(message.from_user.id), "set_yupay_url", "settings", parts[1].strip())
    await message.answer(f"✅ YuPay URL yangilandi: <code>{parts[1].strip().rstrip('/')}</code>", parse_mode="HTML")


@dp.message(Command("set_shop_url"))
async def cmd_set_shop_url(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip().startswith("http"):
        return await message.answer("Misol: <code>/set_shop_url https://sizning-saytingiz.uz</code>", parse_mode="HTML")
    clean_u = parts[1].strip().rstrip("/")
    await set_setting("shop_url", clean_u)
    await log_admin_action(str(message.from_user.id), "set_shop_url", "settings", clean_u)
    warn = "\n⚠️ <i>Telegram Mini App uchun https:// link tavsiya etiladi.</i>" if not clean_u.startswith("https://") else ""
    await message.answer(f"✅ Mini App URL yangilandi: <code>{html.escape(clean_u)}</code>{warn}", parse_mode="HTML")





# ================= ADMIN: TO'LOV & USERBOT (10 TA BANK BOT) =================
async def _send_userbot_menu(chat_id: int):
    st = userbot.status_dict()
    api_id = await get_setting("tg_api_id", "0")
    api_hash = await get_setting("tg_api_hash", "")
    card_num = await get_setting("card_number", "")
    card_hol = await get_setting("card_holder", "")
    banks = await get_watched_banks()
    if st["connected"]:
        acc = st["account"]
        status_line = f"🟢 <b>FAOL — Ulangan!</b> ({html.escape(str(acc.get('phone') or acc.get('name')))} @{acc.get('username') or '-'})"
        pay_line = "✅ <b>To'lov tizimi: ISHLAYAPTI</b>"
    else:
        status_line = "🔴 <b>ULANMAGAN</b>"
        pay_line = "⛔ <b>To'lov tizimi: O'CHIQ</b> (akkaunt ulanmaguncha ishlamaydi)"
    hash_mask = (api_hash[:4] + "..." + api_hash[-4:]) if len(api_hash) >= 10 else ("❌ Kiritilmagan" if not api_hash else "***")
    text = (
        "💳 <b>To'lov & Userbot Boshqaruvi</b>\n\n"
        f"📡 Holat: {status_line}\n"
        f"{pay_line}\n\n"
        f"🆔 <b>API ID:</b> <code>{api_id if api_id != '0' else 'Kiritilmagan'}</code>\n"
        f"🔑 <b>API Hash:</b> <code>{hash_mask}</code>\n"
        f"💳 <b>Karta:</b> <code>{html.escape(card_num)}</code> ({html.escape(card_hol)})\n"
        f"🏦 <b>Bank botlar ({len(banks)} ta):</b>\n<code>{html.escape(', '.join(banks))}</code>"
    )
    if st.get("last_msg_ts"):
        text += f"\n\n🕒 Oxirgi bank xabar: <code>{st['last_msg_ts']}</code>"
    if st.get("last_error"):
        text += f"\n⚠️ Oxirgi xato: <code>{html.escape(st['last_error'][:120])}</code>"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            _styled_btn("🆔 API ID", callback_data="adm_ub_set_id", style="primary"),
            _styled_btn("🔑 API Hash", callback_data="adm_ub_set_hash", style="primary"),
        ],
        [_styled_btn("📱 Telefon orqali ulash", callback_data="adm_ub_login", style="success")],
        [
            _styled_btn("🏦 10 ta Bank bot", callback_data="adm_ub_banks", style="primary"),
            _styled_btn("💳 Karta sozlash", callback_data="adm_ub_card", style="primary"),
        ],
        [
            _styled_btn("📜 Bank xabarlari", callback_data="adm_ub_logs", style="success"),
            _styled_btn("🔌 Uzish", callback_data="adm_ub_disconnect", style="danger"),
        ],
        [_styled_btn("🔙 Admin menyu", callback_data="adm_menu", style="primary")],
    ])
    await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb)


@dp.callback_query(F.data == "adm_userbot_menu")
async def cb_adm_userbot_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    await _send_userbot_menu(cb.message.chat.id)
    await cb.answer()


@dp.callback_query(F.data == "adm_html_panel_link")
async def cb_adm_html_panel_link(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    shop = (await get_setting("shop_url", MINI_APP_URL) or MINI_APP_URL).rstrip("/")
    await cb.message.answer(
        "🌐 <b>HTML Jonli Boshqaruv & To'lov Paneli</b>\n\n"
        f"• Admin Panel (lokal): <code>http://localhost:8000/admin-panel</code>\n"
        f"• Admin Panel (domen): <code>{html.escape(shop)}/admin-panel</code>\n"
        f"• To'lov sahifasi: <code>http://localhost:8000/pay</code>\n"
        f"• Admin Secret: <code>{ADMIN_SECRET}</code>\n"
        f"• API kalit: <code>{await get_or_create_bridge_key(False)}</code>",
        parse_mode="HTML",
    )
    await cb.answer()


@dp.callback_query(F.data == "adm_ub_set_id")
async def cb_adm_ub_set_id(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    _ADMIN_PENDING_INPUT[cb.from_user.id] = "ub_api_id"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm_cancel_input")]])
    await cb.message.answer("🆔 <b>my.telegram.org</b> dan olingan <b>API ID</b> (raqam) ni yuboring:", parse_mode="HTML", reply_markup=kb)
    await cb.answer()


@dp.callback_query(F.data == "adm_ub_set_hash")
async def cb_adm_ub_set_hash(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    _ADMIN_PENDING_INPUT[cb.from_user.id] = "ub_api_hash"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm_cancel_input")]])
    await cb.message.answer("🔑 <b>my.telegram.org</b> dan olingan <b>API Hash</b> ni yuboring:", parse_mode="HTML", reply_markup=kb)
    await cb.answer()


@dp.callback_query(F.data == "adm_ub_login")
async def cb_adm_ub_login(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    _ADMIN_PENDING_INPUT[cb.from_user.id] = "ub_phone"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm_cancel_input")]])
    await cb.message.answer("📱 Userbot ulash uchun <b>telefon raqamingizni</b> yuboring (masalan: <code>+998901234567</code>):", parse_mode="HTML", reply_markup=kb)
    await cb.answer()


@dp.callback_query(F.data == "adm_ub_banks")
async def cb_adm_ub_banks(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    _ADMIN_PENDING_INPUT[cb.from_user.id] = "ub_banks"
    banks = await get_watched_banks()
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm_cancel_input")]])
    await cb.message.answer(
        "🏦 <b>Kuzatiladigan bank botlarini vergul bilan yuboring:</b>\n\n"
        f"Hozirgi ({len(banks)} ta):\n<code>{html.escape(','.join(banks))}</code>",
        parse_mode="HTML",
        reply_markup=kb,
    )
    await cb.answer()


@dp.callback_query(F.data == "adm_ub_card")
async def cb_adm_ub_card(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    _ADMIN_PENDING_INPUT[cb.from_user.id] = "ub_card"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm_cancel_input")]])
    await cb.message.answer(
        "💳 Karta raqam va egasini <code>|</code> bilan yuboring:\n"
        "Misol: <code>8600 1234 5678 9012 | ALI VALIYEV</code>",
        parse_mode="HTML",
        reply_markup=kb,
    )
    await cb.answer()


@dp.callback_query(F.data == "adm_ub_logs")
async def cb_adm_ub_logs(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute("SELECT * FROM bank_messages ORDER BY id DESC LIMIT 12")).fetchall()
    if not rows:
        return await cb.message.answer("Hozircha bank xabarlari kelmagan.")
    lines = []
    for r in rows:
        icon = "✅" if r["status"] == "matched" else "ℹ️"
        lines.append(f"{icon} {r['bank_bot']} | <b>{int(r['amount_uzs']):,} so'm</b> | #{r['matched_deposit_id'] or '-'}\n   <code>{html.escape(str(r['created_at'])[:19])}</code>")
    await cb.message.answer("📜 <b>Oxirgi 12 ta bank xabari:</b>\n" + "\n".join(lines), parse_mode="HTML")
    await cb.answer()


@dp.callback_query(F.data == "adm_ub_disconnect")
async def cb_adm_ub_disconnect(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    await userbot.disconnect(clear_session=True)
    await cb.answer("Userbot uzildi! To'lov tizimi o'chirildi.", show_alert=True)
    await _send_userbot_menu(cb.message.chat.id)


# ================= ADMIN: HAVOLALAR, MINI APP, START RASM & KANALLAR =================
_LINK_FIELDS = {
    "shop_url": ("🛍 Mini App (Xaridni boshlash)", "Yangi <b>Mini App URL</b> yuboring (masalan: <code>https://sizning-saytingiz.uz</code>):"),
    "news_url": ("📰 Yangiliklar linki", "Yangi <b>Yangiliklar</b> havolasini yuboring (masalan: <code>https://t.me/kanalingiz</code>):"),
    "reviews_url": ("⭐ Отзывы linki", "Yangi <b>Отзывы (Sharhlar)</b> havolasini yuboring (masalan: <code>https://t.me/otziv_kanal</code>):"),
    "support_url": ("🆘 Qo'llab-quvvatlash linki", "Yangi <b>Qo'llab-quvvatlash</b> havolasini yuboring (masalan: <code>https://t.me/admin_username</code>):"),
    "api_docs_url": ("🔌 API qo'llanma linki", "Yangi <b>API qo'llanma</b> havolasini yuboring:"),
    "ad_url": ("📢 Reklama linki", "Yangi <b>Reklama</b> havolasini yuboring:"),
    "btn_shop_text": ("✏️ Xarid tugma matni", "<b>1-tugma</b> uchun yangi matn yuboring (masalan: <code>🛍 Xaridni boshlash</code>):"),
    "btn_news_text": ("✏️ Yangiliklar tugma matni", "<b>Yangiliklar</b> tugmasi uchun yangi matn yuboring:"),
    "btn_reviews_text": ("✏️ Отзывы tugma matni", "<b>Отзывы</b> tugmasi uchun yangi matn yuboring:"),
    "btn_support_text": ("✏️ Support tugma matni", "<b>Qo'llab-quvvatlash</b> tugmasi uchun yangi matn yuboring:"),
    "btn_api_text": ("✏️ API tugma matni", "<b>API</b> tugmasi uchun yangi matn yuboring (masalan: <code>🔌 API</code>):"),
    "welcome_text": ("📝 /start matni", "Yangi <b>/start matni</b>ni yuboring (<code>{name}</code> — foydalanuvchi ismi, HTML qo'llab-quvvatlanadi):"),
}


async def _send_links_menu(chat_id: int):
    s = await get_all_settings()
    img_ok = "✅ Mavjud" if _resolve_welcome_image(s.get("welcome_image_path", "assets/welcome.png")) else ("🌐 URL" if str(s.get("welcome_image_path", "")).startswith("http") else "❌ Yo'q")
    text = (
        "🔗 <b>Havolalar, Mini App va /start boshqaruvi</b>\n\n"
        f"• <b>Mini App:</b> <code>{html.escape(s.get('shop_url', ''))}</code>\n"
        f"• <b>Yangiliklar:</b> <code>{html.escape(s.get('news_url', ''))}</code>\n"
        f"• <b>Отзывы:</b> <code>{html.escape(s.get('reviews_url', ''))}</code>\n"
        f"• <b>Support:</b> <code>{html.escape(s.get('support_url', ''))}</code>\n"
        f"• <b>API Docs:</b> <code>{html.escape(s.get('api_docs_url', ''))}</code>\n"
        f"• <b>Reklama:</b> <code>{html.escape(s.get('ad_url', ''))}</code>\n"
        f"• <b>Start rasmi:</b> {img_ok} (<code>{html.escape(s.get('welcome_image_path', ''))}</code>)\n\n"
        "<i>O'zgartirish uchun pastdagi tugmani bosing va yangi link/rasm/matn yuboring.</i>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [_styled_btn("🛍 Mini App URL", callback_data="adm_edit_shop_url", style="primary")],
        [
            _styled_btn("📰 Yangiliklar", callback_data="adm_edit_news_url", style="success"),
            _styled_btn("⭐ Отзывы", callback_data="adm_edit_reviews_url", style="success"),
        ],
        [
            _styled_btn("🆘 Support", callback_data="adm_edit_support_url", style="success"),
            _styled_btn("🔌 API Docs", callback_data="adm_edit_api_docs_url", style="primary"),
        ],
        [
            _styled_btn("📢 Reklama", callback_data="adm_edit_ad_url", style="primary"),
            _styled_btn("🖼 Start rasmi", callback_data="adm_edit_welcome_photo", style="success"),
        ],
        [
            _styled_btn("📝 Start matni", callback_data="adm_edit_welcome_text", style="primary"),
            _styled_btn("✏️ Tugma nomlari", callback_data="adm_btn_names_menu", style="primary"),
        ],
        [
            _styled_btn("👁 /start ko'rinishi", callback_data="adm_preview_welcome", style="success"),
            _styled_btn("🔙 Admin menyu", callback_data="adm_menu", style="primary"),
        ],
    ])
    await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)


@dp.callback_query(F.data == "adm_links_menu")
async def cb_adm_links_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    await _send_links_menu(cb.message.chat.id)
    await cb.answer()


@dp.callback_query(F.data == "adm_btn_names_menu")
async def cb_adm_btn_names_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [_styled_btn("🛍 1-tugma (Xarid)", callback_data="adm_edit_btn_shop_text", style="primary")],
        [
            _styled_btn("📰 Yangiliklar", callback_data="adm_edit_btn_news_text", style="success"),
            _styled_btn("⭐ Отзывы", callback_data="adm_edit_btn_reviews_text", style="success"),
        ],
        [
            _styled_btn("🆘 Support", callback_data="adm_edit_btn_support_text", style="success"),
            _styled_btn("🔌 API", callback_data="adm_edit_btn_api_text", style="primary"),
        ],
        [_styled_btn("🔙 Havolalar menyu", callback_data="adm_links_menu", style="primary")],
    ])
    await cb.message.answer("✏️ Qaysi tugma nomini o'zgartiramiz?", reply_markup=kb)
    await cb.answer()


@dp.callback_query(F.data == "adm_edit_welcome_photo")
async def cb_adm_edit_welcome_photo(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    _ADMIN_PENDING_INPUT[cb.from_user.id] = "welcome_photo"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm_cancel_input")]])
    await cb.message.answer(
        "🖼 <b>Yangi /start rasmini yuboring</b> (oddiy rasm sifatida yuboring) yoki rasm URL manzilini yozing.",
        parse_mode="HTML",
        reply_markup=kb,
    )
    await cb.answer()


@dp.callback_query(F.data.startswith("adm_edit_"))
async def cb_adm_edit_link_field(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    field = cb.data.removeprefix("adm_edit_")
    if field not in _LINK_FIELDS:
        return await cb.answer()
    _ADMIN_PENDING_INPUT[cb.from_user.id] = field
    _, prompt = _LINK_FIELDS[field]
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm_cancel_input")]])
    await cb.message.answer(prompt, parse_mode="HTML", reply_markup=kb)
    await cb.answer()


@dp.callback_query(F.data == "adm_cancel_input")
async def cb_adm_cancel_input(cb: types.CallbackQuery):
    _ADMIN_PENDING_INPUT.pop(cb.from_user.id, None)
    await cb.message.answer("❌ Amal bekor qilindi.")
    await cb.answer()


@dp.callback_query(F.data == "adm_preview_welcome")
async def cb_adm_preview_welcome(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    await send_welcome(cb.message.chat.id, cb.from_user.id, cb.from_user.first_name or "Admin")
    await cb.answer()


@dp.message(Command("bekor"))
async def cmd_cancel_admin_input(message: types.Message):
    if _ADMIN_PENDING_INPUT.pop(message.from_user.id, None):
        await message.answer("❌ Kiritish bekor qilindi.")


@dp.message(Command("set_news_url"))
async def cmd_set_news_url(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip().startswith(("http://", "https://", "tg://")):
        return await message.answer("Misol: <code>/set_news_url https://t.me/paydrop_news</code>", parse_mode="HTML")
    url = parts[1].strip()
    await set_setting("news_url", url)
    await log_admin_action(str(message.from_user.id), "set_news_url", "settings", url)
    await message.answer(f"✅ Yangiliklar linki yangilandi: <code>{html.escape(url)}</code>", parse_mode="HTML")


@dp.message(Command("set_reviews_url"))
async def cmd_set_reviews_url(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip().startswith(("http://", "https://", "tg://")):
        return await message.answer("Misol: <code>/set_reviews_url https://t.me/paydrop_reviews</code>", parse_mode="HTML")
    url = parts[1].strip()
    await set_setting("reviews_url", url)
    await log_admin_action(str(message.from_user.id), "set_reviews_url", "settings", url)
    await message.answer(f"✅ Отзывы linki yangilandi: <code>{html.escape(url)}</code>", parse_mode="HTML")


@dp.message(Command("set_support_url"))
async def cmd_set_support_url(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip().startswith(("http://", "https://", "tg://")):
        return await message.answer("Misol: <code>/set_support_url https://t.me/paydrop_support</code>", parse_mode="HTML")
    url = parts[1].strip()
    await set_setting("support_url", url)
    await log_admin_action(str(message.from_user.id), "set_support_url", "settings", url)
    await message.answer(f"✅ Support linki yangilandi: <code>{html.escape(url)}</code>", parse_mode="HTML")


@dp.message(Command("set_api_docs_url"))
async def cmd_set_api_docs_url(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip().startswith(("http://", "https://", "tg://")):
        return await message.answer("Misol: <code>/set_api_docs_url https://sizning-sayt.uz/partner-docs</code>", parse_mode="HTML")
    url = parts[1].strip()
    await set_setting("api_docs_url", url)
    await log_admin_action(str(message.from_user.id), "set_api_docs_url", "settings", url)
    await message.answer(f"✅ API Docs linki yangilandi: <code>{html.escape(url)}</code>", parse_mode="HTML")


@dp.message(Command("set_ad_url"))
async def cmd_set_ad_url(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].strip().startswith(("http://", "https://", "tg://")):
        return await message.answer("Misol: <code>/set_ad_url https://t.me/reklama</code>", parse_mode="HTML")
    url = parts[1].strip()
    await set_setting("ad_url", url)
    await log_admin_action(str(message.from_user.id), "set_ad_url", "settings", url)
    await message.answer(f"✅ Reklama linki yangilandi: <code>{html.escape(url)}</code>", parse_mode="HTML")


# --- Majburiy obuna kanallarini botdan boshqarish ---
@dp.callback_query(F.data == "adm_channels_menu")
async def cb_adm_channels_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        chs = [dict(r) for r in await (await conn.execute("SELECT * FROM mandatory_channels ORDER BY id DESC")).fetchall()]
    rows = []
    if chs:
        lines = []
        for c in chs:
            st = "🟢" if c["is_active"] else "⚪"
            lines.append(f"{st} <b>{html.escape(c['title'])}</b> (<code>{c['chat_id']}</code>)\n   {html.escape(c['invite_link'])}")
            rows.append([_styled_btn(f"🗑 O'chirish: {c['title'][:20]}", callback_data=f"adm_delch_{c['id']}", style="danger")])
        body = "\n".join(lines)
    else:
        body = "Hozircha majburiy kanallar yo'q."
    rows.append([_styled_btn("🔙 Admin menyu", callback_data="adm_menu", style="primary")])
    await cb.message.answer(
        f"📣 <b>Majburiy obuna kanallari:</b>\n\n{body}\n\n"
        "<b>Kanal qo'shish:</b>\n<code>/addchannel -1001234567890 | Kanal nomi | https://t.me/kanal</code>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
        disable_web_page_preview=True,
    )
    await cb.answer()


@dp.callback_query(F.data.startswith("adm_delch_"))
async def cb_adm_delch(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    cid = int(cb.data.removeprefix("adm_delch_"))
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("DELETE FROM mandatory_channels WHERE id = ?", (cid,))
        await conn.commit()
    await cb.answer("Kanal o'chirildi!", show_alert=True)
    await cb_adm_channels_menu(cb)


@dp.message(Command("addchannel"))
async def cmd_add_channel(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    raw = (message.text or "").split(maxsplit=1)
    if len(raw) < 2 or "|" not in raw[1]:
        return await message.answer("Misol: <code>/addchannel -1001234567890 | Kanal nomi | https://t.me/kanal</code>", parse_mode="HTML")
    parts = [p.strip() for p in raw[1].split("|")]
    if len(parts) < 3:
        return await message.answer("3 ta qism kerak: <code>chat_id | nomi | invite_link</code>", parse_mode="HTML")
    chat_id, title, invite_link = parts[0], parts[1], parts[2]
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "INSERT OR REPLACE INTO mandatory_channels (chat_id, title, invite_link, is_private, check_join_request, is_active) VALUES (?, ?, ?, 0, 0, 1)",
            (chat_id, title, invite_link),
        )
        await conn.commit()
    await message.answer(f"✅ Kanal qo'shildi: <b>{html.escape(title)}</b>", parse_mode="HTML")


@dp.message(F.text, lambda msg: bool(_ADMIN_PENDING_INPUT.get(msg.from_user.id if msg.from_user else 0)) and not (msg.text or "").startswith("/"))
async def handle_admin_pending_text(message: types.Message):
    uid = message.from_user.id
    if not await is_admin(uid):
        _ADMIN_PENDING_INPUT.pop(uid, None)
        return
    field = _ADMIN_PENDING_INPUT.get(uid)
    val = (message.text or "").strip()
    if not field or not val:
        return
    # --- Userbot Wizard kiritishlari ---
    if field == "ub_api_id":
        if not val.isdigit():
            return await message.answer("❌ API ID faqat raqamlardan iborat bo'lishi kerak!")
        await set_setting("tg_api_id", val)
        _ADMIN_PENDING_INPUT.pop(uid, None)
        await message.answer(f"✅ API ID saqlandi: <code>{val}</code>", parse_mode="HTML")
        await _send_userbot_menu(message.chat.id)
        return
    if field == "ub_api_hash":
        if len(val) < 16:
            return await message.answer("❌ API Hash juda qisqa ko'rinadi, qayta tekshirib yuboring.")
        await set_setting("tg_api_hash", val)
        _ADMIN_PENDING_INPUT.pop(uid, None)
        await message.answer("✅ API Hash saqlandi!")
        await _send_userbot_menu(message.chat.id)
        return
    if field == "ub_phone":
        try:
            await userbot.send_code(val)
            _ADMIN_PENDING_INPUT[uid] = "ub_code"
            kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm_cancel_input")]])
            await message.answer(
                "📩 <b>Telegram'ga tasdiqlash kodi yuborildi!</b>\n"
                "Kodni yuboring (xavfsizlik uchun probel bilan ham bo'ladi, masalan: <code>1 2 3 4 5</code>):",
                parse_mode="HTML",
                reply_markup=kb,
            )
        except Exception as exc:
            _ADMIN_PENDING_INPUT.pop(uid, None)
            await message.answer(f"❌ Kod yuborishda xato: <code>{html.escape(str(exc))}</code>", parse_mode="HTML")
        return
    if field == "ub_code":
        try:
            res = await userbot.verify_code(val)
            if res == "2FA_REQUIRED":
                _ADMIN_PENDING_INPUT[uid] = "ub_2fa"
                kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm_cancel_input")]])
                await message.answer("🔐 <b>2-bosqichli parol (2FA) kerak!</b>\nAkkauntingiz parolini yuboring:", parse_mode="HTML", reply_markup=kb)
                return
            _ADMIN_PENDING_INPUT.pop(uid, None)
            await message.answer("🟢 <b>Userbot muvaffaqiyatli ulandi! To'lov tizimi FAOL!</b>", parse_mode="HTML")
            await _send_userbot_menu(message.chat.id)
        except Exception as exc:
            await message.answer(f"❌ Kod noto'g'ri yoki xato: <code>{html.escape(str(exc))}</code>", parse_mode="HTML")
        return
    if field == "ub_2fa":
        try:
            await userbot.verify_2fa(val)
            _ADMIN_PENDING_INPUT.pop(uid, None)
            await message.answer("🟢 <b>Userbot muvaffaqiyatli ulandi (2FA)! To'lov tizimi FAOL!</b>", parse_mode="HTML")
            await _send_userbot_menu(message.chat.id)
        except Exception as exc:
            await message.answer(f"❌ 2FA parol noto'g'ri: <code>{html.escape(str(exc))}</code>", parse_mode="HTML")
        return
    if field == "ub_banks":
        await set_setting("userbot_watch_chats", val)
        _ADMIN_PENDING_INPUT.pop(uid, None)
        banks = [b.strip() for b in val.split(",") if b.strip()]
        await message.answer(f"✅ <b>{len(banks)} ta bank bot</b> ro'yxati yangilandi!", parse_mode="HTML")
        await _send_userbot_menu(message.chat.id)
        return
    if field == "ub_card":
        if "|" in val:
            cn, ch = [x.strip() for x in val.split("|", 1)]
            await set_setting("card_number", cn)
            await set_setting("card_holder", ch)
        else:
            await set_setting("card_number", val)
        _ADMIN_PENDING_INPUT.pop(uid, None)
        await message.answer("✅ Karta ma'lumotlari saqlandi!", parse_mode="HTML")
        await _send_userbot_menu(message.chat.id)
        return
    if field == "fx_api_key":
        if len(val) < 12 or " " in val:
            return await message.answer("❌ FreecurrencyAPI kalit noto'g'ri ko'rinadi (probel bo'lmasin). Qayta yuboring:")
        await set_setting("freecurrency_api_key", val)
        await set_setting("fx_enabled", "1")
        _fx_cache["ts"] = 0.0
        rates = await fetch_fx_rates(force=True)
        _ADMIN_PENDING_INPUT.pop(uid, None)
        await log_admin_action(str(uid), "set_fx_key", "settings", f"status={_fx_quota.get('last_status')}")
        ok_status = _fx_quota.get("last_status") == 200
        await publish_order_event("fx_mode_changed", {"fx_connected": True, "currency_mode": "UZS"})
        usd_uzs = int(float(await get_setting("usd_rate", str(DEFAULT_USD_RATE))))
        badge = "🟢 API kalit TASDIQLANDI va ulandi!" if ok_status else f"⚠️ Saqlandi (HTTP {_fx_quota.get('last_status') or 'fallback'}, zaxira kurs ishlaydi)."
        await message.answer(
            f"{badge}\n💵 <b>1 USD = {usd_uzs:,} so'm</b>\n📊 Oylik kvota: <code>{_fx_quota.get('remaining_month')}/{_fx_quota.get('limit_month')}</code>\n💱 EUR: {rates.get('EUR')} · RUB: {rates.get('RUB')} · KZT: {rates.get('KZT')}",
            parse_mode="HTML",
        )
        await send_fx_status_msg(message.chat.id)
        return
    if field == "add_admin":
        res_msg, ok = await _add_admin_by_identifier(val, uid)
        _ADMIN_PENDING_INPUT.pop(uid, None)
        await message.answer(res_msg, parse_mode="HTML")
        if ok:
            await _send_admins_menu(message.chat.id)
        return
    if field == "welcome_photo":
        if not val.startswith(("http://", "https://")):
            return await message.answer("❌ Rasmni oddiy <b>photo</b> qilib yuboring yoki <code>https://...</code> rasm linkini kiriting.", parse_mode="HTML")
        await set_setting("welcome_image_path", val)
        await set_setting("welcome_image_file_id", "")
        _ADMIN_PENDING_INPUT.pop(uid, None)
        await message.answer("✅ Start rasmi URL yangilandi! Tekshirish: <b>👁 /start ko'rinishi</b>", parse_mode="HTML")
        await _send_links_menu(message.chat.id)
        return
    if field.endswith("_url"):
        if not val.startswith(("https://", "http://", "tg://")):
            return await message.answer("❌ Havola <code>https://</code>, <code>http://</code> yoki <code>tg://</code> bilan boshlanishi kerak!", parse_mode="HTML")
        warn = ""
        if field == "shop_url" and not val.startswith("https://"):
            warn = "\n⚠️ <i>Telegram Mini App faqat https:// link bilan ochiladi!</i>"
        await set_setting(field, val)
        _ADMIN_PENDING_INPUT.pop(uid, None)
        await log_admin_action(str(uid), f"set_{field}", "settings", val)
        await message.answer(f"✅ Yangilandi: <code>{html.escape(val)}</code>{warn}", parse_mode="HTML")
        await _send_links_menu(message.chat.id)
        return
    await set_setting(field, val)
    _ADMIN_PENDING_INPUT.pop(uid, None)
    await log_admin_action(str(uid), f"set_{field}", "settings", val[:200])
    await message.answer(f"✅ <b>{_LINK_FIELDS.get(field, (field,))[0]}</b> yangilandi!", parse_mode="HTML")
    await _send_links_menu(message.chat.id)

@dp.message(Command("set_fx_key"))
async def cmd_set_fx_key(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        return await message.answer("Misol: <code>/set_fx_key fca_live_...</code>", parse_mode="HTML")
    await set_setting("freecurrency_api_key", parts[1].strip())
    await fetch_fx_rates(force=True)
    await message.answer("✅ FreecurrencyAPI kalit yangilandi va kurslar qayta olindi!")


@dp.callback_query(F.data == "adm_users_menu")
async def cb_adm_users_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    async with aiosqlite.connect(DB_PATH) as conn:
        cnt = (await (await conn.execute("SELECT COUNT(*) FROM users")).fetchone())[0]
    await cb.message.answer(
        f"👥 <b>Foydalanuvchilar ({cnt} ta):</b>\n"
        "• <code>/user TG_ID</code> — Ma'lumot\n"
        "• <code>/bal TG_ID +10000</code> — Balans qo'shish/ayirish/x2\n"
        "• <code>/ban TG_ID</code> / <code>/unban TG_ID</code> — Bloklash",
        parse_mode="HTML",
    )
    await cb.answer()


@dp.message(Command("user"))
async def cmd_user_info(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit():
        return await message.answer("Misol: <code>/user 8355669630</code>", parse_mode="HTML")
    uid = int(parts[1])
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        u = await (await conn.execute("SELECT * FROM users WHERE tg_id = ?", (uid,))).fetchone()
    if not u:
        return await message.answer("Topilmadi.")
    await message.answer(
        f"👤 <b>{u['full_name']}</b> (@{u['username']})\nID: <code>{u['tg_id']}</code>\nBalans: <b>{int(u['balance_uzs']):,} so'm</b>\nBlok: {bool(u['is_blocked'])}",
        parse_mode="HTML",
    )


@dp.message(Command("ban"))
async def cmd_ban(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit():
        return await message.answer("Misol: <code>/ban TG_ID</code>", parse_mode="HTML")
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("UPDATE users SET is_blocked = 1 WHERE tg_id = ?", (int(parts[1]),))
        await conn.commit()
    await message.answer(f"🚫 Bloklandi: <code>{parts[1]}</code>", parse_mode="HTML")


@dp.message(Command("unban"))
async def cmd_unban(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 2 or not parts[1].isdigit():
        return await message.answer("Misol: <code>/unban TG_ID</code>", parse_mode="HTML")
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("UPDATE users SET is_blocked = 0 WHERE tg_id = ?", (int(parts[1]),))
        await conn.commit()
    await message.answer(f"✅ Blokdan chiqarildi: <code>{parts[1]}</code>", parse_mode="HTML")


@dp.callback_query(F.data == "adm_promo_menu")
async def cb_adm_promo_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute("SELECT * FROM promocodes ORDER BY created_at DESC LIMIT 10")).fetchall()
    lines = [f"• <code>{r['code']}</code> — {int(r['bonus_uzs']):,} so'm ({r['used_count']}/{r['max_uses']})" for r in rows] if rows else ["Promokodlar yo'q."]
    await cb.message.answer(
        "🎁 <b>Promokodlar:</b>\n" + "\n".join(lines) + "\n\nYaratish: <code>/promo CODE 5000 100</code>\nO'chirish: <code>/delpromo CODE</code>",
        parse_mode="HTML",
    )
    await cb.answer()


@dp.message(Command("promo"))
async def cmd_promo_create(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 3:
        return await message.answer("Misol: <code>/promo PAYDROP5 5000 100</code>", parse_mode="HTML")
    code = parts[1].upper()
    bonus = int(parts[2])
    max_u = int(parts[3]) if len(parts) >= 4 else 100
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("INSERT INTO promocodes (code, bonus_uzs, max_uses) VALUES (?, ?, ?) ON CONFLICT(code) DO UPDATE SET bonus_uzs=excluded.bonus_uzs, max_uses=excluded.max_uses", (code, bonus, max_u))
        await conn.commit()
    await message.answer(f"✅ Promokod yaratildi: <code>{code}</code> — {bonus:,} so'm (max {max_u})", parse_mode="HTML")


@dp.message(Command("delpromo"))
async def cmd_promo_del(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 2:
        return await message.answer("Misol: <code>/delpromo CODE</code>", parse_mode="HTML")
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("DELETE FROM promocodes WHERE code = ?", (parts[1].upper(),))
        await conn.commit()
    await message.answer(f"🗑 O'chirildi: <code>{parts[1].upper()}</code>", parse_mode="HTML")


@dp.callback_query(F.data == "adm_api_menu")
async def cb_adm_api_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute("SELECT name, status, total_orders, api_key FROM partner_apis ORDER BY id DESC LIMIT 10")).fetchall()
    lines = [f"• {r['name']} ({r['status']}) — {r['total_orders']} ta zakaz" for r in rows] if rows else ["Partner API kalitlari yo'q."]
    logs_txt = "\n".join(f"[{l['status']}] {l['method']} {l['path']} ({l['ms']}ms)" for l in list(_api_logs)[:8]) or "Loglar yo'q."
    await cb.message.answer(f"🔌 <b>User/Partner API:</b>\n" + "\n".join(lines) + f"\n\n📜 <b>Oxirgi API loglar:</b>\n<code>{logs_txt}</code>", parse_mode="HTML")
    await cb.answer()


@dp.callback_query(F.data == "adm_sys_menu")
async def cb_adm_sys_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [_styled_btn("💾 DB Backup yuklash", callback_data="adm_backup_db", style="primary"), _styled_btn("📄 Orders CSV", callback_data="adm_export_csv", style="success")],
        [_styled_btn("🩺 API Health", callback_data="adm_health", style="success"), _styled_btn("🔙 Admin menyu", callback_data="adm_menu", style="primary")],
    ])
    await cb.message.answer("⚙️ <b>Tizim va Zaxira nusxa:</b>", parse_mode="HTML", reply_markup=kb)
    await cb.answer()


@dp.callback_query(F.data == "adm_backup_db")
async def cb_adm_backup_db(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    if Path(DB_PATH).exists():
        await cb.message.answer_document(FSInputFile(DB_PATH), caption="💾 SQLite DB Backup")
    else:
        await cb.message.answer("DB fayl topilmadi.")
    await cb.answer()


@dp.callback_query(F.data == "adm_export_csv")
async def cb_adm_export_csv(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    import csv, io
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute("SELECT merchant_order_id, tg_id, brand, title, price_uzs, profit_uzs, status, created_at FROM orders ORDER BY rowid DESC")).fetchall()
    out_csv = BASE_DIR / "orders_export.csv"
    with open(out_csv, "w", newline="", encoding="utf-8") as cf:
        w = csv.writer(cf)
        w.writerow(["order_id", "tg_id", "brand", "title", "price_uzs", "profit_uzs", "status", "created_at"])
        for r in rows:
            w.writerow([r["merchant_order_id"], r["tg_id"], r["brand"], r["title"], r["price_uzs"], r["profit_uzs"], r["status"], r["created_at"]])
    await cb.message.answer_document(FSInputFile(out_csv), caption=f"📄 Orders CSV ({len(rows)} ta)")
    await cb.answer()


async def _get_or_create_user_api(tg_id: int, username: str = "", first_name: str = "", regen: bool = False) -> dict:
    user = await ensure_user(tg_id, username, first_name)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        row = await (await conn.execute("SELECT * FROM partner_apis WHERE owner_tg_id = ?", (tg_id,))).fetchone()
        if not row or regen or not str(row["api_key"]).startswith("PayDrop_"):
            new_key = f"PayDrop_{secrets.token_hex(16)}"
            if row:
                await conn.execute("UPDATE partner_apis SET api_key=?, owner_username=?, status='active' WHERE owner_tg_id=?", (new_key, username or first_name or "", tg_id))
            else:
                await conn.execute("INSERT INTO partner_apis (owner_tg_id, owner_username, api_key, name, status) VALUES (?, ?, ?, ?, 'active')", (tg_id, username or first_name or "", new_key, username or first_name or f"user_{tg_id}"))
            await conn.commit()
            row = await (await conn.execute("SELECT * FROM partner_apis WHERE owner_tg_id = ?", (tg_id,))).fetchone()
        return {"user": user, "api": dict(row)}


async def _send_user_api_menu(chat_id: int, tg_id: int, username: str = "", first_name: str = ""):
    info = await _get_or_create_user_api(tg_id, username, first_name, regen=False)
    api_row, u = info["api"], info["user"]
    status_icon = "🟢 Faol" if api_row["status"] == "active" else ("🟡 Ogohlantirish" if api_row["status"] == "warned" else "🔴 Bloklangan")
    text = (
        "🔌 <b>PayDrop API (Foydalanuvchilar uchun)</b>\n\n"
        f"🔑 <b>Real API kalitingiz:</b>\n<code>{api_row['api_key']}</code>\n\n"
        f"📊 <b>Holat:</b> {status_icon}\n💰 <b>Balans:</b> {u['balance_uzs']:,} so'm\n📦 <b>API buyurtmalar:</b> {api_row.get('total_orders', 0)} ta"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [_styled_btn("♻️ Yangi PayDrop_ kalit", callback_data="user_api_regen", style="primary")],
        [_styled_btn("📖 API Qo'llanma", callback_data="user_api_docs", style="success")],
        [_styled_btn("🔙 Bosh menyu", callback_data="back_home", style="primary")],
    ])
    if bot:
        await bot.send_message(chat_id, text, parse_mode="HTML", reply_markup=kb)


@dp.message(Command("api"))
async def cmd_user_api(message: types.Message):
    await message.answer("ℹ️ Foydalanuvchilar uchun API xizmati o'chirilgan.")


@dp.callback_query(F.data == "user_api_menu")
async def cb_user_api_menu(cb: types.CallbackQuery):
    await cb.answer("Foydalanuvchilar uchun API o'chirilgan.", show_alert=True)


@dp.callback_query(F.data == "user_api_regen")
async def cb_user_api_regen(cb: types.CallbackQuery):
    u = cb.from_user
    info = await _get_or_create_user_api(u.id, u.username or "", u.first_name or "Do'stim", regen=True)
    await cb.message.answer(f"🔑 <b>Yangi API kalit:</b>\n<code>{info['api']['api_key']}</code>", parse_mode="HTML")
    await cb.answer("Yangilandi!")


@dp.callback_query(F.data == "user_api_docs")
async def cb_user_api_docs(cb: types.CallbackQuery):
    docs_url = _safe_url(await get_setting("api_docs_url", ""), "")
    kb = None
    if docs_url.startswith("https://"):
        kb = InlineKeyboardMarkup(inline_keyboard=[[_styled_btn("🌐 To'liq API hujjat", url=docs_url, style="primary")]])
    await cb.message.answer(
        "📖 <b>PayDrop API Qo'llanma</b>\n<code>Authorization: Bearer PayDrop_...</code>\n• <code>GET /partner/v1/me</code>\n• <code>GET /partner/v1/catalog</code>\n• <code>POST /partner/v1/validate/player</code>\n• <code>POST /partner/v1/orders</code>",
        parse_mode="HTML",
        reply_markup=kb,
    )
    await cb.answer()


@dp.callback_query(F.data == "back_home")
async def cb_back_home(cb: types.CallbackQuery):
    await send_welcome(cb.message.chat.id, cb.from_user.id, cb.from_user.first_name or "Do'stim")
    await cb.answer()


@dp.message(Command("api_key"))
async def cmd_api_key(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    await message.answer(f"🔑 <b>HTML API kalit:</b>\n<code>{await get_or_create_bridge_key(False)}</code>", parse_mode="HTML")


@dp.message(Command("api_regen"))
async def cmd_api_regen(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    await message.answer(f"🔑 <b>Yangi HTML API kalit:</b>\n<code>{await get_or_create_bridge_key(True)}</code>", parse_mode="HTML")


@dp.message(Command("rate"))
async def cmd_rate(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2 or not parts[1].replace(".", "").isdigit():
        return await message.answer("Misol: <code>/rate 12950</code>", parse_mode="HTML")
    await set_setting("usd_rate", str(int(float(parts[1]))))
    await publish_order_event("prices_updated", {"usd_rate": int(float(parts[1]))})
    await message.answer(f"✅ USD kursi: <b>{parts[1]} so'm</b>", parse_mode="HTML")


@dp.message(Command("markup"))
async def cmd_markup(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        return await message.answer("Misol: <code>/markup 7.5</code>", parse_mode="HTML")
    await set_setting("markup_percent", str(float(parts[1].replace(",", "."))))
    await publish_order_event("prices_updated", {"markup_percent": float(parts[1].replace(",", "."))})
    await message.answer(f"✅ Ustama: <b>{parts[1]}%</b>", parse_mode="HTML")


@dp.message(Command("top6"))
async def cmd_top6(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        return await message.answer("Misol: <code>/top6 PUBG Mobile, Free Fire, ...</code> yoki <code>/top6 auto</code>", parse_mode="HTML")
    arg = parts[1].strip()
    if arg.lower() == "auto":
        await set_setting("top6_mode", "auto")
        return await message.answer("✅ Top 6: <b>Avto trend</b>", parse_mode="HTML")
    names = [x.strip() for x in arg.split(",") if x.strip()][:6]
    await set_setting("top6_mode", "manual")
    await set_setting("top6_manual", json.dumps(names, ensure_ascii=False))
    await message.answer("✅ Top 6 yangilandi:\n" + "\n".join(f"{i}. {n}" for i, n in enumerate(names, 1)), parse_mode="HTML")


@dp.message(Command("game"))
async def cmd_game_search(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        return await message.answer("Qidirish: <code>/game pubg</code>", parse_mode="HTML")
    q = parts[1].strip().lower()
    try:
        raw = await yupay.get_catalog()
    except Exception as exc:
        return await message.answer(f"⚠️ YuPay xato: {exc}")
    hits = []
    for b in raw.get("brands", []):
        icon_val = (
            b.get("icon_url") or b.get("logo_url") or b.get("logo")
            or b.get("image_url") or b.get("image") or b.get("thumbnail")
            or b.get("cover") or b.get("avatar") or b.get("photo") or ""
        )
        if not icon_val and isinstance(b.get("icon"), str) and b["icon"].startswith(("http://", "https://")):
            icon_val = b["icon"]
        if icon_val:
            b["icon_url"] = icon_val
        bname = str(b.get("name") or b.get("title") or "")
        rate = float(await get_setting("usd_rate", str(DEFAULT_USD_RATE)) or DEFAULT_USD_RATE)
        global_m = float(await get_setting("markup_percent", "0") or 0)
        fixed_add = int(float(await get_setting("fixed_add_uzs", "0") or 0))
        for p in b.get("products", []):
            pname = str(p.get("name") or p.get("title") or "")
            if q not in bname.lower() and q not in pname.lower():
                continue
            for s in p.get("skus", [])[:12]:
                sid = str(s.get("id") or s.get("sku_id") or s.get("code") or s.get("sku") or "").strip()
                sname = str(s.get("name") or s.get("title") or s.get("label") or s.get("denomination") or sid or "Nomsiz")
                raw_p = s.get("price_usd")
                if raw_p is None:
                    raw_p = s.get("price")
                if raw_p is None:
                    raw_p = s.get("cost_usd")
                if raw_p is None:
                    raw_p = s.get("amount")
                if raw_p is not None and str(raw_p).replace(".", "", 1).isdigit():
                    uzs_p = math.ceil(float(raw_p) * (1.0 + global_m / 100.0) * rate / 100.0) * 100 + fixed_add
                    p_txt = f"${float(raw_p):.2f} (~{uzs_p:,} so'm)".replace(",", " ")
                else:
                    p_txt = f"${raw_p}" if raw_p is not None else "?"
                id_txt = f"<code>{html.escape(sid)}</code>" if sid else "<i>yo'q</i>"
                hits.append(f"• <b>{html.escape(bname)}</b> — {html.escape(sname)}\n  ID: {id_txt} · {p_txt}")
                if len(hits) >= 12:
                    break
            if len(hits) >= 12:
                break
        if len(hits) >= 12:
            break
    await message.answer("🔍 <b>Topildi:</b>\n" + "\n".join(hits[:12]) if hits else f"«{q}» topilmadi.", parse_mode="HTML")


@dp.message(Command("price"))
async def cmd_price_override(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 3 or not parts[2].isdigit():
        return await message.answer("Misol: <code>/price SKU_ID 15000</code>", parse_mode="HTML")
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("INSERT INTO product_overrides (sku_id, fixed_uzs, is_hidden) VALUES (?, ?, 0) ON CONFLICT(sku_id) DO UPDATE SET fixed_uzs=excluded.fixed_uzs", (parts[1], int(parts[2])))
        await conn.commit()
    await message.answer(f"✅ <code>{parts[1]}</code> = <b>{int(parts[2]):,} so'm</b>", parse_mode="HTML")


@dp.message(Command("hide"))
async def cmd_hide_sku(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        return await message.answer("Misol: <code>/hide SKU_ID</code>", parse_mode="HTML")
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("INSERT INTO product_overrides (sku_id, is_hidden) VALUES (?, 1) ON CONFLICT(sku_id) DO UPDATE SET is_hidden=1", (parts[1].strip(),))
        await conn.commit()
    await message.answer(f"🙈 Yashirildi: <code>{parts[1].strip()}</code>", parse_mode="HTML")


@dp.message(Command("show"))
async def cmd_show_sku(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        return await message.answer("Misol: <code>/show SKU_ID</code>", parse_mode="HTML")
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("INSERT INTO product_overrides (sku_id, is_hidden) VALUES (?, 0) ON CONFLICT(sku_id) DO UPDATE SET is_hidden=0", (parts[1].strip(),))
        await conn.commit()
    await message.answer(f"👁 Ko'rsatildi: <code>{parts[1].strip()}</code>", parse_mode="HTML")


# ================= FASTAPI & ENDPOINTS =================
def verify_tg_init_data(init_data: str) -> dict:
    if not BOT_TOKEN or not init_data:
        raise HTTPException(status_code=401, detail="Unauthorized")
    parsed = dict(parse_qsl(init_data, keep_blank_values=True))
    received = parsed.pop("hash", "")
    data_check = "\n".join(f"{k}={v}" for k, v in sorted(parsed.items()))
    secret_key = hmac.new(b"WebAppData", BOT_TOKEN.encode(), hashlib.sha256).digest()
    calc = hmac.new(secret_key, data_check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(calc, received):
        raise HTTPException(status_code=401, detail="Invalid Telegram initData")
    return json.loads(parsed.get("user", "{}"))


async def require_admin(x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)) -> int:
    if x_admin_secret and hmac.compare_digest(x_admin_secret, ADMIN_SECRET):
        return 0
    if x_tg_init_data:
        u = verify_tg_init_data(x_tg_init_data)
        if await is_admin(u.get("id", 0)):
            return u["id"]
    raise HTTPException(status_code=403, detail="Admin ruxsati kerak")


async def get_active_partner(authorization: str = Header(...)) -> dict:
    raise HTTPException(status_code=403, detail="Foydalanuvchilar uchun API o'chirilgan")
async def _get_active_partner_disabled(authorization: str = Header(...)) -> dict:
    if not authorization.startswith("Bearer "):
        raise HTTPException(status_code=401, detail="Bearer token kerak")
    token = authorization.removeprefix("Bearer ").strip()
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute("SELECT * FROM partner_apis WHERE api_key = ?", (token,))
        p = await cur.fetchone()
    if not p:
        raise HTTPException(status_code=401, detail="API kalit topilmadi")
    p = dict(p)
    if p["status"] == "blocked":
        raise HTTPException(status_code=403, detail=f"API bloklangan: {p.get('warning_text') or 'Admin qarori'}")
    return p


async def inflight_poller():
    while True:
        try:
            async with aiosqlite.connect(DB_PATH) as conn:
                conn.row_factory = aiosqlite.Row
                cur = await conn.execute("SELECT * FROM orders WHERE status IN ('paid', 'fulfilling', 'pending')")
                rows = [dict(r) for r in await cur.fetchall()]
            for r in rows:
                remote = await yupay.get_order(r["merchant_order_id"])
                st = remote.get("status", r["status"])
                if st != r["status"]:
                    await save_order(
                        r["merchant_order_id"], r["tg_id"], r["sku_id"], r["brand"], r["title"],
                        r["cost_usd"], r["price_usd"], r["price_uzs"], r["profit_uzs"],
                        json.loads(r["fulfillment_data"]), st, r["partner_api_id"], remote.get("delivery"),
                    )
                    if st == "delivered":
                        await notify_user(r["tg_id"], f"✅ Buyurtmangiz bajarildi: {r['title']}")
                    elif st == "failed":
                        await adjust_balance(r["tg_id"], r["price_uzs"], reason="auto_refund")
                        await notify_user(r["tg_id"], f"❌ Buyurtma bekor qilindi, {r['price_uzs']:,} so'm qaytdi.")
        except Exception:
            pass
        await asyncio.sleep(20)


async def rotate_and_deactivate_old_apis() -> tuple[int, str]:
    """On every bot startup/update: deactivate all old partner API keys and rotate HTML bridge key."""
    async with aiosqlite.connect(DB_PATH) as conn:
        cur = await conn.execute(
            """UPDATE partner_apis
               SET status = 'blocked',
                   warning_text = 'Bot yangilandi — eski API kalit nofaol. Yangi kalit oling (/api).'
               WHERE status != 'blocked'"""
        )
        deactivated = cur.rowcount or 0
        await conn.commit()
    new_bridge_key = await get_or_create_bridge_key(regen=True)
    await log_admin_action("system_startup", "deactivate_old_apis", "all", f"deactivated={deactivated}")
    return deactivated, new_bridge_key


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await init_db()
    await ensure_extended_db()
    deactivated, new_bridge_key = await rotate_and_deactivate_old_apis()
    print(f"🔒 Eski API kalitlar nofaol qilindi ({deactivated} ta). Yangi HTML API kalit: {new_bridge_key}")
    await userbot.start_from_db()

    async def _start_bot():
        delay = 5
        while True:
            try:
                await bot.delete_webhook(drop_pending_updates=True)
                print("🤖 Telegram bot polling boshlandi...")
                delay = 5
                await dp.start_polling(bot, handle_signals=False)
                break
            except asyncio.CancelledError:
                break
            except Exception as exc:
                print(f"❌ Bot polling xatosi: {exc} — {delay} soniyadan keyin qayta ulaniladi...")
                await asyncio.sleep(delay)
                delay = min(delay * 2, 30)

    bot_task = asyncio.create_task(_start_bot()) if bot else None
    poll_task = asyncio.create_task(inflight_poller())
    cart_task = asyncio.create_task(_abandoned_cart_loop())
    fx_task = asyncio.create_task(_fx_auto_refresh_loop())
    backup_task = asyncio.create_task(_auto_db_backup_loop())
    await send_admin_startup_notice()
    yield
    try:
        await _send_db_backup_to_admin("🛑 O'chish/yangilanish oldidan avto-backup")
    except Exception:
        pass
    backup_task.cancel()
    fx_task.cancel()
    cart_task.cancel()
    poll_task.cancel()
    if bot_task:
        bot_task.cancel()
        if bot:
            await bot.session.close()
    await userbot.disconnect(clear_session=False)


app = FastAPI(title="PayDrop | Donate", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ValidateIn(BaseModel):
    brand: str
    player_id: str
    server_id: str | None = None


class DepositIn(BaseModel):
    amount_uzs: int


class OrderIn(BaseModel):
    sku_id: str
    brand: str
    title: str
    price_usd: str
    fulfillment_data: dict = {}
    quantity: int | None = None


class PartnerRegIn(BaseModel):
    accepted_terms: bool
    name: str = "PayDrop Partner"


class PartnerOrderIn(BaseModel):
    merchant_order_id: str
    sku_id: str
    brand: str = "partner"
    title: str = "Partner Order"
    fulfillment_data: dict = {}
    quantity: int | None = None


class SettingsIn(BaseModel):
    tg_api_id: int | None = None
    tg_api_hash: str | None = None
    usd_rate: int | None = None
    markup_percent: float | None = None
    api_markup_percent: float | None = None
    referral_percent: float | None = None
    cashback_percent: float | None = None
    maintenance_mode: str | None = None
    maintenance_text: str | None = None
    card_number: str | None = None
    card_holder: str | None = None
    userbot_watch_chats: str | None = None
    support_url: str | None = None
    ad_url: str | None = None
    reviews_url: str | None = None
    news_url: str | None = None
    shop_url: str | None = None
    api_docs_url: str | None = None
    welcome_text: str | None = None


class ChannelIn(BaseModel):
    chat_id: str
    title: str
    invite_link: str
    is_private: bool = False
    check_join_request: bool = False


class BroadcastIn(BaseModel):
    text: str
    photo: str | None = None
    buttons: list[list[dict]] | None = None


class BalanceAdjustIn(BaseModel):
    identifier: str
    delta_uzs: int
    reason: str = "Admin o'zgarishi"


class PartnerActionIn(BaseModel):
    status: str
    warning_text: str = ""
    markup_percent: float | None = None


class OverrideIn(BaseModel):
    sku_id: str
    markup_percent: float | None = None
    fixed_uzs: int | None = None
    is_hidden: bool = False


class PromoIn(BaseModel):
    code: str
    bonus_uzs: int = 0
    discount_percent: float = 0
    max_uses: int = 100


class AdminIn(BaseModel):
    tg_id: int
    username: str = ""


class PhoneIn(BaseModel):
    phone: str


class VerifyIn(BaseModel):
    code: str
    password: str | None = None


# --- USER MINI APP ENDPOINTS ---
@app.get("/api/me")
async def api_me(x_tg_init_data: str = Header(...)):
    tg_u = verify_tg_init_data(x_tg_init_data)
    user = await ensure_user(tg_u["id"], tg_u.get("username", ""), tg_u.get("first_name", ""))
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        orders = [dict(r) for r in await (await conn.execute("SELECT * FROM orders WHERE tg_id = ? ORDER BY created_at DESC LIMIT 20", (tg_u["id"],))).fetchall()]
        players = [dict(r) for r in await (await conn.execute("SELECT * FROM saved_players WHERE tg_id = ?", (tg_u["id"],))).fetchall()]
    return {"user": user, "orders": orders, "saved_players": players, "maintenance": await get_setting("maintenance_mode", "0") == "1"}


import collections as _collections, sys as _sys, time as _time
_BOOT_TS = _time.time()
_api_logs = _collections.deque(maxlen=150)


@app.middleware("http")
async def _log_api_requests(request: Request, call_next):
    t0 = _time.time()
    resp = await call_next(request)
    if request.url.path.startswith("/api/"):
        ms = round((_time.time() - t0) * 1000, 1)
        _api_logs.appendleft({
            "ts": _time.strftime("%H:%M:%S"),
            "method": request.method,
            "path": request.url.path,
            "status": resp.status_code,
            "ms": ms,
        })
    return resp


async def _check_bridge_key(x_paydrop_key: str | None) -> bool:
    stored = await get_or_create_bridge_key(False)
    if not x_paydrop_key:
        return False
    return hmac.compare_digest(x_paydrop_key.strip(), stored)


@app.get("/api/health")
async def api_health(x_paydrop_key: str | None = Header(None)):
    usd_rate = int(float(await get_setting("usd_rate", str(DEFAULT_USD_RATE))))
    markup_percent = float(await get_setting("markup_percent", str(DEFAULT_MARKUP_PERCENT)))
    top6_mode = await get_setting("top6_mode", "auto")
    try:
        top6_manual = json.loads(await get_setting("top6_manual", "[]"))
    except Exception:
        top6_manual = []
    db_ok, users_count, orders_count = True, 0, 0
    try:
        async with aiosqlite.connect(DB_PATH) as conn:
            users_count = (await (await conn.execute("SELECT COUNT(*) FROM users")).fetchone())[0]
            orders_count = (await (await conn.execute("SELECT COUNT(*) FROM orders")).fetchone())[0]
    except Exception:
        db_ok = False
    return {
        "ok": True,
        "online": True,
        "message": "Python to'liq ulandi",
        "uptime_sec": int(_time.time() - _BOOT_TS),
        "python_version": _sys.version.split()[0],
        "db_ok": db_ok,
        "users_count": users_count,
        "orders_count": orders_count,
        "usd_rate": usd_rate,
        "markup_percent": markup_percent,
        "top6_mode": top6_mode,
        "top6_manual": top6_manual,
        "fx_cached": _fx_cache["ts"] > 0,
        "fx_connected": await is_fx_connected(),
        "currency_mode": "UZS" if await is_fx_connected() else "USD",
        "fx_quota": _fx_quota,
        "yupay_configured": bool(YUPAY_API_KEY),
        "userbot_connected": userbot.is_connected(),
        "payment_ready": userbot.is_connected() and (await get_setting("maintenance_mode", "0") != "1"),
        "key_valid": await _check_bridge_key(x_paydrop_key),
        "logs_count": len(_api_logs),
    }


@app.post("/api/verify-key")
async def api_verify_key(x_paydrop_key: str | None = Header(None)):
    ok = await _check_bridge_key(x_paydrop_key)
    if not ok:
        raise HTTPException(status_code=401, detail="API kalit noto'g'ri")
    return {"ok": True, "connected": True, "message": "Python to'liq ulandi!"}


@app.get("/api/config")
async def api_config():
    try:
        top6_manual = json.loads(await get_setting("top6_manual", "[]"))
    except Exception:
        top6_manual = []
    return {
        "usd_rate": int(float(await get_setting("usd_rate", str(DEFAULT_USD_RATE)))),
        "markup_percent": float(await get_setting("markup_percent", "0")),
        "fixed_add_uzs": int(float(await get_setting("fixed_add_uzs", "0") or 0)),
        "fx_last_sync": await get_setting("fx_last_sync", ""),
        "fx_connected": await is_fx_connected(),
        "currency_mode": "UZS" if await is_fx_connected() else "USD",
        "fx_quota": _fx_quota,
        "top6_mode": await get_setting("top6_mode", "auto"),
        "top6_manual": top6_manual,
        "maintenance": await get_setting("maintenance_mode", "0") == "1",
    }



class VisitIn(BaseModel):
    tg_id: int = 0
    username: str = ""
    lang: str = "uz"
    page: str = "mini_app"


@app.post("/api/visit")
async def api_visit(body: VisitIn):
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "INSERT INTO site_visits (tg_id, username, lang, page) VALUES (?, ?, ?, ?)",
            (body.tg_id, body.username, body.lang, body.page),
        )
        await conn.commit()
    return {"ok": True}

@app.get("/api/logs")
async def api_logs(limit: int = 40, x_paydrop_key: str | None = Header(None), x_admin_secret: str | None = Header(None)):
    if not (await _check_bridge_key(x_paydrop_key) or (x_admin_secret and hmac.compare_digest(x_admin_secret, ADMIN_SECRET))):
        raise HTTPException(status_code=401, detail="API kalit kerak")
    return {"items": list(_api_logs)[:max(1, min(150, limit))]}


@app.get("/api/catalog")
async def api_catalog():
    rate = Decimal(await get_setting("usd_rate", str(DEFAULT_USD_RATE)))
    global_m = Decimal(await get_setting("markup_percent", "0"))
    fixed_add = int(float(await get_setting("fixed_add_uzs", "0") or 0))
    try:
        raw = await yupay.get_catalog()
        yupay_online = True
    except Exception as exc:
        return {
            "online": False,
            "fallback": True,
            "error": str(exc),
            "usd_rate": int(rate),
            "markup_percent": float(global_m),
            "fixed_add_uzs": fixed_add,
            "brands": [],
        }
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        ovs = {r["sku_id"]: dict(r) for r in await (await conn.execute("SELECT * FROM product_overrides")).fetchall()}
    for b in raw.get("brands", []):
        icon_val = (
            b.get("icon_url") or b.get("logo_url") or b.get("logo")
            or b.get("image_url") or b.get("image") or b.get("thumbnail")
            or b.get("cover") or b.get("avatar") or b.get("photo") or ""
        )
        if not icon_val and isinstance(b.get("icon"), str) and b["icon"].startswith(("http://", "https://")):
            icon_val = b["icon"]
        if icon_val:
            b["icon_url"] = icon_val
        for p in b.get("products", []):
            if not p.get("icon_url") and icon_val:
                p["icon_url"] = icon_val
            vis = []
            for s in p.get("skus", []):
                ov = ovs.get(s.get("id", ""), {})
                if ov.get("is_hidden"):
                    continue
                if s.get("price_usd") is not None:
                    m = Decimal(str(ov["markup_percent"])) if ov.get("markup_percent") is not None else global_m
                    base_uzs = math.ceil(Decimal(str(s["price_usd"])) * (Decimal("1") + m / 100) * rate / 100) * 100
                    s["price_uzs"] = int(ov.get("fixed_uzs") or max(0, base_uzs + fixed_add))
                vis.append(s)
            p["skus"] = vis
    raw["online"] = yupay_online
    raw["usd_rate"] = int(rate)
    raw["markup_percent"] = float(global_m)
    raw["fixed_add_uzs"] = fixed_add
    fx_ok = await is_fx_connected()
    raw["fx_connected"] = fx_ok
    raw["currency_mode"] = "UZS" if fx_ok else "USD"
    raw["fx_quota"] = _fx_quota
    raw["rates"] = await fetch_fx_rates(force=False) if fx_ok else {"base": "USD", "disabled": True}
    return raw


@app.post("/api/validate-player")
async def api_validate_player(body: ValidateIn, x_tg_init_data: str | None = Header(None)):
    tg_u = None
    if x_tg_init_data:
        try:
            tg_u = verify_tg_init_data(x_tg_init_data)
        except Exception:
            tg_u = None
    raw_brand = (body.brand or "").strip()
    clean_brand = raw_brand.split("—")[0].split(" - ")[0].strip() or raw_brand
    b_low = clean_brand.lower()
    pid_clean = (body.player_id or "").strip()
    if not pid_clean:
        raise HTTPException(status_code=400, detail="Player ID yoki @username kiriting")
    if "telegram" in b_low or "stars" in b_low:
        uname = pid_clean.lstrip("@")
        if not re.fullmatch(r"[A-Za-z0-9_]{4,32}", uname):
            raise HTTPException(status_code=400, detail="To'g'ri @username kiriting (kamida 4 ta harf/raqam)")
        pid_clean = f"@{uname}"
        res = {"status": "valid", "nickname": pid_clean, "brand": clean_brand, "verified_by": "format_check"}
    else:
        try:
            res = await yupay.validate_player(clean_brand, pid_clean, body.server_id)
        except Exception as exc:
            err_msg = str(exc)
            if "404" in err_msg or "not found" in err_msg.lower() or "unsupported" in err_msg.lower():
                res = {"status": "valid", "nickname": pid_clean, "brand": clean_brand, "verified_by": "fallback"}
            else:
                raise HTTPException(status_code=502, detail=f"ID tekshiruv xatosi: {err_msg[:180]}")
    if res.get("status") == "valid" and tg_u and tg_u.get("id"):
        async with aiosqlite.connect(DB_PATH) as conn:
            await conn.execute(
                "INSERT INTO saved_players (tg_id, brand, player_id, server_id, nickname) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(tg_id, brand, player_id) DO UPDATE SET server_id=excluded.server_id, nickname=excluded.nickname",
                (tg_u["id"], clean_brand, pid_clean, body.server_id or "", res.get("nickname") or ""),
            )
            await conn.commit()
    return res


@app.get("/api/payment/status")
async def api_payment_status():
    ub_ok = userbot.is_connected()
    maint = await get_setting("maintenance_mode", "0") == "1"
    banks = await get_watched_banks()
    return {
        "api_online": True,
        "maintenance": maint,
        "userbot_connected": ub_ok,
        "payment_ready": ub_ok and not maint,
        "card_number": await get_setting("card_number") if ub_ok else "",
        "card_holder": await get_setting("card_holder") if ub_ok else "",
        "watched_banks_count": len(banks),
        "watched_banks": banks,
        "fx_connected": await is_fx_connected(),
        "currency_mode": "UZS" if await is_fx_connected() else "USD",
        "fx_quota": _fx_quota,
        "usd_rate": int(float(await get_setting("usd_rate", str(DEFAULT_USD_RATE)))),
        "message": "To'lov tizimi FAOL" if (ub_ok and not maint) else "To'lov tizimi ulanmagan (Userbot faol emas)",
    }


@app.get("/api/deposit/status/{dep_id}")
async def api_deposit_status(dep_id: int):
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        row = await (await conn.execute("SELECT id, tg_id, base_amount_uzs, exact_amount_uzs, status, bank_bot, confirmed_at, created_at FROM deposits WHERE id = ?", (dep_id,))).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="To'lov so'rovi topilmadi")
    return dict(row)


@app.post("/api/deposit/request")
async def api_deposit_request(body: DepositIn, x_tg_init_data: str | None = Header(None), x_paydrop_key: str | None = Header(None), tg_id: int | None = None):
    if await get_setting("maintenance_mode", "0") == "1":
        raise HTTPException(status_code=503, detail=await get_setting("maintenance_text", "Texnik ishlar ketmoqda"))
    if not userbot.is_connected():
        raise HTTPException(
            status_code=503,
            detail="To'lov tizimi hozircha ulanmagan (Userbot faol emas). Admin avval akkauntini ulashi kerak.",
        )
    if body.amount_uzs < 1000:
        raise HTTPException(status_code=400, detail="Minimal summa 1000 so'm")
    if x_tg_init_data:
        tg_u = verify_tg_init_data(x_tg_init_data)
        uid = tg_u["id"]
        uname = tg_u.get("username", "")
    elif await _check_bridge_key(x_paydrop_key) and tg_id:
        uid = int(tg_id)
        uname = ""
    else:
        raise HTTPException(status_code=401, detail="X-Tg-Init-Data yoki X-Paydrop-Key + tg_id kerak")
    await ensure_user(uid, uname)
    async with aiosqlite.connect(DB_PATH) as conn:
        used = {r[0] for r in await (await conn.execute("SELECT exact_amount_uzs FROM deposits WHERE status = 'pending'")).fetchall()}
        exact = next((body.amount_uzs + t for t in range(1, 200) if body.amount_uzs + t not in used), body.amount_uzs)
        cur = await conn.execute("INSERT INTO deposits (tg_id, base_amount_uzs, exact_amount_uzs) VALUES (?, ?, ?)", (uid, body.amount_uzs, exact))
        await conn.commit()
        dep_id = cur.lastrowid
    return {
        "id": dep_id,
        "status": "pending",
        "exact_amount_uzs": exact,
        "card_number": await get_setting("card_number"),
        "card_holder": await get_setting("card_holder"),
        "userbot_connected": True,
        "watched_banks_count": len(await get_watched_banks()),
    }


@app.post("/api/orders")
async def api_create_order(body: OrderIn, x_tg_init_data: str = Header(...)):
    if await get_setting("maintenance_mode", "0") == "1":
        raise HTTPException(status_code=503, detail=await get_setting("maintenance_text"))
    tg_u = verify_tg_init_data(x_tg_init_data)
    await log_event("buy_click", tg_u["id"], body.sku_id)
    user = await ensure_user(tg_u["id"], tg_u.get("username", ""))
    rate = Decimal(await get_setting("usd_rate", str(DEFAULT_USD_RATE)))
    global_m = Decimal(await get_setting("markup_percent", "0.0"))
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        ov_row = await (await conn.execute("SELECT * FROM product_overrides WHERE sku_id = ?", (body.sku_id,))).fetchone()
    ov = dict(ov_row) if ov_row else {}
    m = Decimal(str(ov["markup_percent"])) if ov.get("markup_percent") is not None else global_m
    cost_usd = Decimal(body.price_usd)
    price_uzs = ov.get("fixed_uzs") or math.ceil(cost_usd * (Decimal("1") + m / 100) * rate / 100) * 100
    profit_uzs = max(0, price_uzs - int(cost_usd * rate))

    # Telegram Stars minimum 50 check
    b_low = (body.brand or "").lower()
    if ("telegram" in b_low or "stars" in b_low) and ("stars" in b_low or "stars" in (body.title or "").lower()):
        if body.quantity is not None and int(body.quantity) < 50:
            raise HTTPException(status_code=400, detail="Telegram Stars eng kami 50 ta bo'lishi kerak")

    uname = (tg_u.get("username") or user.get("username") or "").lstrip("@")
    user_label = f"@{uname}" if uname else f"ID:{tg_u['id']}"

    # 1-QADAM: OLDIN FOYDALANUVCHI BALANSI TEKSHIRILADI (API EMAS!)
    if not await adjust_balance(tg_u["id"], -price_uzs, reason=f"order:{body.title}"):
        raise HTTPException(status_code=400, detail="Balans yetarli emas")

    # 2-QADAM: OXIRIDA API BALANSI TEKSHIRILADI
    yp_bal = await yupay.get_balance_usd()
    if yp_bal is not None and yp_bal < float(cost_usd):
        await adjust_balance(tg_u["id"], price_uzs, reason="refund:api_low_balance")
        await notify_user(
            ADMIN_ID,
            f"🚨 <b>API balansda pul yo'q!</b>\n"
            f"👤 <b>{html.escape(user_label)}</b> (ID: <code>{tg_u['id']}</code>) buyurtma qilolmayapti!\n"
            f"🎮 {html.escape(body.title)}\n"
            f"💵 Kerak: ${float(cost_usd):.2f} · API balans: ${yp_bal:.2f}"
        )
        raise HTTPException(status_code=402, detail="API da pul yo'q, iltimos adminga murojaat qiling.")

    m_id = f"pd_{tg_u['id']}_{uuid.uuid4().hex[:10]}"
    try:
        res = await yupay.create_order(m_id, body.sku_id, body.price_usd, body.fulfillment_data, body.quantity)
    except Exception as exc:
        await adjust_balance(tg_u["id"], price_uzs, reason=f"refund:{m_id}")
        err_str = str(exc)
        if yupay.is_insufficient_balance_err(err_str):
            await notify_user(
                ADMIN_ID,
                f"🚨 <b>YuPay API balansi yetarli emas!</b>\n"
                f"👤 <b>{html.escape(user_label)}</b> (ID: <code>{tg_u['id']}</code>) buyurtma qilolmayapti!\n"
                f"🎮 {html.escape(body.title)}\n"
                f"Xato: <code>{html.escape(err_str[:220])}</code>"
            )
            raise HTTPException(status_code=402, detail="API da pul yo'q, iltimos adminga murojaat qiling.")
        raise HTTPException(status_code=502, detail=err_str)
    await save_order(m_id, tg_u["id"], body.sku_id, body.brand, body.title, body.price_usd, body.price_usd, price_uzs, profit_uzs, body.fulfillment_data, res.get("status", "paid"))
    cb = int(Decimal(price_uzs) * Decimal(await get_setting("cashback_percent", "1")) / 100)
    if cb > 0:
        await adjust_balance(tg_u["id"], cb, reason=f"cashback:{m_id}")
    if user.get("referred_by"):
        ref_b = int(Decimal(price_uzs) * Decimal(await get_setting("referral_percent", "2")) / 100)
        if ref_b > 0:
            await adjust_balance(user["referred_by"], ref_b, reason=f"referral:{tg_u['id']}")
    return res


@app.post("/api/partner/register")
async def api_partner_register(body: PartnerRegIn, x_tg_init_data: str | None = Header(None)):
    raise HTTPException(status_code=403, detail="Foydalanuvchilar uchun API o'chirilgan")
async def _api_partner_register_disabled(body: PartnerRegIn, x_tg_init_data: str = Header(...)):
    if not body.accepted_terms:
        raise HTTPException(status_code=400, detail="Avval shartlarga rozilik bildiring")
    tg_u = verify_tg_init_data(x_tg_init_data)
    await ensure_user(tg_u["id"], tg_u.get("username", ""))
    api_key = f"PayDrop_{secrets.token_hex(16)}"
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "INSERT INTO partner_apis (owner_tg_id, owner_username, api_key, name) VALUES (?, ?, ?, ?)",
            (tg_u["id"], tg_u.get("username", "").lstrip("@"), api_key, body.name),
        )
        await conn.commit()
    return {"api_key": api_key, "status": "active"}


@app.get("/api/promocodes/active")
async def api_promocodes_active():
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute(
            "SELECT code, bonus_uzs, discount_percent, max_uses, used_count FROM promocodes WHERE is_active = 1 AND used_count < max_uses ORDER BY created_at DESC LIMIT 20"
        )).fetchall()
    items = []
    for r in rows:
        d = dict(r)
        d["remaining_uses"] = max(0, int(d["max_uses"]) - int(d["used_count"]))
        items.append(d)
    return {"items": items, "count": len(items)}


@app.post("/api/promocode/apply")
async def api_promo_apply(
    request: Request,
    code: str | None = None,
    tg_id: int | None = None,
    x_tg_init_data: str | None = Header(None),
    x_paydrop_key: str | None = Header(None),
):
    body_code = None
    body_tg_id = None
    try:
        payload = await request.json()
        if isinstance(payload, dict):
            body_code = payload.get("code")
            body_tg_id = payload.get("tg_id")
    except Exception:
        pass
    final_code = (code or body_code or "").strip().upper()
    if not final_code:
        raise HTTPException(status_code=400, detail="Promokod kiritilmadi")
    if x_tg_init_data:
        tg_u = verify_tg_init_data(x_tg_init_data)
        uid = tg_u["id"]
    elif await _check_bridge_key(x_paydrop_key) and (tg_id or body_tg_id):
        uid = int(tg_id or body_tg_id)
    else:
        raise HTTPException(status_code=401, detail="Avtorizatsiya kerak (Telegram Mini App orqali oching)")
    await ensure_user(uid)
    ip_addr = request.client.host if request.client else ""
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        pr = await (await conn.execute("SELECT * FROM promocodes WHERE code = ? AND is_active = 1", (final_code,))).fetchone()
        if not pr or pr["used_count"] >= pr["max_uses"]:
            raise HTTPException(status_code=400, detail="Promokod yaroqsiz yoki tugagan")
        if await (await conn.execute("SELECT 1 FROM promo_uses WHERE code = ? AND tg_id = ?", (final_code, uid))).fetchone():
            raise HTTPException(status_code=400, detail="Bu promokod avval ishlatilgan")
        await conn.execute("INSERT INTO promo_uses (code, tg_id) VALUES (?, ?)", (final_code, uid))
        await conn.execute("UPDATE promocodes SET used_count = used_count + 1 WHERE code = ?", (final_code,))
        await conn.execute("INSERT INTO promo_claims (tg_id, code, ip_addr) VALUES (?, ?, ?)", (uid, final_code, ip_addr))
        await conn.commit()
    if pr["bonus_uzs"] > 0:
        await adjust_balance(uid, pr["bonus_uzs"], reason=f"promo:{final_code}")
    u_after = await ensure_user(uid)
    await publish_order_event("promo_applied", {"code": final_code, "tg_id": uid, "bonus_uzs": pr["bonus_uzs"]})
    return {
        "ok": True,
        "code": final_code,
        "bonus_uzs": pr["bonus_uzs"],
        "discount_percent": pr["discount_percent"],
        "new_balance_uzs": u_after["balance_uzs"],
    }


@app.post("/api/event/{event_type}")
async def api_track(event_type: str, x_tg_init_data: str = Header(...)):
    await log_event(event_type, verify_tg_init_data(x_tg_init_data)["id"])
    return {"ok": True}


@app.post("/api/webhooks/yupay")
async def yupay_webhook(request: Request, x_sig: str = Header("", alias="X-Yupay-Key-Signature")):
    raw = await request.body()
    live_key = await get_setting("yupay_api_key", YUPAY_API_KEY)
    if not yupay.verify_webhook(raw, x_sig, live_key):
        raise HTTPException(status_code=401, detail="Invalid signature")
    data = json.loads(raw)
    m_id, st = data.get("merchant_order_id"), data.get("status")
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        local = await (await conn.execute("SELECT * FROM orders WHERE merchant_order_id = ?", (m_id,))).fetchone() if m_id else None
    if local:
        local = dict(local)
        await save_order(m_id, local["tg_id"], local["sku_id"], local["brand"], local["title"], local["cost_usd"], local["price_usd"], local["price_uzs"], local["profit_uzs"], json.loads(local["fulfillment_data"]), st or local["status"], local["partner_api_id"], data.get("delivery"))
        if st == "delivered":
            await notify_user(local["tg_id"], f"✅ Buyurtmangiz bajarildi: {local['title']}")
        elif st == "failed" and local["status"] != "failed":
            await adjust_balance(local["tg_id"], local["price_uzs"], reason=f"refund:{m_id}")
            await notify_user(local["tg_id"], f"❌ Buyurtma bekor qilindi, {local['price_uzs']:,} so'm qaytdi.")
    return {"ok": True}


# --- PARTNER API & DOCS MINI APP ---
@app.get("/partner/v1/me")
async def partner_me(authorization: str = Header(...)):
    p = await get_active_partner(authorization)
    u = await ensure_user(p["owner_tg_id"])
    return {"name": p["name"], "status": p["status"], "balance_uzs": u["balance_uzs"], "markup_percent": p["markup_percent"], "total_orders": p["total_orders"]}


@app.get("/partner/v1/catalog")
async def partner_catalog(authorization: str = Header(...)):
    p = await get_active_partner(authorization)
    raw = await yupay.get_catalog()
    rate = Decimal(await get_setting("usd_rate", "12900"))
    pm = Decimal(str(p["markup_percent"])) if p["markup_percent"] is not None else Decimal(await get_setting("api_markup_percent", "3"))
    for b in raw.get("brands", []):
        for pr in b.get("products", []):
            for s in pr.get("skus", []):
                if s.get("price_usd"):
                    s["price_uzs"] = math.ceil(Decimal(str(s["price_usd"])) * (Decimal("1") + pm / 100) * rate / 100) * 100
    return raw


@app.post("/partner/v1/validate/player")
async def partner_validate(body: ValidateIn, authorization: str = Header(...)):
    await get_active_partner(authorization)
    return await yupay.validate_player(body.brand, body.player_id, body.server_id)


@app.post("/partner/v1/orders")
async def partner_order(body: PartnerOrderIn, authorization: str = Header(...)):
    p = await get_active_partner(authorization)
    raw = await yupay.get_catalog()
    sku = next((s for b in raw.get("brands", []) for pr in b.get("products", []) for s in pr.get("skus", []) if s["id"] == body.sku_id), None)
    if not sku or not sku.get("price_usd"):
        raise HTTPException(status_code=404, detail="SKU topilmadi")
    rate = Decimal(await get_setting("usd_rate", "12900"))
    pm = Decimal(str(p["markup_percent"])) if p["markup_percent"] is not None else Decimal(await get_setting("api_markup_percent", "3"))
    cost_usd = Decimal(str(sku["price_usd"]))
    price_uzs = math.ceil(cost_usd * (Decimal("1") + pm / 100) * rate / 100) * 100
    profit_uzs = max(0, price_uzs - int(cost_usd * rate))
    if not await adjust_balance(p["owner_tg_id"], -price_uzs, reason=f"api_order:{body.merchant_order_id}"):
        raise HTTPException(status_code=400, detail="Partner balansi yetarli emas")
    y_id = f"api_{p['id']}_{uuid.uuid4().hex[:10]}"
    try:
        res = await yupay.create_order(y_id, body.sku_id, str(cost_usd), body.fulfillment_data, body.quantity)
    except Exception as exc:
        await adjust_balance(p["owner_tg_id"], price_uzs, reason=f"api_refund:{body.merchant_order_id}")
        if yupay.is_insufficient_balance_err(str(exc)):
            await notify_user(ADMIN_ID, f"🚨 <b>Partner order: API balansda pul yo'q!</b>\n{html.escape(str(exc)[:200])}")
            raise HTTPException(status_code=402, detail="API da pul yo'q, iltimos adminga murojaat qiling.")
        raise HTTPException(status_code=502, detail=str(exc))
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "UPDATE partner_apis SET total_requests=total_requests+1, total_orders=total_orders+1, total_profit_uzs=total_profit_uzs+?, last_used_at=CURRENT_TIMESTAMP WHERE id=?",
            (profit_uzs, p["id"]),
        )
        await conn.commit()
    await save_order(y_id, p["owner_tg_id"], body.sku_id, body.brand, body.title, str(cost_usd), str(cost_usd), price_uzs, profit_uzs, body.fulfillment_data, res.get("status", "paid"), p["id"])
    return {**res, "partner_order_id": body.merchant_order_id, "charged_uzs": price_uzs}


@app.get("/partner-docs", response_class=HTMLResponse)
async def partner_docs_page():
    return """<!DOCTYPE html><html lang="uz"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PayDrop Partner API Docs</title><script src="https://telegram.org/js/telegram-web-app.js"></script>
<style>body{background:#0b1220;color:#e2e8f0;font-family:system-ui,sans-serif;padding:16px;margin:0}.card{background:#131c31;border:1px solid #1e293b;border-radius:14px;padding:16px;margin-bottom:14px}h1{font-size:20px;color:#38bdf8;margin:0 0 8px}pre{background:#090d16;padding:10px;border-radius:8px;overflow-x:auto;font-size:12px;color:#7dd3fc}.btn{background:#0284c7;color:#fff;border:0;padding:12px;border-radius:10px;width:100%;font-weight:600;cursor:pointer}.btn:disabled{opacity:.5}label{display:flex;gap:8px;align-items:center;font-size:13px;margin:10px 0}</style>
</head><body><div class="card"><h1>💧 PayDrop Partner API</h1>
<p style="font-size:13px;color:#94a3b8">API kalitlar <b>PayDrop_</b> bilan boshlanadi.</p>
<label><input type="checkbox" id="agree"> Shartlarga roziman</label>
<button class="btn" id="btn" disabled onclick="go()">API kalit olish</button><div id="out" style="margin-top:10px;font-size:13px"></div></div>
<div class="card"><pre>GET /partner/v1/me
GET /partner/v1/catalog
POST /partner/v1/validate/player
POST /partner/v1/orders</pre></div>
<script>const tg=window.Telegram?.WebApp;if(tg){tg.ready();tg.expand();}
agree.onchange=()=>btn.disabled=!agree.checked;
async function go(){btn.disabled=true;const r=await fetch('/api/partner/register',{method:'POST',headers:{'Content-Type':'application/json','X-Tg-Init-Data':tg?.initData||''},body:JSON.stringify({accepted_terms:true})});const d=await r.json();out.innerHTML=d.api_key?`<b>API kalit:</b><pre>${d.api_key}</pre>`:(d.detail||'Xatolik');}</script></body></html>"""


# --- ADMIN PANEL ENDPOINTS ---
@app.get("/api/admin/stats")
async def admin_stats(x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    win = {"1h": 1, "2h": 2, "3h": 3, "4h": 4, "5h": 5, "24h": 24, "48h": 48, "7d": 168, "30d": 720, "90d": 2160, "all": None}
    return {"yupay": await yupay.get_me(), "stats": {k: await get_stats_window(v) for k, v in win.items()}, "settings": await get_all_settings(), "userbot_connected": userbot.is_connected()}


@app.post("/api/admin/settings")
async def admin_settings(body: SettingsIn, x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    for k, v in body.model_dump(exclude_none=True).items():
        await set_setting(k, str(v))
    return await get_all_settings()


@app.post("/api/admin/welcome-image")
async def admin_welcome_img(file: UploadFile = File(...), x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    dest = ASSETS_DIR / f"welcome_{Path(file.filename).name}"
    dest.write_bytes(await file.read())
    await set_setting("welcome_image_path", str(dest))
    await set_setting("welcome_image_file_id", "")
    return {"welcome_image_path": str(dest)}


@app.post("/api/admin/channels")
async def admin_add_ch(body: ChannelIn, x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "INSERT OR REPLACE INTO mandatory_channels (chat_id, title, invite_link, is_private, check_join_request, is_active) VALUES (?, ?, ?, ?, ?, 1)",
            (body.chat_id, body.title, body.invite_link, int(body.is_private), int(body.check_join_request)),
        )
        await conn.commit()
    return {"ok": True}


@app.post("/api/admin/broadcast")
async def admin_broadcast(body: BroadcastIn, x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    if not bot:
        return {"sent": 0, "blocked": 0, "failed": 0}
    kb = None
    if body.buttons:
        rows = []
        for row in body.buttons:
            b_row = []
            for b in row:
                kw = {"text": b["text"]}
                if b.get("web_app") and str(b["web_app"]).startswith("https://"):
                    kw["web_app"] = WebAppInfo(url=b["web_app"])
                elif b.get("url"):
                    kw["url"] = b["url"]
                try:
                    b_row.append(InlineKeyboardButton(**kw, style=b["style"]) if b.get("style") else InlineKeyboardButton(**kw))
                except Exception:
                    b_row.append(InlineKeyboardButton(**kw))
            rows.append(b_row)
        kb = InlineKeyboardMarkup(inline_keyboard=rows)
    async with aiosqlite.connect(DB_PATH) as conn:
        uids = [r[0] for r in await (await conn.execute("SELECT tg_id FROM users WHERE is_blocked = 0")).fetchall()]
    sent = blocked = failed = 0
    for uid in uids:
        try:
            await (bot.send_photo(uid, body.photo, caption=body.text, parse_mode="HTML", reply_markup=kb) if body.photo else bot.send_message(uid, body.text, parse_mode="HTML", reply_markup=kb))
            sent += 1
        except TelegramForbiddenError:
            async with aiosqlite.connect(DB_PATH) as conn:
                await conn.execute("UPDATE users SET is_blocked = 1 WHERE tg_id = ?", (uid,))
                await conn.commit()
            blocked += 1
        except Exception:
            failed += 1
        await asyncio.sleep(0.05)
    return {"sent": sent, "blocked": blocked, "failed": failed}


@app.post("/api/admin/users/balance")
async def admin_balance(body: BalanceAdjustIn, x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    adm_id = await require_admin(x_admin_secret, x_tg_init_data)
    u = await find_user(body.identifier)
    if not u:
        raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi")
    if not await adjust_balance(u["tg_id"], body.delta_uzs, reason=body.reason, admin_id=adm_id):
        raise HTTPException(status_code=400, detail="Balans manfiyga tushib ketadi")
    sign = "+" if body.delta_uzs > 0 else ""
    await notify_user(u["tg_id"], f"💳 Balansingiz: <b>{sign}{body.delta_uzs:,} so'm</b>\nSabab: {body.reason}")
    return await find_user(str(u["tg_id"]))


@app.get("/api/admin/partners")
async def admin_partners(x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        return [dict(r) for r in await (await conn.execute("SELECT * FROM partner_apis ORDER BY created_at DESC")).fetchall()]


@app.post("/api/admin/partners/{api_id}")
async def admin_partner_act(api_id: int, body: PartnerActionIn, x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        await conn.execute("UPDATE partner_apis SET status=?, warning_text=?, markup_percent=COALESCE(?, markup_percent) WHERE id=?", (body.status, body.warning_text, body.markup_percent, api_id))
        await conn.commit()
        p = await (await conn.execute("SELECT * FROM partner_apis WHERE id=?", (api_id,))).fetchone()
    if p and body.warning_text:
        await notify_user(p["owner_tg_id"], f"⚠️ <b>PayDrop API xabarnomasi</b> ({p['status']}):\n{body.warning_text}")
    return {"ok": True}


@app.post("/api/admin/product-override")
async def admin_override(
    body: OverrideIn,
    x_admin_secret: str | None = Header(None),
    x_tg_init_data: str | None = Header(None),
    x_paydrop_key: str | None = Header(None),
):
    if not await _check_bridge_key(x_paydrop_key):
        await require_admin(x_admin_secret, x_tg_init_data)
    async with aiosqlite.connect(DB_PATH) as conn:
        if body.fixed_uzs is None and body.markup_percent is None and not body.is_hidden:
            await conn.execute("DELETE FROM product_overrides WHERE sku_id = ?", (body.sku_id,))
        else:
            await conn.execute(
                "INSERT INTO product_overrides (sku_id, markup_percent, fixed_uzs, is_hidden) VALUES (?, ?, ?, ?) "
                "ON CONFLICT(sku_id) DO UPDATE SET markup_percent=excluded.markup_percent, fixed_uzs=excluded.fixed_uzs, is_hidden=excluded.is_hidden",
                (body.sku_id, body.markup_percent, body.fixed_uzs, int(body.is_hidden)),
            )
        await conn.commit()
    await log_admin_action("mini_app_admin", "product_override", body.sku_id, f"fixed={body.fixed_uzs}, pct={body.markup_percent}, hidden={body.is_hidden}")
    await publish_order_event("prices_updated", {"sku_id": body.sku_id, "fixed_uzs": body.fixed_uzs, "is_hidden": body.is_hidden})
    return {"ok": True, "sku_id": body.sku_id}


class GlobalPriceIn(BaseModel):
    mode: str  # "add_uzs" | "add_pct" | "reset"
    value: float = 0


@app.post("/api/admin/global-price")
async def admin_global_price(
    body: GlobalPriceIn,
    x_admin_secret: str | None = Header(None),
    x_tg_init_data: str | None = Header(None),
    x_paydrop_key: str | None = Header(None),
):
    if not await _check_bridge_key(x_paydrop_key):
        await require_admin(x_admin_secret, x_tg_init_data)
    if body.mode == "reset":
        await set_setting("markup_percent", "0")
        await set_setting("fixed_add_uzs", "0")
    elif body.mode == "add_uzs":
        cur_add = int(float(await get_setting("fixed_add_uzs", "0") or 0)) + int(body.value)
        await set_setting("fixed_add_uzs", str(max(0, cur_add)))
    elif body.mode == "add_pct":
        cur_m = round(float(await get_setting("markup_percent", "0") or 0) + float(body.value), 2)
        await set_setting("markup_percent", str(max(0.0, cur_m)))
    else:
        raise HTTPException(status_code=400, detail="mode: add_uzs | add_pct | reset")
    m_now = float(await get_setting("markup_percent", "0") or 0)
    add_now = int(float(await get_setting("fixed_add_uzs", "0") or 0))
    await log_admin_action("mini_app_admin", "global_price", body.mode, f"markup={m_now}%, add={add_now}")
    await publish_order_event("prices_updated", {"markup_percent": m_now, "fixed_add_uzs": add_now})
    return {"ok": True, "markup_percent": m_now, "fixed_add_uzs": add_now}


@app.post("/api/admin/promocodes")
async def admin_promo(body: PromoIn, x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("INSERT OR REPLACE INTO promocodes (code, bonus_uzs, discount_percent, max_uses, used_count, is_active) VALUES (?, ?, ?, ?, 0, 1)", (body.code.strip().upper(), body.bonus_uzs, body.discount_percent, body.max_uses))
        await conn.commit()
    return {"ok": True}


@app.post("/api/admin/admins")
async def admin_add_adm(body: AdminIn, x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    adm_id = await require_admin(x_admin_secret, x_tg_init_data)
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("INSERT OR REPLACE INTO admins (tg_id, username, added_by) VALUES (?, ?, ?)", (body.tg_id, body.username.lstrip("@"), adm_id))
        await conn.commit()
    return {"ok": True}


@app.post("/api/admin/userbot/send-code")
async def admin_ub_code(body: PhoneIn, x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    return {"status": await userbot.send_code(body.phone)}


@app.post("/api/admin/userbot/verify")
async def admin_ub_verify(body: VerifyIn, x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    return {"status": await userbot.verify_code(body.code, body.password), "userbot_connected": userbot.is_connected()}



# ================= ADMIN USERBOT & BANK MESSAGES API + LIVE HTML PANELS =================
class UserbotConfigIn(BaseModel):
    tg_api_id: int | None = None
    tg_api_hash: str | None = None
    card_number: str | None = None
    card_holder: str | None = None
    userbot_watch_chats: str | None = None


@app.get("/api/admin/userbot/status")
async def admin_ub_status(x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    api_id = int(await get_setting("tg_api_id", "0") or 0)
    api_hash = await get_setting("tg_api_hash", "")
    return {
        **userbot.status_dict(),
        "tg_api_id_set": bool(api_id),
        "tg_api_id": api_id,
        "tg_api_hash_set": bool(api_hash),
        "card_number": await get_setting("card_number", ""),
        "card_holder": await get_setting("card_holder", ""),
        "watched_banks": await get_watched_banks(),
        "fx_quota": _fx_quota,
    }


@app.post("/api/admin/userbot/config")
async def admin_ub_config(body: UserbotConfigIn, x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    for k, v in body.model_dump(exclude_none=True).items():
        await set_setting(k, str(v).strip())
    await log_admin_action("html_admin", "userbot_config", "settings", "updated")
    return {"ok": True, "watched_banks": await get_watched_banks()}


@app.get("/api/admin/bank-messages")
async def admin_bank_messages(limit: int = 30, x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute("SELECT * FROM bank_messages ORDER BY id DESC LIMIT ?", (max(1, min(100, limit)),))).fetchall()
    return {"items": [dict(r) for r in rows]}


@app.get("/admin-panel", response_class=HTMLResponse)
async def html_admin_panel_page():
    return """<!DOCTYPE html><html lang="uz"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PayDrop — Jonli API, Userbot & To'lov Paneli</title>
<style>
:root{--bg:#09101f;--card:#121b30;--bdr:#223051;--tx:#e8eefc;--mut:#93a4c7;--acc:#0ea5e9;--ok:#10b981;--err:#ef4444;--warn:#f59e0b}
*{box-sizing:border-box}body{margin:0;padding:18px;background:var(--bg);color:var(--tx);font-family:Inter,system-ui,sans-serif}
.wrap{max-width:960px;margin:0 auto}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(270px,1fr));gap:14px}
.card{background:var(--card);border:1px solid var(--bdr);border-radius:16px;padding:16px;margin-bottom:14px}
h1{font-size:20px;margin:0 0 6px}h2{font-size:15px;margin:0 0 10px;color:#7dd3fc}
.badge{display:inline-flex;align-items:center;gap:6px;padding:5px 10px;border-radius:999px;font-size:12px;font-weight:700}
.ok{background:#064e3b;color:#6ee7b7}.err{background:#7f1d1d;color:#fca5a5}.warn{background:#78350f;color:#fcd34d}
label{display:block;font-size:12px;color:var(--mut);margin:8px 0 4px}
input,textarea{width:100%;padding:9px 11px;border-radius:10px;border:1px solid var(--bdr);background:#0a1224;color:var(--tx);font-size:13px}
textarea{min-height:70px;resize:vertical}
button{background:var(--acc);color:#fff;border:0;border-radius:10px;padding:9px 14px;font-weight:700;cursor:pointer;font-size:13px;margin-top:8px}
button.okb{background:var(--ok)}button.errb{background:var(--err)}button.sec{background:#233152}
.row{display:flex;gap:8px;flex-wrap:wrap;align-items:center}.log{max-height:240px;overflow:auto;font-size:12px;background:#070d1a;border-radius:10px;padding:10px;border:1px solid var(--bdr)}
.item{padding:6px 0;border-bottom:1px solid #1a2642}.item:last-child{border:0}
</style></head><body><div class="wrap">
<div class="card"><div class="row" style="justify-content:space-between"><div><h1>💧 PayDrop — Jonli API & Userbot Paneli</h1><div style="font-size:12px;color:var(--mut)">HTML ichida hammasini boshqaring — Python jonli tasdiqlaydi!</div></div><div id="badges" class="row"><span class="badge warn">Tekshirilmoqda...</span></div></div>
<div class="row" style="margin-top:10px"><input id="sec" type="password" placeholder="Admin Secret (paydrop_admin_secret)" style="max-width:300px"><button onclick="loadAll()">Ulash / Yangilash</button><span id="fxinfo" style="font-size:12px;color:var(--mut)"></span></div></div>
<div class="grid">
<div class="card"><h2>1. API ID / API Hash & Karta</h2>
<label>Telegram API ID</label><input id="api_id" placeholder="my.telegram.org">
<label>Telegram API Hash</label><input id="api_hash" placeholder="my.telegram.org hash">
<label>Karta raqam</label><input id="card_num" placeholder="8600 0000 0000 0000">
<label>Karta egasi</label><input id="card_hol" placeholder="PAYDROP">
<label>10 ta Bank botlar (vergul bilan)</label><textarea id="banks"></textarea>
<button onclick="saveCfg()">Saqlash</button></div>
<div class="card"><h2>2. Admin Akkaunt (Userbot) Ulash</h2>
<div id="ubinfo" style="font-size:12px;color:var(--mut);margin-bottom:8px">Holat yuklanmoqda...</div>
<label>Telefon raqam</label><input id="phone" placeholder="+998901234567"><button onclick="sendCode()">📩 Kod yuborish</button>
<label>Telegram / SMS kod</label><input id="code" placeholder="12345">
<label>2FA parol (kerak bo'lsa)</label><input id="pwd" type="password" placeholder="Ikki bosqichli parol">
<div class="row"><button class="okb" onclick="verifyCode()">✅ Tasdiqlash va Ulash</button><button class="errb" onclick="disc()">🔌 Uzish</button></div>
<div id="ubmsg" style="font-size:12px;margin-top:8px;color:#fcd34d"></div></div></div>
<div class="card"><h2>3. Jonli Bank Xabarlari & To'lov Tasdiqlash (SSE Real-Time)</h2><div id="feed" class="log"><div style="color:var(--mut)">Jonli oqim kutilmoqda...</div></div></div>
</div>
<script>
const H=()=>({'Content-Type':'application/json','X-Admin-Secret':sec.value||'paydrop_admin_secret'});
async function loadPublic(){
  const r=await fetch('/api/payment/status');const d=await r.json();
  badges.innerHTML=`<span class="badge ${d.api_online?'ok':'err'}">API: ${d.api_online?'FAOL':'OFF'}</span>
  <span class="badge ${d.userbot_connected?'ok':'err'}">Userbot: ${d.userbot_connected?'ULANGAN':'ULANMAGAN'}</span>
  <span class="badge ${d.payment_ready?'ok':'err'}">To'lov: ${d.payment_ready?'ISHLAYAPTI':'O\'CHIQ'}</span>`;
  const q=d.fx_quota||{};fxinfo.textContent=`USD: ${d.usd_rate} so'm · FX kvota: ${q.remaining_month??'?'}/${q.limit_month??1000} · Banklar: ${d.watched_banks_count}`;
}
async function loadAll(){
  await loadPublic();
  const r=await fetch('/api/admin/userbot/status',{headers:H()});
  if(!r.ok){ubinfo.textContent='Admin Secret xato!';return;}
  const d=await r.json();
  api_id.value=d.tg_api_id||'';card_num.value=d.card_number||'';card_hol.value=d.card_holder||'';
  banks.value=(d.watched_banks||[]).join(',');
  ubinfo.innerHTML=d.connected?`🟢 <b>Ulangan:</b> ${d.account.phone||d.account.name} (@${d.account.username||'-'})`:'🔴 <b>Ulanmagan</b> — to\'lov hozir o\'chiq';
  const br=await fetch('/api/admin/bank-messages',{headers:H()});
  if(br.ok){const bd=await br.json();feed.innerHTML=(bd.items||[]).map(x=>`<div class="item">${x.status==='matched'?'✅':'ℹ️'} <b>${x.bank_bot}</b> — <b>${Number(x.amount_uzs).toLocaleString()} so'm</b> (Dep #${x.matched_deposit_id||'-'}) <span style="color:#64748b">${x.created_at}</span></div>`).join('')||'<div style="color:#64748b">Hozircha bank xabarlari yo\'q.</div>';}
}
async function saveCfg(){
  const r=await fetch('/api/admin/userbot/config',{method:'POST',headers:H(),body:JSON.stringify({tg_api_id:Number(api_id.value)||0,tg_api_hash:api_hash.value||undefined,card_number:card_num.value,card_holder:card_hol.value,userbot_watch_chats:banks.value})});
  ubmsg.textContent=r.ok?'✅ Saqlandi!':'❌ Xato: '+await r.text();loadAll();
}
async function sendCode(){
  const r=await fetch('/api/admin/userbot/send-code',{method:'POST',headers:H(),body:JSON.stringify({phone:phone.value})});
  const d=await r.json();ubmsg.textContent=r.ok?'📩 '+d.status:'❌ '+(d.detail||'Xato');
}
async function verifyCode(){
  const r=await fetch('/api/admin/userbot/verify',{method:'POST',headers:H(),body:JSON.stringify({code:code.value,password:pwd.value||null})});
  const d=await r.json();ubmsg.textContent=r.ok?(d.status==='2FA_REQUIRED'?'🔐 2FA parolni kiriting va yana Tasdiqlash bosing!':'🟢 Ulandi! To\'lov FAOL!'):'❌ '+(d.detail||'Xato');loadAll();
}
async function disc(){
  await fetch('/api/admin/userbot/disconnect',{method:'POST',headers:H()});ubmsg.textContent='🔌 Userbot uzildi';loadAll();
}
const es=new EventSource('/api/events');
es.onmessage=e=>{try{const p=JSON.parse(e.data);if(p.type==='bank_message'||p.type==='deposit_paid'){const el=document.createElement('div');el.className='item';el.innerHTML=`⚡ <b>${p.type}</b>: ${JSON.stringify(p.data)}`;feed.prepend(el);loadPublic();}}catch(_){}};
sec.value='paydrop_admin_secret';loadAll();setInterval(loadPublic,15000);
</script></body></html>"""


@app.get("/pay", response_class=HTMLResponse)
async def html_live_pay_page():
    return """<!DOCTYPE html><html lang="uz"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>PayDrop — Jonli To'lov</title>
<style>body{margin:0;padding:18px;background:#09101f;color:#e8eefc;font-family:Inter,system-ui,sans-serif}.card{max-width:440px;margin:20px auto;background:#121b30;border:1px solid #223051;border-radius:18px;padding:20px}.b{display:inline-block;padding:6px 12px;border-radius:999px;font-size:12px;font-weight:700}.ok{background:#064e3b;color:#6ee7b7}.err{background:#7f1d1d;color:#fca5a5}input,button{width:100%;padding:12px;border-radius:12px;margin-top:10px;border:1px solid #223051;font-size:14px}input{background:#0a1224;color:#fff}button{background:#0ea5e9;color:#fff;font-weight:700;border:0;cursor:pointer}button:disabled{opacity:.5;cursor:not-allowed}</style>
</head><body><div class="card"><h2>💧 PayDrop — Balans to'ldirish</h2><div id="st">Tekshirilmoqda...</div>
<div id="box" style="display:none"><input id="amt" type="number" placeholder="Summa (masalan: 50000)"><button id="btn" onclick="pay()">To'lov yaratish</button><div id="out" style="margin-top:14px;font-size:14px"></div></div></div>
<script>
async function chk(){const r=await fetch('/api/payment/status');const d=await r.json();
st.innerHTML=d.payment_ready?`<span class="b ok">✅ To'lov FAOL (${d.watched_banks_count} bank ulangan)</span>`:`<span class="b err">⛔ To'lov tizimi ulanmagan (Userbot o'chiq)</span>`;
box.style.display=d.payment_ready?'block':'none';}
async function pay(){const tg=window.Telegram?.WebApp;const r=await fetch('/api/deposit/request',{method:'POST',headers:{'Content-Type':'application/json','X-Tg-Init-Data':tg?.initData||''},body:JSON.stringify({amount_uzs:Number(amt.value)})});
const d=await r.json();if(!r.ok){out.innerHTML='❌ '+(d.detail||'Xato');return;}
out.innerHTML=`💳 Karta: <b>${d.card_number}</b> (${d.card_holder})<br>🎯 Aynan shu summani o'tkazing: <b>${Number(d.exact_amount_uzs).toLocaleString()} so'm</b><br><span id="pst">⏳ Python bank xabarini kutmoqda...</span>`;
const t=setInterval(async()=>{const sr=await fetch('/api/deposit/status/'+d.id);const sd=await sr.json();if(sd.status==='paid'){clearInterval(t);pst.innerHTML='✅ <b>To\'lov Python tomonidan tasdiqlandi!</b>';}},3000);}
chk();setInterval(chk,10000);
</script></body></html>"""
@app.post("/api/admin/userbot/disconnect")
async def admin_ub_disc(x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    await userbot.disconnect(clear_session=True)
    return {"userbot_connected": False}



# ================= 3-PROVIDER SMART FX ENGINE (USD -> RUB & UZS) =================
_fx_cache = {"ts": 0.0, "data": {"RUB": 92.0, "UZS": float(DEFAULT_USD_RATE), "base": "USD"}}
_fx_quota = {
    "limit_month": sum(FX_PROVIDER_LIMITS.values()),
    "remaining_month": sum(FX_PROVIDER_LIMITS.values()),
    "active_provider": "",
    "providers": {},
    "limit_minute": 5,
    "remaining_minute": None,
    "x_cost": None,
    "execution_time_ms": None,
    "last_sync": "",
    "last_status": None,
}


async def _load_fx_usage() -> dict:
    cur_month = datetime.now().strftime("%Y-%m")
    raw = await get_setting("fx_usage_json", "")
    data = {}
    if raw:
        try:
            data = json.loads(raw) or {}
        except Exception:
            data = {}
    if data.get("month") != cur_month:
        data = {
            "month": cur_month,
            "freecurrency": 0,
            "apininjas": 0,
            "exchangerate": 0,
        }
    for k in FX_PROVIDER_LIMITS:
        data[k] = int(data.get(k, 0) or 0)
    return data


async def _save_fx_usage(usage: dict):
    try:
        await set_setting("fx_usage_json", json.dumps(usage, ensure_ascii=False))
    except Exception:
        pass


async def _get_fx_keys() -> dict:
    return {
        "freecurrency": (await get_setting("freecurrency_api_key", FREECURRENCY_API_KEY) or "").strip(),
        "apininjas": (await get_setting("api_ninjas_api_key", API_NINJAS_API_KEY) or "").strip(),
        "exchangerate": (await get_setting("exchangerate_api_key", EXCHANGERATE_API_KEY) or "").strip(),
    }


async def is_fx_connected() -> bool:
    enabled = (await get_setting("fx_enabled", "1") or "0") == "1"
    if not enabled:
        return False
    keys = await _get_fx_keys()
    return any(bool(v) for v in keys.values())


def _pick_fx_provider_order(keys: dict, usage: dict) -> list[str]:
    """Lowest usage-ratio first, skipping providers above 95% monthly cap."""
    candidates = []
    for name, limit in FX_PROVIDER_LIMITS.items():
        if not keys.get(name):
            continue
        used = int(usage.get(name, 0) or 0)
        if used < int(limit * 0.95):
            candidates.append((used / float(limit), name))
    candidates.sort(key=lambda x: x[0])
    return [name for _, name in candidates]


async def _fetch_provider_rates(client: httpx.AsyncClient, name: str, key: str, usage: dict) -> tuple[float | None, float | None, int]:
    """Returns (rub_per_usd, uzs_per_usd, http_status) for a single provider."""
    if name == "exchangerate":
        url = EXCHANGERATE_URL.format(key=key)
        resp = await client.get(url)
        st = resp.status_code
        if st == 200:
            usage["exchangerate"] = int(usage.get("exchangerate", 0)) + 1
            rates = (resp.json() or {}).get("conversion_rates") or {}
            rub = float(rates["RUB"]) if rates.get("RUB") else None
            uzs = float(rates["UZS"]) if rates.get("UZS") else None
            return rub, uzs, st
        return None, None, st

    if name == "apininjas":
        rub = uzs = None
        st = 0
        r_uzs = await client.get(API_NINJAS_URL, params={"have": "USD", "want": "UZS", "amount": 1}, headers={"X-Api-Key": key})
        st = r_uzs.status_code
        if st == 200:
            usage["apininjas"] = int(usage.get("apininjas", 0)) + 1
            val = (r_uzs.json() or {}).get("new_amount")
            if val:
                uzs = float(val)
        r_rub = await client.get(API_NINJAS_URL, params={"have": "USD", "want": "RUB", "amount": 1}, headers={"X-Api-Key": key})
        if r_rub.status_code == 200:
            usage["apininjas"] = int(usage.get("apininjas", 0)) + 1
            val = (r_rub.json() or {}).get("new_amount")
            if val:
                rub = float(val)
            st = 200
        return rub, uzs, st

    if name == "freecurrency":
        resp = await client.get(FREECURRENCY_URL, params={"currencies": "RUB"}, headers={"apikey": key})
        st = resp.status_code
        rub = uzs = None
        if st == 200:
            usage["freecurrency"] = int(usage.get("freecurrency", 0)) + 1
            lim_hdr = resp.headers.get("x-ratelimit-limit-quota-month")
            if lim_hdr and str(lim_hdr).strip().isdigit():
                FX_PROVIDER_LIMITS["freecurrency"] = max(100, int(lim_hdr))
            payload = (resp.json() or {}).get("data") or {}
            if payload.get("RUB"):
                rub = float(payload["RUB"])
        # Official CBU Uzbekistan fallback for UZS (free, no quota)
        try:
            cbu = await client.get("https://cbu.uz/uz/arkhiv-kursov-valyut/json/USD/")
            if cbu.status_code == 200:
                cbu_data = cbu.json()
                if isinstance(cbu_data, list) and cbu_data and cbu_data[0].get("Rate"):
                    uzs = float(cbu_data[0]["Rate"])
        except Exception:
            pass
        return rub, uzs, st

    return None, None, 0


async def fetch_fx_rates(force: bool = False) -> dict:
    import time
    if not await is_fx_connected():
        return {"base": "USD", "disabled": True, "fx_connected": False, "currency_mode": "USD"}
    now = time.time()
    if not force and (now - _fx_cache["ts"] < FX_REFRESH_INTERVAL_SEC) and _fx_cache["ts"] > 0:
        return {**_fx_cache["data"], "cached": True, "fx_connected": True, "currency_mode": "UZS"}

    keys = await _get_fx_keys()
    usage = await _load_fx_usage()
    order = _pick_fx_provider_order(keys, usage)
    rub_val = _fx_cache["data"].get("RUB")
    uzs_val = float(await get_setting("usd_rate", str(DEFAULT_USD_RATE)) or DEFAULT_USD_RATE)
    updated = False
    active = ""
    last_status = None

    try:
        async with httpx.AsyncClient(timeout=12.0) as client:
            for pname in order:
                try:
                    rub, uzs, st = await _fetch_provider_rates(client, pname, keys[pname], usage)
                    last_status = st
                    if rub and 10 <= rub <= 500:
                        rub_val = round(rub, 2)
                        updated = True
                        active = pname
                    if uzs and 8000 <= uzs <= 30000:
                        uzs_val = round(uzs, 0)
                        await set_setting("usd_rate", str(int(uzs_val)))
                        updated = True
                        active = pname
                    if updated and rub and uzs:
                        break
                except Exception:
                    continue
    except Exception:
        pass

    await _save_fx_usage(usage)
    total_limit = sum(FX_PROVIDER_LIMITS.values())
    total_used = sum(int(usage.get(k, 0)) for k in FX_PROVIDER_LIMITS)
    _fx_quota.update({
        "limit_month": total_limit,
        "remaining_month": max(0, total_limit - total_used),
        "active_provider": active or _fx_quota.get("active_provider", ""),
        "last_status": last_status,
        "providers": {
            k: {
                "used": int(usage.get(k, 0)),
                "limit": FX_PROVIDER_LIMITS[k],
                "remaining": max(0, FX_PROVIDER_LIMITS[k] - int(usage.get(k, 0))),
                "connected": bool(keys.get(k)),
            }
            for k in FX_PROVIDER_LIMITS
        },
    })

    if updated:
        ts_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        _fx_cache["ts"] = now
        _fx_cache["data"] = {"base": "USD", "RUB": float(rub_val), "UZS": float(uzs_val)}
        _fx_quota["last_sync"] = ts_str
        await set_setting("fx_last_sync", ts_str)
        return {**_fx_cache["data"], "cached": False, "provider": active, "fx_connected": True, "currency_mode": "UZS"}
    return {**_fx_cache["data"], "cached": True, "fallback": True, "fx_connected": True, "currency_mode": "UZS"}


async def _fx_auto_refresh_loop():
    """Refresh USD -> RUB & UZS automatically every 30 minutes (48 times/day)."""
    while True:
        try:
            await fetch_fx_rates(force=True)
        except Exception:
            pass
        await asyncio.sleep(FX_REFRESH_INTERVAL_SEC)


@app.get("/api/rates")
async def api_rates(refresh: bool = False):
    fx_ok = await is_fx_connected()
    rates = await fetch_fx_rates(force=refresh) if fx_ok else {"base": "USD", "disabled": True}
    usd_uzs = int(await get_setting("usd_rate", str(DEFAULT_USD_RATE)))
    return {
        "fx_connected": fx_ok,
        "currency_mode": "UZS" if fx_ok else "USD",
        "usd_uzs": usd_uzs if fx_ok else 1,
        "raw_usd_uzs": usd_uzs,
        "rates": rates,
        "quota": _fx_quota,
    }


@app.get("/api/admin/analytics")
async def admin_analytics(x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    windows = {"1h": 1, "24h": 24, "7d": 168, "30d": 720, "90d": 2160, "365d": 8760, "all": None}
    summary = {k: await get_stats_window(v) for k, v in windows.items()}
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        cur = await conn.execute(
            """SELECT brand,
                      COUNT(*) AS orders_count,
                      COALESCE(SUM(price_uzs), 0) AS revenue_uzs,
                      COALESCE(SUM(profit_uzs), 0) AS profit_uzs
               FROM orders
               GROUP BY brand
               ORDER BY revenue_uzs DESC"""
        )
        by_brand = [dict(r) for r in await cur.fetchall()]
    return {"summary": summary, "by_brand": by_brand, "fx": await fetch_fx_rates()}



# =====================================================================
# PAYDROP EXTENDED SUITE v2 — ALL 15 BOT FEATURES + ALL 15 API FEATURES
# =====================================================================
EXTENDED_V2_FEATURES_LOADED = True

import csv as _ext_csv
import hmac as _ext_hmac
import hashlib as _ext_hashlib
import io as _ext_io
import platform as _ext_platform
import secrets as _ext_secrets
import smtplib as _ext_smtplib
import time as _ext_time
from collections import defaultdict as _ext_defaultdict, deque as _ext_deque
from email.message import EmailMessage as _ext_EmailMessage
from fastapi import Request as _ext_Request
from fastapi.responses import StreamingResponse as _ext_StreamingResponse, JSONResponse as _ext_JSONResponse
from aiogram.types import (
    InlineQuery as _ext_InlineQuery,
    InlineQueryResultArticle as _ext_InlineQueryResultArticle,
    InputTextMessageContent as _ext_InputTextMessageContent,
    ChatMemberUpdated as _ext_ChatMemberUpdated,
    BufferedInputFile as _ext_BufferedInputFile,
)

# ---- Safe startup & extended DB schema ----
_SSE_SUBSCRIBERS: set[asyncio.Queue] = set()
_RATE_BUCKETS: dict[str, _ext_deque] = _ext_defaultdict(_ext_deque)
_RATE_LIMIT_MAX = 90
_RATE_LIMIT_WINDOW = 60.0
_PENDING_PROOF_ORDERS: dict[int, str] = {}
_LAST_BACKUP_TS: str = "Hali olinmagan"

def get_seasonal_theme(now_dt=None) -> dict:
    dt = now_dt or datetime.now()
    m, d = dt.month, dt.day
    if (m == 12 and d >= 20) or (m == 1 and d <= 10):
        return {"id": "new_year", "name": "Yangi yil", "emoji": "🎄", "accent": "#e11d48", "banner": "Yangi yil muborak! Bayram chegirmalari!"}
    if m == 3 and 15 <= d <= 28:
        return {"id": "navruz", "name": "Navro'z", "emoji": "🌸", "accent": "#10b981", "banner": "Navro'z bayrami muborak!"}
    if (m == 8 and d >= 28) or (m == 9 and d <= 5):
        return {"id": "independence", "name": "Mustaqillik kuni", "emoji": "🇺🇿", "accent": "#0ea5e9", "banner": "Mustaqillik bayrami muborak!"}
    return {"id": "default", "name": "Moviy & Oq", "emoji": "💧", "accent": "#0284c7", "banner": "PayDrop | Donate — Tezkor va ishonchli"}

def detect_user_lang(tg_user) -> str:
    code = (getattr(tg_user, "language_code", None) or "").lower()
    if code.startswith("ru"):
        return "ru"
    if code.startswith("en"):
        return "en"
    return "uz"

def format_price_multi(uzs_amount: int, currency: str = "UZS", fx_data: dict | None = None) -> str:
    amt = int(uzs_amount or 0)
    cur = (currency or "UZS").upper()
    rates = fx_data or {}
    usd_uzs = float(rates.get("usd_uzs") or DEFAULT_USD_RATE or 12900)
    if cur == "USD":
        return f"${amt / usd_uzs:,.2f}"
    if cur == "RUB":
        rub_per_usd = float(rates.get("RUB") or 92.0)
        return f"{(amt / usd_uzs) * rub_per_usd:,.0f} ₽"
    return f"{amt:,} so'm".replace(",", " ")

async def ensure_extended_db():
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.executescript("""
            CREATE TABLE IF NOT EXISTS support_tickets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_id INTEGER NOT NULL,
                username TEXT DEFAULT '',
                status TEXT DEFAULT 'open',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS support_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                ticket_id INTEGER NOT NULL,
                sender TEXT NOT NULL,
                text TEXT NOT NULL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS bot_groups (
                chat_id INTEGER PRIMARY KEY,
                title TEXT DEFAULT '',
                is_active INTEGER DEFAULT 1,
                added_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS abandoned_carts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_id INTEGER NOT NULL,
                brand TEXT NOT NULL,
                sku_label TEXT DEFAULT '',
                price_uzs INTEGER DEFAULT 0,
                reminded INTEGER DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS order_disputes (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_id INTEGER NOT NULL,
                order_id TEXT NOT NULL,
                file_id TEXT NOT NULL,
                note TEXT DEFAULT '',
                status TEXT DEFAULT 'pending',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS shared_wallets (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                owner_tg_id INTEGER NOT NULL,
                name TEXT DEFAULT 'Oilaviy balans',
                balance_uzs INTEGER DEFAULT 0,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS shared_wallet_members (
                wallet_id INTEGER NOT NULL,
                tg_id INTEGER NOT NULL,
                role TEXT DEFAULT 'member',
                PRIMARY KEY (wallet_id, tg_id)
            );
            CREATE TABLE IF NOT EXISTS promo_claims (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                tg_id INTEGER NOT NULL,
                code TEXT NOT NULL,
                ip_addr TEXT DEFAULT '',
                device_hash TEXT DEFAULT '',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS admin_audit_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor TEXT NOT NULL,
                action TEXT NOT NULL,
                target TEXT DEFAULT '',
                details TEXT DEFAULT '',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            CREATE TABLE IF NOT EXISTS gift_transfers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sender_tg_id INTEGER NOT NULL,
                recipient_tg_id INTEGER NOT NULL,
                amount_uzs INTEGER NOT NULL,
                note TEXT DEFAULT '',
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
        """)
        # Safe additive columns on users table
        cur = await conn.execute("PRAGMA table_info(users)")
        cols = {r[1] for r in await cur.fetchall()}
        if "lang" not in cols:
            await conn.execute("ALTER TABLE users ADD COLUMN lang TEXT DEFAULT 'uz'")
        if "currency" not in cols:
            await conn.execute("ALTER TABLE users ADD COLUMN currency TEXT DEFAULT 'UZS'")
        await conn.commit()

async def log_admin_action(actor: str, action: str, target: str = "", details: str = ""):
    try:
        async with aiosqlite.connect(DB_PATH) as conn:
            await conn.execute(
                "INSERT INTO admin_audit_logs (actor, action, target, details) VALUES (?, ?, ?, ?)",
                (str(actor), str(action), str(target), str(details)[:500]),
            )
            await conn.commit()
    except Exception:
        pass

async def publish_order_event(event_type: str, data: dict):
    payload = json.dumps({"type": event_type, "data": data, "ts": datetime.now().isoformat(timespec="seconds")}, ensure_ascii=False)
    dead = []
    for q in list(_SSE_SUBSCRIBERS):
        try:
            q.put_nowait(payload)
        except Exception:
            dead.append(q)
    for q in dead:
        _SSE_SUBSCRIBERS.discard(q)

def verify_webhook_hmac(raw_body: bytes, signature: str | None, secret: str) -> bool:
    if not secret:
        return True
    if not signature:
        return False
    expected = _ext_hmac.new(secret.encode("utf-8"), raw_body, _ext_hashlib.sha256).hexdigest()
    clean_sig = signature.replace("sha256=", "").strip()
    return _ext_hmac.compare_digest(expected.lower(), clean_sig.lower())

async def notify_external_channel(subject: str, message: str):
    # Optional SMTP Email notification configured via settings
    try:
        host = await get_setting("smtp_host", "")
        port = int(await get_setting("smtp_port", "587") or 587)
        user = await get_setting("smtp_user", "")
        pw = await get_setting("smtp_pass", "")
        to_email = await get_setting("alert_email", "")
        if host and user and pw and to_email:
            def _send():
                msg = _ext_EmailMessage()
                msg["Subject"] = subject
                msg["From"] = user
                msg["To"] = to_email
                msg.set_content(message)
                with _ext_smtplib.SMTP(host, port, timeout=10) as s:
                    s.starttls()
                    s.login(user, pw)
                    s.send_message(msg)
            await asyncio.to_thread(_send)
    except Exception:
        pass

def _build_minimal_pdf(lines_list: list[str]) -> bytes:
    """Pure-Python valid single-page PDF generator (no external deps)."""
    esc = lambda s: str(s).encode("latin-1", "replace").decode("latin-1").replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
    y = 780
    content_ops = ["BT", "/F1 14 Tf", f"40 {y} Td", f"(PayDrop - Xaridlar Tarixi) Tj"]
    y -= 26
    content_ops.append("/F1 9 Tf")
    for line in lines_list[:45]:
        content_ops.append(f"0 -14 Td ({esc(line[:95])}) Tj")
    content_ops.append("ET")
    stream = "\n".join(content_ops).encode("latin-1")
    objs = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n",
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 842] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n",
        b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        f"5 0 obj << /Length {len(stream)} >> stream\n".encode("latin-1") + stream + b"\nendstream endobj\n",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for o in objs:
        offsets.append(len(out))
        out.extend(o)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(objs)+1}\n0000000000 65535 f \n".encode("latin-1"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))
    out.extend(f"trailer << /Size {len(objs)+1} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode("latin-1"))
    return bytes(out)

async def send_admin_startup_notice():
    if not bot:
        return
    try:
        db_kb = round(os.path.getsize(DB_PATH) / 1024, 1) if os.path.exists(DB_PATH) else 0.0
        async with aiosqlite.connect(DB_PATH) as conn:
            u_cnt = (await (await conn.execute("SELECT COUNT(*) FROM users")).fetchone())[0]
            o_cnt = (await (await conn.execute("SELECT COUNT(*) FROM orders")).fetchone())[0]
        season = get_seasonal_theme()
        txt = (
            f"✅ <b>Bot ishga tushdi!</b>\n"
            f"🕒 Vaqt: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"🐍 Python: {_ext_platform.python_version()}\n"
            f"🗄 Baza: {db_kb} KB\n"
            f"👥 Foydalanuvchilar: {u_cnt} | 🛒 Buyurtmalar: {o_cnt}\n"
            f"🎨 Tema: {season['emoji']} {season['name']}"
        )
        new_bk = await get_or_create_bridge_key(False)
        txt += f"\n🔒 <b>Eski API kalitlar nofaol qilindi.</b>\n🔑 <b>Yangi HTML API kalit:</b>\n<code>{new_bk}</code>"
        await bot.send_message(ADMIN_ID, txt, parse_mode="HTML")
    except Exception:
        pass

async def _abandoned_cart_loop():
    while True:
        await asyncio.sleep(300)
        if not bot:
            continue
        try:
            async with aiosqlite.connect(DB_PATH) as conn:
                conn.row_factory = aiosqlite.Row
                rows = await (await conn.execute(
                    """SELECT * FROM abandoned_carts
                       WHERE reminded = 0 AND datetime(created_at) <= datetime('now', '-15 minutes')
                       LIMIT 20"""
                )).fetchall()
                for r in rows:
                    try:
                        await bot.send_message(
                            r["tg_id"],
                            f"🛒 Savatingizda tugallanmagan xarid bor!\n"
                            f"🎮 <b>{r['brand']}</b> — {r['sku_label']}\n"
                            f"💰 {int(r['price_uzs']):,} so'm".replace(",", " "),
                            parse_mode="HTML",
                        )
                    except Exception:
                        pass
                    await conn.execute("UPDATE abandoned_carts SET reminded = 1 WHERE id = ?", (r["id"],))
                await conn.commit()
        except Exception:
            pass

# ---- FastAPI Rate-Limiting Middleware ----
@app.middleware("http")
async def paydrop_rate_limit_middleware(request: _ext_Request, call_next):
    if request.url.path.startswith("/api/") and request.url.path != "/api/events":
        ip = request.client.host if request.client else "unknown"
        now = _ext_time.monotonic()
        dq = _RATE_BUCKETS[ip]
        while dq and now - dq[0] > _RATE_LIMIT_WINDOW:
            dq.popleft()
        if len(dq) >= _RATE_LIMIT_MAX:
            return _ext_JSONResponse({"detail": "So'rovlar soni oshib ketdi. Biroz kuting."}, status_code=429)
        dq.append(now)
    return await call_next(request)

# Extended startup (ensure_extended_db, _abandoned_cart_loop, send_admin_startup_notice) runs inside lifespan().

# =====================================================================
# NEW TELEGRAM BOT HANDLERS (15 FEATURES)
# =====================================================================
@dp.message(Command("lang"))
async def cmd_set_lang(message: Message):
    parts = (message.text or "").split()
    if len(parts) < 2 or parts[1].lower() not in ("uz", "ru", "en"):
        auto = detect_user_lang(message.from_user)
        return await message.answer(
            f"🌐 Avtomatik til: <b>{auto.upper()}</b>\nO'zgartirish: <code>/lang uz</code>, <code>/lang ru</code> yoki <code>/lang en</code>",
            parse_mode="HTML",
        )
    lang = parts[1].lower()
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("UPDATE users SET lang = ? WHERE tg_id = ?", (lang, message.from_user.id))
        await conn.commit()
    await message.answer(f"✅ Til yangilandi: <b>{lang.upper()}</b>", parse_mode="HTML")

@dp.message(Command("currency"))
async def cmd_set_currency(message: Message):
    parts = (message.text or "").split()
    fx = await fetch_fx_rates()
    usd_uzs = int(await get_setting("usd_rate", str(DEFAULT_USD_RATE)))
    fx["usd_uzs"] = usd_uzs
    if len(parts) < 2 or parts[1].upper() not in ("UZS", "USD", "RUB"):
        sample = 100000
        return await message.answer(
            f"💱 Valyuta tanlash:\n"
            f"• <code>/currency UZS</code> ({format_price_multi(sample, 'UZS', fx)})\n"
            f"• <code>/currency USD</code> ({format_price_multi(sample, 'USD', fx)})\n"
            f"• <code>/currency RUB</code> ({format_price_multi(sample, 'RUB', fx)})",
            parse_mode="HTML",
        )
    cur = parts[1].upper()
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("UPDATE users SET currency = ? WHERE tg_id = ?", (cur, message.from_user.id))
        await conn.commit()
    await message.answer(f"✅ Asosiy valyuta: <b>{cur}</b>", parse_mode="HTML")

@dp.message(Command("gift"))
async def cmd_gift(message: Message):
    parts = (message.text or "").split(maxsplit=3)
    if len(parts) < 3:
        return await message.answer("🎁 Foydalanish: <code>/gift &lt;tg_id&gt; &lt;summa_uzs&gt; [izoh]</code>", parse_mode="HTML")
    try:
        target_id = int(parts[1])
        amount = int(parts[2])
    except ValueError:
        return await message.answer("❌ tg_id va summa raqam bo'lishi kerak.")
    if amount < 1000 or target_id == message.from_user.id:
        return await message.answer("❌ Summa kamida 1 000 so'm bo'lsin va o'zingizga yubora olmaysiz.")
    note = parts[3] if len(parts) > 3 else ""
    async with aiosqlite.connect(DB_PATH) as conn:
        row = await (await conn.execute("SELECT balance_uzs FROM users WHERE tg_id = ?", (message.from_user.id,))).fetchone()
        if not row or int(row[0] or 0) < amount:
            return await message.answer("❌ Balans yetarli emas.")
        await conn.execute("INSERT OR IGNORE INTO users (tg_id, username, balance_uzs) VALUES (?, '', 0)", (target_id,))
        await conn.execute("UPDATE users SET balance_uzs = balance_uzs - ? WHERE tg_id = ?", (amount, message.from_user.id))
        await conn.execute("UPDATE users SET balance_uzs = balance_uzs + ? WHERE tg_id = ?", (amount, target_id))
        await conn.execute(
            "INSERT INTO gift_transfers (sender_tg_id, recipient_tg_id, amount_uzs, note) VALUES (?, ?, ?, ?)",
            (message.from_user.id, target_id, amount, note),
        )
        await conn.commit()
    await message.answer(f"🎁 <b>{amount:,} so'm</b> muvaffaqiyatli <code>{target_id}</code> ga sovg'a qilindi!".replace(",", " "), parse_mode="HTML")
    if bot:
        try:
            await bot.send_message(target_id, f"🎁 Sizga <code>{message.from_user.id}</code> dan <b>{amount:,} so'm</b> sovg'a keldi! {note}".replace(",", " "), parse_mode="HTML")
        except Exception:
            pass

@dp.message(Command("cancel"))
async def cmd_cancel_order(message: Message):
    parts = (message.text or "").split()
    if len(parts) < 2:
        return await message.answer("↩️ Foydalanish: <code>/cancel &lt;buyurtma_id&gt;</code> (xariddan keyin 2 daqiqa ichida)", parse_mode="HTML")
    order_id = parts[1].strip()
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        row = await (await conn.execute(
            "SELECT * FROM orders WHERE merchant_order_id = ? AND tg_id = ?",
            (order_id, message.from_user.id),
        )).fetchone()
        if not row:
            return await message.answer("❌ Bunday buyurtma topilmadi.")
        if row["status"] in ("cancelled", "refunded"):
            return await message.answer("ℹ️ Bu buyurtma allaqachon bekor qilingan.")
        created_str = row["created_at"]
        try:
            created_dt = datetime.fromisoformat(str(created_str).replace("Z", ""))
            if (datetime.now() - created_dt).total_seconds() > 120:
                return await message.answer("⏳ 2 daqiqalik bekor qilish oynasi tugagan. Muammo bo'lsa: /support")
        except Exception:
            pass
        refund_amt = int(row["price_uzs"] or 0)
        await conn.execute("UPDATE orders SET status = 'cancelled' WHERE merchant_order_id = ?", (row["merchant_order_id"],))
        await conn.execute("UPDATE users SET balance_uzs = balance_uzs + ? WHERE tg_id = ?", (refund_amt, message.from_user.id))
        await conn.commit()
    await log_admin_action(str(message.from_user.id), "self_cancel_refund", order_id, f"refund={refund_amt}")
    await publish_order_event("order_cancelled", {"order_id": order_id, "refund_uzs": refund_amt})
    await message.answer(f"✅ Buyurtma bekor qilindi va <b>{refund_amt:,} so'm</b> balansga qaytarildi!".replace(",", " "), parse_mode="HTML")

@dp.message(Command("faq"))
async def cmd_faq(message: Message):
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="💳 To'lov qancha vaqtda tushadi?", callback_data="faq_pay")],
        [InlineKeyboardButton(text="🎮 Buyurtma qanday yetkaziladi?", callback_data="faq_del")],
        [InlineKeyboardButton(text="↩️ Buyurtmani bekor qilish / qaytarish", callback_data="faq_ref")],
        [InlineKeyboardButton(text="🔌 API kalit qanday olinadi?", callback_data="faq_api")],
    ])
    await message.answer("❓ <b>Tez-tez so'raladigan savollar (FAQ):</b>", reply_markup=kb, parse_mode="HTML")

@dp.callback_query(F.data.startswith("faq_"))
async def cb_faq_answer(call: CallbackQuery):
    answers = {
        "faq_pay": "💳 To'lov tasdiqlangach balans odatda 1–3 daqiqada to'ldiriladi.",
        "faq_del": "🎮 Player ID tekshirilgach buyurtma avtomatik tarzda 5–60 soniyada tushiriladi.",
        "faq_ref": "↩️ Xariddan keyin 2 daqiqa ichida <code>/cancel ID</code> bilan bekor qilishingiz mumkin. Muammo bo'lsa: <code>/support</code>.",
        "faq_api": "🔌 Botda <code>/api</code> buyrug'ini yuborib, shaxsiy <b>PayDrop_</b> API kalitini olasiz.",
    }
    await call.answer()
    await call.message.answer(answers.get(call.data, "Ma'lumot topilmadi."), parse_mode="HTML")

@dp.message(Command("support"))
async def cmd_support(message: Message):
    txt = (message.text or "").replace("/support", "", 1).strip()
    if not txt:
        return await message.answer("💬 Murojaat yuborish: <code>/support Muammoingizni yozing</code>", parse_mode="HTML")
    async with aiosqlite.connect(DB_PATH) as conn:
        cur = await conn.execute(
            "INSERT INTO support_tickets (tg_id, username, status) VALUES (?, ?, 'open')",
            (message.from_user.id, message.from_user.username or ""),
        )
        tid = cur.lastrowid
        await conn.execute("INSERT INTO support_messages (ticket_id, sender, text) VALUES (?, 'user', ?)", (tid, txt))
        await conn.commit()
    await message.answer(f"✅ Murojaatingiz qabul qilindi! Ticket ID: <b>#{tid}</b>", parse_mode="HTML")
    if bot:
        try:
            await bot.send_message(ADMIN_ID, f"🎫 <b>Yangi Ticket #{tid}</b>\n👤 <code>{message.from_user.id}</code>\n💬 {txt}\n\nJavob: <code>/ticket_reply {tid} Javob matni</code>", parse_mode="HTML")
        except Exception:
            pass

@dp.message(Command("ticket_reply"))
async def cmd_ticket_reply(message: Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=2)
    if len(parts) < 3:
        return await message.answer("Javob: <code>/ticket_reply &lt;id&gt; &lt;matn&gt;</code>", parse_mode="HTML")
    tid, reply_txt = int(parts[1]), parts[2]
    async with aiosqlite.connect(DB_PATH) as conn:
        row = await (await conn.execute("SELECT tg_id FROM support_tickets WHERE id = ?", (tid,))).fetchone()
        if not row:
            return await message.answer("❌ Ticket topilmadi.")
        await conn.execute("INSERT INTO support_messages (ticket_id, sender, text) VALUES (?, 'admin', ?)", (tid, reply_txt))
        await conn.execute("UPDATE support_tickets SET status = 'answered' WHERE id = ?", (tid,))
        await conn.commit()
    await log_admin_action(str(ADMIN_ID), "ticket_reply", f"#{tid}", reply_txt)
    if bot:
        await bot.send_message(row[0], f"💬 <b>Ticket #{tid} javobi:</b>\n{reply_txt}", parse_mode="HTML")
    await message.answer(f"✅ Ticket #{tid} ga javob yuborildi.")

@dp.message(Command("proof"))
async def cmd_proof(message: Message):
    parts = (message.text or "").split()
    if len(parts) < 2:
        return await message.answer("📸 Buyurtma raqamini yozing: <code>/proof &lt;order_id&gt;</code> — so'ng skrinshot yuboring.", parse_mode="HTML")
    _PENDING_PROOF_ORDERS[message.from_user.id] = parts[1].strip()
    await message.answer("📸 Endi shu buyurtma bo'yicha skrinshot/dalil rasmini yuboring.")

@dp.message(F.photo)
async def handle_proof_photo(message: Message):
    if _ADMIN_PENDING_INPUT.get(message.from_user.id) == "welcome_photo" and await is_admin(message.from_user.id):
        _ADMIN_PENDING_INPUT.pop(message.from_user.id, None)
        photo = message.photo[-1]
        dest = ASSETS_DIR / "welcome.png"
        try:
            await bot.download(photo, destination=dest)
            await set_setting("welcome_image_path", "assets/welcome.png")
            await set_setting("welcome_image_file_id", photo.file_id)
            await message.answer("✅ <b>/start rasmi saqlandi!</b>", parse_mode="HTML")
            await send_welcome(message.chat.id, message.from_user.id, message.from_user.first_name or "Admin")
        except Exception as exc:
            await message.answer(f"⚠️ Rasmni saqlashda xato: {exc}")
        return
    oid = _PENDING_PROOF_ORDERS.pop(message.from_user.id, None)
    if not oid:
        cap = (message.caption or "").strip()
        if cap.lower().startswith("proof "):
            oid = cap.split(maxsplit=1)[1].strip()
    if not oid:
        return
    fid = message.photo[-1].file_id
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "INSERT INTO order_disputes (tg_id, order_id, file_id, note) VALUES (?, ?, ?, ?)",
            (message.from_user.id, oid, fid, message.caption or ""),
        )
        await conn.commit()
    await message.answer(f"✅ Dalil qabul qilindi (Buyurtma: <code>{oid}</code>). Admin ko'rib chiqadi.", parse_mode="HTML")
    if bot:
        try:
            await bot.send_photo(ADMIN_ID, fid, caption=f"🚨 Dalil | Buyurtma: {oid}\nUser: {message.from_user.id}")
        except Exception:
            pass

@dp.message(Command("my_history_csv"))
async def cmd_my_history_csv(message: Message):
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute("SELECT * FROM orders WHERE tg_id = ? ORDER BY rowid DESC LIMIT 500", (message.from_user.id,))).fetchall()
    buf = _ext_io.StringIO()
    w = _ext_csv.writer(buf)
    w.writerow(["Order ID", "Brand", "SKU", "Player ID", "Price UZS", "Status", "Date"])
    for r in rows:
        fd = json.loads(r["fulfillment_data"] or "{}") if r["fulfillment_data"] else {}
        w.writerow([r["merchant_order_id"], r["brand"], r["sku_id"], fd.get("player_id", ""), r["price_uzs"], r["status"], r["created_at"]])
    data = buf.getvalue().encode("utf-8-sig")
    await message.answer_document(_ext_BufferedInputFile(data, filename="paydrop_xaridlar.csv"), caption="📊 Shaxsiy xaridlar tarixingiz (CSV)")

@dp.message(Command("my_history_pdf"))
async def cmd_my_history_pdf(message: Message):
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute("SELECT * FROM orders WHERE tg_id = ? ORDER BY rowid DESC LIMIT 45", (message.from_user.id,))).fetchall()
    lines_list = [f"User ID: {message.from_user.id} | Jami: {len(rows)} ta buyurtma", "-" * 60]
    for r in rows:
        lines_list.append(f"{r['merchant_order_id']} | {r['brand']} | {r['price_uzs']} UZS | {r['status']} | {str(r['created_at'])[:16]}")
    pdf_bytes = _build_minimal_pdf(lines_list)
    await message.answer_document(_ext_BufferedInputFile(pdf_bytes, filename="paydrop_xaridlar.pdf"), caption="📄 Shaxsiy xaridlar tarixingiz (PDF)")

@dp.message(Command("family_create"))
async def cmd_family_create(message: Message):
    name = (message.text or "").replace("/family_create", "", 1).strip() or "Oilaviy balans"
    async with aiosqlite.connect(DB_PATH) as conn:
        cur = await conn.execute("INSERT INTO shared_wallets (owner_tg_id, name, balance_uzs) VALUES (?, ?, 0)", (message.from_user.id, name))
        wid = cur.lastrowid
        await conn.execute("INSERT OR IGNORE INTO shared_wallet_members (wallet_id, tg_id, role) VALUES (?, ?, 'owner')", (wid, message.from_user.id))
        await conn.commit()
    await message.answer(f"👨‍👩‍👧‍👦 <b>{name}</b> yaratildi! ID: <code>{wid}</code>\nA'zo qo'shish: <code>/family_add {wid} &lt;tg_id&gt;</code>", parse_mode="HTML")

@dp.message(Command("family_add"))
async def cmd_family_add(message: Message):
    parts = (message.text or "").split()
    if len(parts) < 3:
        return await message.answer("Foydalanish: <code>/family_add &lt;wallet_id&gt; &lt;tg_id&gt;</code>", parse_mode="HTML")
    wid, member_id = int(parts[1]), int(parts[2])
    async with aiosqlite.connect(DB_PATH) as conn:
        owner = await (await conn.execute("SELECT owner_tg_id FROM shared_wallets WHERE id = ?", (wid,))).fetchone()
        if not owner or owner[0] != message.from_user.id:
            return await message.answer("❌ Siz bu oilaviy balans egasi emassiz.")
        await conn.execute("INSERT OR IGNORE INTO shared_wallet_members (wallet_id, tg_id, role) VALUES (?, ?, 'member')", (wid, member_id))
        await conn.commit()
    await message.answer(f"✅ <code>{member_id}</code> oilaviy balansga (#{wid}) qo'shildi!", parse_mode="HTML")

@dp.message(Command("family_info"))
async def cmd_family_info(message: Message):
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute(
            """SELECT sw.* FROM shared_wallets sw
               JOIN shared_wallet_members m ON m.wallet_id = sw.id
               WHERE m.tg_id = ?""",
            (message.from_user.id,),
        )).fetchall()
    if not rows:
        return await message.answer("👨‍👩‍👧‍👦 Sizda oilaviy balans yo'q. Yaratish: <code>/family_create</code>", parse_mode="HTML")
    out = "\n".join(f"• #{r['id']} <b>{r['name']}</b> — {int(r['balance_uzs']):,} so'm".replace(",", " ") for r in rows)
    await message.answer(f"👨‍👩‍👧‍👦 <b>Oilaviy balanslaringiz:</b>\n{out}", parse_mode="HTML")

@dp.message(Command("group_promo"))
async def cmd_group_promo(message: Message):
    if not await is_admin(message.from_user.id):
        return
    txt = (message.text or "").replace("/group_promo", "", 1).strip()
    if not txt:
        return await message.answer("Foydalanish: <code>/group_promo Aksiya matni</code>", parse_mode="HTML")
    sent = 0
    async with aiosqlite.connect(DB_PATH) as conn:
        groups = await (await conn.execute("SELECT chat_id FROM bot_groups WHERE is_active = 1")).fetchall()
    for (cid,) in groups:
        try:
            await bot.send_message(cid, f"🔥 <b>PayDrop Aksiya:</b>\n{txt}", parse_mode="HTML")
            sent += 1
        except Exception:
            pass
    await message.answer(f"✅ {sent} ta guruhga yuborildi.")

@dp.message(Command("fraud"))
async def cmd_fraud_check(message: Message):
    if not await is_admin(message.from_user.id):
        return
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute(
            """SELECT ip_addr, COUNT(DISTINCT tg_id) AS accs, GROUP_CONCAT(DISTINCT code) AS codes
               FROM promo_claims
               WHERE ip_addr != ''
               GROUP BY ip_addr
               HAVING accs >= 2
               ORDER BY accs DESC LIMIT 20"""
        )).fetchall()
    if not rows:
        return await message.answer("✅ Shubhali ko'p akkaunt faolligi aniqlanmadi.")
    out = "\n".join(f"• IP <code>{r['ip_addr']}</code>: <b>{r['accs']} akkaunt</b> ({r['codes']})" for r in rows)
    await message.answer(f"🚨 <b>Ko'p akkaunt aniqlangan IP'lar:</b>\n{out}", parse_mode="HTML")

@dp.my_chat_member(F.chat.type.in_({"group", "supergroup"}))
async def on_bot_added_to_group(event: _ext_ChatMemberUpdated):
    if event.chat.type in ("group", "supergroup"):
        is_active = 1 if event.new_chat_member.status in ("member", "administrator") else 0
        async with aiosqlite.connect(DB_PATH) as conn:
            await conn.execute(
                "INSERT INTO bot_groups (chat_id, title, is_active) VALUES (?, ?, ?) "
                "ON CONFLICT(chat_id) DO UPDATE SET title=excluded.title, is_active=excluded.is_active",
                (event.chat.id, event.chat.title or "", is_active),
            )
            await conn.commit()

@dp.inline_query()
async def on_inline_search(query: _ext_InlineQuery):
    q = (query.query or "").strip().lower()
    popular = [
        ("pubg", "PUBG Mobile — UC", "Tezkor UC to'ldirish"),
        ("free fire", "Free Fire — Olmos", "Avtomatik olmos"),
        ("mobile legends", "Mobile Legends — Diamonds", "Tezkor olmos"),
        ("standoff", "Standoff 2 — Gold", "Rasmiy gold"),
        ("roblox", "Roblox — Robux", "Robux sotib olish"),
        ("stars", "Telegram Stars", "Tezkor Telegram Stars"),
    ]
    matched = [x for x in popular if not q or q in x[0] or q in x[1].lower()] or popular[:3]
    results = [
        _ext_InlineQueryResultArticle(
            id=f"pd_{i}",
            title=title,
            description=desc,
            input_message_content=_ext_InputTextMessageContent(
                message_text=f"🎮 <b>{title}</b>\n⚡ {desc}\n👉 PayDrop | Donate orqali tezkor xarid qiling!",
                parse_mode="HTML",
            ),
        )
        for i, (_, title, desc) in enumerate(matched[:10])
    ]
    await query.answer(results, cache_time=30, is_personal=False)

# =====================================================================
# NEW API & /api/v1/ ENDPOINTS (15 FEATURES)
# =====================================================================
@app.get("/api/season")
@app.get("/api/v1/season")
async def api_season():
    return get_seasonal_theme()

@app.get("/api/v1/health")
async def api_v1_health():
    db_bytes = os.path.getsize(DB_PATH) if os.path.exists(DB_PATH) else 0
    return {
        "ok": True,
        "version": "v1",
        "db_size_bytes": db_bytes,
        "db_size_kb": round(db_bytes / 1024, 1),
        "last_backup": _LAST_BACKUP_TS,
        "sse_subscribers": len(_SSE_SUBSCRIBERS),
        "season": get_seasonal_theme(),
        "python": _ext_platform.python_version(),
    }

@app.get("/api/events")
async def api_sse_events():
    q: asyncio.Queue = asyncio.Queue(maxsize=50)
    _SSE_SUBSCRIBERS.add(q)
    async def _stream():
        try:
            yield f"data: {json.dumps({'type': 'connected'})}\n\n"
            while True:
                try:
                    msg = await asyncio.wait_for(q.get(), timeout=25.0)
                    yield f"data: {msg}\n\n"
                except asyncio.TimeoutError:
                    yield ": keepalive\n\n"
        finally:
            _SSE_SUBSCRIBERS.discard(q)
    return _ext_StreamingResponse(_stream(), media_type="text/event-stream")

@app.get("/api/user/history")
@app.get("/api/v1/user/history")
async def api_user_history(
    tg_id: int | None = None,
    limit: int = 20,
    offset: int = 0,
    x_tg_init_data: str | None = Header(None),
):
    limit = max(1, min(limit, 100))
    offset = max(0, offset)
    uid = tg_id
    if x_tg_init_data:
        try:
            uid = verify_tg_init_data(x_tg_init_data)["id"]
        except Exception:
            pass
    if not uid:
        raise HTTPException(status_code=400, detail="tg_id yoki X-Tg-Init-Data kerak")
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        total = (await (await conn.execute("SELECT COUNT(*) FROM orders WHERE tg_id = ?", (uid,))).fetchone())[0]
        rows = await (await conn.execute(
            "SELECT * FROM orders WHERE tg_id = ? ORDER BY rowid DESC LIMIT ? OFFSET ?",
            (uid, limit, offset),
        )).fetchall()
    return {"total": total, "limit": limit, "offset": offset, "items": [dict(r) for r in rows]}

@app.post("/api/cart/save")
@app.post("/api/v1/cart/save")
async def api_save_cart(payload: dict):
    uid = int(payload.get("tg_id") or 0)
    brand = str(payload.get("brand") or "").strip()
    if not uid or not brand:
        raise HTTPException(status_code=400, detail="tg_id va brand kerak")
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "INSERT INTO abandoned_carts (tg_id, brand, sku_label, price_uzs) VALUES (?, ?, ?, ?)",
            (uid, brand, str(payload.get("sku_label") or ""), int(payload.get("price_uzs") or 0)),
        )
        await conn.commit()
    return {"ok": True}

# ---- Admin Pagination, Search, Refund, Exports, Bulk Coupon, CORS, Audit ----
@app.get("/api/admin/orders")
async def api_admin_orders_paginated(
    limit: int = 25,
    offset: int = 0,
    x_admin_secret: str | None = Header(None),
    x_tg_init_data: str | None = Header(None),
):
    await require_admin(x_admin_secret, x_tg_init_data)
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        total = (await (await conn.execute("SELECT COUNT(*) FROM orders")).fetchone())[0]
        rows = await (await conn.execute("SELECT * FROM orders ORDER BY rowid DESC LIMIT ? OFFSET ?", (limit, offset))).fetchall()
    return {"total": total, "limit": limit, "offset": offset, "items": [dict(r) for r in rows]}

@app.get("/api/admin/deposits")
async def api_admin_deposits_paginated(
    limit: int = 25,
    offset: int = 0,
    x_admin_secret: str | None = Header(None),
    x_tg_init_data: str | None = Header(None),
):
    await require_admin(x_admin_secret, x_tg_init_data)
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        total = (await (await conn.execute("SELECT COUNT(*) FROM deposits")).fetchone())[0]
        rows = await (await conn.execute("SELECT * FROM deposits ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset))).fetchall()
    return {"total": total, "limit": limit, "offset": offset, "items": [dict(r) for r in rows]}

@app.get("/api/admin/users")
async def api_admin_users_paginated(
    limit: int = 25,
    offset: int = 0,
    x_admin_secret: str | None = Header(None),
    x_tg_init_data: str | None = Header(None),
):
    await require_admin(x_admin_secret, x_tg_init_data)
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        total = (await (await conn.execute("SELECT COUNT(*) FROM users")).fetchone())[0]
        rows = await (await conn.execute("SELECT * FROM users ORDER BY rowid DESC LIMIT ? OFFSET ?", (limit, offset))).fetchall()
    return {"total": total, "limit": limit, "offset": offset, "items": [dict(r) for r in rows]}

@app.get("/api/admin/search")
async def api_admin_search(
    q: str,
    x_admin_secret: str | None = Header(None),
    x_tg_init_data: str | None = Header(None),
):
    await require_admin(x_admin_secret, x_tg_init_data)
    term = f"%{q.strip()}%"
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        users = [dict(r) for r in await (await conn.execute(
            "SELECT * FROM users WHERE CAST(tg_id AS TEXT) LIKE ? OR username LIKE ? LIMIT 20", (term, term)
        )).fetchall()]
        orders = [dict(r) for r in await (await conn.execute(
            "SELECT * FROM orders WHERE merchant_order_id LIKE ? OR CAST(tg_id AS TEXT) LIKE ? OR fulfillment_data LIKE ? LIMIT 20",
            (term, term, term),
        )).fetchall()]
        promos = [dict(r) for r in await (await conn.execute(
            "SELECT * FROM promocodes WHERE code LIKE ? LIMIT 20", (term,)
        )).fetchall()]
        if await (await conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='coupons'")).fetchone():
            promos.extend([dict(r) for r in await (await conn.execute(
                "SELECT * FROM coupons WHERE code LIKE ? LIMIT 20", (term,)
            )).fetchall()])
    return {"query": q, "users": users, "orders": orders, "promos": promos}

@app.post("/api/admin/refund")
async def api_admin_refund(
    payload: dict,
    x_admin_secret: str | None = Header(None),
    x_tg_init_data: str | None = Header(None),
):
    await require_admin(x_admin_secret, x_tg_init_data)
    order_id = str(payload.get("order_id") or "").strip()
    reason = str(payload.get("reason") or "Admin refund").strip()
    if not order_id:
        raise HTTPException(status_code=400, detail="order_id kerak")
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        row = await (await conn.execute(
            "SELECT * FROM orders WHERE merchant_order_id = ?", (order_id,)
        )).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Buyurtma topilmadi")
        if row["status"] == "refunded":
            raise HTTPException(status_code=400, detail="Allaqachon qaytarilgan")
        amt = int(row["price_uzs"] or 0)
        await conn.execute("UPDATE orders SET status = 'refunded' WHERE merchant_order_id = ?", (row["merchant_order_id"],))
        await conn.execute("UPDATE users SET balance_uzs = balance_uzs + ? WHERE tg_id = ?", (amt, row["tg_id"]))
        await conn.commit()
    await log_admin_action("admin_api", "refund", order_id, f"amount={amt}; reason={reason}")
    await publish_order_event("order_refunded", {"order_id": order_id, "tg_id": row["tg_id"], "amount_uzs": amt})
    if bot:
        try:
            await bot.send_message(row["tg_id"], f"↩️ Buyurtma <code>{order_id}</code> uchun <b>{amt:,} so'm</b> qaytarildi ({reason}).".replace(",", " "), parse_mode="HTML")
        except Exception:
            pass
    return {"ok": True, "order_id": order_id, "refunded_uzs": amt}

@app.get("/api/admin/export/{kind}.csv")
async def api_admin_export_csv(
    kind: str,
    x_admin_secret: str | None = Header(None),
    x_tg_init_data: str | None = Header(None),
):
    await require_admin(x_admin_secret, x_tg_init_data)
    if kind not in ("orders", "users", "deposits"):
        raise HTTPException(status_code=400, detail="kind faqat orders, users yoki deposits")
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute(f"SELECT * FROM {kind} ORDER BY rowid DESC LIMIT 5000")).fetchall()
    buf = _ext_io.StringIO()
    w = _ext_csv.writer(buf)
    if rows:
        w.writerow(rows[0].keys())
        for r in rows:
            w.writerow(list(r))
    return _ext_StreamingResponse(
        iter([buf.getvalue().encode("utf-8-sig")]),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="paydrop_{kind}.csv"'},
    )

@app.post("/api/admin/coupon-bulk")
async def api_admin_coupon_bulk(
    payload: dict,
    x_admin_secret: str | None = Header(None),
    x_tg_init_data: str | None = Header(None),
):
    await require_admin(x_admin_secret, x_tg_init_data)
    count = max(1, min(int(payload.get("count") or 10), 200))
    prefix = str(payload.get("prefix") or "PD").upper()[:8]
    bonus = int(payload.get("bonus_uzs") or 1000)
    max_uses = max(1, int(payload.get("max_uses") or 1))
    codes = []
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS coupons (code TEXT PRIMARY KEY, bonus_uzs INTEGER, max_uses INTEGER, used_count INTEGER DEFAULT 0)"
        )
        for _ in range(count):
            code = f"{prefix}-{_ext_secrets.token_hex(3).upper()}"
            await conn.execute(
                "INSERT OR IGNORE INTO coupons (code, bonus_uzs, max_uses, used_count) VALUES (?, ?, ?, 0)",
                (code, bonus, max_uses),
            )
            codes.append(code)
        await conn.commit()
    await log_admin_action("admin_api", "coupon_bulk", prefix, f"count={count}; bonus={bonus}")
    return {"ok": True, "count": len(codes), "codes": codes}

@app.get("/api/admin/cors")
async def api_admin_get_cors(x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    raw = await get_setting("cors_origins", "*")
    return {"origins": [o.strip() for o in raw.split(",") if o.strip()]}

@app.post("/api/admin/cors")
async def api_admin_set_cors(payload: dict, x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    origins = payload.get("origins") or ["*"]
    val = ",".join(str(o).strip() for o in origins if str(o).strip())
    await set_setting("cors_origins", val)
    await log_admin_action("admin_api", "cors_update", val, "")
    return {"ok": True, "origins": val.split(",")}

@app.get("/api/admin/audit-logs")
async def api_admin_audit_logs(
    limit: int = 50,
    offset: int = 0,
    x_admin_secret: str | None = Header(None),
    x_tg_init_data: str | None = Header(None),
):
    await require_admin(x_admin_secret, x_tg_init_data)
    limit = max(1, min(limit, 200))
    offset = max(0, offset)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        total = (await (await conn.execute("SELECT COUNT(*) FROM admin_audit_logs")).fetchone())[0]
        rows = await (await conn.execute(
            "SELECT * FROM admin_audit_logs ORDER BY id DESC LIMIT ? OFFSET ?", (limit, offset)
        )).fetchall()
    return {"total": total, "limit": limit, "offset": offset, "items": [dict(r) for r in rows]}

@app.post("/api/admin/alerts-config")
async def api_admin_alerts_config(payload: dict, x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    for k in ("smtp_host", "smtp_port", "smtp_user", "smtp_pass", "alert_email"):
        if k in payload:
            await set_setting(k, str(payload[k]))
    await log_admin_action("admin_api", "alerts_config_update", "smtp", "")
    return {"ok": True}

@app.get("/api/admin/openapi.json")
async def api_admin_openapi(x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    return app.openapi()

@app.post("/api/webhooks/yupay/v2")
async def api_webhook_yupay_signed(request: _ext_Request):
    raw_body = await request.body()
    sig = request.headers.get("X-YuPay-Signature") or request.headers.get("X-Signature")
    secret = await get_setting("yupay_webhook_secret", "")
    if not verify_webhook_hmac(raw_body, sig, secret):
        raise HTTPException(status_code=401, detail="HMAC imzo noto'g'ri")
    payload = json.loads(raw_body.decode("utf-8") or "{}")
    await publish_order_event("yupay_webhook", payload)
    await notify_external_channel("PayDrop Webhook", json.dumps(payload, ensure_ascii=False))
    return {"ok": True, "verified": True}




# =====================================================================
# PAYDROP V6 UPGRADE — MORE ADMIN FUNCTIONS, CARD CMD, FX USD/UZS, DEPOSITS
# =====================================================================
@dp.message(Command("card"))
async def cmd_set_card(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        cn = await get_setting("card_number", "")
        ch = await get_setting("card_holder", "")
        return await message.answer(
            f"💳 <b>Joriy karta:</b>\n<code>{html.escape(cn)}</code> ({html.escape(ch)})\n\n"
            "O'zgartirish:\n<code>/card 8600 1234 5678 9012 | ALI VALIYEV</code>",
            parse_mode="HTML",
        )
    raw = parts[1].strip()
    if "|" in raw:
        cn, ch = [x.strip() for x in raw.split("|", 1)]
        await set_setting("card_number", cn)
        await set_setting("card_holder", ch)
    else:
        await set_setting("card_number", raw)
    await log_admin_action(str(message.from_user.id), "set_card", "settings", raw[:60])
    await publish_order_event("card_updated", {"card_number": await get_setting("card_number"), "card_holder": await get_setting("card_holder")})
    await message.answer(
        f"✅ <b>Karta yangilandi!</b>\n💳 <code>{html.escape(await get_setting('card_number'))}</code> ({html.escape(await get_setting('card_holder'))})",
        parse_mode="HTML",
    )


@dp.callback_query(F.data == "adm_yupay_bal")
async def cb_adm_yupay_bal(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    await send_yupay_balance_info(cb.message.chat.id)
    await cb.answer()


@dp.message(Command("yupay_balance"))
async def cmd_yupay_balance(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    await send_yupay_balance_info(message.chat.id)


async def send_yupay_balance_info(chat_id: int):
    try:
        me = await yupay.get_me()
        bal = await yupay.get_balance_usd()
        rate = int(float(await get_setting("usd_rate", str(DEFAULT_USD_RATE))))
        if bal is not None:
            warn = "\n⚠️ <b>OGOHLANTIRISH: API balansi juda kam!</b>" if bal < 2.0 else ""
            txt = (
                f"🏦 <b>YuPay Merchant Balansi</b>\n\n"
                f"💵 USD: <b>${bal:,.2f}</b>\n"
                f"🇺🇿 UZS ekvivalenti: <b>{int(bal * rate):,} so'm</b>\n"
                f"📡 Status: 🟢 Ulangan{warn}"
            )
        else:
            txt = f"🏦 <b>YuPay Merchant Javobi:</b>\n<code>{html.escape(json.dumps(me, ensure_ascii=False)[:600])}</code>"
        await bot.send_message(chat_id, txt, parse_mode="HTML")
    except Exception as exc:
        await bot.send_message(chat_id, f"❌ YuPay balansni olishda xato:\n<code>{html.escape(str(exc)[:300])}</code>", parse_mode="HTML")


@dp.callback_query(F.data == "adm_fx_menu")
async def cb_adm_fx_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    await send_fx_status_msg(cb.message.chat.id)
    await cb.answer()


@dp.message(Command("fx_status"))
async def cmd_fx_status(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    await send_fx_status_msg(message.chat.id)


async def send_fx_status_msg(chat_id: int):
    fx_ok = await is_fx_connected()
    rate = int(float(await get_setting("usd_rate", str(DEFAULT_USD_RATE))))
    rub = float(_fx_cache["data"].get("RUB") or 92.0)
    q = _fx_quota
    provs = q.get("providers") or {}
    prov_lines = []
    for label, key in [("FreecurrencyAPI", "freecurrency"), ("API Ninjas", "apininjas"), ("ExchangeRate-API", "exchangerate")]:
        info = provs.get(key) or {}
        st_icon = "🟢" if info.get("connected") else "⚪"
        prov_lines.append(f"  {st_icon} {label}: <code>{info.get('used', 0)}/{info.get('limit', FX_PROVIDER_LIMITS[key])}</code>")
    prov_txt = "\n".join(prov_lines)
    mode_txt = "UZS & RUB (USD asosiy)" if fx_ok else "USD (FX API o'chiq — hammasi dollarda)"
    txt = (
        f"💱 <b>3-API Smart Valyuta Holati</b>\n\n"
        f"📡 Holat: {'🟢 Ulangan' if fx_ok else '🔴 O‘chiq (USD rejimi)'}\n"
        f"🌐 Rejim: <b>{mode_txt}</b>\n"
        f"💵 1 USD = <b>{rate:,} so'm</b> · <b>{rub:.2f} ₽</b>\n"
        f"🔄 Yangilanish: har <b>30 daqiqa</b> (kuniga ~48 marta)\n"
        f"🎯 Faol provayder: <code>{q.get('active_provider') or 'auto'}</code>\n"
        f"📊 Oylik umumiy kvota: <code>{q.get('remaining_month')}/{q.get('limit_month')}</code>\n"
        f"{prov_txt}\n"
        f"🕒 Oxirgi yangilanish: <code>{q.get('last_sync') or '—'}</code>\n\n"
        f"Buyruqlar: <code>/fx_on</code> · <code>/fx_off</code> · <code>/set_fx_key KEY</code> · <code>/fx_clear_key</code> · <code>/clear_cache</code>"
    )
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [
            _styled_btn("🔑 FX API kalit kiritish", callback_data="adm_fx_set_key_btn", style="primary"),
            _styled_btn("🧪 Konvertorni test qilish", callback_data="adm_fx_test_btn", style="success"),
        ],
        [
            _styled_btn("🟢 FX ON (UZS)", callback_data="adm_fx_toggle_on", style="success"),
            _styled_btn("🔴 FX OFF (USD)", callback_data="adm_fx_toggle_off", style="danger"),
        ],
        [
            _styled_btn("♻️ Keshni yangilash", callback_data="adm_fx", style="primary"),
            _styled_btn("🔙 Admin menyu", callback_data="adm_menu", style="primary"),
        ],
    ])
    await bot.send_message(chat_id, txt, parse_mode="HTML", reply_markup=kb)


@dp.callback_query(F.data == "adm_fx_toggle_on")
async def cb_adm_fx_on(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    await set_setting("fx_enabled", "1")
    await fetch_fx_rates(force=True)
    await publish_order_event("fx_mode_changed", {"fx_connected": await is_fx_connected(), "currency_mode": "UZS" if await is_fx_connected() else "USD"})
    await cb.answer("FX API yoqildi (UZS rejimi)!", show_alert=True)
    await send_fx_status_msg(cb.message.chat.id)


@dp.callback_query(F.data == "adm_fx_toggle_off")
async def cb_adm_fx_off(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    await set_setting("fx_enabled", "0")
    await publish_order_event("fx_mode_changed", {"fx_connected": False, "currency_mode": "USD"})
    await cb.answer("FX API o'chirildi! Ilovada hammasi dollarda ($) ko'rsatiladi.", show_alert=True)
    await send_fx_status_msg(cb.message.chat.id)


@dp.message(Command("fx_on"))
async def cmd_fx_on(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    await set_setting("fx_enabled", "1")
    await fetch_fx_rates(force=True)
    await publish_order_event("fx_mode_changed", {"fx_connected": await is_fx_connected(), "currency_mode": "UZS" if await is_fx_connected() else "USD"})
    await message.answer("🟢 FX API yoqildi! USD → UZS kursi ishlayapti.")


@dp.message(Command("fx_off"))
async def cmd_fx_off(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    await set_setting("fx_enabled", "0")
    await publish_order_event("fx_mode_changed", {"fx_connected": False, "currency_mode": "USD"})
    await message.answer("🔴 FX API o'chirildi! Endi ilovada hamma narxlar <b>dollarda ($)</b> ko'rsatiladi.", parse_mode="HTML")


@dp.message(Command("fx_clear_key"))
async def cmd_fx_clear_key(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    await set_setting("freecurrency_api_key", "")
    await set_setting("fx_enabled", "0")
    await publish_order_event("fx_mode_changed", {"fx_connected": False, "currency_mode": "USD"})
    await message.answer("🗑 FreecurrencyAPI kaliti o'chirildi. Ilova to'liq USD ($) rejimiga o'tdi.")


@dp.message(Command("clear_cache"))
async def cmd_clear_cache(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    _fx_cache["ts"] = 0.0
    if await is_fx_connected():
        await fetch_fx_rates(force=True)
    await message.answer("♻️ Kesh tozalandi va kurslar yangilandi!")


@dp.message(Command("promo_list"))
async def cmd_promo_list(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute("SELECT * FROM promocodes ORDER BY created_at DESC LIMIT 30")).fetchall()
    if not rows:
        return await message.answer("Promokodlar yo'q. Yaratish: <code>/promo CODE 5000 100</code>", parse_mode="HTML")
    lines = []
    for r in rows:
        st = "🟢" if r["is_active"] else "🔴"
        lines.append(f"{st} <code>{r['code']}</code> · {int(r['bonus_uzs']):,} so'm ({r['used_count']}/{r['max_uses']})")
    await message.answer("🎁 <b>Barcha promokodlar:</b>\n" + "\n".join(lines) + "\n\n<code>/promo_toggle CODE</code> · <code>/delpromo CODE</code>", parse_mode="HTML")


@dp.message(Command("promo_toggle"))
async def cmd_promo_toggle(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split()
    if len(parts) < 2:
        return await message.answer("Misol: <code>/promo_toggle CODE</code>", parse_mode="HTML")
    code = parts[1].strip().upper()
    async with aiosqlite.connect(DB_PATH) as conn:
        row = await (await conn.execute("SELECT is_active FROM promocodes WHERE code = ?", (code,))).fetchone()
        if not row:
            return await message.answer("❌ Promokod topilmadi.")
        new_st = 0 if row[0] else 1
        await conn.execute("UPDATE promocodes SET is_active = ? WHERE code = ?", (new_st, code))
        await conn.commit()
    await message.answer(f"{'🟢 Yoqildi' if new_st else '🔴 O‘chirildi'}: <code>{code}</code>", parse_mode="HTML")


@dp.message(Command("deposits_pending"))
async def cmd_deposits_pending(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    await send_pending_deposits(message.chat.id)


@dp.callback_query(F.data == "adm_deps_pending")
async def cb_adm_deps_pending(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    await send_pending_deposits(cb.message.chat.id)
    await cb.answer()


async def send_pending_deposits(chat_id: int):
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute("SELECT * FROM deposits WHERE status = 'pending' ORDER BY id DESC LIMIT 10")).fetchall()
    if not rows:
        return await bot.send_message(chat_id, "✅ Kutilayotgan to'lovlar yo'q.")
    for r in rows:
        kb = InlineKeyboardMarkup(inline_keyboard=[[
            _styled_btn("✅ Tasdiqlash", callback_data=f"adm_dep_ok_{r['id']}", style="success"),
            _styled_btn("❌ Rad etish", callback_data=f"adm_dep_no_{r['id']}", style="danger"),
        ]])
        await bot.send_message(
            chat_id,
            f"⏳ <b>To'lov #{r['id']}</b>\n👤 User: <code>{r['tg_id']}</code>\n💰 Aniq summa: <b>{int(r['exact_amount_uzs']):,} so'm</b>\n🕒 {r['created_at']}",
            parse_mode="HTML",
            reply_markup=kb,
        )


@dp.callback_query(F.data.startswith("adm_dep_ok_"))
async def cb_adm_dep_ok(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    dep_id = int(cb.data.removeprefix("adm_dep_ok_"))
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        dep = await (await conn.execute("SELECT * FROM deposits WHERE id = ? AND status = 'pending'", (dep_id,))).fetchone()
        if not dep:
            return await cb.answer("Allaqachon ko'rilgan!", show_alert=True)
        await conn.execute("UPDATE deposits SET status = 'paid', bank_bot = 'admin_manual', confirmed_at = CURRENT_TIMESTAMP WHERE id = ?", (dep_id,))
        await conn.commit()
    await adjust_balance(dep["tg_id"], int(dep["exact_amount_uzs"]), reason=f"manual_deposit:{dep_id}", admin_id=cb.from_user.id)
    await publish_order_event("deposit_paid", {"deposit_id": dep_id, "tg_id": dep["tg_id"], "amount_uzs": int(dep["exact_amount_uzs"]), "bank_bot": "admin_manual"})
    await notify_user(dep["tg_id"], f"✅ <b>To'lovingiz (#{dep_id}) admin tomonidan tasdiqlandi!</b>\n💰 +{int(dep['exact_amount_uzs']):,} so'm")
    await cb.message.edit_text(f"✅ To'lov #{dep_id} tasdiqlandi (+{int(dep['exact_amount_uzs']):,} so'm).")
    await cb.answer("Tasdiqlandi!")


@dp.callback_query(F.data.startswith("adm_dep_no_"))
async def cb_adm_dep_no(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    dep_id = int(cb.data.removeprefix("adm_dep_no_"))
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute("UPDATE deposits SET status = 'rejected' WHERE id = ? AND status = 'pending'", (dep_id,))
        await conn.commit()
    await cb.message.edit_text(f"❌ To'lov #{dep_id} rad etildi.")
    await cb.answer("Rad etildi!")


@dp.callback_query(F.data == "adm_tickets_menu")
async def cb_adm_tickets_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        tks = await (await conn.execute("SELECT * FROM support_tickets WHERE status = 'open' ORDER BY id DESC LIMIT 10")).fetchall()
        dsp = await (await conn.execute("SELECT * FROM order_disputes WHERE status = 'pending' ORDER BY id DESC LIMIT 10")).fetchall()
    t_lines = [f"• #{t['id']} | @{t['username'] or t['tg_id']} | <code>/ticket_reply {t['id']} ...</code>" for t in tks] or ["Ochiq ticketlar yo'q."]
    d_lines = [f"• #{d['id']} | Buyurtma: <code>{d['order_id']}</code> | User: {d['tg_id']}" for d in dsp] or ["Dalillar yo'q."]
    await cb.message.answer(
        f"🎫 <b>Ochiq ticketlar ({len(tks)}):</b>\n" + "\n".join(t_lines) +
        f"\n\n🚨 <b>Kutilayotgan dalillar ({len(dsp)}):</b>\n" + "\n".join(d_lines),
        parse_mode="HTML",
    )
    await cb.answer()


@dp.message(Command("tickets"))
async def cmd_tickets_list(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        tks = await (await conn.execute("SELECT * FROM support_tickets WHERE status = 'open' ORDER BY id DESC LIMIT 15")).fetchall()
    t_lines = [f"• #{t['id']} | @{t['username'] or t['tg_id']} | <code>/ticket_reply {t['id']} javob</code>" for t in tks] or ["Ochiq ticketlar yo'q."]
    await message.answer("🎫 <b>Ochiq ticketlar:</b>\n" + "\n".join(t_lines), parse_mode="HTML")


@dp.message(Command("settings_dump"))
async def cmd_settings_dump(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    s = await get_all_settings()
    safe_keys = ("usd_rate", "markup_percent", "fixed_add_uzs", "fx_enabled", "fx_last_sync", "card_number", "card_holder", "maintenance_mode", "shop_url", "support_url", "top6_mode")
    lines = [f"• <b>{k}:</b> <code>{html.escape(str(s.get(k, '')))}</code>" for k in safe_keys]
    await message.answer("⚙️ <b>Joriy sozlamalar:</b>\n" + "\n".join(lines), parse_mode="HTML")


@app.post("/api/deposit/cancel/{dep_id}")
async def api_deposit_cancel(dep_id: int):
    async with aiosqlite.connect(DB_PATH) as conn:
        cur = await conn.execute("UPDATE deposits SET status = 'cancelled' WHERE id = ? AND status = 'pending'", (dep_id,))
        await conn.commit()
    if cur.rowcount == 0:
        raise HTTPException(status_code=404, detail="Kutilayotgan to'lov topilmadi")
    return {"ok": True, "id": dep_id, "status": "cancelled"}


@app.get("/api/admin/deposits/pending")
async def api_admin_deps_pending(x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = await (await conn.execute("SELECT * FROM deposits WHERE status = 'pending' ORDER BY id DESC LIMIT 50")).fetchall()
    return {"items": [dict(r) for r in rows]}




# =====================================================================
# CURRENCY CONVERTER API + INTERACTIVE FX KEY MANAGER + HOSTING READY
# =====================================================================
SUPPORTED_CURRENCIES = ("USD", "UZS", "RUB", "EUR", "GBP", "KZT", "TRY")


def convert_currency_amount(amount: float, from_cur: str, to_cur: str, rates: dict | None, usd_uzs: float) -> dict:
    """Convert any amount between USD, UZS, RUB, EUR, GBP, KZT, TRY using live FX rates."""
    fc = (from_cur or "USD").strip().upper()
    tc = (to_cur or "UZS").strip().upper()
    amt = float(amount)
    if amt < 0:
        raise ValueError("Summa manfiy bo'lishi mumkin emas")
    if fc not in SUPPORTED_CURRENCIES or tc not in SUPPORTED_CURRENCIES:
        raise ValueError(f"Qo'llab-quvvatlanadigan valyutalar: {', '.join(SUPPORTED_CURRENCIES)}")
    r = rates or {}
    # Express everything as units per 1 USD
    per_usd = {
        "USD": 1.0,
        "UZS": float(usd_uzs or DEFAULT_USD_RATE),
        "EUR": float(r.get("EUR") or 0.92),
        "RUB": float(r.get("RUB") or 92.0),
        "GBP": float(r.get("GBP") or 0.79),
        "KZT": float(r.get("KZT") or 495.0),
        "TRY": float(r.get("TRY") or 34.5),
    }
    usd_val = amt / per_usd[fc]
    out_val = usd_val * per_usd[tc]
    unit_rate = per_usd[tc] / per_usd[fc]
    decimals = 0 if tc in ("UZS", "KZT") else 2
    return {
        "amount": amt,
        "from": fc,
        "to": tc,
        "result": round(out_val, decimals),
        "rate": round(unit_rate, 6),
        "usd_equivalent": round(usd_val, 4),
        "formatted": f"{round(out_val, decimals):,.{decimals}f} {tc}".replace(",", " "),
    }


@app.get("/")
async def hosting_root():
    return {
        "ok": True,
        "service": "PayDrop | Donate Bot & API",
        "version": "v7-hosting-full",
        "uptime_sec": int(_time.time() - _BOOT_TS),
        "endpoints": {
            "health": "/api/health",
            "healthz": "/healthz",
            "catalog": "/api/catalog",
            "convert": "/api/convert?amount=10&from=USD&to=UZS",
            "rates": "/api/rates",
            "admin_panel": "/admin-panel",
            "pay_page": "/pay",
            "partner_docs": "/partner-docs",
        },
    }


@app.get("/healthz")
async def hosting_healthz():
    return {"status": "ok", "uptime_sec": int(_time.time() - _BOOT_TS)}


@app.get("/api/convert")
@app.get("/api/v1/convert")
async def api_convert(amount: float = 1.0, from_cur: str = "USD", to_cur: str = "UZS", request: Request = None):
    # Support both ?from=USD&to=UZS and ?from_cur=USD&to_cur=UZS
    if request is not None:
        qp = request.query_params
        from_cur = qp.get("from", from_cur)
        to_cur = qp.get("to", to_cur)
    fx_ok = await is_fx_connected()
    rates = await fetch_fx_rates(force=False) if fx_ok else _fx_cache["data"]
    usd_uzs = float(await get_setting("usd_rate", str(DEFAULT_USD_RATE)))
    try:
        conv = convert_currency_amount(amount, from_cur, to_cur, rates, usd_uzs)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return {
        "ok": True,
        **conv,
        "fx_connected": fx_ok,
        "usd_uzs": int(usd_uzs),
        "last_sync": _fx_quota.get("last_sync") or await get_setting("fx_last_sync", ""),
    }


class FxKeyIn(BaseModel):
    api_key: str
    enabled: bool = True


@app.post("/api/admin/fx-key")
async def api_admin_set_fx_key(body: FxKeyIn, x_admin_secret: str | None = Header(None), x_tg_init_data: str | None = Header(None)):
    await require_admin(x_admin_secret, x_tg_init_data)
    clean_key = (body.api_key or "").strip()
    if len(clean_key) < 12 or " " in clean_key:
        raise HTTPException(status_code=400, detail="FreecurrencyAPI kaliti noto'g'ri")
    await set_setting("freecurrency_api_key", clean_key)
    await set_setting("fx_enabled", "1" if body.enabled else "0")
    _fx_cache["ts"] = 0.0
    rates = await fetch_fx_rates(force=True) if body.enabled else {"base": "USD", "disabled": True}
    await log_admin_action("admin_api", "set_fx_key", "settings", f"http={_fx_quota.get('last_status')}")
    await publish_order_event("fx_mode_changed", {"fx_connected": body.enabled, "currency_mode": "UZS" if body.enabled else "USD"})
    return {
        "ok": True,
        "fx_connected": await is_fx_connected(),
        "http_status": _fx_quota.get("last_status"),
        "quota": _fx_quota,
        "usd_uzs": int(float(await get_setting("usd_rate", str(DEFAULT_USD_RATE)))),
        "sample_rates": {k: rates.get(k) for k in ("EUR", "RUB", "GBP", "KZT", "TRY") if k in rates},
    }


@dp.callback_query(F.data == "adm_fx_set_key_btn")
async def cb_adm_fx_set_key_btn(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    _ADMIN_PENDING_INPUT[cb.from_user.id] = "fx_api_key"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm_cancel_input")]])
    await cb.message.answer(
        "🔑 <b>FreecurrencyAPI kalitingizni yuboring</b> (<code>fca_live_...</code>)\n\n"
        "Kalit <code>apikey</code> HTTP sarlavhasi orqali tekshiriladi va darhol ulanadi.\n"
        "<i>Bekor qilish uchun /bekor yozing.</i>",
        parse_mode="HTML",
        reply_markup=kb,
    )
    await cb.answer()


@dp.callback_query(F.data == "adm_fx_test_btn")
async def cb_adm_fx_test_btn(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    fx_ok = await is_fx_connected()
    rates = await fetch_fx_rates(force=True) if fx_ok else _fx_cache["data"]
    usd_uzs = float(await get_setting("usd_rate", str(DEFAULT_USD_RATE)))
    c1 = convert_currency_amount(1, "USD", "UZS", rates, usd_uzs)
    c2 = convert_currency_amount(100000, "UZS", "USD", rates, usd_uzs)
    c3 = convert_currency_amount(100, "RUB", "UZS", rates, usd_uzs)
    await cb.message.answer(
        f"🧪 <b>Konvertor Jonli Testi</b> ({'🟢 FX API FAOL' if fx_ok else '⚠️ Zaxira kurs'})\n\n"
        f"• 1 USD = <b>{c1['formatted']}</b>\n"
        f"• 100 000 UZS = <b>{c2['formatted']}</b>\n"
        f"• 100 RUB = <b>{c3['formatted']}</b>\n\n"
        f"📊 Oylik kvota: <code>{_fx_quota.get('remaining_month')}/{_fx_quota.get('limit_month')}</code>",
        parse_mode="HTML",
    )
    await cb.answer("Test bajarildi!")


@dp.message(Command("convert"))
async def cmd_convert(message: types.Message):
    parts = (message.text or "").split()
    if len(parts) < 4:
        kb = InlineKeyboardMarkup(inline_keyboard=[
            [
                _styled_btn("1 USD → UZS", callback_data="conv_q_1_USD_UZS", style="primary"),
                _styled_btn("10 USD → UZS", callback_data="conv_q_10_USD_UZS", style="primary"),
            ],
            [
                _styled_btn("100 000 UZS → USD", callback_data="conv_q_100000_UZS_USD", style="success"),
                _styled_btn("500 RUB → UZS", callback_data="conv_q_500_RUB_UZS", style="success"),
            ],
        ])
        return await message.answer(
            "💱 <b>Valyuta Konvertori</b>\n"
            "Foydalanish: <code>/convert 10 USD UZS</code>\n"
            f"Valyutalar: <code>{', '.join(SUPPORTED_CURRENCIES)}</code>",
            parse_mode="HTML",
            reply_markup=kb,
        )
    try:
        amt = float(parts[1].replace(",", "."))
        fc, tc = parts[2].upper(), parts[3].upper()
        fx_ok = await is_fx_connected()
        rates = await fetch_fx_rates(force=False) if fx_ok else _fx_cache["data"]
        usd_uzs = float(await get_setting("usd_rate", str(DEFAULT_USD_RATE)))
        res = convert_currency_amount(amt, fc, tc, rates, usd_uzs)
        await message.answer(
            f"💱 <b>{amt:g} {fc}</b> = <b>{res['formatted']}</b>\n"
            f"📈 Kurs: 1 {fc} = {res['rate']} {tc}\n"
            f"💵 USD ekvivalenti: ${res['usd_equivalent']:,.2f}",
            parse_mode="HTML",
        )
    except Exception as exc:
        await message.answer(f"❌ {html.escape(str(exc))}")


@dp.callback_query(F.data.startswith("conv_q_"))
async def cb_conv_quick(cb: types.CallbackQuery):
    _, _, amt_s, fc, tc = cb.data.split("_")
    fx_ok = await is_fx_connected()
    rates = await fetch_fx_rates(force=False) if fx_ok else _fx_cache["data"]
    usd_uzs = float(await get_setting("usd_rate", str(DEFAULT_USD_RATE)))
    res = convert_currency_amount(float(amt_s), fc, tc, rates, usd_uzs)
    await cb.message.answer(f"💱 <b>{float(amt_s):g} {fc}</b> = <b>{res['formatted']}</b>\n📈 1 {fc} = {res['rate']} {tc}", parse_mode="HTML")
    await cb.answer()




# =====================================================================
# IN-BOT ADMIN MANAGEMENT (ADD / LIST / REMOVE ADMINS)
# =====================================================================
async def _resolve_target_user_id(identifier: str) -> tuple[int | None, str]:
    clean = (identifier or "").strip()
    if clean.lstrip("-").isdigit():
        tid = int(clean)
        u = await find_user(str(tid))
        return tid, (u.get("username", "") if u else "")
    u = await find_user(clean)
    if u:
        return int(u["tg_id"]), u.get("username", "")
    return None, ""


async def _add_admin_by_identifier(identifier: str, added_by: int) -> tuple[str, bool]:
    tid, uname = await _resolve_target_user_id(identifier)
    if not tid:
        return (
            "❌ Foydalanuvchi topilmadi.\n"
            "• Raqamli <b>Telegram ID</b> yuboring (masalan: <code>123456789</code>), yoki\n"
            "• U avval botga <code>/start</code> bosgan bo'lsa <code>@username</code> yuboring.",
            False,
        )
    if await is_admin(tid):
        return (f"ℹ️ <code>{tid}</code> allaqachon admin ro'yxatida!", False)
    clean_un = (uname or "").lstrip("@")
    async with aiosqlite.connect(DB_PATH) as conn:
        await conn.execute(
            "INSERT OR REPLACE INTO admins (tg_id, username, added_by) VALUES (?, ?, ?)",
            (tid, clean_un, added_by),
        )
        await conn.commit()
    await log_admin_action(str(added_by), "add_admin", str(tid), f"@{clean_un}" if clean_un else "")
    await notify_user(
        tid,
        "👑 <b>Siz PayDrop botiga Admin qilib qo'shildingiz!</b>\n"
        "Admin panelni ochish uchun: <code>/admin</code>",
    )
    label = f"@{html.escape(clean_un)} (<code>{tid}</code>)" if clean_un else f"<code>{tid}</code>"
    return (f"✅ Yangi admin qo'shildi: {label}", True)


async def _remove_admin_by_identifier(identifier: str, removed_by: int) -> tuple[str, bool]:
    tid, _ = await _resolve_target_user_id(identifier)
    if not tid:
        return ("❌ Admin topilmadi. Telegram ID yoki @username kiriting.", False)
    if tid in ADMIN_IDS:
        return ("⛔ Asosiy egasini (SUPER ADMIN) o'chirib bo'lmaydi!", False)
    async with aiosqlite.connect(DB_PATH) as conn:
        cur = await conn.execute("DELETE FROM admins WHERE tg_id = ?", (tid,))
        await conn.commit()
    if cur.rowcount == 0:
        return (f"ℹ️ <code>{tid}</code> admin ro'yxatida emas.", False)
    await log_admin_action(str(removed_by), "del_admin", str(tid), "")
    await notify_user(tid, "ℹ️ Siz PayDrop bot adminlari ro'yxatidan chiqarildingiz.")
    return (f"🗑 Admin o'chirildi: <code>{tid}</code>", True)


async def _send_admins_menu(chat_id: int):
    async with aiosqlite.connect(DB_PATH) as conn:
        conn.row_factory = aiosqlite.Row
        rows = [dict(r) for r in await (await conn.execute("SELECT * FROM admins ORDER BY created_at ASC")).fetchall()]
    lines = []
    kb_rows = []
    seen = set()
    for owner_id in sorted(ADMIN_IDS):
        seen.add(owner_id)
        lines.append(f"• 👑 <code>{owner_id}</code> <i>(Asosiy admin)</i>")
    for r in rows:
        tid = int(r["tg_id"])
        if tid in seen:
            continue
        seen.add(tid)
        un = f" @{html.escape(r['username'])}" if r.get("username") else ""
        lines.append(f"• 🛡 <code>{tid}</code>{un}")
        kb_rows.append([
            _styled_btn(f"🗑 O'chirish: {r.get('username') or tid}", callback_data=f"adm_deladm_{tid}", style="danger")
        ])
    kb_rows.append([
        _styled_btn("➕ Admin qo'shish", callback_data="adm_addadm_btn", style="success"),
        _styled_btn("🔙 Admin menyu", callback_data="adm_menu", style="primary"),
    ])
    body = "\n".join(lines) if lines else "Adminlar yo'q."
    await bot.send_message(
        chat_id,
        f"👑 <b>Bot Adminlari ({len(seen)} ta)</b>\n\n{body}\n\n"
        "<b>Buyruqlar:</b>\n"
        "• <code>/addadmin 123456789</code> (yoki <code>@username</code>)\n"
        "• <code>/deladmin 123456789</code>\n"
        "• <code>/admins</code>",
        parse_mode="HTML",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=kb_rows),
    )


@dp.callback_query(F.data == "adm_admins_menu")
async def cb_adm_admins_menu(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    await _send_admins_menu(cb.message.chat.id)
    await cb.answer()


@dp.callback_query(F.data == "adm_addadm_btn")
async def cb_adm_addadm_btn(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    _ADMIN_PENDING_INPUT[cb.from_user.id] = "add_admin"
    kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="❌ Bekor qilish", callback_data="adm_cancel_input")]])
    await cb.message.answer(
        "➕ <b>Yangi adminning Telegram ID raqamini</b> (masalan: <code>123456789</code>) yoki botga start bosgan bo'lsa <code>@username</code> ini yuboring:\n\n"
        "<i>Bekor qilish uchun /bekor yozing.</i>",
        parse_mode="HTML",
        reply_markup=kb,
    )
    await cb.answer()


@dp.callback_query(F.data.startswith("adm_deladm_"))
async def cb_adm_deladm(cb: types.CallbackQuery):
    if not await is_admin(cb.from_user.id):
        return await cb.answer("Ruxsat yo'q", show_alert=True)
    tid = cb.data.removeprefix("adm_deladm_")
    msg, ok = await _remove_admin_by_identifier(tid, cb.from_user.id)
    await cb.answer("O'chirildi!" if ok else "Xato", show_alert=not ok)
    await cb.message.answer(msg, parse_mode="HTML")
    if ok:
        await _send_admins_menu(cb.message.chat.id)


@dp.message(Command("admins"))
async def cmd_admins_list(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    await _send_admins_menu(message.chat.id)


@dp.message(Command("addadmin"))
async def cmd_add_admin(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        return await message.answer("Misol: <code>/addadmin 123456789</code> yoki <code>/addadmin @username</code>", parse_mode="HTML")
    msg, _ = await _add_admin_by_identifier(parts[1], message.from_user.id)
    await message.answer(msg, parse_mode="HTML")


@dp.message(Command("deladmin"))
async def cmd_del_admin(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) < 2:
        return await message.answer("Misol: <code>/deladmin 123456789</code> yoki <code>/deladmin @username</code>", parse_mode="HTML")
    msg, _ = await _remove_admin_by_identifier(parts[1], message.from_user.id)
    await message.answer(msg, parse_mode="HTML")




# =====================================================================
# PERSISTENT DATABASE PROTECTION: AUTO-BACKUP (6H) + /backup + /restore
# =====================================================================
def _is_sqlite_file(path: Path) -> bool:
    try:
        with open(path, "rb") as f:
            return f.read(16) == b"SQLite format 3\x00"
    except Exception:
        return False


def _create_clean_db_snapshot() -> Path:
    """Create a consistent SQLite snapshot (safe with WAL mode)."""
    import sqlite3
    snap = DATA_DIR / "paydrop_backup.db"
    src = sqlite3.connect(DB_PATH)
    dst = sqlite3.connect(str(snap))
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()
    return snap


async def _send_db_backup_to_admin(label: str = "⏰ Avtomatik zaxira nusxa"):
    global _LAST_BACKUP_TS
    if not bot or not os.path.exists(DB_PATH):
        return False
    try:
        snap = await asyncio.to_thread(_create_clean_db_snapshot)
        kb = round(os.path.getsize(snap) / 1024, 1)
        ts = datetime.now().strftime("%Y-%m-%d_%H-%M")
        _LAST_BACKUP_TS = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        await bot.send_document(
            ADMIN_ID,
            FSInputFile(snap, filename=f"paydrop_backup_{ts}.db"),
            caption=(
                f"💾 <b>{label}</b>\n"
                f"📦 Hajmi: <b>{kb} KB</b>\n"
                f"📁 Joylashuv: <code>{html.escape(DB_PATH)}</code>\n\n"
                f"<i>Boshqa hostga ko'chirsangiz, shu faylni botga <code>/restore</code> izohi bilan yuboring!</i>"
            ),
            parse_mode="HTML",
        )
        return True
    except Exception as exc:
        logging.warning("DB auto-backup xatosi: %s", exc)
        return False


async def _auto_db_backup_loop():
    interval_sec = int(os.getenv("BACKUP_INTERVAL_HOURS", "6")) * 3600
    await asyncio.sleep(45)
    while True:
        await _send_db_backup_to_admin("⏰ Rejali avto-backup (har 6 soat)")
        await asyncio.sleep(max(1800, interval_sec))


@dp.message(Command("backup"))
async def cmd_manual_backup(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    ok = await _send_db_backup_to_admin("📤 Qo'lda olingan backup")
    if ok:
        await message.answer(
            f"✅ Zaxira nusxa yuborildi!\n📁 Baza yo'li: <code>{html.escape(DB_PATH)}</code>",
            parse_mode="HTML",
        )
    else:
        await message.answer("❌ Backup yaratishda xato yuz berdi.")


@dp.message(Command("dbinfo"))
async def cmd_db_info(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    size_kb = round(os.path.getsize(DB_PATH) / 1024, 1) if os.path.exists(DB_PATH) else 0.0
    is_vol = str(DATA_DIR).startswith("/data") or bool(os.getenv("DATA_DIR"))
    async with aiosqlite.connect(DB_PATH) as conn:
        u = (await (await conn.execute("SELECT COUNT(*) FROM users")).fetchone())[0]
        o = (await (await conn.execute("SELECT COUNT(*) FROM orders")).fetchone())[0]
        d = (await (await conn.execute("SELECT COUNT(*) FROM deposits")).fetchone())[0]
    await message.answer(
        f"🗄 <b>Database Holati</b>\n\n"
        f"📁 Fayl: <code>{html.escape(DB_PATH)}</code>\n"
        f"💽 Disk turi: {'🟢 Doimiy Volume (xavfsiz!)' if is_vol else '⚠️ Vaqtinchalik disk (Railway Volume ulang!)'}\n"
        f"📦 Hajmi: <b>{size_kb} KB</b>\n"
        f"👥 Foydalanuvchilar: <b>{u}</b>\n"
        f"🛒 Buyurtmalar: <b>{o}</b>\n"
        f"💳 To'lovlar: <b>{d}</b>\n"
        f"🕒 Oxirgi backup: <code>{_LAST_BACKUP_TS}</code>\n\n"
        f"Buyruqlar: <code>/backup</code> · <i>tiklash uchun .db faylni <code>/restore</code> izohi bilan yuboring</i>",
        parse_mode="HTML",
    )


@dp.message(F.document)
async def handle_db_restore_document(message: types.Message):
    cap = (message.caption or "").strip().lower()
    if not cap.startswith("/restore"):
        return
    if not await is_admin(message.from_user.id):
        return
    doc = message.document
    if not doc or not (doc.file_name or "").lower().endswith((".db", ".sqlite", ".sqlite3")):
        return await message.answer("❌ Faqat <code>.db</code> / <code>.sqlite</code> fayl yuboring!", parse_mode="HTML")
    tmp_path = DATA_DIR / "restore_tmp.db"
    try:
        await bot.download(doc, destination=tmp_path)
        if not _is_sqlite_file(tmp_path):
            tmp_path.unlink(missing_ok=True)
            return await message.answer("❌ Bu fayl haqiqiy SQLite database emas!")
        # Safety backup of current DB before replacing
        if os.path.exists(DB_PATH):
            await asyncio.to_thread(_create_clean_db_snapshot)
        import shutil
        shutil.move(str(tmp_path), DB_PATH)
        # Remove stale WAL/SHM files so restored DB opens cleanly
        for ext in ("-wal", "-shm"):
            p = Path(DB_PATH + ext)
            if p.exists():
                p.unlink(missing_ok=True)
        await init_db()
        await ensure_extended_db()
        async with aiosqlite.connect(DB_PATH) as conn:
            u = (await (await conn.execute("SELECT COUNT(*) FROM users")).fetchone())[0]
            o = (await (await conn.execute("SELECT COUNT(*) FROM orders")).fetchone())[0]
        await message.answer(
            f"✅ <b>Database muvaffaqiyatli tiklandi!</b>\n\n"
            f"👥 Foydalanuvchilar: <b>{u}</b>\n"
            f"🛒 Buyurtmalar: <b>{o}</b>\n"
            f"📁 Saqlandi: <code>{html.escape(DB_PATH)}</code>",
            parse_mode="HTML",
        )
    except Exception as exc:
        tmp_path.unlink(missing_ok=True)
        await message.answer(f"❌ Tiklashda xato: <code>{html.escape(str(exc)[:220])}</code>", parse_mode="HTML")




# =====================================================================
# SMART GAME PRICE OVERRIDE: /game_pubg 60 uc +1000 | +5% | 15000 | reset
# =====================================================================
def _parse_smart_game_price_cmd(text: str) -> tuple[str, str, str] | None:
    t = (text or "").strip()
    m = re.match(r"^/game_([a-zA-Z0-9]+)(?:@\w+)?\s+(.+?)\s+([+\-]?\d+(?:[.,]\d+)?%?|reset|0)\s*$", t, re.IGNORECASE)
    if not m:
        return None
    game_q = m.group(1).replace("_", " ").strip().lower()
    pkg_q = m.group(2).strip().lower()
    action = m.group(3).strip().lower().replace(",", ".")
    return game_q, pkg_q, action


@dp.message(F.text.regexp(r"^/game_[a-zA-Z0-9]+"))
async def cmd_smart_game_price(message: types.Message):
    if not await is_admin(message.from_user.id):
        return
    parsed = _parse_smart_game_price_cmd(message.text or "")
    if not parsed:
        return await message.answer(
            "🎮 <b>Tezkor narx o'zgartirish (SKU ID siz):</b>\n\n"
            "• <code>/game_pubg 60 uc +1000</code> — +1 000 so'm qo'shish\n"
            "• <code>/game_pubg 60 uc +5%</code> — +5% ustama\n"
            "• <code>/game_pubg 60 uc 15000</code> — aniq narx qo'yish\n"
            "• <code>/game_pubg 60 uc reset</code> — asl API narxiga qaytarish",
            parse_mode="HTML",
        )
    game_q, pkg_q, action = parsed
    try:
        raw = await yupay.get_catalog()
    except Exception as exc:
        return await message.answer(f"⚠️ YuPay katalog xatosi: <code>{html.escape(str(exc)[:180])}</code>", parse_mode="HTML")

    rate = float(await get_setting("usd_rate", str(DEFAULT_USD_RATE)) or DEFAULT_USD_RATE)
    global_m = float(await get_setting("markup_percent", "0") or 0)
    fixed_add = int(float(await get_setting("fixed_add_uzs", "0") or 0))
    pkg_tokens = [tok for tok in pkg_q.split() if tok]

    matches = []
    for b in raw.get("brands", []):
        bname = str(b.get("name") or b.get("title") or "")
        for p in b.get("products", []):
            pname = str(p.get("name") or p.get("title") or "")
            if game_q not in bname.lower() and game_q not in pname.lower():
                continue
            for s in p.get("skus", []):
                sid = str(s.get("id") or s.get("sku_id") or s.get("code") or s.get("sku") or "").strip()
                sname = str(s.get("name") or s.get("title") or s.get("label") or s.get("denomination") or sid or "")
                hay = f"{sname} {pname} {bname}".lower()
                if sid and all(tok in hay for tok in pkg_tokens):
                    raw_p = s.get("price_usd")
                    if raw_p is None:
                        raw_p = s.get("price")
                    if raw_p is None:
                        raw_p = s.get("cost_usd")
                    if raw_p is None:
                        raw_p = s.get("amount")
                    try:
                        p_usd = float(raw_p) if raw_p is not None else 0.0
                    except (TypeError, ValueError):
                        p_usd = 0.0
                    matches.append((bname, sname, sid, p_usd))

    if not matches:
        return await message.answer(
            f"❌ <b>{html.escape(game_q)}</b> ichida «{html.escape(pkg_q)}» topilmadi.\n"
            f"Tekshirish uchun: <code>/game {html.escape(game_q)}</code>",
            parse_mode="HTML",
        )

    bname, sname, sid, p_usd = matches[0]
    base_uzs = math.ceil(p_usd * (1.0 + global_m / 100.0) * rate / 100.0) * 100 + fixed_add if p_usd > 0 else 0

    async with aiosqlite.connect(DB_PATH) as conn:
        if action == "reset":
            await conn.execute("DELETE FROM product_overrides WHERE sku_id = ?", (sid,))
            await conn.commit()
            await log_admin_action(str(message.from_user.id), "smart_price_reset", sid, f"{bname} {sname}")
            await publish_order_event("prices_updated", {"sku_id": sid, "reset": True})
            return await message.answer(
                f"♻️ <b>{html.escape(bname)} — {html.escape(sname)}</b> asl API narxiga qaytdi!\n"
                f"SKU: <code>{html.escape(sid)}</code> · ~{base_uzs:,} so'm".replace(",", " "),
                parse_mode="HTML",
            )
        if action.endswith("%"):
            pct = float(action[:-1])
            new_uzs = math.ceil(p_usd * (1.0 + pct / 100.0) * rate / 100.0) * 100 + fixed_add if p_usd > 0 else 0
            await conn.execute(
                "INSERT INTO product_overrides (sku_id, markup_percent, fixed_uzs, is_hidden) VALUES (?, ?, NULL, 0) "
                "ON CONFLICT(sku_id) DO UPDATE SET markup_percent=excluded.markup_percent, fixed_uzs=NULL, is_hidden=0",
                (sid, pct),
            )
            await conn.commit()
            await log_admin_action(str(message.from_user.id), "smart_price_pct", sid, f"{pct}% -> {new_uzs}")
            await publish_order_event("prices_updated", {"sku_id": sid, "markup_percent": pct})
            return await message.answer(
                f"✅ <b>{html.escape(bname)} — {html.escape(sname)}</b>\n"
                f"SKU: <code>{html.escape(sid)}</code>\n"
                f"📈 Ustama: <b>+{pct}%</b> (≈ <b>{new_uzs:,} so'm</b>)".replace(",", " "),
                parse_mode="HTML",
            )
        if action.startswith(("+", "-")):
            delta = int(float(action))
            cur_row = await (await conn.execute("SELECT fixed_uzs FROM product_overrides WHERE sku_id = ?", (sid,))).fetchone()
            old_uzs = int(cur_row[0]) if (cur_row and cur_row[0] is not None) else base_uzs
            new_uzs = max(0, old_uzs + delta)
            await conn.execute(
                "INSERT INTO product_overrides (sku_id, fixed_uzs, is_hidden) VALUES (?, ?, 0) "
                "ON CONFLICT(sku_id) DO UPDATE SET fixed_uzs=excluded.fixed_uzs, is_hidden=0",
                (sid, new_uzs),
            )
            await conn.commit()
            await log_admin_action(str(message.from_user.id), "smart_price_delta", sid, f"{old_uzs} -> {new_uzs} ({delta:+})")
            await publish_order_event("prices_updated", {"sku_id": sid, "price_uzs": new_uzs})
            return await message.answer(
                f"✅ <b>{html.escape(bname)} — {html.escape(sname)}</b>\n"
                f"SKU: <code>{html.escape(sid)}</code>\n"
                f"💰 Narx: {old_uzs:,} → <b>{new_uzs:,} so'm</b> ({delta:+,} so'm)".replace(",", " "),
                parse_mode="HTML",
            )
        # Fixed absolute price
        new_uzs = max(0, int(float(action)))
        await conn.execute(
            "INSERT INTO product_overrides (sku_id, fixed_uzs, is_hidden) VALUES (?, ?, 0) "
            "ON CONFLICT(sku_id) DO UPDATE SET fixed_uzs=excluded.fixed_uzs, is_hidden=0",
            (sid, new_uzs),
        )
        await conn.commit()
        await log_admin_action(str(message.from_user.id), "smart_price_fixed", sid, f"{new_uzs}")
        await publish_order_event("prices_updated", {"sku_id": sid, "price_uzs": new_uzs})
        await message.answer(
            f"✅ <b>{html.escape(bname)} — {html.escape(sname)}</b>\n"
            f"SKU: <code>{html.escape(sid)}</code>\n"
            f"💰 Yangi narx: <b>{new_uzs:,} so'm</b>".replace(",", " "),
            parse_mode="HTML",
        )



@app.middleware("http")
async def paydrop_nocache_middleware(request: Request, call_next):
    resp = await call_next(request)
    if request.url.path in ("/api/catalog", "/api/config", "/api/rates", "/api/v1/convert"):
        resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    return resp


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8000"))
    host = os.getenv("HOST", "0.0.0.0")
    try:
        import uvicorn
        print(f"🚀 PayDrop Bot + API ishga tushmoqda: http://{host}:{port}")
        uvicorn.run(app, host=host, port=port, log_level=os.getenv("LOG_LEVEL", "info"))
    except ImportError:
        print("🤖 PayDrop Bot ishga tushmoqda...")
        async def _run_bot():
            await init_db()
            await ensure_extended_db()
            if bot:
                await bot.delete_webhook(drop_pending_updates=True)
                await dp.start_polling(bot)
        asyncio.run(_run_bot())
