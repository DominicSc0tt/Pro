"""Оформление приложения: светлая и тёмная темы (QSS)."""

LIGHT_QSS = """
* { font-family: 'Segoe UI', 'PT Sans', sans-serif; font-size: 12pt; }
QMainWindow, QDialog { background-color: #f4f6fa; }
QGroupBox { background: #ffffff; border: 1px solid #d9e0ea; border-radius: 10px; margin-top: 16px; padding: 12px 10px 10px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 14px; top: 4px; padding: 0 6px; color: #06090e; font-size: 12pt; font-weight: 700; }
QLabel { color: #06090e; background: transparent; font-size: 12pt; }
QCheckBox, QRadioButton { color: #06090e; background: transparent; spacing: 8px; }
QComboBox, QDateEdit, QSpinBox {
    background: #ffffff; color: #0a0e14;
    border: 1px solid #c8d2e0; border-radius: 6px; padding: 5px 8px;
}
QComboBox QAbstractItemView {
    background: #ffffff; color: #2b3440; border: 1px solid #d3dae5;
    selection-background-color: #e1ecff; selection-color: #2b3440;
}
QComboBox:focus, QDateEdit:focus, QSpinBox:focus { border: 1px solid #2f7cf6; }
QComboBox:hover, QDateEdit:hover, QSpinBox:hover { border: 1px solid #c8d2e0; }
QTableWidget {
    background: #ffffff; alternate-background-color: #f8fafd;
    color: #06090e; font-size: 12pt;
    gridline-color: #e8edf4; border: 1px solid #e2e7ef; border-radius: 8px;
    selection-background-color: #dcebff; selection-color: #1b2733;
}
QTableWidget::item { color: #06090e; padding: 4px; }
QHeaderView::section {
    background: #eef2f8; color: #06090e; font-weight: 800; padding: 8px 9px;
    border: none; border-right: 1px solid #e2e7ef; border-bottom: 1px solid #e2e7ef;
}
QListWidget { background: #ffffff; border: 1px solid #d3dae5; border-radius: 6px; color: #2b3440; }
QListWidget::item { padding: 4px; }
QListWidget::item:selected { background: #dcebff; color: #1b2733; }
QSplitter::handle { background: #e2e7ef; width: 3px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #c3ccd8; border-radius: 5px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #a5b1c0; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #c3ccd8; border-radius: 5px; min-width: 30px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QMenu { background: #ffffff; border: 1px solid #e2e7ef; padding: 4px; }
QMenu::item { padding: 5px 18px; border-radius: 4px; }
QMenu::item:selected { background: #e1ecff; color: #2b3440; }
QToolTip { background: #2b3440; color: #ffffff; border: none; padding: 4px; }
QCalendarWidget { background: #ffffff; border: 1px solid #d3dae5; }
QCalendarWidget QWidget { background: #ffffff; color: #2b3440; }
QCalendarWidget QHeaderView::section {
    background: #eef2f8; color: #2b3440; border: none; padding: 4px;
}
QStatusBar { background: #ffffff; color: #3a4652; border-top: 1px solid #e2e7ef; }

QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QAbstractScrollArea { background: transparent; }
QAbstractScrollArea::corner { background: #e2e7ef; }
QTableCornerButton::section { background: #f0f3f9; border: none; }
QTabWidget::pane {
    background: #ffffff; border: 1px solid #d9e0ea; border-radius: 8px; top: -1px;
}
QTabBar::tab {
    background: #eef2f8; color: #2b3440; border: 1px solid #d9e0ea;
    border-bottom: none; border-top-left-radius: 6px; border-top-right-radius: 6px;
    padding: 6px 14px; margin-right: 3px;
}
QTabBar::tab:hover { background: #e1ecff; }
QTabBar::tab:selected {
    background: #ffffff; color: #06090e; font-weight: 700;
    border-bottom: 2px solid #7b5cf6;
}
"""
DARK_QSS = """
* { font-family: 'Segoe UI', 'PT Sans', sans-serif; font-size: 12pt; }
QMainWindow, QDialog { background-color: #0b0c12; }
QGroupBox { background: #12141f; border: 1px solid #3a3f58; border-radius: 12px; margin-top: 16px; padding: 12px; font-weight: 600; }
QGroupBox::title { subcontrol-origin: margin; subcontrol-position: top left; left: 16px; top: 4px; padding: 0 6px; color: #ffffff; font-size: 12pt; font-weight: 700; }
QLabel { color: #f5f6fa; background: transparent; }
QCheckBox, QRadioButton { color: #f5f6fa; background: transparent; spacing: 8px; }
QComboBox, QDateEdit, QSpinBox {
    background: #171a28; color: #f5f6fa;
    border: 1px solid #3a3f58; border-radius: 8px; padding: 5px 10px;
    selection-background-color: #5b3fd6; selection-color: #ffffff;
}
QComboBox QAbstractItemView {
    background: #12141f; color: #f5f6fa; border: 1px solid #3a3f58;
    selection-background-color: #5b3fd6; selection-color: #ffffff;
}
QComboBox::drop-down { border: none; width: 22px; }
QComboBox:focus, QDateEdit:focus, QSpinBox:focus { border: 1px solid #7b5cf6; }
QComboBox:hover, QDateEdit:hover, QSpinBox:hover { border: 1px solid #3a3f58; }
QTableWidget {
    background-color: #12141f; alternate-background-color: #171a28;
    color: #ffffff; font-size: 12pt;
    gridline-color: #3a3f58; border: 1px solid #3a3f58; border-radius: 10px;
    selection-background-color: #5b3fd6; selection-color: #ffffff;
}
QTableWidget::item { color: #ffffff; padding: 4px; }
QTableWidget QWidget { background-color: #12141f; }
QTableCornerButton::section { background: #171a28; border: none; }
QHeaderView::section {
    background: #171a28; color: #ffffff; font-weight: 800; padding: 8px 10px;
    border: none; border-right: 1px solid #3a3f58; border-bottom: 1px solid #3a3f58;
}
QListWidget { background: #171a28; border: 1px solid #3a3f58; border-radius: 8px; color: #f5f6fa; }
QListWidget::item { padding: 5px; border-radius: 4px; }
QListWidget::item:selected { background: #5b3fd6; color: #ffffff; }
QSplitter::handle { background: #3a3f58; width: 3px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #4a5178; border-radius: 5px; min-height: 30px; }
QScrollBar::handle:vertical:hover { background: #5d6590; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 2px; }
QScrollBar::handle:horizontal { background: #4a5178; border-radius: 5px; min-width: 30px; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }
QMenu { background: #12141f; border: 1px solid #3a3f58; padding: 5px; }
QMenu::item { padding: 6px 20px; border-radius: 6px; color: #f5f6fa; }
QMenu::item:selected { background: #5b3fd6; color: #ffffff; }
QToolTip { background: #06070c; color: #f5f6fa; border: 1px solid #3a3f58; padding: 5px; }
QCalendarWidget { background: #12141f; border: 1px solid #3a3f58; }
QCalendarWidget QWidget { background: #12141f; color: #f5f6fa; }
QCalendarWidget QAbstractItemView:enabled {
    color: #f5f6fa; selection-background-color: #5b3fd6; selection-color: #ffffff;
    alternate-background-color: #12141f;
}
QCalendarWidget QHeaderView::section {
    background: #171a28; color: #f5f6fa; border: none; padding: 4px;
}
QCalendarWidget QSpinBox { background: #171a28; color: #f5f6fa; }
QCalendarWidget #qt_calendar_navigationbar { background: #171a28; border-bottom: 1px solid #3a3f58; }
QCalendarWidget #qt_calendar_monthbutton, QCalendarWidget #qt_calendar_yearbutton {
    background: transparent; color: #f5f6fa;
}
QStatusBar { background: #0f1119; color: #ffffff; border-top: 1px solid #3a3f58; }
QDateEdit::drop-down { border: none; width: 20px; }

QScrollArea { background: transparent; border: none; }
QScrollArea > QWidget > QWidget { background: transparent; }
QAbstractScrollArea { background: transparent; }
QAbstractScrollArea::corner { background: #0f1119; }
QTabWidget::pane {
    background: #12141f; border: 1px solid #3a3f58; border-radius: 10px; top: -1px;
}
QTabWidget > QStackedWidget > QWidget { background: #12141f; }
QTabWidget::tab-bar { left: 6px; }
QTabBar::tab {
    background: #171a28; color: #b8bfd6; border: 1px solid #3a3f58;
    border-bottom: none; border-top-left-radius: 8px; border-top-right-radius: 8px;
    padding: 7px 16px; margin-right: 4px;
}
QTabBar::tab:hover { background: #22263a; color: #ffffff; }
QTabBar::tab:selected {
    background: #12141f; color: #ffffff; font-weight: 700;
    border-bottom: 2px solid #7b5cf6;
}
"""


def theme_qss(name):
    """QSS для темы по её имени: 'dark' — тёмная, иначе светлая."""
    return LIGHT_QSS if name != "dark" else DARK_QSS


def apply_dark_titlebar(widget):
    """Включает тёмную/светлую системную шапку окна (Windows 10/11) по текущей теме."""
    import sys
    if sys.platform != "win32" or widget is None:
        return
    try:
        import ctypes
        from qfluentwidgets import isDarkTheme
        hwnd = int(widget.winId())
        value = ctypes.c_int(1 if isDarkTheme() else 0)
        dwm = ctypes.windll.dwmapi
        # 20 — Windows 11 и новые сборки Win10, 19 — более ранние сборки Win10.
        if dwm.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value)) != 0:
            dwm.DwmSetWindowAttribute(hwnd, 19, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:
        pass
