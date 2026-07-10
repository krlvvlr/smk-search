from pathlib import Path

BOT_FILE = Path("bot.py")
text = BOT_FILE.read_text(encoding="utf-8")


def insert_import(import_line: str, after_line: str) -> None:
    global text

    if import_line in text:
        return

    marker = after_line + "\n"

    if marker not in text:
        raise RuntimeError(f"Не найден импорт: {after_line}")

    text = text.replace(
        marker,
        marker + import_line + "\n",
        1,
    )


# ────────────────────────────────────────
# 1. Импорты
# ────────────────────────────────────────

insert_import("import subprocess", "import re")
insert_import("import sys", "import subprocess")
insert_import("import time", "import sys")


# ────────────────────────────────────────
# 2. Кнопка поиска username
# ────────────────────────────────────────

if '"username"' not in text:
    lines = text.splitlines()

    for index, line in enumerate(lines):
        if (
            "KeyboardButton" in line
            and "По Telegram" in line
            and "По ИНН" in line
        ):
            indent = line[: len(line) - len(line.lstrip())]

            lines.insert(
                index + 1,
                f'{indent}[KeyboardButton(text="🔎 По username")],',
            )
            break
    else:
        raise RuntimeError(
            "Не найдена строка кнопок Telegram / ИНН"
        )

    text = "\n".join(lines) + "\n"


# ────────────────────────────────────────
# 3. TYPE_MAP
# ────────────────────────────────────────

if '"🔎 По username": "username"' not in text:
    lines = text.splitlines()

    in_type_map = False

    for index, line in enumerate(lines):
        if line.strip() == "TYPE_MAP = {":
            in_type_map = True
            continue

        if in_type_map and line.strip() == "}":
            raise RuntimeError(
                "Не найдена строка Telegram внутри TYPE_MAP"
            )

        if in_type_map and '"telegram"' in line:
            indent = line[: len(line) - len(line.lstrip())]

            lines.insert(
                index + 1,
                f'{indent}"🔎 По username": "username",',
            )
            break

    text = "\n".join(lines) + "\n"


# ────────────────────────────────────────
# 4. TYPE_TITLE
# ────────────────────────────────────────

if '"username": "Username"' not in text:
    lines = text.splitlines()

    in_type_title = False

    for index, line in enumerate(lines):
        if line.strip() == "TYPE_TITLE = {":
            in_type_title = True
            continue

        if in_type_title and line.strip() == "}":
            raise RuntimeError(
                "Не найдена строка Telegram внутри TYPE_TITLE"
            )

        if in_type_title and '"telegram"' in line:
            indent = line[: len(line) - len(line.lstrip())]

            lines.insert(
                index + 1,
                f'{indent}"username": "Username",',
            )
            break

    text = "\n".join(lines) + "\n"


# ────────────────────────────────────────
# 5. Встроенный запуск Sherlock
# ────────────────────────────────────────

sherlock_code = r'''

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

'''

if "def run_sherlock(" not in text:
    api_marker = (
        "# =========================\n"
        "# API\n"
        "# ========================="
    )

    if api_marker not in text:
        raise RuntimeError("Не найден раздел API")

    text = text.replace(
        api_marker,
        sherlock_code + "\n" + api_marker,
        1,
    )


# ────────────────────────────────────────
# 6. Ветка Sherlock в search_handler
# ────────────────────────────────────────

if 'if search_type == "username":' not in text:
    handler_start = text.find(
        "@dp.message(SearchState.waiting_query)"
    )

    if handler_start == -1:
        raise RuntimeError(
            "Не найден обработчик SearchState.waiting_query"
        )

    handler_end = text.find(
        "@dp.message(F.photo)",
        handler_start,
    )

    if handler_end == -1:
        raise RuntimeError(
            "Не найден конец search_handler"
        )

    handler = text[handler_start:handler_end]

    target = (
        "    try:\n"
        "        result = api_search(search_type, query)"
    )

    target_position = handler.find(target)

    if target_position == -1:
        raise RuntimeError(
            "Не найден вызов api_search внутри search_handler"
        )

    username_handler = r'''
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

'''

    insert_at = handler_start + target_position

    text = (
        text[:insert_at]
        + username_handler
        + text[insert_at:]
    )


BOT_FILE.write_text(text, encoding="utf-8")

print("✅ Sherlock успешно встроен в bot.py")
