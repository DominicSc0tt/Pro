"""Главное окно приложения: навигация по модулям, темы, настройки.

Модули («Люди», «График смен», «Почта») описаны в реестре MainWindow.MODULES.
Их состав и видимость настраиваются в «Настройках» и хранятся в QSettings:
  modules/added  — модули, добавленные в главное окно (через запятую);
  modules/hidden — добавленные модули, скрытые из навигации (продолжают работать).
Тяжёлые модули обёрнуты в LazyPage и создаются при первом открытии.
"""
import logging

from PyQt6.QtCore import QSettings, Qt, QTimer
from PyQt6.QtWidgets import QApplication, QWidget
from qfluentwidgets import FluentIcon as FIF
from qfluentwidgets import (
    FluentWindow,
    InfoBar,
    InfoBarPosition,
    NavigationItemPosition,
    Theme,
    setTheme,
    setThemeColor,
)
from qfluentwidgets.common import qrouter

from app.core.database import DatabaseManager
from app.dialogs import AppSettingsDialog
from app.lazy_page import LazyPage
from app.people.people_page import PeoplePage
from app.theme import apply_dark_titlebar, theme_qss

logger = logging.getLogger(__name__)


class MainWindow(FluentWindow):
    # Реестр модулей главного окна в порядке отображения в навигации
    MODULES = (
        {"key": "peopleInterface", "title": "Люди", "icon": FIF.PEOPLE},
        {"key": "scheduleInterface", "title": "График смен", "icon": FIF.CALENDAR},
        {"key": "vacationInterface", "title": "График отпусков", "icon": FIF.DATE_TIME},
        {"key": "mailInterface", "title": "Почта", "icon": FIF.MAIL},
    )
    # Служебная скрытая страница в stackedWidget: не даёт стеку остаться пустым при
    # снятии всех вкладок (qfluentwidgets не переваривает пустой стек) и служит
    # запасным маршрутом роутера при пересборке навигации.
    ANCHOR_KEY = "navAnchor"

    def __init__(self):
        super().__init__()
        # Отложенная инициализация БД: миграции, проверка целостности и бэкапы
        # выполняются в фоне, чтобы повреждённая или медленная БД не «вешала»
        # окно при запуске. Страницы модулей получают тот же объект DatabaseManager.
        self.db = self._init_database()
        self.setWindowTitle("Учет людей и документов")
        self.setGeometry(100, 100, 1320, 800)
        # Страницы модулей имеют разные минимальные размеры — фиксируем минимум
        # окна, чтобы при переключении вкладок окно не «прыгало» по размеру.
        self.setMinimumSize(1100, 700)
        self._db_ready = False
        self.settings = QSettings("PersonDB", "UI")
        self.current_theme = self.settings.value("theme", "dark")

        self.people_interface = None
        self.schedule_interface = None
        self.vacation_interface = None
        self.mail_interface = None
        self._module_pages = {}     # key -> страница или LazyPage (включая скрытые)
        self._attached_keys = []    # ключи вкладок, которые сейчас в окне и в меню
        self._added_keys = []       # ключи модулей, добавленных в окно (по настройкам)
        self._hidden_keys = set()   # из них скрытые из навигации

        setThemeColor("#7b5cf6")
        setTheme(Theme.DARK if self.current_theme == "dark" else Theme.LIGHT)
        QApplication.instance().setStyleSheet(theme_qss(self.current_theme))
        self._init_ui()
        self._update_theme_btn_text()

    # ---------- Реестр модулей ----------

    def _init_database(self) -> DatabaseManager:
        """Создаёт DatabaseManager без блокировки UI.

        Схема создаётся/обновляется асинхронно через QTimer сразу после
        отрисовки окна. Модули используют один и тот же объект: к моменту,
        когда пользователь начинает работать (открывает вкладки), миграции
        и бэкапы уже выполнены.
        """
        db = DatabaseManager(init_immediately=False)
        QTimer.singleShot(100, self._complete_db_init)
        return db

    def _complete_db_init(self) -> None:
        """Завершает отложенную инициализацию БД и обновляет активные модули."""
        self.db.init()
        self._db_ready = True
        if self.people_interface is not None:
            self.people_interface.load_people()
        self._apply_mail_autocheck()

    @classmethod
    def module_keys(cls):
        return [m["key"] for m in cls.MODULES]

    @classmethod
    def _module_info(cls, key):
        for m in cls.MODULES:
            if m["key"] == key:
                return m
        return None

    def _load_modules_state(self):
        """Читает настройки модулей. Возвращает ключи вкладок, видимых в окне."""
        all_keys = self.module_keys()
        raw_added = str(self.settings.value("modules/added", "") or "")
        added = [k.strip() for k in raw_added.split(",") if k.strip()]
        added = [k for k in all_keys if k in set(added)] if added else list(all_keys)
        raw_hidden = str(self.settings.value("modules/hidden", "") or "")
        hidden = {k.strip() for k in raw_hidden.split(",") if k.strip() and k in added}
        visible = [k for k in added if k not in hidden]
        if not visible:
            # хотя бы один модуль должен быть в окне (защита от битых настроек)
            added, hidden, visible = list(all_keys), set(), list(all_keys)
        self._added_keys = added
        self._hidden_keys = hidden
        return visible

    def _save_modules_state(self):
        self.settings.setValue("modules/added", ",".join(self._added_keys))
        hidden = [k for k in self.module_keys() if k in self._hidden_keys]
        self.settings.setValue("modules/hidden", ",".join(hidden))

    # ---------- Построение окна ----------

    def _init_ui(self):
        visible = self._load_modules_state()

        # Страницы создаются для всех добавленных модулей (скрытые продолжают
        # работать, например таймер автопроверки почты), в навигацию попадают видимые.
        for key in self._added_keys:
            self._create_module_page(key)

        # Вкладки добавляются до «якоря», чтобы сработала внутренняя инициализация
        # qfluentwidgets (подключение currentChanged и маршрута по умолчанию).
        for key in visible:
            self._attach_module(key)

        self._anchor = QWidget()
        self._anchor.setObjectName(self.ANCHOR_KEY)
        self._anchor.hide()
        self.stackedWidget.addWidget(self._anchor)

        # Постоянная кнопка настроек внизу навигации: модули можно скрыть/убрать,
        # не потеряв доступ к настройкам.
        self.navigationInterface.addItem(
            routeKey="appSettings", icon=FIF.SETTING, text="Настройки",
            onClick=self.open_app_settings, selectable=False,
            position=NavigationItemPosition.BOTTOM, tooltip="Настройки приложения и модулей"
        )

        if self._db_ready:
            self._apply_mail_autocheck()

    def _create_module_page(self, key):
        """Создаёт страницу модуля (или возвращает уже созданную)."""
        page = self._module_pages.get(key)
        if page is not None:
            return page

        if key == "peopleInterface":
            page = PeoplePage(self.db)
            page.settingsRequested.connect(self.open_app_settings)
            page.themeRequested.connect(self.toggle_theme)
            self.people_interface = page
            if self._db_ready:
                page.load_people()
        elif key == "scheduleInterface":
            page = LazyPage(self._create_schedule_page)
            self.schedule_interface = page
        elif key == "vacationInterface":
            page = LazyPage(self._create_vacation_page)
            self.vacation_interface = page
        elif key == "mailInterface":
            page = LazyPage(self._create_mail_page)
            self.mail_interface = page
        else:
            raise KeyError(f"Неизвестный модуль: {key}")

        page.setObjectName(key)
        self._module_pages[key] = page
        return page

    def _attach_module(self, key):
        """Добавляет страницу модуля в стек и навигацию."""
        info = self._module_info(key)
        page = self._create_module_page(key)
        self.addSubInterface(page, info["icon"], info["title"], NavigationItemPosition.TOP)
        if key not in self._attached_keys:
            self._attached_keys.append(key)

    # ---------- Изменение состава модулей ----------

    def _shutdown_module_page(self, page):
        """Останавливает фоновые задачи страницы перед её удалением (модуль убран)."""
        candidates = [page]
        content = getattr(page, "content", None)
        if content is not None:
            candidates.append(content)
        for p in candidates:
            timer = getattr(p, "timer", None)
            if timer is not None:
                try:
                    timer.stop()
                except Exception:
                    logger.exception("Не удалось остановить таймер модуля")
            worker = getattr(p, "worker", None)
            if worker is not None and worker.isRunning():
                try:
                    worker.requestInterruption()
                    worker.wait(8000)
                except Exception:
                    logger.exception("Не удалось остановить фоновый поток модуля")

    def _rebuild_modules_ui(self, visible_keys):
        """Пересобирает вкладки окна: порядок как в реестре, убранные — вон."""
        # Анимации переключения на время пересборки отключаем: иначе смена текущей
        # вкладки откладывается до конца анимации.
        animation_was_enabled = self.stackedWidget.isAnimationEnabled()
        self.stackedWidget.setAnimationEnabled(False)
        try:
            # Запасной маршрут роутера и «якорь» не дают qfluentwidgets упасть,
            # когда снимается текущая (или последняя) вкладка.
            qrouter.setDefaultRouteKey(self.stackedWidget, self.ANCHOR_KEY)
            for key in list(self._attached_keys):
                page = self._module_pages.get(key)
                if page is not None:
                    self.removeInterface(page)
            self._attached_keys = []

            # Страницы модулей, убранных из окна, освобождаем (останавливая их потоки)
            for key in list(self._module_pages):
                if key not in self._added_keys:
                    page = self._module_pages.pop(key)
                    self._shutdown_module_page(page)
                    page.deleteLater()
                    if key == "peopleInterface":
                        self.people_interface = None
                    elif key == "scheduleInterface":
                        self.schedule_interface = None
                    elif key == "vacationInterface":
                        self.vacation_interface = None
                    elif key == "mailInterface":
                        self.mail_interface = None

            for key in visible_keys:
                self._attach_module(key)

            if visible_keys:
                qrouter.setDefaultRouteKey(self.stackedWidget, visible_keys[0])
                self.switchTo(self._module_pages[visible_keys[0]])
        finally:
            self.stackedWidget.setAnimationEnabled(animation_was_enabled)

    def apply_modules_config(self, added_keys, hidden_keys):
        """Применяет настройку модулей из «Настроек».

        added_keys  — модули, подключённые к окну;
        hidden_keys — подключённые, но скрытые из навигации (продолжают работать).
        Возвращает False, если не осталось ни одного видимого модуля.
        """
        known = self.module_keys()
        selected = set(added_keys or [])
        added = [k for k in known if k in selected]
        hidden = {k for k in (hidden_keys or []) if k in added}
        visible = [k for k in added if k not in hidden]
        if not visible:
            return False

        self._added_keys = added
        self._hidden_keys = hidden
        self._rebuild_modules_ui(visible)
        self._save_modules_state()
        self._apply_mail_autocheck()
        return True

    def _apply_mail_autocheck(self):
        """Если автопроверка почты включена, а модуль «Почта» добавлен (даже скрытый),
        заранее создаём страницу почты — иначе её таймер автопроверки не запустится."""
        page = self._module_pages.get("mailInterface")
        if page is None:
            return
        try:
            auto_enabled = self.db.get_mail_settings().get("auto_enabled") == "1"
        except Exception:
            logger.exception("Не удалось прочитать настройки почты")
            return
        if auto_enabled and hasattr(page, "ensure_loaded"):
            page.ensure_loaded()

    def _mail_page_loaded(self):
        """Загруженная страница почты (MailParserPage) или None."""
        page = self._module_pages.get("mailInterface")
        if page is None:
            return None
        return getattr(page, "content", None)

    # ---------- Вкладки (ленивые фабрики) ----------

    def _create_schedule_page(self):
        from app.schedule.schedule_page import ShiftSchedulePage
        return ShiftSchedulePage(self)

    def _create_vacation_page(self):
        from app.vacation.vacation_page import VacationSchedulePage
        return VacationSchedulePage(self)

    def _create_mail_page(self):
        from app.mail.mail_parser_tab import MailParserPage
        page = MailParserPage(self)
        show_reload = self.settings.value("show_reload_mail_btn", True, type=bool)
        page.set_reload_button_visible(show_reload)
        return page

    # ---------- Тема, настройки, закрытие ----------

    def _update_theme_btn_text(self):
        if self.people_interface is not None:
            self.people_interface.set_theme_label(
                "Тёмная тема" if self.current_theme == "light" else "Светлая тема"
            )

    def toggle_theme(self):
        self.current_theme = "dark" if self.current_theme == "light" else "light"
        setTheme(Theme.DARK if self.current_theme == "dark" else Theme.LIGHT)
        QApplication.instance().setStyleSheet(theme_qss(self.current_theme))
        self.settings.setValue("theme", self.current_theme)
        apply_dark_titlebar(self)
        self._update_theme_btn_text()

    def open_app_settings(self):
        cur_val = self.settings.value("show_reload_mail_btn", True, type=bool)
        dlg = AppSettingsDialog(
            cur_val, self,
            modules=[(m["key"], m["title"]) for m in self.MODULES],
            added_keys=list(self._added_keys),
            hidden_keys=set(self._hidden_keys),
            dark_theme=(self.current_theme == "dark"),
            db=self.db,
        )
        if not dlg.exec():
            return

        new_val = dlg.get_show_reload_mail_btn()
        self.settings.setValue("show_reload_mail_btn", new_val)
        mail = self._mail_page_loaded()
        if mail is not None:
            mail.set_reload_button_visible(new_val)

        added, hidden = dlg.get_modules_config()
        if not self.apply_modules_config(added, hidden):
            InfoBar.warning(
                title="Модули", content="Должен остаться хотя бы один модуль в главном окне.",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=3500, parent=self
            )
            return

        new_theme = "dark" if dlg.get_dark_theme() else "light"
        if new_theme != self.current_theme:
            self.current_theme = new_theme
            setTheme(Theme.DARK if new_theme == "dark" else Theme.LIGHT)
            QApplication.instance().setStyleSheet(theme_qss(new_theme))
            self.settings.setValue("theme", new_theme)
            apply_dark_titlebar(self)
            self._update_theme_btn_text()

        InfoBar.success(
            title="Сохранено",
            content="Настройки интерфейса обновлены",
            orient=Qt.Orientation.Horizontal,
            isClosable=True,
            position=InfoBarPosition.TOP,
            duration=2500,
            parent=self
        )

    def showEvent(self, event):
        super().showEvent(event)
        apply_dark_titlebar(self)

    def closeEvent(self, event):
        mail = self._mail_page_loaded()
        if mail is not None and mail.worker and mail.worker.isRunning():
            mail.timer.stop()
            # Кооперативная остановка: воркер сам прервёт работу между письмами
            # (terminate() может убить поток посреди записи в SQLite и повредить базу).
            mail.worker.requestInterruption()
            if self.people_interface is not None:
                self.people_interface.set_status("Остановка фоновой проверки почты...")
            if not mail.worker.wait(8000):
                mail.worker.wait(4000)
        super().closeEvent(event)



