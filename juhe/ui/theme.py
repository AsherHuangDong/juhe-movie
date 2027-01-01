"""深色主题：统一配色、字体与控件样式（类腾讯视频/爱奇艺的黑金蓝风格）。"""

from __future__ import annotations

C = {
    "bg": "#0e1015",
    "bg_soft": "#12151c",
    "panel": "#171b23",
    "panel_hi": "#1e232d",
    "line": "#262c38",
    "text": "#e8ecf4",
    "text_dim": "#9aa4b6",
    "text_mute": "#6b7688",
    "accent": "#4d7cff",
    "accent_hi": "#6b92ff",
    "accent_soft": "#22304f",
    "ok": "#3ecf8e",
    "warn": "#f2b23e",
    "err": "#ef5f6b",
}

QSS = f"""
* {{ outline: none; }}
QWidget {{ background: {C['bg']}; color: {C['text']};
           font-family: "Microsoft YaHei UI", "Noto Sans SC", "Segoe UI", sans-serif; font-size: 13px; }}
QToolTip {{ background: {C['panel_hi']}; color: {C['text']}; border: 1px solid {C['line']};
            padding: 6px 8px; border-radius: 6px; }}

#Sidebar {{ background: {C['bg_soft']}; border-right: 1px solid {C['line']}; }}
#Brand {{ font-size: 16px; font-weight: 700; color: {C['text']}; }}
#BrandSub {{ color: {C['text_mute']}; font-size: 11px; }}

QPushButton#NavBtn {{
    background: transparent; border: none; border-radius: 8px; padding: 10px 14px;
    text-align: left; color: {C['text_dim']}; font-size: 13px;
}}
QPushButton#NavBtn:hover {{ background: {C['panel']}; color: {C['text']}; }}
QPushButton#NavBtn:checked {{ background: {C['accent_soft']}; color: #ffffff; font-weight: 600; }}

QLabel#PageTitle {{ font-size: 20px; font-weight: 700; }}
QLabel#PageSub {{ color: {C['text_mute']}; font-size: 12px; }}
QLabel#SectionTitle {{ font-size: 14px; font-weight: 600; color: {C['text']}; }}
QLabel#SectionNote {{ color: {C['text_mute']}; font-size: 11px; }}
QLabel#Dim {{ color: {C['text_dim']}; }}
QLabel#Mute {{ color: {C['text_mute']}; font-size: 11px; }}

QFrame#Card {{ background: {C['panel']}; border: 1px solid {C['line']}; border-radius: 10px; }}
QFrame#Card:hover {{ background: {C['panel_hi']}; border-color: {C['accent']}; }}
QFrame#Panel {{ background: {C['panel']}; border: 1px solid {C['line']}; border-radius: 12px; }}
QFrame#ContinueCard {{ background: {C['panel']}; border: 1px solid {C['line']}; border-radius: 10px; }}
QFrame#ContinueCard:hover {{ background: {C['panel_hi']}; border-color: {C['accent']}; }}
QFrame#SameSource {{ background: {C['panel']}; border: 1px solid {C['line']}; border-radius: 9px; }}
QFrame#SameSource:hover {{ background: {C['panel_hi']}; border-color: {C['accent']}; }}
QFrame#SameSource[current="true"] {{ background: {C['accent_soft']}; border-color: {C['accent']}; }}

QPushButton {{
    background: {C['panel_hi']}; color: {C['text']}; border: 1px solid {C['line']};
    border-radius: 8px; padding: 7px 14px;
}}
QPushButton:hover {{ border-color: {C['accent']}; color: #fff; }}
QPushButton:pressed {{ background: {C['accent_soft']}; }}
QPushButton:disabled {{ color: {C['text_mute']}; border-color: {C['line']}; background: {C['panel']}; }}
QPushButton#Primary {{ background: {C['accent']}; border: 1px solid {C['accent']}; color: #fff; font-weight: 600; }}
QPushButton#Primary:hover {{ background: {C['accent_hi']}; }}
QPushButton#Ghost {{ background: transparent; border: 1px solid {C['line']}; }}
QPushButton#Chip {{ background: transparent; border: 1px solid {C['line']}; border-radius: 14px;
                    padding: 5px 14px; color: {C['text_dim']}; }}
QPushButton#Chip:checked {{ background: {C['accent_soft']}; border-color: {C['accent']}; color: #fff; }}
QPushButton#EpBtn {{ background: {C['panel_hi']}; border: 1px solid {C['line']}; border-radius: 6px;
                     padding: 6px 8px; min-width: 52px; }}
QPushButton#EpBtn[watched="true"] {{ background: #151b24; border-color: #222b38; color: #748094; }}
QPushButton#EpBtn[inprogress="true"] {{ border-color: #3b5a92; color: #c7d6f5; }}
QPushButton#EpBtn:checked {{ background: {C['accent']}; border-color: {C['accent']}; color: #fff; }}
QPushButton#PlayerBtn {{ background: transparent; border: none; border-radius: 6px;
                         padding: 4px 8px; color: {C['text']}; font-size: 15px; }}
QPushButton#PlayerBtn:hover {{ background: rgba(255,255,255,0.12); }}
QToolButton#PlayerLink {{ background: transparent; border: none; border-radius: 6px; padding: 4px; }}
QToolButton#PlayerLink:hover {{ background: rgba(255,255,255,0.12); }}

QLineEdit {{ background: {C['panel']}; border: 1px solid {C['line']}; border-radius: 8px;
             padding: 7px 10px; selection-background-color: {C['accent']}; }}
QLineEdit:focus {{ border-color: {C['accent']}; }}
QComboBox {{ background: {C['panel']}; border: 1px solid {C['line']}; border-radius: 8px; padding: 6px 10px; }}
QComboBox QAbstractItemView {{ background: {C['panel']}; border: 1px solid {C['line']};
                              selection-background-color: {C['accent_soft']}; }}
QSpinBox {{ background: {C['panel']}; border: 1px solid {C['line']}; border-radius: 8px;
            padding: 5px 8px; min-height: 20px; }}
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}

QScrollArea {{ border: none; background: transparent; }}
/* 槽深、滑块浅；add-page/sub-page 必须显式上色，否则 Qt 会用 palette 的白色填槽。 */
QScrollBar:vertical {{ background: #333c4d; width: 10px; margin: 2px; border-radius: 5px; }}
QScrollBar::handle:vertical {{ background: {C['text']}; border-radius: 4px; min-height: 30px; }}
QScrollBar::handle:vertical:hover {{ background: {C['accent_hi']}; }}
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{ background: #333c4d; }}
QScrollBar::add-line, QScrollBar::sub-line {{ height: 0; }}
QScrollBar:horizontal {{ background: #333c4d; height: 10px; margin: 2px; border-radius: 5px; }}
QScrollBar::handle:horizontal {{ background: {C['text']}; border-radius: 4px; min-width: 30px; }}
QScrollBar::handle:horizontal:hover {{ background: {C['accent_hi']}; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background: #333c4d; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width: 0; }}

QTableWidget {{ background: {C['panel']}; border: 1px solid {C['line']}; border-radius: 10px;
                gridline-color: {C['line']}; }}
QTableWidget::item {{ padding: 6px; }}
QTableWidget::item:selected {{ background: {C['accent_soft']}; color: #fff; }}
QHeaderView::section {{ background: {C['bg_soft']}; color: {C['text_dim']}; border: none;
                        border-bottom: 1px solid {C['line']}; padding: 8px; }}

QListWidget {{ background: {C['panel']}; border: 1px solid {C['line']}; border-radius: 8px; }}
QListWidget::item {{ padding: 8px; border-bottom: 1px solid {C['line']}; }}
QListWidget::item:selected {{ background: {C['accent_soft']}; color: #fff; }}

QSlider::groove:horizontal {{ height: 4px; background: #2a3140; border-radius: 2px; }}
QSlider::sub-page:horizontal {{ background: {C['accent']}; border-radius: 2px; }}
QSlider::handle:horizontal {{ background: #fff; width: 12px; height: 12px; margin: -5px 0;
                             border-radius: 6px; }}

QProgressBar {{ background: {C['panel_hi']}; border: none; border-radius: 4px; height: 8px;
                text-align: center; color: transparent; }}
QProgressBar::chunk {{ background: {C['accent']}; border-radius: 4px; }}
"""
