"""Dark application stylesheet (navy with tan accents, matching the pocket-gm logo)."""
from __future__ import annotations

from pathlib import Path

_ASSETS = (Path(__file__).resolve().parent / "assets").as_posix()

STYLESHEET = """
* { font-family: "Segoe UI"; font-size: 13px; }
QMainWindow, QWidget#root, QDialog, QMessageBox { background-color: #0f141a; color: #e9e6e1; }
QLabel { color: #c9d3dd; background: transparent; }
QLabel#title { font-size: 18px; font-weight: 700; color: #f6f1ea; }
QLabel#hint { color: #93a4b6; font-size: 12px; }
QLabel#section { color: #f6f1ea; font-weight: 700; font-size: 15px; }
QLabel#fieldName, QLabel#qualityChip { color: #f6f1ea; font-weight: 600; }

QFrame#card { background-color: #171f28; border: none; border-radius: 12px; }
QLabel#caption { color: #a3b1bf; font-size: 13px; }
QLabel#bestMove { font-size: 30px; font-weight: 700; color: #f6f1ea; }
QLabel#bestEval { font-size: 20px; font-weight: 600; color: #e3b48a; padding-bottom: 3px; }
QLabel#explain { font-size: 14px; color: #f6f1ea; }
QLabel#only {
    font-size: 13px; font-weight: 600; color: #17202a; background-color: #dba673;
    border-radius: 6px; padding: 4px 9px;
}
QLabel#next { font-size: 13px; color: #b3c0cc; }
QLabel#waitingTitle { font-size: 20px; font-weight: 700; color: #f6f1ea; padding-bottom: 5px; }
QLabel#welcomeTitle { font-size: 24px; font-weight: 700; color: #f6f1ea; }
QLabel#welcomeText { font-size: 14px; color: #b3c0cc; }
QLabel#waitingTitle[state="error"], QLabel#welcomeTitle[state="error"] { color: #ffb4ab; }
QLabel#status { border-radius: 6px; padding: 5px 9px; font-size: 12px; }
QLabel#status[state="error"] { background-color: #4a1f1c; color: #ffd9d5; }
QLabel#status[state="warn"] { background-color: #443413; color: #ffe6ad; }

QLabel#pill { font-size: 12px; font-weight: 600; color: #93a4b6; }
QLabel#pill[tone="ok"] { color: #9fd67a; }
QLabel#pill[tone="busy"] { color: #e3b48a; }
QLabel#pill[tone="warn"] { color: #ffd98a; }
QLabel#pill[tone="error"] { color: #ffb4ab; }

QFrame#moveRow { border: none; border-radius: 6px; background: transparent; }
QFrame#moveRow:hover { background-color: #1a232d; }
QLabel#moveSan { font-size: 14px; font-weight: 700; color: #f6f1ea; }
QLabel#moveQuality { font-size: 12px; font-weight: 600; }
QLabel#moveScore { font-size: 13px; font-weight: 600; color: #e9e6e1; }
QLabel#movePv { color: #93a4b6; font-size: 12px; }

QPushButton {
    background-color: #233140; color: #f6f1ea; border: 1px solid #34465a;
    border-radius: 8px; padding: 7px 14px; font-weight: 600;
}
QPushButton:hover { background-color: #2c3d4f; }
QPushButton:pressed { background-color: #1d2935; }
QPushButton:focus { border-color: #e6b582; }
QPushButton:disabled { color: #66788b; background-color: #1b2530; border-color: #243140; }
QPushButton#start:enabled { background-color: #d9a26c; border-color: #d9a26c; color: #151d26; }
QPushButton#start:enabled:hover { background-color: #e6b582; }
QTabBar { background-color: #171f28; border-radius: 9px; }
QTabBar::tab {
    background: transparent; color: #93a4b6; padding: 6px 0; margin: 3px;
    font-weight: 600; border: 1px solid transparent; border-radius: 7px;
}
QTabBar::tab:hover { color: #f6f1ea; }
QTabBar::tab:selected { color: #f6f1ea; background-color: #2b3946; }
QTabBar::tab:focus { border-color: #dba673; }
QScrollArea, QScrollArea > QWidget > QWidget, QWidget#page { background: transparent; border: none; }
QSpinBox, QDoubleSpinBox, QPlainTextEdit {
    background-color: #1b2530; border: 1px solid #34465a; border-radius: 5px;
    padding: 4px 7px; color: #f6f1ea; selection-background-color: #3b5269;
}
QComboBox {
    background-color: #1b2530; border: 1px solid #34465a; border-radius: 5px;
    padding: 5px 8px; color: #f6f1ea;
}
QComboBox:hover { background-color: #22303d; }
QComboBox::drop-down { border: none; width: 22px; }
QComboBox::down-arrow { image: url("__ASSETS__/chevron_down.png"); width: 8px; height: 6px; }
QComboBox QAbstractItemView, QMenu {
    background-color: #1b2530; color: #f6f1ea; border: 1px solid #34465a;
    selection-background-color: #3b5269; outline: none;
}
QMenu::item { padding: 6px 18px; }
QMenu::item:selected { background-color: #3b5269; }
QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus { border-color: #e6b582; }
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border; subcontrol-position: top right;
    width: 19px; margin: 1px 1px 0 0; background-color: #233140; border-top-right-radius: 4px;
}
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border; subcontrol-position: bottom right;
    width: 19px; margin: 0 1px 1px 0; background-color: #233140; border-bottom-right-radius: 4px;
}
QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover { background-color: #34465a; }
QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
    image: url("__ASSETS__/chevron_up.png"); width: 8px; height: 6px;
}
QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
    image: url("__ASSETS__/chevron_down.png"); width: 8px; height: 6px;
}
QCheckBox { color: #e9e6e1; spacing: 8px; }
QCheckBox::indicator {
    width: 16px; height: 16px; border: 1px solid #66788b; border-radius: 4px;
    background-color: #1b2530;
}
QCheckBox::indicator:hover, QCheckBox::indicator:focus { border-color: #e6b582; }
QCheckBox::indicator:checked {
    background-color: #a86f38; border-color: #d9a26c; image: url("__ASSETS__/check.png");
}
QSlider::groove:horizontal { height: 4px; background: #34465a; border-radius: 2px; }
QSlider::sub-page:horizontal { background: #d9a26c; border-radius: 2px; }
QSlider::handle:horizontal {
    width: 14px; height: 14px; margin: -5px 0; border-radius: 7px; background: #f6f1ea;
}
QPlainTextEdit {
    font-family: "Consolas"; font-size: 12px; color: #c9d3dd;
    background-color: #171f28; border-color: #223041; border-radius: 12px; padding: 8px;
}
QScrollBar:vertical { background: transparent; width: 10px; margin: 0; }
QScrollBar::handle:vertical { background: #34465a; border-radius: 5px; min-height: 24px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QToolTip { background-color: #151d26; color: #e9e6e1; border: 1px solid #34465a; padding: 4px; }
""".replace("__ASSETS__", _ASSETS)
