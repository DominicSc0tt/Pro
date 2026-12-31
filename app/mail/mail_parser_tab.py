from __future__ import annotations

import os
import json
import shutil
import subprocess
import html
import logging
from PyQt6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QTableWidget, QTableWidgetItem,
    QLabel, QGroupBox, QHeaderView, QAbstractItemView, QListWidget,
    QListWidgetItem, QSplitter, QStackedWidget, QScrollArea,
    QTextBrowser, QTabWidget, QStyledItemDelegate
)
from PyQt6.QtCore import Qt, QTimer, QThread, pyqtSignal
from PyQt6.QtGui import QColor, QPixmap, QImage, QPalette
from qfluentwidgets import (
    PushButton, PrimaryPushButton, TextEdit, MessageBox,
    InfoBar, InfoBarPosition, FluentIcon as FIF
)
from app.core.database import DatabaseManager
from app.core.paths import DB_PATH
from app.flow_layout import FlowLayout

# mail_settings / mail_worker / mail_doc_parser / file_preview_helper
# импортируются лениво — внутри методов, которым они действительно нужны.

logger = logging.getLogger(__name__)


class _PreviewWorker(QThread):
    """Фоновая подготовка предпросмотра Word/Excel.

    Тяжёлая часть — COM-конвертация .doc/.xls через Word/Excel — выполняется
    в этом потоке, чтобы не блокировать главный поток GUI.
    """
    done = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, filepath: str, parent=None):
        super().__init__(parent)
        self.filepath = filepath
        self.is_word = os.path.splitext(filepath)[1].lower() in (".docx", ".doc")

    def run(self):
        try:
            from app.mail import file_preview_helper as preview_helper
            if self.is_word:
                result = preview_helper.docx_to_html(self.filepath)
            else:
                result = preview_helper.read_excel_sheets(self.filepath)
            self.done.emit(result)
        except Exception as e:
            logger.exception("Ошибка подготовки предпросмотра вложения")
            self.failed.emit(str(e))


class _OcrWorker(QThread):
    """Фоновое распознавание вложений и пересчёт анализа письма (OCR)."""
    progress = pyqtSignal(str)
    done = pyqtSignal(int, str, str, str)  # email_id, категория, срок, текст
    failed = pyqtSignal(str)

    def __init__(self, email_id: int, subject: str, folder_path: str, kw_map: dict, parent=None):
        super().__init__(parent)
        self.email_id = email_id
        self.subject = subject
        self.folder_path = folder_path
        self.kw_map = kw_map

    def run(self):
        try:
            from app.mail import mail_doc_parser as doc_parser
            combined_text = f"{self.subject}\n"
            if self.folder_path and os.path.exists(self.folder_path):
                for fname in sorted(os.listdir(self.folder_path)):
                    fpath = os.path.join(self.folder_path, fname)
                    if os.path.isfile(fpath):
                        self.progress.emit(f"Распознавание: {fname}...")
                        combined_text += f"\n--- Файл: {fname} ---\n"
                        combined_text += doc_parser.extract_text_from_file(fpath)
            new_cat = doc_parser.classify_text(combined_text, self.kw_map)
            new_dl = doc_parser.find_deadline(combined_text)
            self.done.emit(self.email_id, new_cat, new_dl, combined_text[:15000])
        except Exception as e:
            logger.exception("Ошибка пересчёта OCR")
            self.failed.emit(str(e))


class MailParserPage(QWidget):
    def __init__(self, parent: QWidget | None = None, db_path: str = DB_PATH):
        super().__init__(parent)
        self.db_path = db_path
        self.db = DatabaseManager(db_path)
        self.worker = None
        self._preview_worker = None
        self._preview_workers = []
        self._ocr_worker = None
        self._ocr_row = -1
        self.current_pdf_images = []
        self.current_pdf_page = 0
        self.current_zoom_width = 540
        self._init_ui()
        self._setup_timer()
        self.load_emails()

    def _load_settings(self) -> dict:
        return self.db.get_mail_settings()

    def _save_settings(self, settings: dict) -> None:
        self.db.save_mail_settings(settings)

    def _init_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 12, 24, 8)
        layout.setSpacing(10)

        # Панель действий — FlowLayout: при узком (неразвёрнутом) окне кнопки
        # переносятся на следующую строку, а не сжимаются с обрезанным текстом.
        top_widget = QWidget()
        top = FlowLayout(top_widget, h_spacing=6, v_spacing=6)
        self.btn_check = PrimaryPushButton(FIF.SYNC, "Проверить почту")
        self.btn_settings = PushButton(FIF.SETTING, "Настройки")
        self.btn_open_folder = PushButton(FIF.FOLDER, "Папка")
        self.btn_toggle_status = PushButton(FIF.ACCEPT, "Исполнено")
        self.btn_reparse = PushButton(FIF.UPDATE, "Пересчитать OCR")
        self.btn_reload_mail = PushButton(FIF.HISTORY, "Удалить (скачать при проверке)")
        self.btn_delete_forever = PushButton(FIF.DELETE, "Удалить полностью")

        self.btn_check.clicked.connect(lambda: self.run_check(is_auto=False))
        self.btn_settings.clicked.connect(self.open_settings)
        self.btn_open_folder.clicked.connect(self.open_selected_folder)
        self.btn_toggle_status.clicked.connect(self.toggle_status)
        self.btn_reparse.clicked.connect(self.reparse_selected_email)
        self.btn_reload_mail.clicked.connect(self.delete_and_reload_email)
        self.btn_delete_forever.clicked.connect(self.delete_email_permanently)

        self.status_lbl = QLabel("Ожидание проверки")
        for btn in (
            self.btn_check, self.btn_settings, self.btn_open_folder,
            self.btn_toggle_status, self.btn_reparse,
            self.btn_reload_mail, self.btn_delete_forever
        ):
            top.addWidget(btn)
        top.addWidget(self.status_lbl)
        layout.addWidget(top_widget)
        main_splitter = QSplitter(Qt.Orientation.Vertical)

        self.table = QTableWidget()
        self.table.setColumnCount(8)
        self.table.setHorizontalHeaderLabels([
            "ID", "Получено", "Ящик", "Отправитель", "Тема письма",
            "Срок исполнения", "Категория / Файлы", "Статус"
        ])
        self.table.setColumnHidden(0, True)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setAlternatingRowColors(True)

        hdr = self.table.horizontalHeader()
        hdr.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnWidth(1, 130)
        self.table.setColumnWidth(2, 135)
        self.table.setColumnWidth(3, 210)
        self.table.setColumnWidth(5, 140)
        self.table.setColumnWidth(6, 200)
        self.table.setColumnWidth(7, 95)

        self.table.itemSelectionChanged.connect(self.on_email_selected)
        main_splitter.addWidget(self.table)

        bottom_splitter = QSplitter(Qt.Orientation.Horizontal)

        mail_group = QGroupBox("Текст письма и сводка")
        m_layout = QVBoxLayout(mail_group)
        self.preview_text = TextEdit()
        self.preview_text.setReadOnly(True)
        self.preview_text.setPlaceholderText("Выберите письмо в таблице выше...")
        m_layout.addWidget(self.preview_text)
        bottom_splitter.addWidget(mail_group)

        att_group = QGroupBox("Вложенные файлы (двойной клик — открыть файл)")
        att_layout = QVBoxLayout(att_group)

        self.att_list = QListWidget()
        self.att_list.setMaximumHeight(90)
        self.att_list.itemSelectionChanged.connect(self.on_attachment_selected)
        self.att_list.itemDoubleClicked.connect(self.open_attachment_external)
        att_layout.addWidget(self.att_list)

        nav_bar = QHBoxLayout()
        self.btn_prev_page = PushButton(FIF.LEFT_ARROW, "")
        self.btn_next_page = PushButton(FIF.RIGHT_ARROW, "")
        self.page_lbl = QLabel("Страница: -")
        self.btn_zoom_out = PushButton(FIF.ZOOM_OUT, "")
        self.btn_zoom_in = PushButton(FIF.ZOOM_IN, "")
        self.btn_open_file = PushButton(FIF.DOCUMENT, "Открыть в программе")

        for b in (self.btn_prev_page, self.btn_next_page, self.btn_zoom_out, self.btn_zoom_in):
            b.setFixedWidth(34)

        self.btn_prev_page.clicked.connect(self._prev_pdf_page)
        self.btn_next_page.clicked.connect(self._next_pdf_page)
        self.btn_zoom_out.clicked.connect(self._zoom_out)
        self.btn_zoom_in.clicked.connect(self._zoom_in)
        self.btn_open_file.clicked.connect(self.open_attachment_external)

        nav_bar.addWidget(self.btn_prev_page)
        nav_bar.addWidget(self.page_lbl)
        nav_bar.addWidget(self.btn_next_page)
        nav_bar.addSpacing(10)
        nav_bar.addWidget(self.btn_zoom_out)
        nav_bar.addWidget(self.btn_zoom_in)
        nav_bar.addStretch(1)
        nav_bar.addWidget(self.btn_open_file)
        att_layout.addLayout(nav_bar)

        self.file_viewer_stack = QStackedWidget()

        self.img_scroll = QScrollArea()
        self.img_scroll.setWidgetResizable(True)
        self.img_label = QLabel("Выберите вложение из списка выше для предпросмотра")
        self.img_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.img_scroll.setWidget(self.img_label)

        self.word_browser = QTextBrowser()
        self.word_browser.setOpenExternalLinks(False)
        self.word_browser.setStyleSheet("QTextBrowser { background-color: #ffffff; color: #111111; }")

        self.excel_tabs = QTabWidget()

        self.file_viewer_stack.addWidget(self.img_scroll)
        self.file_viewer_stack.addWidget(self.word_browser)
        self.file_viewer_stack.addWidget(self.excel_tabs)
        att_layout.addWidget(self.file_viewer_stack, 1)

        bottom_splitter.addWidget(att_group)
        bottom_splitter.setSizes([420, 580])

        main_splitter.addWidget(bottom_splitter)
        main_splitter.setSizes([300, 400])
        layout.addWidget(main_splitter, 1)

    def set_reload_button_visible(self, visible: bool) -> None:
        self.btn_reload_mail.setVisible(bool(visible))
    def _setup_timer(self) -> None:
        self.timer = QTimer(self)
        self.timer.timeout.connect(lambda: self.run_check(is_auto=True))
        self._apply_timer_settings()

    def _apply_timer_settings(self) -> None:
        cfg = self._load_settings()
        if cfg.get("auto_enabled") == "1":
            mins = max(1, int(cfg.get("interval_min", 15)))
            self.timer.start(mins * 60 * 1000)
            self.status_lbl.setText(f"Автопроверка: каждые {mins} мин.")
        else:
            self.timer.stop()
            self.status_lbl.setText("Автопроверка отключена")

    def open_settings(self) -> None:
        from app.mail.mail_settings import MailSettingsDialog
        dlg = MailSettingsDialog(self._load_settings(), self)
        if dlg.exec():
            self._save_settings(dlg.get_settings())
            self._apply_timer_settings()
            InfoBar.success(
                title="Сохранено", content="Настройки почты и расписания обновлены",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=3000, parent=self.window()
            )

    def run_check(self, is_auto: bool = False) -> None:
        if self.worker and self.worker.isRunning():
            return
        cfg = self._load_settings()
        if not cfg.get("personal_email"):
            if not is_auto:
                self.open_settings()
            return

        self.btn_check.setEnabled(False)
        from app.mail.mail_worker import MailWorker
        self.worker = MailWorker(cfg, self.db_path)
        self.worker.progress.connect(self.status_lbl.setText)
        self.worker.finished_ok.connect(self._on_check_finished)
        self.worker.error.connect(lambda err: self._on_check_error(err, is_auto))
        self.worker.start()

    def _on_check_finished(self, count: int) -> None:
        self.btn_check.setEnabled(True)
        self._apply_timer_settings()
        self.load_emails()
        if count > 0:
            InfoBar.success(
                title="Новая почта", content=f"Загружено новых писем: {count}",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=5000, parent=self.window()
            )

    def _on_check_error(self, err: str, is_auto: bool = False) -> None:
        self.btn_check.setEnabled(True)
        self.status_lbl.setText("Ошибка проверки")
        if not is_auto:
            InfoBar.error(
                title="Ошибка почты", content=err,
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=5000, parent=self.window()
            )

    def load_emails(self) -> None:
        rows = self.db.get_parsed_emails()

        self.table.setUpdatesEnabled(False)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            eid, rec_at, mbox, sender, subj, dl, cat, flist, stat, fpath = r
            self.table.setItem(i, 0, QTableWidgetItem(str(eid)))
            self.table.setItem(i, 1, QTableWidgetItem(str(rec_at or "")))
            self.table.setItem(i, 2, QTableWidgetItem(str(mbox or "")))
            self.table.setItem(i, 3, QTableWidgetItem(str(sender or "")))

            subj_item = QTableWidgetItem(str(subj or ""))
            subj_item.setData(Qt.ItemDataRole.UserRole, str(fpath or ""))
            self.table.setItem(i, 4, subj_item)

            dl_text = str(dl or "Не указан")
            dl_item = QTableWidgetItem(dl_text)
            if dl_text != "Не указан" and stat != "Исполнено":
                dl_item.setBackground(QColor(239, 108, 0, 90))
                f = dl_item.font()
                f.setBold(True)
                dl_item.setFont(f)
            self.table.setItem(i, 5, dl_item)

            cat_files = f"{cat} | {flist}" if flist else str(cat)
            self.table.setItem(i, 6, QTableWidgetItem(cat_files))

            st_item = QTableWidgetItem(str(stat or "В работе"))
            if stat == "Исполнено":
                st_item.setBackground(QColor(46, 125, 50, 80))
            self.table.setItem(i, 7, st_item)
        self.table.setUpdatesEnabled(True)

    def on_email_selected(self) -> None:
        row = self.table.currentRow()
        self._preview_worker = None
        self.att_list.clear()
        self.current_pdf_images = []
        self.current_pdf_page = 0
        self.page_lbl.setText("Страница: -")
        self.img_label.setPixmap(QPixmap())
        self.img_label.setText("Выберите вложение из списка выше")
        self.file_viewer_stack.setCurrentIndex(0)

        if row < 0:
            self.preview_text.clear()
            return

        email_id = int(self.table.item(row, 0).text())
        res = self.db.get_parsed_email(email_id)

        if res:
            subj, sender, rec_at, dl, flist, body, folder_path = res
            header = (
                f"ТЕМА: {subj}\n"
                f"ОТ КОГО: {sender}   |   ДАТА: {rec_at}\n"
                f"СРОК ИСПОЛНЕНИЯ: {dl}\n"
                f"{'=' * 50}\n\n"
            )
            self.preview_text.setPlainText(header + (body or ""))

            if folder_path and os.path.exists(folder_path):
                files = sorted(os.listdir(folder_path))
                for fname in files:
                    full_p = os.path.join(folder_path, fname)
                    if os.path.isfile(full_p):
                        item = QListWidgetItem(f"📄 {fname}")
                        item.setData(Qt.ItemDataRole.UserRole, full_p)
                        self.att_list.addItem(item)
                if self.att_list.count() > 0:
                    self.att_list.setCurrentRow(0)
            else:
                self.img_label.setText("У этого письма нет сохраненных вложений")
    def on_attachment_selected(self) -> None:
        # Результат предыдущего фонового предпросмотра больше не нужен
        self._preview_worker = None
        item = self.att_list.currentItem()
        if not item:
            return
        filepath = item.data(Qt.ItemDataRole.UserRole)
        if not filepath or not os.path.exists(filepath):
            return

        ext = os.path.splitext(filepath)[1].lower()
        self.current_pdf_images = []
        self.current_pdf_page = 0

        if ext in (".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"):
            self.file_viewer_stack.setCurrentIndex(0)
            self.page_lbl.setText("Изображение")
            from PIL import Image
            with Image.open(filepath) as im:
                self.current_pdf_images = [im.copy()]
            self._render_current_pdf_page()

        elif ext == ".pdf":
            self.file_viewer_stack.setCurrentIndex(0)
            try:
                # Кэшированный рендер страниц (file_preview_helper.render_pdf_pages)
                from app.mail import file_preview_helper as preview_helper
                self.current_pdf_images = list(preview_helper.render_pdf_pages(filepath))
                if self.current_pdf_images:
                    self._render_current_pdf_page()
                else:
                    self.img_label.setText("Не удалось отобразить страницы PDF")
            except Exception as e:
                self.img_label.setText(f"Ошибка предпросмотра PDF: {e}")

        elif ext in (".docx", ".doc", ".xlsx", ".xls"):
            # Предпросмотр Word/Excel (включая COM-конвертацию .doc/.xls) — в фоновом потоке
            self._start_preview_worker(filepath, ext)

        else:
            self.file_viewer_stack.setCurrentIndex(1)
            self.page_lbl.setText("Текстовый файл")
            try:
                with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
                    self.word_browser.setPlainText(f.read()[:20000])
            except Exception as e:
                self.word_browser.setPlainText(f"Файл не поддерживается для предпросмотра: {e}")

    def _start_preview_worker(self, filepath: str, ext: str) -> None:
        """Запускает фоновую подготовку предпросмотра Word/Excel.

        COM-конвертация .doc/.xls выполняется в отдельном потоке, поэтому
        главный поток GUI не замирает; в панели предпросмотра и в статусной
        строке показывается индикация загрузки.
        """
        is_word = ext in (".docx", ".doc")
        if is_word:
            self.file_viewer_stack.setCurrentIndex(1)
            self.word_browser.setHtml("<p style='color:#666;'>Загрузка предпросмотра...</p>")
            self.page_lbl.setText("Конвертация документа..." if ext == ".doc" else "Загрузка документа...")
        else:
            self.file_viewer_stack.setCurrentIndex(2)
            self.excel_tabs.clear()
            loading_lbl = QLabel("Загрузка предпросмотра таблицы...")
            loading_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.excel_tabs.addTab(loading_lbl, "Загрузка...")
            self.page_lbl.setText("Конвертация таблицы..." if ext == ".xls" else "Загрузка таблицы...")

        worker = _PreviewWorker(filepath, self)
        self._preview_workers.append(worker)
        worker.done.connect(self._on_preview_done)
        worker.failed.connect(self._on_preview_failed)
        worker.finished.connect(self._on_thread_finished)
        self._preview_worker = worker
        worker.start()

    def _on_preview_done(self, result: object) -> None:
        worker = self.sender()
        if worker is not self._preview_worker:
            return  # пользователь уже выбрал другое вложение
        if worker.is_word:
            self.page_lbl.setText("Документ Word")
            self.word_browser.setHtml(result)
        else:
            self.page_lbl.setText("Таблица Excel")
            self._populate_excel_tabs(result)

    def _on_preview_failed(self, err: str) -> None:
        worker = self.sender()
        if worker is not self._preview_worker:
            return
        self.page_lbl.setText("Ошибка предпросмотра")
        if worker.is_word:
            self.word_browser.setHtml(
                f"<p style='color:red;'>Ошибка предпросмотра Word: {html.escape(err)}</p>"
            )
        else:
            self.excel_tabs.clear()
            err_lbl = QLabel(f"Не удалось открыть таблицу: {err}")
            err_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            err_lbl.setWordWrap(True)
            self.excel_tabs.addTab(err_lbl, "Ошибка")

    def _on_thread_finished(self) -> None:
        worker = self.sender()
        if worker in self._preview_workers:
            self._preview_workers.remove(worker)
        if worker is self._preview_worker:
            self._preview_worker = None
        if worker is self._ocr_worker:
            self._ocr_worker = None
            self.btn_reparse.setEnabled(True)
        worker.deleteLater()

    def _render_current_pdf_page(self) -> None:
        if not self.current_pdf_images:
            return
        total = len(self.current_pdf_images)
        pil_img = self.current_pdf_images[self.current_pdf_page].convert("RGB")
        data = pil_img.tobytes("raw", "RGB")
        qimg = QImage(data, pil_img.width, pil_img.height, pil_img.width * 3, QImage.Format.Format_RGB888)
        pix = QPixmap.fromImage(qimg)
        scaled = pix.scaledToWidth(self.current_zoom_width, Qt.TransformationMode.SmoothTransformation)
        self.img_label.setPixmap(scaled)
        self.page_lbl.setText(f"Стр. {self.current_pdf_page + 1} из {total}")

    def _populate_excel_tabs(self, sheets: dict) -> None:
        self.excel_tabs.clear()
        for sheet_name, sdata in sheets.items():
            rows = sdata.get("rows", [])
            merges = sdata.get("merges", [])
            bold_cells = sdata.get("bold", set())

            tbl = QTableWidget()
            tbl.setItemDelegate(QStyledItemDelegate(tbl))
            tbl.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
            tbl.setWordWrap(True)

            pal = tbl.palette()
            pal.setColor(QPalette.ColorRole.Base, QColor("#ffffff"))
            pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#f8fafc"))
            pal.setColor(QPalette.ColorRole.Text, QColor("#000000"))
            pal.setColor(QPalette.ColorRole.WindowText, QColor("#000000"))
            tbl.setPalette(pal)

            tbl.setStyleSheet("""
                QTableWidget {
                    background-color: #ffffff;
                    color: #000000;
                    gridline-color: #cbd5e1;
                    font-size: 9.5pt;
                }
                QTableWidget::item {
                    color: #000000;
                }
                QHeaderView::section {
                    background-color: #e2e8f0;
                    color: #0f172a;
                    padding: 4px;
                    border: 1px solid #cbd5e1;
                }
            """)

            if rows:
                max_cols = max(len(r) for r in rows)
                tbl.setRowCount(len(rows))
                tbl.setColumnCount(max_cols)

                for r_idx, r_vals in enumerate(rows):
                    for c_idx, val in enumerate(r_vals):
                        cell_item = QTableWidgetItem(val)
                        cell_item.setForeground(QColor("#000000"))
                        if (r_idx, c_idx) in bold_cells:
                            f = cell_item.font()
                            f.setBold(True)
                            cell_item.setFont(f)
                            cell_item.setBackground(QColor("#f1f5f9"))
                        else:
                            cell_item.setBackground(QColor("#ffffff"))
                        tbl.setItem(r_idx, c_idx, cell_item)

                for r0, c0, r_span, c_span in merges:
                    tbl.setSpan(r0, c0, r_span, c_span)
                    top_item = tbl.item(r0, c0)
                    if top_item:
                        top_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter | Qt.AlignmentFlag.AlignVCenter)

                tbl.resizeColumnsToContents()
                for c_idx in range(max_cols):
                    if tbl.columnWidth(c_idx) > 240:
                        tbl.setColumnWidth(c_idx, 240)
                    elif tbl.columnWidth(c_idx) < 45:
                        tbl.setColumnWidth(c_idx, 45)

                tbl.resizeRowsToContents()
                for r_idx in range(len(rows)):
                    h = tbl.rowHeight(r_idx)
                    if h > 60:
                        tbl.setRowHeight(r_idx, 60)
                    elif h < 24:
                        tbl.setRowHeight(r_idx, 24)

            self.excel_tabs.addTab(tbl, sheet_name)

    def _zoom_in(self) -> None:
        if self.current_pdf_images and self.current_zoom_width < 1400:
            self.current_zoom_width += 120
            self._render_current_pdf_page()

    def _zoom_out(self) -> None:
        if self.current_pdf_images and self.current_zoom_width > 300:
            self.current_zoom_width -= 120
            self._render_current_pdf_page()

    def _prev_pdf_page(self) -> None:
        if self.current_pdf_images and self.current_pdf_page > 0:
            self.current_pdf_page -= 1
            self._render_current_pdf_page()

    def _next_pdf_page(self) -> None:
        if self.current_pdf_images and self.current_pdf_page < len(self.current_pdf_images) - 1:
            self.current_pdf_page += 1
            self._render_current_pdf_page()

    def open_attachment_external(self) -> None:
        item = self.att_list.currentItem()
        if not item:
            return
        filepath = item.data(Qt.ItemDataRole.UserRole)
        if filepath and os.path.exists(filepath):
            os.startfile(os.path.normpath(filepath))

    def open_selected_folder(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        folder = self.table.item(row, 4).data(Qt.ItemDataRole.UserRole)
        if folder and os.path.exists(folder):
            subprocess.Popen(["explorer", os.path.normpath(folder)])
        else:
            InfoBar.warning(
                title="Нет папки", content="Для этого письма вложения не сохранялись или папка удалена.",
                orient=Qt.Orientation.Horizontal, isClosable=True,
                position=InfoBarPosition.TOP, duration=3000, parent=self.window()
            )

    def toggle_status(self) -> None:
        row = self.table.currentRow()
        if row < 0:
            return
        email_id = int(self.table.item(row, 0).text())
        cur_status = self.table.item(row, 7).text()
        new_status = "В работе" if cur_status == "Исполнено" else "Исполнено"
        self.db.set_email_status(email_id, new_status)
        self.load_emails()
        self.table.selectRow(row)

    def reparse_selected_email(self) -> None:
        if self._ocr_worker is not None:
            return  # распознавание уже выполняется
        row = self.table.currentRow()
        if row < 0:
            return
        email_id = int(self.table.item(row, 0).text())
        cfg = self._load_settings()
        from app.mail.mail_settings import DEFAULT_KEYWORDS
        kw_map = json.loads(cfg.get("keywords_json", json.dumps(DEFAULT_KEYWORDS)))

        res = self.db.get_parsed_email_subject_folder(email_id)
        if not res:
            return

        subj, folder_path = res
        self.btn_reparse.setEnabled(False)
        self._ocr_row = row
        self.status_lbl.setText("Распознавание вложений (OCR)...")
        worker = _OcrWorker(email_id, subj, folder_path, kw_map, self)
        self._ocr_worker = worker
        worker.progress.connect(self.status_lbl.setText)
        worker.done.connect(self._on_ocr_done)
        worker.failed.connect(self._on_ocr_failed)
        worker.finished.connect(self._on_thread_finished)
        worker.start()

    def _on_ocr_done(self, email_id: int, new_cat: str, new_dl: str, text_preview: str) -> None:
        if self.sender() is not self._ocr_worker:
            return
        self.btn_reparse.setEnabled(True)
        self.status_lbl.setText("Пересчёт OCR завершён")
        self.db.update_parsed_email_analysis(email_id, text_preview, new_cat, new_dl)
        self.load_emails()
        if 0 <= self._ocr_row < self.table.rowCount():
            self.table.selectRow(self._ocr_row)
        InfoBar.success(
            title="Пересчитано", content=f"Найденный срок: {new_dl}",
            orient=Qt.Orientation.Horizontal, isClosable=True,
            position=InfoBarPosition.TOP, duration=3000, parent=self.window()
        )

    def _on_ocr_failed(self, err: str) -> None:
        if self.sender() is not self._ocr_worker:
            return
        self.btn_reparse.setEnabled(True)
        self.status_lbl.setText("Ошибка распознавания OCR")
        InfoBar.error(
            title="Ошибка OCR", content=err,
            orient=Qt.Orientation.Horizontal, isClosable=True,
            position=InfoBarPosition.TOP, duration=5000, parent=self.window()
        )

    def delete_and_reload_email(self) -> None:
        """Удаляет письмо и его файлы из локальной базы; при следующей проверке оно скачается снова."""
        row = self.table.currentRow()
        if row < 0:
            return
        email_id = int(self.table.item(row, 0).text())
        subj = self.table.item(row, 4).text()

        confirm = MessageBox(
            "Удалить письмо из списка?",
            f"Письмо «{subj}» и его файлы будут удалены.\n"
            "При следующей проверке почты оно будет загружено заново.",
            self.window()
        )
        confirm.yesButton.setText("Удалить")
        confirm.cancelButton.setText("Отмена")
        if not confirm.exec():
            return

        res = self.db.get_parsed_email_subject_folder(email_id)
        folder = res[1] if res else None
        if folder and os.path.exists(folder):
            shutil.rmtree(folder, ignore_errors=True)
        self.db.delete_parsed_email(email_id)

        self.load_emails()
        self.on_email_selected()
        InfoBar.info(
            title="Удалено из списка",
            content="Письмо удалено и будет загружено снова при следующей проверке почты.",
            orient=Qt.Orientation.Horizontal, isClosable=True,
            position=InfoBarPosition.TOP, duration=3500, parent=self.window()
        )

    def delete_email_permanently(self) -> None:
        """Полностью удаляет письмо и все его файлы без возможности повторного скачивания."""
        row = self.table.currentRow()
        if row < 0:
            return
        email_id = int(self.table.item(row, 0).text())
        subj = self.table.item(row, 4).text()

        confirm = MessageBox(
            "Удалить письмо полностью?",
            f"Письмо «{subj}» и все вложенные файлы будут безвозвратно удалены с диска.\n"
            "Повторно из почты оно скачиваться не будет.",
            self.window()
        )
        confirm.yesButton.setText("Удалить навсегда")
        confirm.cancelButton.setText("Отмена")
        if not confirm.exec():
            return

        res = self.db.get_parsed_email_subject_folder(email_id)
        folder = res[1] if res else None
        if folder and os.path.exists(folder):
            shutil.rmtree(folder, ignore_errors=True)
        self.db.mark_parsed_email_deleted(email_id)

        self.load_emails()
        self.on_email_selected()
        InfoBar.info(
            title="Удалено",
            content="Письмо и файлы удалены без возможности повторного скачивания.",
            orient=Qt.Orientation.Horizontal, isClosable=True,
            position=InfoBarPosition.TOP, duration=3500, parent=self.window()
        )
