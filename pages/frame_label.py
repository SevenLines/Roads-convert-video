"""Метка кадра видео: картинка с подписью и перемотка колесом/кликами.

Виджет объявлен в ``ui/main_window.ui`` как promoted-виджет ``FrameLabel``,
поэтому внешний вид (размер, выравнивание, tooltip) правится в дизайнере,
а здесь остаётся только поведение:

* показать кадр с подписью, сохранив исходник для перерисовки
  и для пересчёта под новый размер;
* сообщить наружу о жесте колесом или кликом через сигнал ``step_requested``,
  а не обращением к ``TrackMap`` напрямую.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPixmap
from PySide6.QtWidgets import QLabel


class FrameLabel(QLabel):
    """QLabel под единственный листаемый кадр видео."""

    #: Размер метки изменился (окно, сплиттер) — кадр нужно перерисовать
    resized = Signal()
    #: Пользователь прокрутил колесо/кликнул: роль, направление, кадров, в секундах
    step_requested = Signal(str, int, int, bool)

    def __init__(self, parent=None, text=""):
        super().__init__(text, parent)
        #: Какую точку маршрута показывает метка ('start'/'end')
        self._role = ""
        #: Размер, под который масштабируется кадр. Постоянный: иначе sizeHint
        #: меняется от кадра к кадру и раскладка дёргается при перемотке.
        self._frame_box = None
        #: Исходный кадр и подпись — чтобы перерисовать после resize
        self._raw = None  # (pixmap, caption, time)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setCursor(Qt.SizeVerCursor)

    # ---------- Роль ----------

    def set_role(self, role):
        """Назначить роль метки: кадр начала или конца ролика."""
        self._role = role
        return self

    # ---------- Показ кадра ----------

    def set_frame(self, pixmap, caption="", time=None, tooltip=None):
        """Показать кадр с подписью.

        ``pixmap=None`` — ffmpeg не отдал кадр: оставляем прежний, чтобы не
        было пустой метки и мерцания. Размер берём постоянный (``_frame_box``),
        чтобы метка не меняла sizeHint от картинки к картинке.
        """
        if pixmap is not None:
            box = self._frame_box or (self.width() or 200, self.height() or 100)
            # Сначала уменьшаем, потом подписываем: иначе шрифт «съедается»
            scaled = pixmap.scaled(
                box[0], box[1], Qt.KeepAspectRatio, Qt.SmoothTransformation
            )
            # Один setPixmap: картинка подменяется целиком, без промежуточной
            # очистки метки (иначе виден пустой кадр)
            self.setPixmap(self._paint_caption(scaled, caption))
            self._frame_box = (self.width() or box[0], self.height() or box[1])
            self._raw = (pixmap, caption, time)
        elif self.pixmap() is None or self.pixmap().isNull():
            self.setText("-")
        if tooltip is not None:
            self.setToolTip(tooltip)

    def rescale(self):
        """Перерисовать последний кадр под текущий размер метки."""
        if self._raw is None:
            return
        pixmap, caption, time = self._raw
        self.set_frame(pixmap, caption, time)

    def clear_frame(self):
        """Сбросить кадр: показать прочерк и забыть сохранённый исходник.

        Без сброса ``_raw`` старый кадр возвращался бы при следующем resize
        (например, после переподключения к другой базе или смены заезда).
        """
        self._raw = None
        self._frame_box = None
        self.setText("-")

    @staticmethod
    def _paint_caption(pixmap, caption):
        """Рисует подпись поверх изображения (белым с тёмным контуром)."""
        painted = pixmap.copy()
        painter = QPainter(painted)
        painter.setRenderHint(QPainter.TextAntialiasing)
        painter.setFont(QFont("Segoe UI", 13, QFont.Bold))
        painter.setPen(QPen(QColor(255, 255, 255, 220), 2))
        painter.drawText(
            painted.rect().adjusted(1, 1, 0, 0), Qt.AlignTop | Qt.AlignHCenter, caption
        )
        painter.setPen(QPen(QColor(0, 0, 0, 200), 2))
        painter.drawText(painted.rect(), Qt.AlignTop | Qt.AlignHCenter, caption)
        painter.end()
        return painted

    # ---------- Жесты ----------

    def wheelEvent(self, event):
        delta = event.angleDelta().y()
        if not delta:
            super().wheelEvent(event)
            return
        # Один щелчок колеса = один кадр; Shift — по 10 кадров,
        # Ctrl — шаг в секундах
        modifiers = event.modifiers()
        notches = max(1, abs(delta) // 120)
        frames = notches * (10 if modifiers & Qt.ShiftModifier else 1)
        self.step_requested.emit(
            self._role,
            1 if delta > 0 else -1,
            frames,
            bool(modifiers & Qt.ControlModifier),
        )
        event.accept()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.step_requested.emit(self._role, 1, 1, False)
            event.accept()
            return
        if event.button() == Qt.RightButton:
            self.step_requested.emit(self._role, -1, 1, False)
            event.accept()
            return
        super().mousePressEvent(event)

    def resizeEvent(self, event):
        # Размер изменился — кадр масштабируем под новый
        self._frame_box = None
        super().resizeEvent(event)
        self.resized.emit()

    def enterEvent(self, event):
        self.setFocus()
        super().enterEvent(event)
