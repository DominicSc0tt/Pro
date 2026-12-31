"""Ленивая обёртка для тяжёлых вкладок: содержимое создаётся при первом показе."""
from PyQt6.QtWidgets import QWidget, QVBoxLayout


class LazyPage(QWidget):
    """Страница-контейнер: тяжёлый виджет создаётся фабрикой один раз при первом показе."""

    def __init__(self, factory, parent=None):
        super().__init__(parent)
        self._factory = factory
        self._widget = None
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

    @property
    def is_loaded(self) -> bool:
        return self._widget is not None

    @property
    def content(self):
        """Загруженный виджет или None (если вкладку ещё не открывали)."""
        return self._widget

    def ensure_loaded(self):
        if self._widget is None:
            self._widget = self._factory()
            self._layout.addWidget(self._widget)
        return self._widget

    def showEvent(self, event):
        # qfluentwidgets переключает вкладки через QStackedWidget.setCurrentIndex —
        # showEvent срабатывает только у реально открываемой вкладки.
        self.ensure_loaded()
        super().showEvent(event)
