import os
import json
import shutil
import sqlite3
import logging
from datetime import datetime, date
from PyQt6.QtCore import QThread, pyqtSignal
from app.core import secure_store
from app.core.paths import DB_PATH
from app.mail.mail_settings import DEFAULT_KEYWORDS

logger = logging.getLogger(__name__)

class MailWorker(QThread):
    progress = pyqtSignal(str)
    finished_ok = pyqtSignal(int)
    error = pyqtSignal(str)

    def __init__(self, settings: dict, db_path=DB_PATH):
        super().__init__()
        self.cfg = settings
        self.db_path = db_path

    def _resolve_secret(self, key: str) -> str:
        """Пароль из системного хранилища (keyring).

        Если keyring недоступен или значение не задано — берём значение из
        переданных настроек (fallback: пароль остался в БД).
        """
        value = secure_store.get_secret(key)
        if value:
            return value
        return self.cfg.get(key, "") or ""

    def run(self):
        temp_dir = ""
        try:
            # Тяжёлые зависимости (imap_tools, rarfile, Playwright) — только на время проверки
            import rarfile
            from app.mail.mail_edge_parser import fetch_shared_via_edge
            rarfile.UNRAR_TOOL = self.cfg.get("unrar_tool", "")
            base_dir = self.cfg.get("base_dir", r"C:\Documents\МЧС_Сортировка")
            temp_dir = os.path.join(base_dir, "_temp")
            os.makedirs(temp_dir, exist_ok=True)

            personal = self.cfg.get("personal_email", "").strip()
            shared = self.cfg.get("shared_email", "").strip()
            password = self._resolve_secret("password")
            server = self.cfg.get("imap_server", "imap.armgs.team")
            sd_str = self.cfg.get("start_date", date.today().strftime("%Y-%m-%d"))
            start_dt = datetime.strptime(sd_str, "%Y-%m-%d").date()
            kw_map = json.loads(self.cfg.get("keywords_json", json.dumps(DEFAULT_KEYWORDS)))

            if not personal or not password:
                self.error.emit("Не указан личный логин или пароль в настройках почты.")
                return

            new_count = 0
            self.progress.emit("Проверка личной почты (IMAP)...")
            new_count += self._process_personal_imap(
                server, personal, password, start_dt, base_dir, temp_dir, kw_map
            )

            if not self.isInterruptionRequested():
                self.progress.emit("Проверка общих ящиков организации (Edge)...")
                new_count += fetch_shared_via_edge(
                    personal_email=personal,
                    shared_emails_str=shared,
                    base_dir=base_dir,
                    temp_dir=temp_dir,
                    kw_map=kw_map,
                    poppler_dir="",
                    db_path=self.db_path,
                    progress_cb=self.progress.emit,
                    web_password=self._resolve_secret("web_password"),
                    should_stop=self.isInterruptionRequested,
                    start_date=start_dt
                )

            self.finished_ok.emit(new_count)
        except Exception as e:
            logger.exception("Ошибка фоновой проверки почты")
            self.error.emit(str(e))
        finally:
            if temp_dir:
                shutil.rmtree(temp_dir, ignore_errors=True)

    def _process_personal_imap(self, server, login_str, password, start_dt, base_dir, temp_dir, kw_map):
        from imap_tools import MailBox, AND
        from app.mail import mail_doc_parser as parser
        added = 0
        conn = sqlite3.connect(self.db_path)
        try:
            existing_uids = {r[0] for r in conn.execute("SELECT uid FROM parsed_emails").fetchall()}

            with MailBox(server).login(login_str, password, initial_folder="INBOX") as mailbox:
                for msg in mailbox.fetch(AND(date_gte=start_dt), mark_seen=False):
                    if self.isInterruptionRequested():
                        self.progress.emit("Остановлено: проверка прервана пользователем.")
                        break
                    uid_key = f"Личная_{msg.uid}"
                    if uid_key in existing_uids:
                        continue

                    # Отдельная временная папка на письмо — исключает конфликты имён вложений
                    msg_temp = os.path.join(temp_dir, f"imap_{msg.uid}")
                    os.makedirs(msg_temp, exist_ok=True)
                    try:
                        self.progress.emit(f"[Личная] Обработка: {msg.subject[:45]}...")
                        extracted_files = []
                        combined_text = f"{msg.subject}\n{msg.text or ''}\n"

                        for att in msg.attachments:
                            fname = parser.clean_name(att.filename)
                            if fname.lower().endswith((".png", ".jpg", ".jpeg", ".gif")) and att.size < 25000:
                                continue
                            tpath = parser.unique_dest_path(msg_temp, fname)
                            with open(tpath, "wb") as f:
                                f.write(att.payload)
                            if fname.lower().endswith((".zip", ".rar")):
                                extracted_files.extend(
                                    (os.path.basename(p), p)
                                    for p in parser.extract_archive(tpath, msg_temp)
                                )
                            else:
                                extracted_files.append((fname, tpath))

                        for att_name, fpath in extracted_files:
                            combined_text += f"\n--- Файл: {att_name} ---\n"
                            combined_text += parser.extract_text_from_file(fpath)

                        category = parser.classify_text(combined_text, kw_map)
                        deadline = parser.find_deadline(combined_text)
                        received_str = msg.date.strftime("%Y-%m-%d %H:%M")

                        final_dir = ""
                        saved_paths = []
                        if extracted_files:
                            sub = parser.clean_name(f"{msg.date.strftime('%Y-%m-%d')}_{msg.subject[:40]}")
                            final_dir = os.path.join(base_dir, category, sub)
                            os.makedirs(final_dir, exist_ok=True)
                            for att_name, fpath in extracted_files:
                                dest = parser.unique_dest_path(final_dir, att_name)
                                shutil.move(fpath, dest)
                                saved_paths.append(dest)

                        files_str = "; ".join(os.path.basename(p) for p in saved_paths)
                        conn.execute("""
                            INSERT INTO parsed_emails
                            (uid, received_at, mailbox, sender, subject, body_preview, deadline, category, folder_path, files_list, status)
                            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (
                            uid_key, received_str, "Личная", msg.from_, msg.subject,
                            combined_text[:15000], deadline, category, final_dir,
                            files_str, "В работе"
                        ))
                        conn.commit()
                        existing_uids.add(uid_key)
                        added += 1
                    finally:
                        shutil.rmtree(msg_temp, ignore_errors=True)
        finally:
            conn.close()
        return added
