import os
import json
import shutil
from datetime import date
from PyQt6.QtWidgets import (
    QVBoxLayout, QHBoxLayout, QDialog, QFormLayout, QSpinBox,
    QCheckBox, QFileDialog, QGroupBox, QDateEdit, QLabel
)
from PyQt6.QtCore import QDate, QThread, pyqtSignal, Qt
from qfluentwidgets import (
    PushButton, PrimaryPushButton, LineEdit, TextEdit, PasswordLineEdit,
    InfoBar, InfoBarPosition, FluentIcon as FIF
)
from app.core import secure_store
from app.core.paths import EDGE_SESSION_DIR
from app.dialogs import guard_wheel
from app.theme import apply_dark_titlebar

DEFAULT_KEYWORDS = {
    "1_ЕДДС_и_Сводки": ["еддс", "сводка", "оперативная", "происшеств"],
    "2_Приказы_и_Распоряжения": ["приказ", "распоряжение", "указание", "директива"],
    "3_Техника_и_ГСМ": ["техника", "гсм", "ремонт", "вооружение", "птв"],
    "4_Личный_состав": ["график", "отпуск", "кадры", "наряд", "строевая"],
    "5_Профилактика_и_Учения": ["учения", "птз", "инструктаж", "профилактика"]
}

class EdgeLoginThread(QThread):
    finished_login = pyqtSignal(bool, str)

    def __init__(self, session_dir=EDGE_SESSION_DIR, login="", web_pass=""):
        super().__init__()
        self.session_dir = session_dir
        self.login = login
        self.web_pass = web_pass

    def run(self):
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as p:
                ctx = p.chromium.launch_persistent_context(
                    self.session_dir, channel="msedge", headless=False
                )
                page = ctx.pages[0] if ctx.pages else ctx.new_page()
                page.goto("https://armgs.team", wait_until="domcontentloaded")
                page.wait_for_timeout(2000)

                # Если указаны логин и пароль — подставляем их автоматически
                if self.login and self.web_pass:
                    from app.mail.mail_edge_parser import try_auto_login_web
                    page = try_auto_login_web(ctx, page, self.login, self.web_pass)

                page.wait_for_event("close", timeout=0)
                ctx.close()
            self.finished_login.emit(True, "Сессия Microsoft Edge успешно сохранена!")
        except Exception as e:
            self.finished_login.emit(False, f"Ошибка запуска Edge: {e}")

class MailSettingsDialog(QDialog):
    def __init__(self, settings: dict, parent=None, session_dir=EDGE_SESSION_DIR):
        super().__init__(parent)
        self.setWindowTitle("Настройки парсера почты")
        self.setMinimumWidth(580)
        self.settings = settings
        self.session_dir = session_dir
        self.login_thread = None
        self._init_ui()
        self._update_edge_status()

    def showEvent(self, event):
        super().showEvent(event)
        apply_dark_titlebar(self)

    def _load_secret(self, key: str) -> str:
        """Пароль из системного хранилища (keyring).

        Если keyring недоступен или значение не задано — берём значение из
        переданных настроек (fallback: пароль остался в БД).
        """
        value = secure_store.get_secret(key)
        if value:
            return value
        return self.settings.get(key, "") or ""

    def _init_ui(self):
        layout = QVBoxLayout(self)

        mail_group = QGroupBox("Учетная запись АРМ ГС")
        form = QFormLayout(mail_group)
        self.server_edit = LineEdit()
        self.server_edit.setText(self.settings.get("imap_server", "imap.armgs.team"))
        self.personal_edit = LineEdit()
        self.personal_edit.setText(self.settings.get("personal_email", ""))
        self.personal_edit.setPlaceholderText("ivanov_ii@armgs.team")

        self.web_pass_edit = PasswordLineEdit()
        self.web_pass_edit.setText(self._load_secret("web_password"))
        self.web_pass_edit.setPlaceholderText("Обычный пароль для авто-входа в веб-почту (общие ящики)")

        self.pass_edit = PasswordLineEdit()
        self.pass_edit.setText(self._load_secret("password"))
        self.pass_edit.setPlaceholderText("Пароль приложения IMAP (для личного ящика)")

        self.start_date_edit = QDateEdit(calendarPopup=True)
        self.start_date_edit.setDisplayFormat("dd.MM.yyyy")
        sd = self.settings.get("start_date", date.today().strftime("%Y-%m-%d"))
        qdt = QDate.fromString(sd, "yyyy-MM-dd")
        self.start_date_edit.setDate(qdt if qdt.isValid() else QDate.currentDate())

        form.addRow("IMAP-сервер:", self.server_edit)
        form.addRow("Логин (Email):", self.personal_edit)
        form.addRow("Обычный пароль:", self.web_pass_edit)
        form.addRow("Пароль IMAP:", self.pass_edit)
        form.addRow("Забирать письма с:", self.start_date_edit)
        layout.addWidget(mail_group)
        edge_group = QGroupBox("Общие ящики организации (авто-вход через Edge)")
        edge_layout = QVBoxLayout(edge_group)

        edge_form = QFormLayout()
        self.shared_edit = LineEdit()
        self.shared_edit.setText(self.settings.get("shared_email", ""))
        self.shared_edit.setPlaceholderText("Пусто для автопоиска или укажите (напр. 50psch_1pso)")
        edge_form.addRow("Общие ящики:", self.shared_edit)
        edge_layout.addLayout(edge_form)

        edge_ctrl = QHBoxLayout()
        self.edge_status_lbl = QLabel()
        self.btn_edge_login = PrimaryPushButton(FIF.GLOBE, "Проверить вход в Edge")
        self.btn_edge_reset = PushButton(FIF.DELETE, "Сбросить сессию")

        self.btn_edge_login.clicked.connect(self._start_edge_login)
        self.btn_edge_reset.clicked.connect(self._reset_edge_session)

        edge_ctrl.addWidget(self.edge_status_lbl, 1)
        edge_ctrl.addWidget(self.btn_edge_login)
        edge_ctrl.addWidget(self.btn_edge_reset)
        edge_layout.addLayout(edge_ctrl)

        hint_lbl = QLabel("Если указан «Обычный пароль», программа войдёт сама в фоне. Кнопка «Проверить вход» нужна только если требуется 2FA/капча.")
        hint_lbl.setWordWrap(True)
        hint_lbl.setStyleSheet("color: gray; font-size: 10pt;")
        edge_layout.addWidget(hint_lbl)
        layout.addWidget(edge_group)

        auto_group = QGroupBox("Расписание и папки")
        auto_form = QFormLayout(auto_group)

        self.auto_check = QCheckBox("Включить автоматическую проверку почты (работает во всех вкладках)")
        self.auto_check.setChecked(self.settings.get("auto_enabled", "0") == "1")

        self.interval_spin = QSpinBox()
        self.interval_spin.setRange(1, 1440)
        self.interval_spin.setSuffix(" мин.")
        self.interval_spin.setValue(int(self.settings.get("interval_min", 15)))

        dir_row = QHBoxLayout()
        self.base_dir_edit = LineEdit()
        self.base_dir_edit.setText(self.settings.get("base_dir", r"C:\Documents\МЧС_Сортировка"))
        btn_browse = PushButton("Обзор...")
        btn_browse.clicked.connect(self._choose_dir)
        dir_row.addWidget(self.base_dir_edit, 1)
        dir_row.addWidget(btn_browse)

        self.unrar_edit = LineEdit()
        self.unrar_edit.setText(self.settings.get("unrar_tool", r"C:\Program Files\WinRAR\UnRAR.exe"))

        auto_form.addRow(self.auto_check)
        auto_form.addRow("Интервал проверки:", self.interval_spin)
        auto_form.addRow("Папка сохранения:", dir_row)
        auto_form.addRow("Путь UnRAR.exe:", self.unrar_edit)
        layout.addWidget(auto_group)

        kw_group = QGroupBox("Правила сортировки (формат: Папка: слово1, слово2)")
        kw_layout = QVBoxLayout(kw_group)
        self.kw_edit = TextEdit()
        self.kw_edit.setMaximumHeight(100)
        kw_dict = json.loads(self.settings.get("keywords_json", json.dumps(DEFAULT_KEYWORDS, ensure_ascii=False)))
        lines = [f"{folder}: {', '.join(words)}" for folder, words in kw_dict.items()]
        self.kw_edit.setPlainText("\n".join(lines))
        kw_layout.addWidget(self.kw_edit)
        layout.addWidget(kw_group)

        btns = QHBoxLayout()
        btn_save = PrimaryPushButton("Сохранить настройки")
        btn_cancel = PushButton("Отмена")
        btn_save.clicked.connect(self.accept)
        btn_cancel.clicked.connect(self.reject)
        btns.addStretch(1)
        btns.addWidget(btn_save)
        btns.addWidget(btn_cancel)
        layout.addLayout(btns)
        guard_wheel(self)

    def _update_edge_status(self):
        if os.path.exists(self.session_dir) and os.listdir(self.session_dir):
            self.edge_status_lbl.setText("Статус сессии: ● Активна (сохранена)")
            self.edge_status_lbl.setStyleSheet("color: #2e7d32; font-weight: bold;")
            self.btn_edge_reset.setEnabled(True)
        elif self.web_pass_edit.text().strip():
            self.edge_status_lbl.setText("Статус сессии: ● Авто-вход по паролю")
            self.edge_status_lbl.setStyleSheet("color: #1565c0; font-weight: bold;")
            self.btn_edge_reset.setEnabled(False)
        else:
            self.edge_status_lbl.setText("Статус сессии: ○ Не выполнена")
            self.edge_status_lbl.setStyleSheet("color: #ef6c00; font-weight: bold;")
            self.btn_edge_reset.setEnabled(False)

    def _start_edge_login(self):
        if self.login_thread and self.login_thread.isRunning():
            return
        self.btn_edge_login.setEnabled(False)
        self.edge_status_lbl.setText("Выполняется вход в Edge...")
        self.edge_status_lbl.setStyleSheet("color: #1565c0; font-weight: bold;")

        self.login_thread = EdgeLoginThread(
            self.session_dir,
            self.personal_edit.text().strip(),
            self.web_pass_edit.text()
        )
        self.login_thread.finished_login.connect(self._on_edge_login_done)
        self.login_thread.start()

    def _on_edge_login_done(self, ok: bool, msg: str):
        self.btn_edge_login.setEnabled(True)
        self._update_edge_status()
        if ok:
            InfoBar.success(title="Готово", content=msg, orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, duration=4000, parent=self)
        else:
            InfoBar.error(title="Ошибка Edge", content=msg, orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, duration=5000, parent=self)

    def _reset_edge_session(self):
        if os.path.exists(self.session_dir):
            shutil.rmtree(self.session_dir, ignore_errors=True)
        self._update_edge_status()
        InfoBar.info(title="Сброшено", content="Сохраненная сессия Edge удалена.", orient=Qt.Orientation.Horizontal, isClosable=True, position=InfoBarPosition.TOP, duration=3000, parent=self)

    def _choose_dir(self):
        d = QFileDialog.getExistingDirectory(self, "Выберите папку для сохранения документов")
        if d:
            self.base_dir_edit.setText(d)

    def get_settings(self) -> dict:
        kw_dict = {}
        for line in self.kw_edit.toPlainText().splitlines():
            if ":" in line:
                folder, words_str = line.split(":", 1)
                words = [w.strip() for w in words_str.split(",") if w.strip()]
                if folder.strip() and words:
                    kw_dict[folder.strip()] = words

        return {
            "imap_server": self.server_edit.text().strip(),
            "personal_email": self.personal_edit.text().strip(),
            "web_password": self.web_pass_edit.text(),
            "shared_email": self.shared_edit.text().strip(),
            "password": self.pass_edit.text(),
            "start_date": self.start_date_edit.date().toString("yyyy-MM-dd"),
            "auto_enabled": "1" if self.auto_check.isChecked() else "0",
            "interval_min": str(self.interval_spin.value()),
            "base_dir": self.base_dir_edit.text().strip(),
            "unrar_tool": self.unrar_edit.text().strip(),
            "keywords_json": json.dumps(kw_dict or DEFAULT_KEYWORDS, ensure_ascii=False)
        }
