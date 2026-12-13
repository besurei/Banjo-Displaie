"""Banjo Displaie の操作用ダイアログ（設定ウィンドウ・OBS 連携ガイド）。

オーバーレイ本体の描画とは完全に分離しているため、開いたままリアルタイムに
サイズ・背景透過・表示ステージ・OBS 推奨サイズを確認・変更できる。
"""
from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPalette
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStyleFactory,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

import i18n
import icon_extract
from i18n import format_hack_label, t
from overlay_server import DEFAULT_PORT

if TYPE_CHECKING:
    from jiggy_display import Display

DIALOG_QSS = """
QDialog {
    background-color: #1e2128;
    color: #edf0f5;
    font-size: 13px;
}
QTabWidget::pane {
    border: 1px solid #353b47;
    background-color: #242831;
    border-radius: 6px;
    padding: 4px;
}
QTabBar::tab {
    background-color: #1a1d23;
    color: #a6b0c3;
    border: 1px solid #353b47;
    border-bottom: none;
    padding: 7px 14px;
    margin-right: 3px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #242831;
    color: #ffffff;
    border-color: #4b5568;
}
QTabBar::tab:hover:!selected {
    background-color: #2a2f3a;
    color: #dce2ec;
}
QGroupBox {
    border: 1px solid #383f4d;
    border-radius: 6px;
    margin-top: 10px;
    padding: 14px 12px 10px 12px;
    font-weight: 600;
    color: #d8dee9;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    top: 2px;
    padding: 0 6px;
    background-color: #242831;
    color: #f5c242;
}
QLabel {
    color: #e5e9f0;
    border: none;
    background: transparent;
}
QLabel[muted="true"] {
    color: #9ba5b7;
    font-size: 12px;
}
QFrame[card="true"] {
    background-color: #262b35;
    border: 1px solid #3a4150;
    border-radius: 6px;
}
QFrame[dimBox="true"] {
    background-color: #171a20;
    border: 1px solid #3e4656;
    border-radius: 5px;
}
QFrame[notice="true"] {
    background-color: #252e3c;
    border: 1px solid #3c5472;
    border-radius: 6px;
}
QLineEdit, QSpinBox, QComboBox {
    background-color: #171a20;
    color: #edf0f5;
    border: 1px solid #3e4656;
    border-radius: 4px;
    padding: 4px 8px;
    min-height: 22px;
}
QLineEdit:read-only {
    color: #cfd6e4;
}
QComboBox QAbstractItemView {
    background-color: #1f232b;
    color: #edf0f5;
    selection-background-color: #3b4b66;
}
QPushButton {
    background-color: #323846;
    color: #edf0f5;
    border: 1px solid #495265;
    border-radius: 5px;
    padding: 5px 12px;
    min-height: 20px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #3e4657;
    border-color: #637089;
}
QPushButton:pressed {
    background-color: #282d38;
}
QPushButton[accent="true"] {
    background-color: #d99b1e;
    color: #14161a;
    border-color: #f5c242;
}
QPushButton[accent="true"]:hover {
    background-color: #ebb030;
}
QRadioButton, QCheckBox {
    spacing: 8px;
    color: #edf0f5;
}
QSlider::groove:horizontal {
    height: 6px;
    background: #171a20;
    border: 1px solid #3a4150;
    border-radius: 3px;
}
QSlider::sub-page:horizontal {
    background: #e3a72b;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #f5c242;
    border: 1px solid #1e2128;
    width: 16px;
    margin: -6px 0;
    border-radius: 8px;
}
QScrollArea {
    border: 1px solid #353b47;
    border-radius: 5px;
    background-color: #1b1e24;
}
"""


def _apply_dark_style(dialog: QDialog) -> None:
    fusion = QStyleFactory.create("Fusion")
    if fusion is not None:
        dialog.setStyle(fusion)
    pal = dialog.palette()
    pal.setColor(QPalette.ColorRole.Window, QColor("#1e2128"))
    pal.setColor(QPalette.ColorRole.WindowText, QColor("#edf0f5"))
    pal.setColor(QPalette.ColorRole.Base, QColor("#2a303c"))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor("#242831"))
    pal.setColor(QPalette.ColorRole.Text, QColor("#edf0f5"))
    pal.setColor(QPalette.ColorRole.Button, QColor("#3a4252"))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor("#edf0f5"))
    pal.setColor(QPalette.ColorRole.Mid, QColor("#58637a"))
    pal.setColor(QPalette.ColorRole.Dark, QColor("#454e61"))
    pal.setColor(QPalette.ColorRole.Light, QColor("#6b7790"))
    pal.setColor(QPalette.ColorRole.Highlight, QColor("#e3a72b"))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#14161a"))
    dialog.setPalette(pal)
    dialog.setStyleSheet(DIALOG_QSS)


def _esc_amp(text: str) -> str:
    """Qt のタブ名・グループ見出しで '&' がショートカット下線にならないようエスケープする。"""
    return text.replace("&", "&&")


def _flash_copied(btn: QPushButton, original_text_key: str) -> None:
    btn.setText(t("btn_copied"))
    QTimer.singleShot(1400, lambda: btn.setText(t(original_text_key)))


def _copy_text(text: str, btn: QPushButton, original_text_key: str = "btn_copy") -> None:
    cb = QApplication.clipboard()
    if cb is not None:
        cb.setText(text)
    _flash_copied(btn, original_text_key)


class SettingsDialog(QDialog):
    """表示・ステージ・詳細設定をまとめて扱えるモードレス設定ウィンドウ。"""

    def __init__(self, display: Display):
        super().__init__(display)
        self.display = display
        self._syncing = False
        self._stage_checks: dict[int, QCheckBox] = {}
        self._profile_files: list[str] = []
        self._icon_rows: dict[str, tuple[QLabel, QLabel, QLabel, QPushButton, QPushButton]] = {}
        _apply_dark_style(self)
        self.setMinimumWidth(520)
        self.setMinimumHeight(640)
        self.resize(550, 660)
        self._build_ui()
        self.retranslate()
        self.sync_from_display()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        self.tabs = QTabWidget()
        root.addWidget(self.tabs, 1)

        # ---- タブ 1: 表示・見た目 ----
        tab_disp = QWidget()
        dl = QVBoxLayout(tab_disp)
        dl.setSpacing(10)

        self.grp_layout = QGroupBox()
        ll = QVBoxLayout(self.grp_layout)
        ll.setSpacing(6)
        self.layout_group = QButtonGroup(self)
        self.rb_layout: dict[str, QRadioButton] = {}
        for code in ("wide", "tall", "vtuber"):
            rb = QRadioButton()
            self.rb_layout[code] = rb
            self.layout_group.addButton(rb)
            ll.addWidget(rb)
            rb.toggled.connect(lambda checked, c=code: self._on_layout_toggled(c, checked))
        dl.addWidget(self.grp_layout)

        self.grp_size = QGroupBox()
        sl = QVBoxLayout(self.grp_size)
        sl.setSpacing(8)
        row_zoom = QHBoxLayout()
        self.lbl_zoom = QLabel()
        self.slider_zoom = QSlider(Qt.Orientation.Horizontal)
        self.slider_zoom.setRange(50, 300)
        self.slider_zoom.setSingleStep(5)
        self.slider_zoom.setPageStep(10)
        self.spin_zoom = QSpinBox()
        self.spin_zoom.setRange(50, 300)
        self.spin_zoom.setSuffix("%")
        self.spin_zoom.setFixedWidth(78)
        self.btn_zoom_reset = QPushButton()
        row_zoom.addWidget(self.lbl_zoom)
        row_zoom.addWidget(self.slider_zoom, 1)
        row_zoom.addWidget(self.spin_zoom)
        row_zoom.addWidget(self.btn_zoom_reset)
        sl.addLayout(row_zoom)
        self.lbl_obs_size = QLabel()
        self.lbl_obs_size.setStyleSheet("color: #f5c242; font-weight: 600;")
        sl.addWidget(self.lbl_obs_size)
        self.lbl_shortcut = QLabel()
        self.lbl_shortcut.setProperty("muted", True)
        self.lbl_shortcut.setWordWrap(True)
        sl.addWidget(self.lbl_shortcut)
        dl.addWidget(self.grp_size)

        self.slider_zoom.valueChanged.connect(self._on_zoom_slider)
        self.spin_zoom.valueChanged.connect(self._on_zoom_spin)
        self.btn_zoom_reset.clicked.connect(lambda: self.display.set_zoom(1.0))

        self.grp_bg = QGroupBox()
        bl = QVBoxLayout(self.grp_bg)
        bl.setSpacing(8)
        row_op = QHBoxLayout()
        self.lbl_opacity = QLabel()
        self.slider_opacity = QSlider(Qt.Orientation.Horizontal)
        self.slider_opacity.setRange(0, 100)
        self.slider_opacity.setSingleStep(5)
        self.spin_opacity = QSpinBox()
        self.spin_opacity.setRange(0, 100)
        self.spin_opacity.setSuffix("%")
        self.spin_opacity.setFixedWidth(78)
        row_op.addWidget(self.lbl_opacity)
        row_op.addWidget(self.slider_opacity, 1)
        row_op.addWidget(self.spin_opacity)
        bl.addLayout(row_op)
        row_op_presets = QHBoxLayout()
        self.btn_op_0 = QPushButton()
        self.btn_op_50 = QPushButton()
        self.btn_op_100 = QPushButton()
        self.btn_op_0.clicked.connect(lambda: self.display.choose_opacity(0))
        self.btn_op_50.clicked.connect(lambda: self.display.choose_opacity(50))
        self.btn_op_100.clicked.connect(lambda: self.display.choose_opacity(100))
        row_op_presets.addWidget(self.btn_op_0)
        row_op_presets.addWidget(self.btn_op_50)
        row_op_presets.addWidget(self.btn_op_100)
        row_op_presets.addStretch()
        bl.addLayout(row_op_presets)
        dl.addWidget(self.grp_bg)

        self.slider_opacity.valueChanged.connect(self._on_opacity_slider)
        self.spin_opacity.valueChanged.connect(self._on_opacity_spin)

        self.grp_win = QGroupBox()
        wl = QVBoxLayout(self.grp_win)
        wl.setSpacing(8)
        self.chk_on_top = QCheckBox()
        self.chk_on_top.toggled.connect(self._on_top_toggled)
        wl.addWidget(self.chk_on_top)
        row_lang = QHBoxLayout()
        self.lbl_lang = QLabel()
        self.cmb_lang = QComboBox()
        for code, label in i18n.LANG_LABELS:
            self.cmb_lang.addItem(label, code)
        self.cmb_lang.currentIndexChanged.connect(self._on_lang_changed)
        row_lang.addWidget(self.lbl_lang)
        row_lang.addWidget(self.cmb_lang)
        row_lang.addStretch()
        wl.addLayout(row_lang)
        dl.addWidget(self.grp_win)
        dl.addStretch()
        self.tabs.addTab(tab_disp, "")

        # ---- タブ 2: アイコン ----
        tab_icons = QWidget()
        il = QVBoxLayout(tab_icons)
        il.setSpacing(10)

        self.grp_icon_mode = QGroupBox()
        iml = QVBoxLayout(self.grp_icon_mode)
        iml.setSpacing(6)
        self.icon_mode_group = QButtonGroup(self)
        self.rb_icon_mode: dict[str, QRadioButton] = {}
        for code in ("builtin", "rom", "custom"):
            rb = QRadioButton()
            self.rb_icon_mode[code] = rb
            self.icon_mode_group.addButton(rb)
            iml.addWidget(rb)
            rb.toggled.connect(lambda checked, c=code: self._on_icon_mode_toggled(c, checked))
        self.lbl_icon_mode_desc = QLabel()
        self.lbl_icon_mode_desc.setProperty("muted", True)
        self.lbl_icon_mode_desc.setWordWrap(True)
        iml.addWidget(self.lbl_icon_mode_desc)
        il.addWidget(self.grp_icon_mode)

        self.grp_icon_rom = QGroupBox()
        irl = QVBoxLayout(self.grp_icon_rom)
        irl.setSpacing(8)
        row_rom_st = QHBoxLayout()
        self.lbl_rom_dot = QLabel("●")
        self.lbl_rom_status = QLabel()
        self.lbl_rom_status.setWordWrap(True)
        row_rom_st.addWidget(self.lbl_rom_dot)
        row_rom_st.addWidget(self.lbl_rom_status, 1)
        irl.addLayout(row_rom_st)

        row_rom_btns = QHBoxLayout()
        self.btn_import_rom = QPushButton()
        self.btn_import_rom.setProperty("accent", True)
        self.btn_import_rom.clicked.connect(lambda: self.display.import_game_icons(self))
        self.btn_import_lh = QPushButton()
        self.btn_import_lh.clicked.connect(lambda: self.display.import_game_icons_from_lighthouse(self))
        row_rom_btns.addWidget(self.btn_import_rom)
        row_rom_btns.addWidget(self.btn_import_lh)
        row_rom_btns.addStretch()
        irl.addLayout(row_rom_btns)

        self.lbl_rom_hint = QLabel()
        self.lbl_rom_hint.setProperty("muted", True)
        self.lbl_rom_hint.setWordWrap(True)
        irl.addWidget(self.lbl_rom_hint)
        il.addWidget(self.grp_icon_rom)

        self.grp_icon_list = QGroupBox()
        ill = QVBoxLayout(self.grp_icon_list)
        ill.setSpacing(8)
        row_custom_top = QHBoxLayout()
        self.btn_custom_folder = QPushButton()
        self.btn_custom_folder.clicked.connect(lambda: self.display.import_custom_icon_folder(self))
        self.btn_custom_reset_all = QPushButton()
        self.btn_custom_reset_all.clicked.connect(self.display.clear_custom_icons)
        row_custom_top.addWidget(self.btn_custom_folder)
        row_custom_top.addStretch()
        row_custom_top.addWidget(self.btn_custom_reset_all)
        ill.addLayout(row_custom_top)

        self.icon_scroll = QScrollArea()
        self.icon_scroll.setWidgetResizable(True)
        self.icon_host = QWidget()
        self.icon_host.setStyleSheet("background-color: #1b1e24;")
        icon_list_layout = QVBoxLayout(self.icon_host)
        icon_list_layout.setContentsMargins(4, 6, 4, 6)  # 9 行で縦の棒が出ても、横の棒が出ない余白
        icon_list_layout.setSpacing(6)
        for name in icon_extract.ICON_NAMES:
            row = QHBoxLayout()
            row.setSpacing(8)
            lbl_thumb = QLabel()
            lbl_thumb.setFixedSize(30, 30)
            lbl_thumb.setAlignment(Qt.AlignmentFlag.AlignCenter)
            lbl_name = QLabel()
            lbl_name.setMinimumWidth(120)
            lbl_src = QLabel()
            lbl_src.setProperty("muted", True)
            btn_pick = QPushButton()
            btn_pick.clicked.connect(lambda _=False, n=name: self.display.choose_custom_icon(n, self))
            btn_reset = QPushButton()
            btn_reset.clicked.connect(lambda _=False, n=name: self.display.set_custom_icon(n, "", switch_mode=False))
            row.addWidget(lbl_thumb)
            row.addWidget(lbl_name)
            row.addWidget(lbl_src, 1)
            row.addWidget(btn_pick)
            row.addWidget(btn_reset)
            icon_list_layout.addLayout(row)
            self._icon_rows[name] = (lbl_thumb, lbl_name, lbl_src, btn_pick, btn_reset)
        icon_list_layout.addStretch()
        self.icon_scroll.setWidget(self.icon_host)
        ill.addWidget(self.icon_scroll, 1)
        il.addWidget(self.grp_icon_list, 1)
        self.tabs.addTab(tab_icons, "")

        # ---- タブ 3: 表示するステージ ----
        tab_stages = QWidget()
        stl = QVBoxLayout(tab_stages)
        stl.setSpacing(8)
        self.lbl_stages_target = QLabel()
        self.lbl_stages_target.setStyleSheet("font-weight: 600; color: #f5c242;")
        self.lbl_stages_target.setWordWrap(True)
        stl.addWidget(self.lbl_stages_target)
        self.lbl_stages_hint = QLabel()
        self.lbl_stages_hint.setProperty("muted", True)
        self.lbl_stages_hint.setWordWrap(True)
        stl.addWidget(self.lbl_stages_hint)

        self.stage_scroll = QScrollArea()
        self.stage_scroll.setWidgetResizable(True)
        self.stage_list_host = QWidget()
        self.stage_list_host.setStyleSheet("background-color: #1b1e24;")
        self.stage_list_layout = QVBoxLayout(self.stage_list_host)
        self.stage_list_layout.setContentsMargins(10, 8, 10, 8)
        self.stage_list_layout.setSpacing(6)
        self.stage_scroll.setWidget(self.stage_list_host)
        stl.addWidget(self.stage_scroll, 1)

        row_stage_btns = QHBoxLayout()
        self.btn_show_all = QPushButton()
        self.btn_hide_all = QPushButton()
        self.btn_reset_auto = QPushButton()
        self.btn_show_all.clicked.connect(lambda: self.display.set_all_levels(True))
        self.btn_hide_all.clicked.connect(lambda: self.display.set_all_levels(False))
        self.btn_reset_auto.clicked.connect(self.display.reset_levels)
        row_stage_btns.addWidget(self.btn_show_all)
        row_stage_btns.addWidget(self.btn_hide_all)
        row_stage_btns.addStretch()
        row_stage_btns.addWidget(self.btn_reset_auto)
        stl.addLayout(row_stage_btns)
        self.tabs.addTab(tab_stages, "")

        # ---- タブ 3: 詳細・ヘルプ ----
        tab_adv = QWidget()
        al = QVBoxLayout(tab_adv)
        al.setSpacing(10)

        notice = QFrame()
        notice.setProperty("notice", True)
        nl = QVBoxLayout(notice)
        nl.setContentsMargins(10, 8, 10, 8)
        self.lbl_adv_notice = QLabel()
        self.lbl_adv_notice.setWordWrap(True)
        nl.addWidget(self.lbl_adv_notice)
        al.addWidget(notice)

        self.lbl_adv_game_dir = QLabel()
        self.lbl_adv_game_dir.setWordWrap(True)
        al.addWidget(self.lbl_adv_game_dir)
        row_gd = QHBoxLayout()
        self.edit_game_dir = QLineEdit()
        self.edit_game_dir.setReadOnly(True)
        self.btn_game_dir = QPushButton()
        self.btn_game_dir_clear = QPushButton()
        self.btn_game_dir.clicked.connect(self.display.choose_game_dir)
        self.btn_game_dir_clear.clicked.connect(self.display.clear_game_dir)
        row_gd.addWidget(self.edit_game_dir, 1)
        row_gd.addWidget(self.btn_game_dir)
        row_gd.addWidget(self.btn_game_dir_clear)
        al.addLayout(row_gd)

        self.lbl_adv_save = QLabel()
        self.lbl_adv_save.setWordWrap(True)
        al.addWidget(self.lbl_adv_save)
        row_sf = QHBoxLayout()
        self.edit_save = QLineEdit()
        self.edit_save.setReadOnly(True)
        self.btn_save = QPushButton()
        self.btn_save_clear = QPushButton()
        self.btn_save.clicked.connect(self.display.choose_save)
        self.btn_save_clear.clicked.connect(self.display.clear_save)
        row_sf.addWidget(self.edit_save, 1)
        row_sf.addWidget(self.btn_save)
        row_sf.addWidget(self.btn_save_clear)
        al.addLayout(row_sf)

        self.lbl_adv_profile = QLabel()
        self.lbl_adv_profile.setWordWrap(True)
        al.addWidget(self.lbl_adv_profile)
        self.cmb_profile = QComboBox()
        self.cmb_profile.currentIndexChanged.connect(self._on_profile_changed)
        al.addWidget(self.cmb_profile)

        self.grp_help = QGroupBox()
        hl = QVBoxLayout(self.grp_help)
        self.lbl_help = QLabel()
        self.lbl_help.setWordWrap(True)
        self.lbl_help.setProperty("muted", True)
        hl.addWidget(self.lbl_help)
        row_help = QHBoxLayout()
        self.btn_open_app_dir = QPushButton()
        self.btn_open_app_dir.clicked.connect(self._open_app_folder)
        row_help.addWidget(self.btn_open_app_dir)
        row_help.addStretch()
        hl.addLayout(row_help)
        al.addWidget(self.grp_help)
        al.addStretch()
        self.tabs.addTab(tab_adv, "")

        # ---- 下部ボタン ----
        bottom = QHBoxLayout()
        self.lbl_version = QLabel()
        self.lbl_version.setProperty("muted", True)
        bottom.addWidget(self.lbl_version)
        bottom.addStretch()
        self.btn_close = QPushButton()
        self.btn_close.clicked.connect(self.close)
        bottom.addWidget(self.btn_close)
        root.addLayout(bottom)

    def retranslate(self):
        self.setWindowTitle(t("settings_title"))
        self.tabs.setTabText(0, _esc_amp(t("tab_display")))
        self.tabs.setTabText(1, _esc_amp(t("tab_icons")))
        self.tabs.setTabText(2, _esc_amp(t("tab_stages")))
        self.tabs.setTabText(3, _esc_amp(t("tab_advanced")))
        self.grp_layout.setTitle(_esc_amp(t("sec_layout")))
        for code, rb in self.rb_layout.items():
            rb.setText(t(f"layout_{code}"))
        self.grp_size.setTitle(_esc_amp(t("sec_size")))
        self.lbl_zoom.setText(t("lbl_zoom"))
        self.btn_zoom_reset.setText(t("btn_reset_100"))
        self.lbl_shortcut.setText(t("lbl_shortcut_hint"))
        self.grp_bg.setTitle(_esc_amp(t("sec_bg")))
        self.lbl_opacity.setText(t("lbl_opacity"))
        self.btn_op_0.setText(t("btn_opacity_0"))
        self.btn_op_50.setText(t("btn_opacity_50"))
        self.btn_op_100.setText(t("btn_opacity_100"))
        self.grp_win.setTitle(_esc_amp(t("sec_window")))
        self.chk_on_top.setText(t("menu_on_top"))
        self.lbl_lang.setText(t("lbl_language"))
        # アイコンタブ
        self.grp_icon_mode.setTitle(_esc_amp(t("sec_icon_mode")))
        for code, rb in self.rb_icon_mode.items():
            rb.setText(t(f"icon_mode_{code}"))
        self.grp_icon_rom.setTitle(_esc_amp(t("sec_icon_rom")))
        self.btn_import_rom.setText(t("btn_import_rom"))
        self.btn_import_lh.setText(t("btn_import_lighthouse"))
        self.lbl_rom_hint.setText(t("icon_rom_hint"))
        self.grp_icon_list.setTitle(_esc_amp(t("sec_icon_list")))
        self.btn_custom_folder.setText(t("btn_custom_folder"))
        self.btn_custom_reset_all.setText(t("btn_custom_reset_all"))
        for name, (_thumb, lbl_name, _src, btn_pick, btn_reset) in self._icon_rows.items():
            lbl_name.setText(t(f"icon_name_{name}"))
            btn_pick.setText(t("btn_icon_pick"))
            btn_reset.setText(t("btn_icon_reset"))
        # ステージタブ
        self.lbl_stages_hint.setText(t("stages_target_hint"))
        self.btn_show_all.setText(t("btn_show_all"))
        self.btn_hide_all.setText(t("btn_hide_all"))
        self.btn_reset_auto.setText(t("btn_reset_auto"))
        # 詳細タブ
        self.lbl_adv_notice.setText(t("adv_notice"))
        self.lbl_adv_game_dir.setText(t("adv_game_dir"))
        self.lbl_adv_save.setText(t("adv_save_file"))
        self.lbl_adv_profile.setText(t("adv_profile"))
        self.btn_game_dir.setText(t("btn_browse"))
        self.btn_game_dir_clear.setText(t("btn_clear"))
        self.btn_save.setText(t("btn_browse"))
        self.btn_save_clear.setText(t("btn_clear"))
        self.grp_help.setTitle(_esc_amp(t("sec_help")))
        self.lbl_help.setText(t("help_text"))
        self.btn_open_app_dir.setText(t("btn_open_folder"))
        from jiggy_display import APP_VERSION
        self.lbl_version.setText(t("lbl_version", ver=APP_VERSION))
        self.btn_close.setText(t("btn_close"))
        # 言語切替でボタン幅が変わったときに文字が切れないようレイアウトを再計算
        for btn in self.findChildren(QPushButton):
            btn.updateGeometry()
        if self.icon_host.layout() is not None:
            self.icon_host.layout().invalidate()
            self.icon_host.layout().activate()
        if self.layout() is not None:
            self.layout().invalidate()
            self.layout().activate()

    def sync_from_display(self):
        self._syncing = True
        try:
            self.retranslate()
            mode = self.display.layout_mode()
            self.rb_layout[mode].setChecked(True)

            zoom_pct = round(self.display.zoom() * 100)
            self.slider_zoom.setValue(zoom_pct)
            self.spin_zoom.setValue(zoom_pct)
            size = self.display.content_size()
            self.lbl_obs_size.setText(t("lbl_obs_size", w=size.width(), h=size.height()))

            op = int(self.display.settings.get("bg_opacity", 0))
            self.slider_opacity.setValue(op)
            self.spin_opacity.setValue(op)

            self.chk_on_top.setChecked(bool(self.display.settings.get("on_top")))
            idx = self.cmb_lang.findData(i18n.current())
            if idx >= 0:
                self.cmb_lang.setCurrentIndex(idx)

            # アイコンタブの同期
            imode = self.display.icon_mode()
            self.rb_icon_mode[imode].setChecked(True)
            self.lbl_icon_mode_desc.setText(t(f"icon_mode_desc_{imode}"))

            ext_dir = self.display.extracted_icon_dir()
            rom_ready = self.display.has_extracted_icons()
            if rom_ready:
                self.lbl_rom_dot.setStyleSheet("color: #3ddc84; font-size: 13px;")
                found = sum((ext_dir / f"{n}.png").is_file() for n in icon_extract.ICON_NAMES)
                self.lbl_rom_status.setText(t("icon_rom_ready", n=found, total=len(icon_extract.ICON_NAMES)))
            else:
                self.lbl_rom_dot.setStyleSheet("color: #8b95a5; font-size: 13px;")
                self.lbl_rom_status.setText(t("icon_rom_empty"))
            lh_o2r = self.display.detected_bk_o2r()
            self.btn_import_lh.setVisible(lh_o2r is not None)
            self.btn_import_lh.setEnabled(lh_o2r is not None)

            cmap = self.display.custom_icons_map()
            self.btn_custom_reset_all.setEnabled(bool(cmap))
            for name, (lbl_thumb, _lbl_name, lbl_src, _btn_pick, btn_reset) in self._icon_rows.items():
                pm = self.display.icons.get(name)
                if pm is not None:
                    scaled = pm.scaled(
                        26, 26, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation
                    )
                    lbl_thumb.setPixmap(scaled)
                else:
                    lbl_thumb.clear()
                custom_path = cmap.get(name, "")
                btn_reset.setEnabled(bool(custom_path))
                if imode == "builtin":
                    lbl_src.setText(t("icon_src_builtin"))
                    lbl_src.setToolTip("")
                elif imode == "rom":
                    has_file = (ext_dir / f"{name}.png").is_file()
                    lbl_src.setText(t("icon_src_rom") if has_file else t("icon_src_fallback"))
                    lbl_src.setToolTip("")
                else:
                    if custom_path:
                        lbl_src.setText(Path(custom_path).name)
                        lbl_src.setToolTip(custom_path)
                    else:
                        lbl_src.setText(t("icon_src_fallback"))
                        lbl_src.setToolTip("")

            # ステージ一覧の更新
            target = format_hack_label(self.display.hack_key())
            self.lbl_stages_target.setText(t("stages_target", target=target))
            self._rebuild_stage_checks()

            # 詳細タブ
            gd = self.display.settings.get("game_dir") or ""
            self.edit_game_dir.setText(gd if gd else t("adv_game_dir_auto"))
            self.btn_game_dir_clear.setEnabled(bool(gd))

            sf = self.display.settings.get("save_file") or ""
            self.edit_save.setText(sf if sf else t("adv_save_none"))
            self.btn_save_clear.setEnabled(bool(sf))

            # 予備プロファイル一覧
            self.cmb_profile.clear()
            self._profile_files = []
            for fn, label in self.display.available_profiles():
                self._profile_files.append(fn)
                self.cmb_profile.addItem(label, fn)
            p_idx = self.cmb_profile.findData(self.display.settings.get("profile"))
            if p_idx >= 0:
                self.cmb_profile.setCurrentIndex(p_idx)
        finally:
            self._syncing = False

    def _rebuild_stage_checks(self):
        order = [lv["level"] for lv in self.display.profile["levels"]]
        shown = set(self.display.rows())
        if list(self._stage_checks.keys()) != order:
            while self.stage_list_layout.count():
                item = self.stage_list_layout.takeAt(0)
                if item.widget() is not None:
                    item.widget().deleteLater()
            self._stage_checks.clear()
            for lv in order:
                cb = QCheckBox()
                cb.toggled.connect(lambda checked, v=lv: self._on_stage_toggled(v, checked))
                self._stage_checks[lv] = cb
                self.stage_list_layout.addWidget(cb)
            self.stage_list_layout.addStretch()
        for lv, cb in self._stage_checks.items():
            cb.setText(self.display.level_name(lv))
            cb.setChecked(lv in shown)

    def _on_layout_toggled(self, code: str, checked: bool):
        if not self._syncing and checked:
            self.display.choose_layout(code)

    def _on_icon_mode_toggled(self, code: str, checked: bool):
        if not self._syncing and checked:
            self.display.choose_icon_mode(code)

    def _on_zoom_slider(self, val: int):
        if not self._syncing:
            self.display.set_zoom(val / 100.0)

    def _on_zoom_spin(self, val: int):
        if not self._syncing:
            self.display.set_zoom(val / 100.0)

    def _on_opacity_slider(self, val: int):
        if not self._syncing:
            self.display.choose_opacity(val)

    def _on_opacity_spin(self, val: int):
        if not self._syncing:
            self.display.choose_opacity(val)

    def _on_top_toggled(self, checked: bool):
        if not self._syncing:
            self.display.toggle_on_top(checked)

    def _on_lang_changed(self, _idx: int):
        if not self._syncing:
            code = self.cmb_lang.currentData()
            if code:
                self.display.choose_lang(code)

    def _on_stage_toggled(self, level: int, checked: bool):
        if not self._syncing:
            self.display.toggle_level(level, checked)

    def _on_profile_changed(self, _idx: int):
        if not self._syncing:
            fn = self.cmb_profile.currentData()
            if fn:
                self.display.choose_profile(fn)

    def _open_app_folder(self):
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.display.app_dir())))


class ObsGuideDialog(QDialog):
    """OBS のブラウザソース設定をワンクリック補助付きで案内するモードレスウィンドウ。"""

    def __init__(self, display: Display):
        super().__init__(display)
        self.display = display
        _apply_dark_style(self)
        self.setMinimumWidth(520)
        self.setMinimumHeight(490)
        self.resize(550, 510)
        self._build_ui()
        self.sync_from_display()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        # サーバー状態バー
        self.status_frame = QFrame()
        self.status_frame.setProperty("card", True)
        sl = QHBoxLayout(self.status_frame)
        sl.setContentsMargins(10, 8, 10, 8)
        self.lbl_server_dot = QLabel("●")
        self.lbl_server_text = QLabel()
        self.lbl_server_text.setWordWrap(True)
        sl.addWidget(self.lbl_server_dot)
        sl.addWidget(self.lbl_server_text, 1)
        root.addWidget(self.status_frame)

        self.lbl_intro = QLabel()
        self.lbl_intro.setWordWrap(True)
        root.addWidget(self.lbl_intro)

        # 手順カード
        card = QFrame()
        card.setProperty("card", True)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(12, 12, 12, 12)
        cl.setSpacing(10)

        self.lbl_step1 = QLabel()
        self.lbl_step1.setWordWrap(True)
        cl.addWidget(self.lbl_step1)

        self.lbl_step2 = QLabel()
        self.lbl_step2.setWordWrap(True)
        cl.addWidget(self.lbl_step2)

        row_path = QHBoxLayout()
        self.edit_html = QLineEdit()
        self.edit_html.setReadOnly(True)
        self.btn_copy_html = QPushButton()
        self.btn_open_html = QPushButton()
        self.btn_copy_html.clicked.connect(
            lambda: _copy_text(self.edit_html.text(), self.btn_copy_html)
        )
        self.btn_open_html.clicked.connect(self._open_html_folder)
        row_path.addWidget(self.edit_html, 1)
        row_path.addWidget(self.btn_copy_html)
        row_path.addWidget(self.btn_open_html)
        cl.addLayout(row_path)

        self.lbl_step3 = QLabel()
        self.lbl_step3.setWordWrap(True)
        cl.addWidget(self.lbl_step3)

        row_dims = QHBoxLayout()
        row_dims.setSpacing(12)

        w_box = QFrame()
        w_box.setProperty("dimBox", True)
        w_box.setMinimumHeight(46)
        wl = QHBoxLayout(w_box)
        wl.setContentsMargins(10, 6, 8, 6)
        self.lbl_w_cap = QLabel()
        self.lbl_w_cap.setProperty("muted", True)
        self.lbl_w_val = QLabel()
        self.lbl_w_val.setStyleSheet("font-size: 18px; font-weight: 700; color: #f5c242;")
        self.btn_copy_w = QPushButton()
        self.btn_copy_w.clicked.connect(
            lambda: _copy_text(self.lbl_w_val.text(), self.btn_copy_w)
        )
        wl.addWidget(self.lbl_w_cap)
        wl.addWidget(self.lbl_w_val)
        wl.addStretch()
        wl.addWidget(self.btn_copy_w)

        h_box = QFrame()
        h_box.setProperty("dimBox", True)
        h_box.setMinimumHeight(46)
        hl = QHBoxLayout(h_box)
        hl.setContentsMargins(10, 6, 8, 6)
        self.lbl_h_cap = QLabel()
        self.lbl_h_cap.setProperty("muted", True)
        self.lbl_h_val = QLabel()
        self.lbl_h_val.setStyleSheet("font-size: 18px; font-weight: 700; color: #f5c242;")
        self.btn_copy_h = QPushButton()
        self.btn_copy_h.clicked.connect(
            lambda: _copy_text(self.lbl_h_val.text(), self.btn_copy_h)
        )
        hl.addWidget(self.lbl_h_cap)
        hl.addWidget(self.lbl_h_val)
        hl.addStretch()
        hl.addWidget(self.btn_copy_h)

        row_dims.addWidget(w_box, 1)
        row_dims.addWidget(h_box, 1)
        cl.addLayout(row_dims)
        root.addWidget(card)

        self.lbl_note = QLabel()
        self.lbl_note.setProperty("muted", True)
        self.lbl_note.setWordWrap(True)
        root.addWidget(self.lbl_note)

        # 便利アクション
        row_tools = QHBoxLayout()
        self.btn_sample = QPushButton()
        self.btn_sample.setProperty("accent", True)
        self.btn_sample.clicked.connect(lambda: self.display.toggle_sample(not self.display.sample_mode))
        self.btn_browser = QPushButton()
        self.btn_browser.clicked.connect(self._open_in_browser)
        row_tools.addWidget(self.btn_sample, 1)
        row_tools.addWidget(self.btn_browser)
        root.addLayout(row_tools)

        bottom = QHBoxLayout()
        bottom.addStretch()
        self.btn_close = QPushButton()
        self.btn_close.clicked.connect(self.close)
        bottom.addWidget(self.btn_close)
        root.addLayout(bottom)

    def sync_from_display(self):
        self.setWindowTitle(t("obs_title"))
        ok = not self.display.server_failed and self.display.server is not None
        if ok:
            self.lbl_server_dot.setStyleSheet("color: #3ddc84; font-size: 14px;")
            self.lbl_server_text.setText(t("obs_server_ok", port=DEFAULT_PORT))
        else:
            self.lbl_server_dot.setStyleSheet("color: #ff6b6b; font-size: 14px;")
            self.lbl_server_text.setText(t("obs_server_err", port=DEFAULT_PORT))

        self.lbl_intro.setText(t("obs_intro"))
        self.lbl_step1.setText(t("obs_step1"))
        self.lbl_step2.setText(t("obs_step2"))
        self.lbl_step3.setText(t("obs_step3"))
        self.lbl_note.setText(t("obs_note"))

        html_path = self.display.overlay_html_path()
        self.edit_html.setText(str(html_path))
        self.btn_copy_html.setText(t("btn_copy"))
        self.btn_open_html.setText(t("btn_open_html_folder"))

        size = self.display.content_size()
        self.lbl_w_cap.setText(t("obs_width"))
        self.lbl_h_cap.setText(t("obs_height"))
        self.lbl_w_val.setText(str(size.width()))
        self.lbl_h_val.setText(str(size.height()))
        self.btn_copy_w.setText(t("btn_copy"))
        self.btn_copy_h.setText(t("btn_copy"))

        self.btn_sample.setText(t("btn_sample_off" if self.display.sample_mode else "btn_sample_on"))
        self.btn_browser.setText(t("btn_open_browser"))
        self.btn_browser.setEnabled(ok)
        self.btn_close.setText(t("btn_close"))

    def _open_html_folder(self):
        p: Path = self.display.overlay_html_path()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent)))

    def _open_in_browser(self):
        QDesktopServices.openUrl(QUrl(f"http://127.0.0.1:{DEFAULT_PORT}/"))
