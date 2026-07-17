"""Small custom controls shared by the desktop surfaces."""

from PyQt6.QtCore import QEasingCurve, QPropertyAnimation, QRectF, Qt, pyqtProperty
from PyQt6.QtGui import QColor, QPainter, QPen
from PyQt6.QtWidgets import QCheckBox, QRadioButton


class StyledCheckBox(QCheckBox):
    """A compact state control without a distracting check glyph."""

    INDICATOR_SIZE = 18

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._hover_level = 0.0
        self._hover_animation = QPropertyAnimation(self, b"hoverLevel", self)
        self._hover_animation.setDuration(140)
        self._hover_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    @pyqtProperty(float)
    def hoverLevel(self):
        return self._hover_level

    @hoverLevel.setter
    def hoverLevel(self, value):
        self._hover_level = float(value)
        self.update()

    def _animate_hover(self, value):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_level)
        self._hover_animation.setEndValue(value)
        self._hover_animation.start()

    def enterEvent(self, event):  # noqa: N802 - Qt override
        self._animate_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802 - Qt override
        self._animate_hover(0.0)
        super().leaveEvent(event)

    def paintEvent(self, event):  # noqa: N802 - Qt override
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        dark = self.property("checkTheme") == "dark"
        enabled = self.isEnabled()
        checked = self.isChecked()
        text_color = QColor("#E5E7EB" if dark else "#111827")
        if not enabled:
            text_color.setAlpha(125)

        indicator = QRectF(0, (self.height() - self.INDICATOR_SIZE) / 2, self.INDICATOR_SIZE, self.INDICATOR_SIZE)
        if self.layoutDirection() == Qt.LayoutDirection.RightToLeft:
            indicator.moveLeft(self.width() - self.INDICATOR_SIZE)

        if checked:
            fill = QColor("#2563EB")
            border = QColor("#60A5FA" if dark else "#2563EB")
        else:
            fill = QColor("#111D31" if dark else "#FFFDF8")
            border = QColor("#64748B" if dark else "#A9B8CC")
        hover_amount = self._hover_level
        hover_border = QColor("#93C5FD" if dark else "#2563EB")
        hover_fill = QColor("#1B2E48" if dark else "#F1F6FF")
        if hover_amount > 0:
            border = self._blend(border, hover_border, hover_amount)
            if not checked:
                fill = self._blend(fill, hover_fill, hover_amount)
        if not enabled:
            fill.setAlpha(115)
            border.setAlpha(115)

        painter.setPen(QPen(border, 1.5))
        painter.setBrush(fill)
        painter.drawRoundedRect(indicator, 5, 5)

        text_rect = self.rect().adjusted(self.INDICATOR_SIZE + 8, 0, 0, 0)
        if self.layoutDirection() == Qt.LayoutDirection.RightToLeft:
            text_rect = self.rect().adjusted(0, 0, -self.INDICATOR_SIZE - 8, 0)
        painter.setPen(text_color)
        painter.setFont(self.font())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())

        # The selected ring already communicates both state and focus.  Do not
        # stack a second blue ring on top of it; keep the explicit focus ring
        # for an unchecked radio button where it adds useful keyboard feedback.
        if self.hasFocus() and not checked:
            focus = indicator.adjusted(-3, -3, 3, 3)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#60A5FA"), 2))
            painter.drawRoundedRect(focus, 7, 7)

    @staticmethod
    def _blend(start, end, amount):
        amount = max(0.0, min(1.0, float(amount)))
        return QColor(
            round(start.red() + (end.red() - start.red()) * amount),
            round(start.green() + (end.green() - start.green()) * amount),
            round(start.blue() + (end.blue() - start.blue()) * amount),
        )


class StyledRadioButton(QRadioButton):
    """Professional circular single-choice control."""

    INDICATOR_SIZE = 18
    INDICATOR_LEFT = 4

    def __init__(self, text="", parent=None):
        super().__init__(text, parent)
        self._hover_level = 0.0
        self._hover_animation = QPropertyAnimation(self, b"hoverLevel", self)
        self._hover_animation.setDuration(140)
        self._hover_animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    @pyqtProperty(float)
    def hoverLevel(self):
        return self._hover_level

    @hoverLevel.setter
    def hoverLevel(self, value):
        self._hover_level = float(value)
        self.update()

    def _animate_hover(self, value):
        self._hover_animation.stop()
        self._hover_animation.setStartValue(self._hover_level)
        self._hover_animation.setEndValue(value)
        self._hover_animation.start()

    def enterEvent(self, event):  # noqa: N802 - Qt override
        self._animate_hover(1.0)
        super().enterEvent(event)

    def leaveEvent(self, event):  # noqa: N802 - Qt override
        self._animate_hover(0.0)
        super().leaveEvent(event)

    def paintEvent(self, event):  # noqa: N802 - Qt override
        del event
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        dark = self.property("radioTheme") == "dark"
        enabled = self.isEnabled()
        checked = self.isChecked()
        text_color = QColor("#E5E7EB" if dark else "#111827")
        if not enabled:
            text_color.setAlpha(125)

        indicator = QRectF(self.INDICATOR_LEFT, (self.height() - self.INDICATOR_SIZE) / 2, self.INDICATOR_SIZE, self.INDICATOR_SIZE)
        if checked:
            fill = QColor("#111827" if dark else "#FFFDF8")
            border = QColor("#60A5FA" if dark else "#2563EB")
        else:
            fill = QColor("#111D31" if dark else "#FFFDF8")
            border = QColor("#64748B" if dark else "#A9B8CC")
        if self._hover_level > 0:
            border = StyledCheckBox._blend(border, QColor("#93C5FD" if dark else "#2563EB"), self._hover_level)
        if not enabled:
            fill.setAlpha(115)
            border.setAlpha(115)

        painter.setPen(QPen(border, 2))
        painter.setBrush(fill)
        painter.drawEllipse(indicator)
        if checked:
            dot = indicator.adjusted(5, 5, -5, -5)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor("#60A5FA" if dark else "#2563EB"))
            painter.drawEllipse(dot)

        text_rect = self.rect().adjusted(self.INDICATOR_LEFT + self.INDICATOR_SIZE + 8, 0, 0, 0)
        painter.setPen(text_color)
        painter.setFont(self.font())
        painter.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, self.text())
        if self.hasFocus():
            focus = indicator.adjusted(-3, -3, 3, 3)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(QColor("#60A5FA"), 2))
            painter.drawEllipse(focus)
