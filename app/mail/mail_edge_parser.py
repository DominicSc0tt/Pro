import os
import re
import uuid
import sqlite3
import shutil
import logging
from datetime import datetime, timedelta

from app.core.paths import EDGE_SESSION_DIR

logger = logging.getLogger(__name__)

MONTHS_RU = {
    "янв": 1, "фев": 2, "мар": 3, "апр": 4, "май": 5, "мая": 5,
    "июн": 6, "июл": 7, "авг": 8, "сен": 9, "окт": 10, "ноя": 11, "дек": 12
}

NAV_WORDS = {
    "входящие", "отправленные", "черновики", "удаленные", "удалённые",
    "спам", "корзина", "мои папки", "написать", "архив", "исходящие"
}

def _parse_webmail_date(raw_text: str) -> datetime:
    now = datetime.now()
    if not raw_text:
        return now

    txt = raw_text.lower()
    time_m = re.search(r"\b(\d{1,2}):(\d{2})\b", txt)
    hour = int(time_m.group(1)) if time_m else 0
    minute = int(time_m.group(2)) if time_m else 0

    if "сегодня" in txt:
        return now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if "вчера" in txt:
        return (now - timedelta(days=1)).replace(hour=hour, minute=minute, second=0, microsecond=0)

    d_num = re.search(r"\b(\d{1,2})\.(\d{1,2})\.(\d{2,4})\b", txt)
    if d_num:
        day, month, year = int(d_num.group(1)), int(d_num.group(2)), int(d_num.group(3))
        if year < 100:
            year += 2000
        try:
            return datetime(year, month, day, hour, minute)
        except ValueError:
            pass

    d_ru = re.search(r"\b(\d{1,2})\s+([а-я]{3,8})(?:\s+(\d{4}))?\b", txt)
    if d_ru:
        day = int(d_ru.group(1))
        mon_prefix = d_ru.group(2)[:3]
        if mon_prefix in MONTHS_RU:
            month = MONTHS_RU[mon_prefix]
            year = int(d_ru.group(3)) if d_ru.group(3) else now.year
            try:
                dt = datetime(year, month, day, hour, minute)
                if not d_ru.group(3) and dt > now + timedelta(days=1):
                    dt = dt.replace(year=year - 1)
                return dt
            except ValueError:
                pass

    if time_m:
        return now.replace(hour=hour, minute=minute, second=0, microsecond=0)

    return now

def _is_row_unread(row) -> bool:
    try:
        return row.evaluate("""el => {
            const html = (el.outerHTML || '').toLowerCase();
            if (html.includes('unread') || html.includes('непрочитан') || html.includes('is-new')) return true;
            const nodes = [el, ...el.querySelectorAll('*')];
            for (const n of nodes) {
                const fw = window.getComputedStyle(n).fontWeight;
                if (fw === 'bold' || parseInt(fw, 10) >= 600) return true;
            }
            return false;
        }""")
    except Exception:
        return False

def _restore_unread_state(page, row):
    try:
        unread_btn = page.locator(
            "[title*='непрочитан' i], [aria-label*='непрочитан' i], "
            "button:has-text('Не прочитано'), button:has-text('Непрочитанным'), "
            "[data-qa*='unread' i]"
        ).first
        if unread_btn.count() > 0 and unread_btn.is_visible():
            unread_btn.click()
            page.wait_for_timeout(400)
    except Exception:
        pass

def _return_to_inbox_list(page, search_key: str):
    """Гарантированно возвращает браузер из открытого письма обратно в список Входящих."""
    for _ in range(3):
        if page.locator(".letter-body, [data-qa='letter-body'], [class*='letter-body' i]").count() == 0:
            return
        back_btn = page.locator("[title*='Назад' i], [aria-label*='Назад' i], [data-qa='back-button'], button:has-text('Назад')").first
        if back_btn.count() > 0 and back_btn.is_visible():
            back_btn.click()
            page.wait_for_timeout(1200)
        else:
            page.go_back()
            page.wait_for_timeout(1200)
    _open_shared_box_inbox(page, search_key)
def try_auto_login_web(ctx, page, login: str, password: str):
    if not login or not password:
        return page
    try:
        login_input = page.locator(
            "input[type='email'], input[name*='login' i], input[name*='user' i], "
            "input[id*='login' i], input[id*='user' i], input[placeholder*='логин' i], input[placeholder*='почт' i]"
        ).first
        if login_input.count() > 0 and login_input.is_visible():
            login_input.fill(login)
            page.wait_for_timeout(300)

            pass_input = page.locator("input[type='password']").first
            if pass_input.count() == 0 or not pass_input.is_visible():
                next_btn = page.locator("button[type='submit'], button:has-text('Далее'), button:has-text('Продолжить'), button:has-text('Войти')").first
                if next_btn.count() > 0:
                    next_btn.click()
                    page.wait_for_timeout(1500)

        pass_input = page.locator("input[type='password']").first
        if pass_input.count() > 0 and pass_input.is_visible():
            pass_input.fill(password)
            page.wait_for_timeout(300)
            submit_btn = page.locator("button[type='submit'], button:has-text('Войти'), input[type='submit']").first
            if submit_btn.count() > 0:
                submit_btn.click()
                page.wait_for_timeout(3500)

        if "sreda.digital.gov.ru" in page.url:
            btn = page.get_by_text("Открыть почту в браузере", exact=False).first
            if btn.count() > 0:
                try:
                    with ctx.expect_page(timeout=10000) as new_page_info:
                        btn.click()
                    page = new_page_info.value
                    page.wait_for_load_state("domcontentloaded")
                except Exception:
                    pass
                page.wait_for_timeout(3000)
    except Exception:
        pass
    return page

def _open_shared_box_inbox(page, search_key: str) -> bool:
    shared_folder = page.locator(f":text('{search_key}') >> visible=true").first
    if shared_folder.count() == 0:
        return False

    box_container = shared_folder.locator("xpath=ancestor::div[1]/..")
    local_inbox = box_container.locator(":text-is('Входящие') >> visible=true").first

    if local_inbox.count() == 0:
        shared_folder.click()
        page.wait_for_timeout(1500)
        local_inbox = box_container.locator(":text-is('Входящие') >> visible=true").first

    if local_inbox.count() > 0:
        local_inbox.click(timeout=5000)
        page.wait_for_timeout(2000)
        return True

    all_visible_inboxes = page.locator(":text-is('Входящие') >> visible=true").all()
    if len(all_visible_inboxes) > 1:
        all_visible_inboxes[-1].click(timeout=5000)
        page.wait_for_timeout(2000)
        return True

    return False

_LETTER_ROW_SELECTOR = "[data-qa='letter-item'], .llc, a[href*='/inbox/'], a[href*='/thread/'], tr[data-id]"

_ROW_SCAN_JS = """(args) => {
    const sel = args[0];
    const navWords = args[1];
    const out = [];
    document.querySelectorAll(sel).forEach((el, i) => {
        const box = el.getBoundingClientRect();
        if (box.width < 260 || box.height < 28) return;
        const txt = (el.innerText || '').trim();
        const lines = txt.split('\\n').map(s => s.trim()).filter(Boolean);
        if (lines.length < 2) return;
        if (navWords.includes(lines[0].toLowerCase())) return;
        out.push({
            index: i,
            sender: lines[0],
            subject: lines[1],
            text: txt,
            id: el.getAttribute('data-id') || el.getAttribute('data-qa-id') || el.getAttribute('href') || ''
        });
    });
    return out;
}"""


def _get_valid_letter_rows(page):
    """Реальные строки писем центральной панели (отсекает пункты меню).

    Один вызов page.evaluate вместо десятков round-trip'ов
    (is_visible/bounding_box/inner_text по каждой строке) — заметно ускоряет
    обход списка входящих. Возвращает список словарей:
    locator, index, sender, subject, text, id.
    """
    try:
        data = page.evaluate(_ROW_SCAN_JS, [_LETTER_ROW_SELECTOR, sorted(NAV_WORDS)])
    except Exception:
        logger.warning("Не удалось прочитать список писем", exc_info=True)
        return []
    if not data:
        return []
    locator_base = page.locator(_LETTER_ROW_SELECTOR)
    return [{
        "locator": locator_base.nth(item["index"]),
        "index": item["index"],
        "sender": item.get("sender", ""),
        "subject": item.get("subject", ""),
        "text": item.get("text", ""),
        "id": str(item.get("id") or "").strip(),
    } for item in data]
def fetch_shared_via_edge(
    personal_email: str,
    shared_emails_str: str,
    base_dir: str,
    temp_dir: str,
    kw_map: dict,
    poppler_dir: str,
    db_path: str,
    progress_cb=None,
    session_dir: str = EDGE_SESSION_DIR,
    web_password: str = "",
    should_stop=None,
    start_date=None
) -> int:
    # Playwright и разбор документов нужны только при реальном запуске обхода
    # веб-почты — импортируем здесь, чтобы не грузить их при старте приложения.
    from playwright.sync_api import sync_playwright
    from app.mail import mail_doc_parser as parser

    if not os.path.exists(session_dir) and not web_password:
        if progress_cb:
            progress_cb("Сессия Edge и пароль не заданы")
        return 0

    added = 0
    conn = sqlite3.connect(db_path)
    try:
        existing_uids = {r[0] for r in conn.execute("SELECT uid FROM parsed_emails").fetchall()}
        target_boxes = [b.strip() for b in shared_emails_str.split(",") if b.strip()]

        with sync_playwright() as p:
            ctx = p.chromium.launch_persistent_context(
                session_dir,
                channel="msedge",
                headless=True,
                args=["--headless=new"],
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0",
                accept_downloads=True
            )
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            if progress_cb:
                progress_cb("Фоновая проверка общих ящиков (Edge)...")

            page.goto("https://armgs.team", wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(2500)

            if ("login" in page.url.lower() or "auth" in page.url.lower() or page.locator("input[type='password']").count() > 0) and web_password:
                if progress_cb:
                    progress_cb("Автоматический вход по логину и паролю...")
                page = try_auto_login_web(ctx, page, personal_email, web_password)

            if "sreda.digital.gov.ru" in page.url:
                btn = page.get_by_text("Открыть почту в браузере", exact=False).first
                if btn.count() > 0:
                    try:
                        with ctx.expect_page(timeout=10000) as new_page_info:
                            btn.click()
                        page = new_page_info.value
                        page.wait_for_load_state("domcontentloaded")
                    except Exception:
                        pass
                page.wait_for_timeout(3000)

            if "login" in page.url.lower() or "auth" in page.url.lower():
                ctx.close()
                raise RuntimeError("Не удалось войти в веб-почту. Проверьте обычный пароль или нажмите «Проверить вход в Edge».")

            if not target_boxes:
                all_text = page.locator("body").inner_text()
                found = set()
                for line in all_text.splitlines():
                    ln = line.strip()
                    if not ln or ln.lower() == personal_email.lower() or len(ln) > 60:
                        continue
                    if "@" in ln or re.search(r'\b(псч|псо|офпс|спт)\b', ln, flags=re.IGNORECASE):
                        found.add(ln)
                target_boxes = list(found)

            if not target_boxes:
                ctx.close()
                return 0
            for box_name in target_boxes:
                if should_stop and should_stop():
                    ctx.close()
                    return added
                search_key = box_name.split("@")[0].strip()
                box_label = f"Орг ({search_key})"

                if progress_cb:
                    progress_cb(f"Открытие «Входящие» ящика: {search_key}...")

                if not _open_shared_box_inbox(page, search_key):
                    continue

                for idx in range(15):
                    if should_stop and should_stop():
                        ctx.close()
                        return added
                    try:
                        rows = _get_valid_letter_rows(page)
                        if idx >= len(rows):
                            break

                        entry = rows[idx]
                        row = entry["locator"]
                        sender = entry["sender"]
                        subject = entry["subject"]
                        lines = [ln.strip() for ln in entry["text"].splitlines() if ln.strip()] or [sender, subject]

                        mail_dt = _parse_webmail_date(" ".join(lines[1:]))

                        # Стабильный uid: id/ссылку письма берём из DOM; старую схему
                        # (отправитель + тема) оставляем для совместимости с уже обработанными письмами.
                        legacy_uid = f"{box_label}_{parser.clean_name(sender[:30])}_{parser.clean_name(subject[:50])}"
                        if entry["id"]:
                            uid_key = f"{box_label}_id_{parser.clean_name(entry['id'])[:100]}"
                        else:
                            uid_key = legacy_uid
                        if uid_key in existing_uids or legacy_uid in existing_uids:
                            continue

                        if progress_cb:
                            progress_cb(f"[{search_key} / Входящие] Читаю ({idx+1}/15): {subject[:35]}...")

                        was_unread = _is_row_unread(row)

                        row.click()
                        page.wait_for_timeout(1800)

                        header_loc = page.locator("[data-qa*='date' i], [class*='date' i], .letter-head, header").first
                        if header_loc.count() > 0:
                            hdr_txt = header_loc.inner_text().strip()
                            if hdr_txt:
                                mail_dt = _parse_webmail_date(hdr_txt)

                        if start_date is not None and mail_dt.date() < start_date:
                            if progress_cb:
                                progress_cb(f"[{search_key}] Письмо от {mail_dt.strftime('%d.%m.%Y')} старше даты начала — пропуск")
                            if was_unread:
                                _restore_unread_state(page, row)
                            _return_to_inbox_list(page, search_key)
                            continue

                        body_loc = page.locator(".letter-body, [data-qa='letter-body'], [class*='letter-body' i], [class*='message-body' i], main").first
                        body_text = body_loc.inner_text() if body_loc.count() > 0 else ""
                        combined_text = f"{subject}\n{body_text}\n"

                        extracted_files = []
                        # Отдельная временная папка на письмо — исключает конфликты имён вложений
                        msg_temp = os.path.join(temp_dir, f"edge_{uuid.uuid4().hex[:8]}")
                        os.makedirs(msg_temp, exist_ok=True)
                        zip_all_btn = page.get_by_text("Скачать одним архивом", exact=False).first
                        if zip_all_btn.count() > 0 and zip_all_btn.is_visible():
                            try:
                                with page.expect_download(timeout=15000) as dl_info:
                                    zip_all_btn.click()
                                download = dl_info.value
                                fname = parser.clean_name(download.suggested_filename or "archive.zip")
                                tpath = parser.unique_dest_path(msg_temp, fname)
                                download.save_as(tpath)
                                extracted_files.extend(
                                    (os.path.basename(p), p)
                                    for p in parser.extract_archive(tpath, msg_temp)
                                )
                            except Exception:
                                pass
                        else:
                            att_cards = page.locator("[data-qa='attach-item'], [class*='attach' i]").all()
                            for card in att_cards[:6]:
                                try:
                                    if card.is_visible():
                                        card.hover()
                                        page.wait_for_timeout(200)
                                except Exception:
                                    pass

                            att_btns = page.locator("[data-qa='attach-download'], [title*='Скачать' i], [aria-label*='Скачать' i], a[download]").all()
                            for att_btn in att_btns[:6]:
                                try:
                                    if not att_btn.is_visible():
                                        continue
                                    href = (att_btn.get_attribute("href") or "").lower()
                                    target = (att_btn.get_attribute("target") or "").lower()
                                    btn_txt = att_btn.inner_text().lower()
                                    if target == "_blank" or "диск" in btn_txt or "сохранить" in btn_txt:
                                        continue
                                    if href.startswith("http") and "attach" not in href and "download" not in href:
                                        continue
                                    with page.expect_download(timeout=6000) as dl_info:
                                        att_btn.click()
                                    download = dl_info.value
                                    fname = parser.clean_name(download.suggested_filename)
                                    if fname.lower().endswith((".png", ".jpg", ".jpeg", ".gif")) and "скан" not in fname.lower():
                                        continue
                                    tpath = parser.unique_dest_path(msg_temp, fname)
                                    download.save_as(tpath)
                                    if fname.lower().endswith((".zip", ".rar")):
                                        extracted_files.extend(
                                            (os.path.basename(p), p)
                                            for p in parser.extract_archive(tpath, msg_temp)
                                        )
                                    else:
                                        extracted_files.append((fname, tpath))
                                except Exception:
                                    continue

                        if was_unread:
                            _restore_unread_state(page, row)

                        _return_to_inbox_list(page, search_key)

                        for att_name, fpath in extracted_files:
                            combined_text += f"\n--- Файл: {att_name} ---\n"
                            combined_text += parser.extract_text_from_file(fpath, poppler_dir)

                        category = parser.classify_text(combined_text, kw_map)
                        deadline = parser.find_deadline(combined_text)
                        received_str = mail_dt.strftime("%Y-%m-%d %H:%M")

                        final_dir = ""
                        saved_paths = []
                        if extracted_files:
                            sub = parser.clean_name(f"{mail_dt.strftime('%Y-%m-%d')}_{subject[:40]}")
                            final_dir = os.path.join(base_dir, category, sub)
                            os.makedirs(final_dir, exist_ok=True)
                            for att_name, fpath in extracted_files:
                                dest = parser.unique_dest_path(final_dir, att_name)
                                shutil.move(fpath, dest)
                                saved_paths.append(dest)
                        shutil.rmtree(msg_temp, ignore_errors=True)

                        files_str = "; ".join(os.path.basename(p) for p in saved_paths)
                        conn.execute("""
                            INSERT INTO parsed_emails
                            (uid, received_at, mailbox, sender, subject, body_preview, deadline, category, folder_path, files_list, status)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (
                            uid_key, received_str, box_label, sender, subject,
                            combined_text[:15000], deadline, category, final_dir,
                            files_str, "В работе"
                        ))
                        conn.commit()
                        existing_uids.add(uid_key)
                        added += 1

                    except Exception:
                        logger.exception("Ошибка обработки письма (ящик %s, строка %s)", search_key, idx)
                        _return_to_inbox_list(page, search_key)
                        continue

            ctx.close()
    finally:
        conn.close()
    return added
