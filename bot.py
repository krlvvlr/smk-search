import asyncio
import contextlib
import html
import json
import logging
import os
import re
import subprocess
import sys
import time
from typing import Any

import requests
from dotenv import load_dotenv
from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import (
    Message,
    CallbackQuery,
    KeyboardButton,
    ReplyKeyboardMarkup,
    InlineKeyboardMarkup,
    InlineKeyboardButton,
)

load_dotenv()

BOT_TOKEN = os.getenv("BOT_TOKEN")
API_TOKEN = os.getenv("API_TOKEN")
API_BASE_URL = os.getenv("API_BASE_URL") or os.getenv("API_URL") or "http://midnightc.fun/api"

ACCESS_FILE = "access.json"
ADMIN_IDS = [
    8640550309,  # TODO: сюда вставь свой Telegram ID
]

logging.basicConfig(level=logging.INFO)

bot = Bot(BOT_TOKEN)
dp = Dispatcher()
RESULTS_CACHE: dict[str, list[str]] = {}


class SearchState(StatesGroup):
    waiting_query = State()

search_menu = ReplyKeyboardMarkup(
    keyboard=[
        [KeyboardButton(text="📁 Любые данные")],
        [
            KeyboardButton(text="🔎 По ФИО"),
            KeyboardButton(text="📞 По телефону"),
        ],
        [
            KeyboardButton(text="✉️ По Telegram"),
            KeyboardButton(text="🧾 По ИНН"),
        ],
        [KeyboardButton(text="🔎 По username")],
        [
            KeyboardButton(text="🌐 По IP"),
            KeyboardButton(text="📸 По фото лица"),
        ],
    ],
    resize_keyboard=True,
)



TYPE_MAP = {
    "📂 Любые данные": "anydata",
    "🔎 По ФИО": "fullname",
    "📞 По телефону": "phonenumber",
    "📧 По Telegram": "telegram",
    "🔎 По username": "username",
    "🧾 По ИНН": "inn",
    "🌐 По IP": "ip",
    "📸 По фото лица": "photo",
}

TYPE_TITLE = {
    "anydata": "Любые данные",
    "fullname": "ФИО",
    "phonenumber": "Телефон",
    "telegram": "Telegram",
    "inn": "ИНН",
    "ip": "IP",
    "photo": "Фото лица",
}


# =========================
# ACCESS CONTROL
# =========================

def load_access() -> set[int]:
    if not os.path.exists(ACCESS_FILE):
        return set()

    try:
        with open(ACCESS_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)
            return set(int(x) for x in data.get("users", []))
    except Exception:
        return set()


def save_access(users: set[int]) -> None:
    with open(ACCESS_FILE, "w", encoding="utf-8") as file:
        json.dump({"users": sorted(list(users))}, file, ensure_ascii=False, indent=2)


ALLOWED_USERS = load_access()


def is_admin(user_id: int) -> bool:
    return user_id in ADMIN_IDS


def has_access(user_id: int) -> bool:
    return is_admin(user_id) or user_id in ALLOWED_USERS


async def check_access(message: Message) -> bool:
    user_id = message.from_user.id

    if not has_access(user_id):
        await message.answer(
            "⛔ <b>Доступ закрыт</b>\n\n"
            f"Твой Telegram ID:\n<code>{user_id}</code>\n\n"
            "Передай этот ID администратору.",
            parse_mode="HTML",
        )
        return False

    return True


# =========================
# HELPERS
# =========================

def safe(value: Any, default: str = "Не найдено") -> str:
    if value is None:
        return default

    if isinstance(value, str):
        value = value.strip()
        return html.escape(value) if value else default

    return html.escape(str(value))


def is_empty(value: Any) -> bool:
    return value in (None, "", [], {}, "Не найдено")


def detect_search_type(query: str) -> str:
    q = query.strip()

    if q.startswith("@"):
        return "telegram"

    if re.fullmatch(r"\d{1,3}(\.\d{1,3}){3}", q):
        return "ip"

    digits = re.sub(r"\D", "", q)

    if len(digits) == 10:
        return "inn"

    if 10 <= len(digits) <= 15:
        return "phonenumber"

    if len(q.split()) >= 2:
        return "fullname"

    return "anydata"




# =========================
# SHERLOCK USERNAME SEARCH
# =========================

def run_sherlock(username: str, site_timeout: int = 5) -> dict:
    username = username.strip().lstrip("@")

    if not username:
        raise ValueError("Username не указан")

    if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", username):
        raise ValueError(
            "Username может содержать латинские буквы, "
            "цифры, точку, дефис и нижнее подчёркивание"
        )

    command = [
        sys.executable,
        "-m",
        "sherlock_project",
        username,
        "--timeout",
        str(site_timeout),
        "--print-found",
        "--no-color",
        "--local",
    ]

    started = time.monotonic()

    process = subprocess.run(
        command,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )

    elapsed = round(time.monotonic() - started, 2)

    stdout = process.stdout or ""
    stderr = process.stderr or ""

    results = []

    for raw_line in stdout.splitlines():
        line = raw_line.strip()

        if not line.startswith("[+]"):
            continue

        line = line[3:].strip()

        if ": " not in line:
            continue

        site, url = line.split(": ", 1)

        site = site.strip()
        url = url.strip()

        if not url.startswith(("https://", "http://")):
            continue

        results.append(
            {
                "site": site,
                "url": url,
            }
        )

    if process.returncode != 0 and not results:
        error_text = (
            stderr.strip()
            or stdout.strip()
            or "Sherlock завершился с ошибкой"
        )

        raise RuntimeError(error_text[:1200])

    return {
        "username": username,
        "results": results,
        "found": len(results),
        "time": elapsed,
    }


async def run_sherlock_async(
    username: str,
    site_timeout: int = 5,
) -> dict:
    return await asyncio.to_thread(
        run_sherlock,
        username,
        site_timeout,
    )


def build_sherlock_pages(data: dict) -> list[str]:
    username = safe(data.get("username"))
    results = data.get("results") or []
    elapsed = safe(data.get("time"))

    header = (
        "🔎 <b>Поиск по username</b>\n\n"
        f"👤 Username: <code>{username}</code>\n"
        f"✅ Найдено совпадений: <b>{len(results)}</b>\n"
        f"⏱ Время: {elapsed} сек."
    )

    if not results:
        return [
            header
            + "\n\n"
            + "Совпадений на проверенных площадках не найдено."
        ]

    pages = []
    chunk_size = 20

    for start in range(0, len(results), chunk_size):
        chunk = results[start:start + chunk_size]
        lines = [header, ""]

        for item in chunk:
            site = safe(item.get("site"))
            url = safe(item.get("url"))

            lines.append(
                f'• <b>{site}</b>\n'
                f'<a href="{url}">{url}</a>'
            )

        pages.append(limit_page("\n\n".join(lines)))

    return pages


# =========================
# API
# =========================

def api_search(search_type: str, query: str) -> dict | list | str:
    url = f"{API_BASE_URL}/{search_type}/search"

    response = requests.post(
        url,
        json={"token": API_TOKEN, "query": query},
        timeout=30,
    )

    print("=" * 60)
    print("URL:", url)
    print("STATUS:", response.status_code)
    print("BODY:", response.text[:5000])
    print("=" * 60)

    try:
        data = response.json()
    except Exception:
        data = {"success": False, "error": response.text}

    if response.status_code >= 400:
        return {"success": False, "status_code": response.status_code, "error": data}

    return data


def api_photo_search(image_bytes: bytes) -> dict | list | str:
    url = f"{API_BASE_URL}/photo/search"

    files = {"query": ("photo.jpg", image_bytes, "image/jpeg")}
    data = {"token": API_TOKEN}

    response = requests.post(
        url,
        data=data,
        files=files,
        timeout=300,
    )

    print("=" * 60)
    print("URL:", url)
    print("STATUS:", response.status_code)
    print("BODY:", response.text[:5000])
    print("=" * 60)

    try:
        result = response.json()
    except Exception:
        result = {"success": False, "error": response.text}

    if response.status_code >= 400:
        return {"success": False, "status_code": response.status_code, "error": result}

    return result


async def api_photo_search_async(image_bytes: bytes):
    return await asyncio.to_thread(api_photo_search, image_bytes)


# =========================
# DATA EXTRACTION / FORMAT
# =========================

def extract_payload(data: Any) -> Any:
    if isinstance(data, list):
        return data

    if not isinstance(data, dict):
        return data

    for key in ("data", "results", "result", "items", "databases"):
        if key in data and data.get(key):
            return data.get(key)

    return data


def pretty_key(key: str) -> str:
    names = {
        "phonedata": "Информация о номере",
        "number": "Номер",
        "local_format": "Локальный формат",
        "international_format": "Международный формат",
        "country_prefix": "Код страны",
        "country_code": "Код страны",
        "country_name": "Страна",
        "carrier": "Оператор",
        "line_type": "Тип линии",
        "timezones": "Часовой пояс",
        "databases": "Базы данных",
        "fullname": "ФИО",
        "full_name": "ФИО",
        "fio": "ФИО",
        "name": "Имя",
        "first_name": "Имя",
        "lastname": "Фамилия",
        "last_name": "Фамилия",
        "middlename": "Отчество",
        "middle_name": "Отчество",
        "phone": "Телефон",
        "phonenumber": "Телефон",
        "telegram": "Telegram",
        "username": "Username",
        "email": "Email",
        "address": "Адрес",
        "address_street": "Адрес",
        "city": "Город",
        "region": "Регион",
        "birthday": "Дата рождения",
        "birthdate": "Дата рождения",
        "bdate": "Дата рождения",
        "dob": "Дата рождения",
        "inn": "ИНН",
        "ip": "IP",
        "source": "Источник",
        "database": "База",
        "passport_number": "Номер паспорта",
        "passport_series": "Серия паспорта",
        "passport_issue_date": "Дата выдачи паспорта",
        "passport_issued_by": "Кем выдан паспорт",
    }
    return names.get(str(key), str(key))


def icon_for_key(key: str) -> str:
    key = str(key).lower()

    if "phone" in key or "number" in key:
        return "📞"
    if "name" in key or "fio" in key or "full" in key:
        return "👤"
    if "telegram" in key or "username" in key:
        return "💬"
    if "email" in key or "mail" in key:
        return "📧"
    if "address" in key or "city" in key or "region" in key:
        return "📍"
    if "birth" in key or "bdate" in key or "dob" in key:
        return "🎂"
    if "inn" in key or "ipn" in key:
        return "🧾"
    if "ip" in key:
        return "🌐"
    if "country" in key:
        return "🌍"
    if "carrier" in key:
        return "📡"
    if "passport" in key:
        return "🪪"
    if "database" in key or "source" in key:
        return "🗂"

    return "🔸"


def format_any_value(value: Any, level: int = 0) -> str:
    indent = "  " * level

    if is_empty(value):
        return "Не найдено"

    if isinstance(value, str):
        return safe(value)

    if isinstance(value, (int, float, bool)):
        return safe(value)

    if isinstance(value, list):
        lines = []
        for index, item in enumerate(value, start=1):
            if is_empty(item):
                continue

            if isinstance(item, dict):
                lines.append(f"\n{indent}🧩 <b>Запись #{index}</b>")
                lines.append(f"{indent}──────────────")
                lines.append(format_any_value(item, level + 1))
            else:
                lines.append(f"{indent}• {format_any_value(item, level + 1)}")

        return "\n".join(lines) if lines else "Не найдено"

    if isinstance(value, dict):
        lines = []
        for key, val in value.items():
            if is_empty(val):
                continue

            pretty = pretty_key(key)
            icon = icon_for_key(key)

            if isinstance(val, (dict, list)):
                lines.append(f"{indent}{icon} <b>{safe(pretty)}:</b>")
                lines.append(format_any_value(val, level + 1))
            else:
                lines.append(
                    f"{indent}{icon} <b>{safe(pretty)}:</b> "
                    f"{format_any_value(val, level + 1)}"
                )

        return "\n".join(lines) if lines else "Не найдено"

    return safe(value)


def format_error(data: dict, search_type: str, query: str) -> str:
    title = TYPE_TITLE.get(search_type, search_type)
    status_code = data.get("status_code", "Неизвестно")
    error = data.get("error", {})

    if isinstance(error, dict):
        error_text = json.dumps(error, ensure_ascii=False, indent=2)
    else:
        error_text = str(error)

    if len(error_text) > 1500:
        error_text = error_text[:1500] + "\n..."

    return (
        "❌ <b>Ошибка API</b>\n\n"
        f"🔍 <b>Тип:</b> {safe(title)}\n"
        f"📌 <b>Запрос:</b> <code>{safe(query)}</code>\n"
        f"🧾 <b>Код:</b> <code>{safe(status_code)}</code>\n\n"
        f"<pre>{html.escape(error_text)}</pre>"
    )


def make_header(search_type: str, query: str, data=None) -> str:
    title = TYPE_TITLE.get(search_type, search_type)

    text = (
        "✅ <b>Результат поиска</b>\n\n"
        f"🔍 <b>Тип:</b> {safe(title)}\n"
        f"📌 <b>Запрос:</b> <code>{safe(query)}</code>\n"
    )

    if isinstance(data, dict):
        time_search = data.get("time_search") or data.get("time")
        if time_search:
            text += f"⏱ <b>Время:</b> {safe(time_search)} сек.\n"

    return text


def limit_page(text: str) -> str:
    if len(text) > 3900:
        return text[:3900] + "\n\n⚠️ Страница обрезана."
    return text


# =========================
# SUMMARY PAGE
# =========================

SUMMARY_KEYS = {
    "names": ["fullname", "full_name", "fio", "name", "first_name", "lastname", "last_name", "middlename", "middle_name"],
    "phones": ["phone", "phonenumber", "number", "local_format", "international_format"],
    "telegram": ["telegram", "username"],
    "emails": ["email", "mail"],
    "addresses": ["address", "address_street", "city", "region"],
    "birthdays": ["birthday", "birthdate", "bdate", "dob"],
}


def collect_summary(value: Any, result: dict[str, set[str]] | None = None) -> dict[str, set[str]]:
    if result is None:
        result = {
            "names": set(),
            "phones": set(),
            "telegram": set(),
            "emails": set(),
            "addresses": set(),
            "birthdays": set(),
        }

    if isinstance(value, dict):
        for key, val in value.items():
            key_lower = str(key).lower()

            for group, keys in SUMMARY_KEYS.items():
                if key_lower in keys and not is_empty(val):
                    if isinstance(val, list):
                        for item in val:
                            if not is_empty(item):
                                result[group].add(str(item))
                    elif isinstance(val, dict):
                        result[group].add(json.dumps(val, ensure_ascii=False))
                    else:
                        result[group].add(str(val))

            collect_summary(val, result)

    elif isinstance(value, list):
        for item in value:
            collect_summary(item, result)

    return result


def make_summary_line(title: str, values: set[str]) -> str:
    values_list = sorted(list(values))

    if not values_list:
        return ""

    text = "\n".join(f"• {safe(v)}" for v in values_list[:5])

    if len(values_list) > 5:
        text += f"\n• ...ещё {len(values_list) - 5}"

    return f"\n<b>{title}</b>\n{text}\n"


def make_summary_page(data: Any, search_type: str, query: str) -> str:
    payload = extract_payload(data)
    summary = collect_summary(payload)

    sources_count = 0
    if isinstance(payload, dict) and isinstance(payload.get("databases"), list):
        sources_count = len(payload.get("databases"))
    elif isinstance(payload, list):
        sources_count = len(payload)

    page = make_header(search_type, query, data)

    page += (
        "\n━━━━━━━━━━━━━━━━━━━━\n"
        "🧾 <b>Краткая сводка</b>\n"
        "━━━━━━━━━━━━━━━━━━━━\n"
    )

    before = page

    page += make_summary_line("👤 ФИО / имена:", summary["names"])
    page += make_summary_line("📞 Телефоны:", summary["phones"])
    page += make_summary_line("💬 Telegram:", summary["telegram"])
    page += make_summary_line("📧 Email:", summary["emails"])
    page += make_summary_line("📍 Адреса:", summary["addresses"])
    page += make_summary_line("🎂 Даты рождения:", summary["birthdays"])

    if sources_count:
        page += f"\n🗂 <b>Источников:</b> {sources_count}\n"

    if page == before:
        page += "\nДанных для сводки мало. Листай источники ниже."

    return limit_page(page)


# =========================
# PAGES
# =========================

def build_result_pages(data: Any, search_type: str, query: str) -> list[str]:
    if isinstance(data, dict) and data.get("success") is False:
        return [format_error(data, search_type, query)]

    payload = extract_payload(data)

    if is_empty(payload):
        return [
            "❌ <b>Ничего не найдено</b>\n\n"
            f"🔍 <b>Тип:</b> {safe(TYPE_TITLE.get(search_type, search_type))}\n"
            f"📌 <b>Запрос:</b> <code>{safe(query)}</code>"
        ]

    pages = [make_summary_page(data, search_type, query)]
    header = make_header(search_type, query, data)

    if isinstance(payload, dict):
        phonedata = payload.get("phonedata")
        databases = payload.get("databases")

        if phonedata:
            pages.append(
                limit_page(
                    header
                    + "\n━━━━━━━━━━━━━━━━━━━━\n"
                    + "📱 <b>Информация о номере</b>\n"
                    + "━━━━━━━━━━━━━━━━━━━━\n\n"
                    + format_any_value(phonedata)
                )
            )

        if isinstance(databases, list):
            for index, db_item in enumerate(databases, start=1):
                source_name = None

                if isinstance(db_item, dict):
                    source_name = (
                        db_item.get("source")
                        or db_item.get("database")
                        or db_item.get("db")
                        or db_item.get("name")
                    )

                section_title = (
                    f"🗂 <b>{safe(source_name)}</b>"
                    if source_name
                    else f"🗂 <b>База #{index}</b>"
                )

                pages.append(
                    limit_page(
                        header
                        + "\n━━━━━━━━━━━━━━━━━━━━\n"
                        + section_title
                        + "\n━━━━━━━━━━━━━━━━━━━━\n\n"
                        + format_any_value(db_item)
                    )
                )

        elif databases:
            pages.append(
                limit_page(
                    header
                    + "\n━━━━━━━━━━━━━━━━━━━━\n"
                    + "🗂 <b>Базы данных</b>\n"
                    + "━━━━━━━━━━━━━━━━━━━━\n\n"
                    + format_any_value(databases)
                )
            )

        other_data = {
            k: v
            for k, v in payload.items()
            if k not in ("phonedata", "databases") and not is_empty(v)
        }

        if other_data:
            pages.append(
                limit_page(
                    header
                    + "\n━━━━━━━━━━━━━━━━━━━━\n"
                    + "🧾 <b>Дополнительные данные</b>\n"
                    + "━━━━━━━━━━━━━━━━━━━━\n\n"
                    + format_any_value(other_data)
                )
            )

    elif isinstance(payload, list):
        for index, item in enumerate(payload, start=1):
            pages.append(
                limit_page(
                    header
                    + "\n━━━━━━━━━━━━━━━━━━━━\n"
                    + f"🧩 <b>Запись #{index}</b>\n"
                    + "━━━━━━━━━━━━━━━━━━━━\n\n"
                    + format_any_value(item)
                )
            )

    else:
        pages.append(
            limit_page(
                header
                + "\n━━━━━━━━━━━━━━━━━━━━\n"
                + "🧾 <b>Данные</b>\n"
                + "━━━━━━━━━━━━━━━━━━━━\n\n"
                + format_any_value(payload)
            )
        )

    return pages


def page_keyboard(key: str, page: int, total: int) -> InlineKeyboardMarkup:
    nav = []

    if page > 0:
        nav.append(InlineKeyboardButton(text="⬅️ Назад", callback_data=f"page:{key}:{page - 1}"))

    nav.append(InlineKeyboardButton(text=f"{page + 1}/{total}", callback_data="noop"))

    if page < total - 1:
        nav.append(InlineKeyboardButton(text="➡️ Далее", callback_data=f"page:{key}:{page + 1}"))

    return InlineKeyboardMarkup(
        inline_keyboard=[
            nav,
            [InlineKeyboardButton(text="🗑 Закрыть", callback_data=f"close:{key}")],
        ]
    )


async def send_pages(message: Message, pages: list[str]) -> None:
    key = f"{message.chat.id}_{message.message_id}"
    RESULTS_CACHE[key] = pages

    await message.answer(
        pages[0],
        parse_mode="HTML",
        reply_markup=page_keyboard(key, 0, len(pages)),
    )


# =========================
# ADMIN COMMANDS
# =========================

@dp.message(F.text.startswith("/grant"))
async def grant_access(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет прав.")
        return

    parts = message.text.split()

    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Формат: <code>/grant 123456789</code>", parse_mode="HTML")
        return

    user_id = int(parts[1])
    ALLOWED_USERS.add(user_id)
    save_access(ALLOWED_USERS)

    await message.answer(f"✅ Доступ выдан:\n<code>{user_id}</code>", parse_mode="HTML")


@dp.message(F.text.startswith("/revoke"))
async def revoke_access(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет прав.")
        return

    parts = message.text.split()

    if len(parts) != 2 or not parts[1].isdigit():
        await message.answer("Формат: <code>/revoke 123456789</code>", parse_mode="HTML")
        return

    user_id = int(parts[1])
    ALLOWED_USERS.discard(user_id)
    save_access(ALLOWED_USERS)

    await message.answer(f"🗑 Доступ удалён:\n<code>{user_id}</code>", parse_mode="HTML")


@dp.message(F.text == "/users")
async def list_users(message: Message):
    if not is_admin(message.from_user.id):
        await message.answer("⛔ Нет прав.")
        return

    if not ALLOWED_USERS:
        await message.answer("Список пользователей пуст.")
        return

    users = "\n".join(f"• <code>{user_id}</code>" for user_id in sorted(ALLOWED_USERS))

    await message.answer(f"👥 <b>Пользователи с доступом:</b>\n\n{users}", parse_mode="HTML")


@dp.message(F.text == "/myid")
async def my_id(message: Message):
    await message.answer(f"🆔 Твой Telegram ID:\n<code>{message.from_user.id}</code>", parse_mode="HTML")


# =========================
# BOT HANDLERS
# =========================

@dp.message(CommandStart())
async def start(message: Message):
    if not await check_access(message):
        return

    await message.answer(
        "⚡ <b>SMK Search</b>\n\n"
        "Отправь запрос сразу или выбери тип поиска кнопкой:",
        reply_markup=search_menu,
        parse_mode="HTML",
    )


@dp.message(F.text.in_(TYPE_MAP.keys()))
async def choose_search_type(message: Message, state: FSMContext):
    if not await check_access(message):
        return

    search_type = TYPE_MAP[message.text]

    await state.update_data(search_type=search_type)
    await state.set_state(SearchState.waiting_query)

    if search_type == "photo":
        await message.answer("📸 Отправь фото лица для поиска:")
    else:
        await message.answer(
            f"✍️ Введи запрос для поиска: <b>{safe(TYPE_TITLE.get(search_type))}</b>",
            parse_mode="HTML",
        )


@dp.message(SearchState.waiting_query)
async def search_handler(message: Message, state: FSMContext):
    if not await check_access(message):
        return

    data = await state.get_data()
    search_type = data.get("search_type")

    if search_type == "photo":
        if not message.photo:
            await message.answer("❌ Нужно отправить именно фото.")
            return

        status_msg = await message.answer("📸 Фото получено.\n🔍 Ищу, это может занять до 5 минут...")

        try:
            photo = message.photo[-1]
            file = await bot.get_file(photo.file_id)
            downloaded = await bot.download_file(file.file_path)
            image_bytes = downloaded.read()

            result = await api_photo_search_async(image_bytes)
            pages = build_result_pages(result, search_type, "Фото")
            await send_pages(message, pages)

            with contextlib.suppress(Exception):
                await status_msg.delete()

        except Exception as e:
            await message.answer(f"❌ <b>Ошибка:</b>\n<code>{safe(e)}</code>", parse_mode="HTML")

        await state.clear()
        await message.answer("Можешь отправить новый запрос или выбрать тип кнопкой:", reply_markup=search_menu)
        return

    query = message.text.strip() if message.text else ""

    if not query:
        await message.answer("❌ Пустой запрос.")
        return

    await message.answer("🔍 Ищу...")


    if search_type == "username":
        status_msg = await message.answer(
            "🔎 Ищу username по открытым площадкам...\n"
            "Обычно это занимает от нескольких секунд "
            "до нескольких минут."
        )

        try:
            result = await run_sherlock_async(
                query,
                site_timeout=5,
            )

            pages = build_sherlock_pages(result)
            await send_pages(message, pages)

            with contextlib.suppress(Exception):
                await status_msg.delete()

        except subprocess.TimeoutExpired:
            with contextlib.suppress(Exception):
                await status_msg.delete()

            await message.answer(
                "❌ Sherlock не завершил поиск за 3 минуты."
            )

        except Exception as error:
            with contextlib.suppress(Exception):
                await status_msg.delete()

            await message.answer(
                "❌ <b>Ошибка поиска username:</b>\n"
                f"<code>{safe(error)}</code>",
                parse_mode="HTML",
            )

        await state.clear()

        await message.answer(
            "Можешь отправить новый запрос "
            "или выбрать тип кнопкой:",
            reply_markup=search_menu,
        )
        return

    try:
        result = api_search(search_type, query)

        if isinstance(result, dict) and result.get("success") is False and search_type != "anydata":
            result = api_search("anydata", query)
            search_type = "anydata"

        pages = build_result_pages(result, search_type, query)
        await send_pages(message, pages)

    except Exception as e:
        await message.answer(f"❌ <b>Ошибка:</b>\n<code>{safe(e)}</code>", parse_mode="HTML")

    await state.clear()
    await message.answer("Можешь отправить новый запрос или выбрать тип кнопкой:", reply_markup=search_menu)


@dp.message(F.photo)
async def auto_photo_search(message: Message):
    if not await check_access(message):
        return

    status_msg = await message.answer("📸 Фото получено.\n🔍 Ищу, это может занять до 5 минут...")

    try:
        photo = message.photo[-1]
        file = await bot.get_file(photo.file_id)
        downloaded = await bot.download_file(file.file_path)
        image_bytes = downloaded.read()

        result = await api_photo_search_async(image_bytes)
        pages = build_result_pages(result, "photo", "Фото")
        await send_pages(message, pages)

        with contextlib.suppress(Exception):
            await status_msg.delete()

    except Exception as e:
        await message.answer(f"❌ <b>Ошибка:</b>\n<code>{safe(e)}</code>", parse_mode="HTML")

    await message.answer("Можешь отправить новый запрос или выбрать тип кнопкой:", reply_markup=search_menu)


@dp.message()
async def auto_search(message: Message):
    if not await check_access(message):
        return

    query = message.text.strip() if message.text else ""

    if not query:
        await message.answer("❌ Пустой запрос.")
        return

    search_type = detect_search_type(query)

    await message.answer(
        f"🤖 Определил тип: <b>{safe(TYPE_TITLE.get(search_type))}</b>\n"
        "🔍 Ищу...",
        parse_mode="HTML",
    )

    try:
        result = api_search(search_type, query)

        if isinstance(result, dict) and result.get("success") is False and search_type != "anydata":
            result = api_search("anydata", query)
            search_type = "anydata"

        pages = build_result_pages(result, search_type, query)
        await send_pages(message, pages)

    except Exception as e:
        await message.answer(f"❌ <b>Ошибка:</b>\n<code>{safe(e)}</code>", parse_mode="HTML")

    await message.answer("Можешь отправить новый запрос или выбрать тип кнопкой:", reply_markup=search_menu)


@dp.callback_query(F.data.startswith("page:"))
async def switch_page(callback: CallbackQuery):
    _, key, page_str = callback.data.rsplit(":", 2)
    page = int(page_str)

    pages = RESULTS_CACHE.get(key)

    if not pages:
        await callback.answer("Результат устарел")
        return

    await callback.message.edit_text(
        pages[page],
        parse_mode="HTML",
        reply_markup=page_keyboard(key, page, len(pages)),
    )

    await callback.answer()


@dp.callback_query(F.data.startswith("close:"))
async def close_result(callback: CallbackQuery):
    _, key = callback.data.split(":", 1)

    RESULTS_CACHE.pop(key, None)

    await callback.message.delete()
    await callback.answer()


@dp.callback_query(F.data == "noop")
async def noop(callback: CallbackQuery):
    await callback.answer()


async def main():
    if not BOT_TOKEN:
        raise ValueError("BOT_TOKEN не найден в .env")

    if not API_TOKEN:
        raise ValueError("API_TOKEN не найден в .env")

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
