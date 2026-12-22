"""Shared neutral workspace styling; never changes evidence or workflow state."""
from __future__ import annotations

import re

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QLabel, QLayout, QLineEdit, QComboBox, QPushButton, QTableWidget, QTabWidget, QWidget
from qfluentwidgets import CardWidget, ComboBox, EditableComboBox, PrimaryPushButton

PAGE_MARGIN = 24
SECTION_GAP = 12
CONTROL_HEIGHT = 36
TABLE_ROW_HEIGHT = 36
SIDEBAR_WIDTH = 208
TEXT = "#242424"
MUTED = "#71717a"
BORDER = "#e4e4e7"
SURFACE = "#ffffff"
SUBTLE = "#f7f7f8"
SELECTED = "#ededf0"

WORKSPACE_STYLE = """
QWidget { font-family:'Segoe UI','Microsoft YaHei UI','Microsoft YaHei'; font-size:13px; color:#242424; background:#ffffff; }
QWidget#plantmsWorkspace { background:#ffffff; }
QLabel { background:transparent; }
QLabel[visualRole="pageTitle"] { font-size:22px; font-weight:600; color:#242424; }
QLabel[visualRole="fieldLabel"] { font-size:12px; font-weight:600; color:#52525b; }
CardWidget { background:#ffffff; border:1px solid #e4e4e7; border-radius:8px; }
QPlainTextEdit,QTextEdit { background:#ffffff; border:1px solid #e4e4e7; border-radius:8px; padding:10px; }
QCheckBox { background:transparent; spacing:8px; }
QScrollArea { border:none; background:transparent; }
QScrollBar:vertical { width:10px; background:transparent; margin:2px; }
QScrollBar::handle:vertical { background:#d4d4d8; border-radius:3px; min-height:24px; }
QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical { height:0; }
QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical { background:transparent; }
QScrollBar:horizontal { height:10px; background:transparent; margin:2px; }
QScrollBar::handle:horizontal { background:#d4d4d8; border-radius:3px; min-width:24px; }
QScrollBar::add-line:horizontal,QScrollBar::sub-line:horizontal { width:0; }
QScrollBar::add-page:horizontal,QScrollBar::sub-page:horizontal { background:transparent; }
QSplitter::handle { background:#e4e4e7; }
"""

BUTTON_STYLE = """
QPushButton { background:#ffffff; color:#242424; border:1px solid #dedee3;
    border-radius:7px; padding:6px 12px; font-size:13px; font-weight:500; text-align:center; }
QPushButton:hover { background:#f4f4f5; border-color:#c9c9cf; }
QPushButton:pressed,QPushButton:checked { background:#ededf0; border-color:#bdbdc5; }
QPushButton:focus { border-color:#71717a; }
QPushButton:disabled { background:#fafafa; color:#a1a1aa; border-color:#e8e8eb; }
QPushButton[hasIcon="true"] { padding-left:32px; padding-right:12px; }
"""

PRIMARY_BUTTON_STYLE = """
QPushButton { background:#27272a; color:#ffffff; border:1px solid #27272a;
    border-radius:7px; padding:6px 12px; font-size:13px; font-weight:600; text-align:center; }
QPushButton:hover { background:#3f3f46; border-color:#3f3f46; }
QPushButton:pressed { background:#18181b; border-color:#18181b; }
QPushButton:focus { border-color:#71717a; }
QPushButton:disabled { background:#e4e4e7; color:#a1a1aa; border-color:#e4e4e7; }
QPushButton[hasIcon="true"] { padding-left:32px; padding-right:12px; }
"""

INPUT_STYLE = """
QLineEdit,ComboBox,EditableComboBox,QComboBox { background:#ffffff; color:#242424;
    border:1px solid #dedee3; border-radius:7px; padding-left:10px; font-size:13px; }
ComboBox,QComboBox { text-align:left; padding-right:28px; }
QLineEdit:hover,ComboBox:hover,QComboBox:hover { border-color:#bdbdc5; }
QLineEdit:focus,ComboBox:focus,QComboBox:focus { border:1px solid #71717a; }
QLineEdit:disabled,ComboBox:disabled,QComboBox:disabled { background:#fafafa; color:#a1a1aa; border-color:#e8e8eb; }
QComboBox::drop-down { width:24px; border:none; }
"""

TABLE_STYLE = """
QTableWidget { background:#ffffff; border:1px solid #e4e4e7; border-radius:7px;
    gridline-color:#eeeeef; alternate-background-color:#fafafa; outline:none;
    selection-background-color:#ededf0; selection-color:#242424; font-size:13px; }
QTableWidget::item { padding:5px 9px; border:none; outline:none; }
QTableWidget::item:selected,QTableWidget::item:selected:active,QTableWidget::item:selected:!active {
    background:#ededf0; color:#242424; border:none; outline:none; }
QHeaderView::section { background:#f7f7f8; color:#71717a; font-weight:600;
    border:none; border-bottom:1px solid #e4e4e7; padding:7px 9px; font-size:12px; }
QTableCornerButton::section { background:#f7f7f8; border:none; }
"""

TAB_STYLE = """
QTabWidget::pane { background:#ffffff; border:none; }
QTabBar::tab { background:transparent; color:#71717a; border:none;
    border-bottom:2px solid transparent; padding:9px 12px; font-size:13px; font-weight:500; }
QTabBar::tab:hover { background:#f7f7f8; color:#242424; }
QTabBar::tab:selected { background:#ffffff; color:#242424; border-bottom:2px solid #27272a; font-weight:600; }
"""

SIDEBAR_STYLE = """
QWidget#navigationSidebar { background:#f7f7f8; border-right:1px solid #e4e4e7; }
QLabel { background:transparent; }
QToolButton { background:transparent; color:#52525b; border:none; border-radius:7px;
    padding:7px 10px; font-size:13px; font-weight:500; text-align:left; }
QToolButton:hover { background:#ededf0; color:#242424; }
QToolButton:checked { background:#e7e7eb; color:#18181b; font-weight:600; }
"""

# Only replace old neutral decoration. Scientific success/warning/failure colors
# are deliberately not in this map, nor are plot or table-item evidence colors.
_NEUTRAL_COLORS = {
    "#eef2f5": SURFACE, "#f5f7f8": SURFACE, "#eef1f4": SUBTLE,
    "#f8fafc": SUBTLE, "#f7f9fb": SUBTLE, "#fbfaf7": SUBTLE,
    "#d8e0e4": BORDER, "#dfe5ec": BORDER, "#e2e8ef": BORDER,
    "#e4e7ec": BORDER, "#ebe7df": BORDER, "#eee9df": BORDER,
    "#dfd8cd": "#dedee3", "#d9e2ec": BORDER, "#edf1f3": "#eeeeef",
    "#e4e9ec": BORDER, "#c5d0d5": "#dedee3", "#dff1ee": SELECTED,
    "#17262c": TEXT, "#17212b": TEXT, "#101828": TEXT,
    "#111111": TEXT, "#39342f": TEXT, "#344054": "#52525b",
    "#475467": "#52525b", "#65757c": MUTED, "#667085": MUTED,
    "#7a746b": MUTED, "#98a2b3": MUTED,
}


def neutral_surface_style(style: str) -> str:
    """Normalize old neutral QSS while retaining semantic status colors."""
    style = re.sub(r"#[0-9a-fA-F]{6}\b", lambda match: _NEUTRAL_COLORS.get(match.group().lower(), match.group()), style)
    style = re.sub(r"font-size:\s*10px", "font-size:12px", style)
    style = re.sub(r"font-weight:\s*(?:700|800|900)\b", "font-weight:600", style)
    return style


def page_layout(layout: QLayout) -> None:
    layout.setContentsMargins(PAGE_MARGIN, PAGE_MARGIN, PAGE_MARGIN, PAGE_MARGIN)
    layout.setSpacing(SECTION_GAP)


def page_title(label: QLabel) -> None:
    label.setProperty("visualRole", "pageTitle")
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(22)
    font.setWeight(QFont.Weight.DemiBold)
    label.setFont(font)
    label.setStyleSheet("color:#242424;font-size:22px;font-weight:600;background:transparent;border:none;")


def apply_workspace_theme(root: QWidget, *, embedded: bool = False) -> None:
    """Apply visual contracts without changing signals, values, or selections."""
    if not embedded:
        root.setObjectName("plantmsWorkspace")
        root.setStyleSheet(WORKSPACE_STYLE)
    widgets = [root, *root.findChildren(QWidget)]
    for widget in widgets:
        if widget is not root or embedded:
            style = widget.styleSheet()
            if style:
                widget.setStyleSheet(neutral_surface_style(style))
        if isinstance(widget, (ComboBox, EditableComboBox, QComboBox, QLineEdit)):
            widget.setFixedHeight(CONTROL_HEIGHT)
            widget.setStyleSheet(INPUT_STYLE)
        elif isinstance(widget, QPushButton):
            # The multi-line AI composer deliberately has a taller send button.
            if not widget.property("preserveVisualHeight"):
                widget.setFixedHeight(CONTROL_HEIGHT)
            widget.setStyleSheet(PRIMARY_BUTTON_STYLE if isinstance(widget, PrimaryPushButton) else BUTTON_STYLE)
        elif isinstance(widget, QTableWidget):
            widget.setStyleSheet(TABLE_STYLE)
            widget.verticalHeader().setDefaultSectionSize(TABLE_ROW_HEIGHT)
            widget.horizontalHeader().setFixedHeight(CONTROL_HEIGHT)
        elif isinstance(widget, QTabWidget):
            widget.setStyleSheet(TAB_STYLE)
        elif isinstance(widget, CardWidget) and widget.layout() is not None:
            widget.layout().setContentsMargins(16, 16, 16, 16)
            widget.layout().setSpacing(SECTION_GAP)
        if widget.property("visualRole") == "pageTitle":
            page_title(widget)
