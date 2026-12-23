"""Banjo Displaie の操作用ダイアログ（設定ウィンドウ・OBS 連携ガイド）。

オーバーレイ本体の描画とは完全に分離しているため、開いたままリアルタイムに
サイズ・背景透過・表示ステージ・OBS 推奨サイズを確認・変更できる。
"""
from __future__ import annotations

import string
import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QFontMetrics, QImage, QPainter, QPalette, QPen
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
    QLayout,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QStackedWidget,
    QStyleFactory,
    QTabBar,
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

# 色の役割: 金色（ACCENT）は「選択中・主な操作・状態」にだけ使い、見出しや飾りには使わない。
# 選択中は「全周の枠＋薄い金色の地＋金色の印」の3つで示す（視野が狭くても気づけるように）。
# Qt のスタイルシートには遷移がないので、押す・乗る・フォーカスはすべて即時に切り替える
# （設定画面は頻繁に触るため、動きは足さない）。
DIALOG_QSS_TEMPLATE = string.Template("""
QWidget {
    font-size: ${fs}px;
}
QDialog {
    background-color: #1e2128;
    color: #edf0f5;
}
QTabWidget::pane {
    border: 1px solid #353b47;
    background-color: #242831;
    border-radius: 6px;
    padding: 6px;
    top: -1px;
}
QTabBar::tab {
    background-color: #1a1d23;
    color: #a6b0c3;
    border: 1px solid #353b47;
    padding: 7px 14px;
    margin-right: 4px;
    border-top-left-radius: 6px;
    border-top-right-radius: 6px;
    font-weight: 600;
}
QTabBar::tab:selected {
    background-color: #3a321c;
    color: #ffd666;
    border: 1px solid #e3a72b;
}
QTabBar::tab:hover:!selected {
    background-color: #2a2f3a;
    color: #edf0f5;
    border-color: #4b5568;
}
QTabBar::tab:focus {
    color: #ffffff;
}
QGroupBox {
    border: none;
    border-top: 1px solid #353b47;
    margin-top: ${gap}px;
    padding: ${pad_top}px 4px 4px 4px;
    font-weight: 700;
    font-size: ${fs_head}px;
    color: #edf0f5;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 0px;
    top: 0px;
    padding: 0 8px 0 0;
    background-color: #242831;
    color: #edf0f5;
}
QLabel {
    color: #e5e9f0;
    border: none;
    background: transparent;
}
QLabel[muted="true"] {
    color: #a3adbf;
    font-size: ${fs_small}px;
}
QLabel[info="true"] {
    color: #edf0f5;
    font-weight: 600;
}
QLabel[target="true"] {
    color: #edf0f5;
    font-weight: 700;
    font-size: ${fs_head}px;
}
QLabel[count="true"] {
    color: #ffd666;
    font-weight: 700;
}
QLabel[warn="true"] {
    color: #ffb3b3;
}
QLabel[dimVal="true"] {
    color: #ffd666;
    font-weight: 700;
    font-size: ${fs_big}px;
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
QFrame[error="true"] {
    background-color: #3a2023;
    border: 1px solid #ff6b6b;
    border-radius: 6px;
}
QLineEdit, QSpinBox, QComboBox {
    background-color: #171a20;
    color: #edf0f5;
    border: 1px solid #3e4656;
    border-radius: 4px;
    padding: 4px 8px;
    min-height: 22px;
    selection-background-color: #e3a72b;
    selection-color: #14161a;
}
QLineEdit:hover, QSpinBox:hover, QComboBox:hover {
    border-color: #5a6477;
}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus {
    border: 1px solid #e8edf5;
}
QLineEdit:read-only {
    color: #cfd6e4;
    background-color: #1b1e24;
}
QSpinBox {
    font-weight: 700;
}
QComboBox QAbstractItemView {
    background-color: #1f232b;
    color: #edf0f5;
    border: 1px solid #3e4656;
    selection-background-color: #3a321c;
    selection-color: #ffd666;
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
QPushButton:focus {
    border: 1px solid #e8edf5;
}
QPushButton:pressed {
    background-color: #252a33;
    border-color: #637089;
    padding-top: 6px;
    padding-bottom: 4px;
}
QPushButton:disabled {
    background-color: #262a32;
    color: #6c7486;
    border-color: #323845;
}
QPushButton:checked {
    background-color: #3a321c;
    color: #ffd666;
    border: 1px solid #e3a72b;
}
QPushButton[step="true"] {
    padding-left: 0;
    padding-right: 0;
}
QPushButton[accent="true"] {
    background-color: #d99b1e;
    color: #14161a;
    border-color: #f5c242;
}
QPushButton[accent="true"]:hover {
    background-color: #ebb030;
}
QPushButton[accent="true"]:focus {
    border: 1px solid #ffffff;
}
QPushButton[accent="true"]:pressed {
    background-color: #c48a16;
}
QPushButton[accent="true"]:disabled {
    background-color: #4a4030;
    color: #8f8670;
    border-color: #4a4030;
}
QRadioButton, QCheckBox {
    spacing: 10px;
    color: #edf0f5;
}
QRadioButton {
    background-color: #1f232b;
    border: 1px solid #353b47;
    border-radius: 6px;
    padding: 7px 10px;
}
QRadioButton:hover {
    background-color: #2a2f3a;
    border-color: #5a6477;
}
QRadioButton:checked {
    background-color: #3a321c;
    border: 1px solid #e3a72b;
    color: #ffffff;
    font-weight: 700;
}
QRadioButton:focus {
    border: 1px dashed #e8edf5;
}
QRadioButton::indicator {
    width: 12px;
    height: 12px;
    border-radius: 8px;
    border: 2px solid #6b7790;
    background-color: #171a20;
}
QRadioButton::indicator:checked {
    border: 5px solid #f5c242;
    width: 6px;
    height: 6px;
    background-color: #14161a;
}
QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 4px;
    border: 2px solid #6b7790;
    background-color: #171a20;
}
QCheckBox::indicator:hover {
    border-color: #a3adbf;
}
QCheckBox::indicator:checked {
    border: 2px solid #f5c242;
    background-color: #f5c242;
    image: url("${check_png}");
}
QCheckBox:focus {
    color: #ffffff;
    text-decoration: underline;
}
QCheckBox[stageRow="true"] {
    padding: 5px 8px;
    border: 1px solid transparent;
    border-radius: 5px;
}
QCheckBox[stageRow="true"]:hover {
    background-color: #262b35;
    border-color: #3a4150;
}
QCheckBox[stageRow="true"]:unchecked {
    color: #7d8698;
}
QCheckBox[stageRow="true"]:focus {
    border: 1px dashed #e8edf5;
    text-decoration: none;
}
QSlider {
    min-height: 22px;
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
    border: 2px solid #1e2128;
    width: 14px;
    margin: -6px 0;
    border-radius: 9px;
}
QSlider::handle:horizontal:hover {
    background: #ffd666;
}
QSlider::handle:horizontal:focus {
    border: 2px solid #ffffff;
}
QScrollArea {
    border: 1px solid #353b47;
    border-radius: 5px;
    background-color: #1b1e24;
}
QScrollArea[page="true"] {
    border: none;
    background: transparent;
}
QScrollBar:vertical {
    background: #1b1e24;
    width: 10px;
    margin: 0;
}
QScrollBar::handle:vertical {
    background: #3e4656;
    min-height: 24px;
    border-radius: 5px;
}
QScrollBar::handle:vertical:hover {
    background: #5a6477;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0;
}
QToolTip {
    background-color: #2a2f3a;
    color: #edf0f5;
    border: 1px solid #4b5568;
}
""")

# 設定画面の文字の大きさ（px）。Ctrl+＋− / Ctrl+0 で変え、settings.json の ui_font_px に保存する。
UI_FONT_DEFAULT = 13
UI_FONT_MIN = 11
UI_FONT_MAX = 20

# 背景の濃さのプリセット（%）。右クリックメニューと設定画面で同じものを出す。
OPACITY_PRESETS = (0, 25, 50, 75, 100)

_STYLED_DIALOGS: list = []


def _ui_font_px(display: Display | None) -> int:
    try:
        px = int((display.settings if display is not None else {}).get("ui_font_px", UI_FONT_DEFAULT))
    except (TypeError, ValueError):
        px = UI_FONT_DEFAULT
    return max(UI_FONT_MIN, min(UI_FONT_MAX, px))


def _check_png_path() -> str:
    """チェック印の画像を一度だけ描いて一時フォルダに置く（QSS は data URI を読めないため）。"""
    out = Path(tempfile.gettempdir()) / "banjo_displaie_ui" / "check.png"
    if not out.is_file():
        out.parent.mkdir(parents=True, exist_ok=True)
        img = QImage(32, 32, QImage.Format.Format_ARGB32)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#14161a"), 5)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.drawPolyline([QPointF(7, 17), QPointF(13, 23), QPointF(25, 9)])
        p.end()
        img.save(str(out), "PNG")
    return out.as_posix()


def dialog_qss(font_px: int = UI_FONT_DEFAULT) -> str:
    fs = max(UI_FONT_MIN, min(UI_FONT_MAX, int(font_px)))
    return DIALOG_QSS_TEMPLATE.substitute(
        fs=fs,
        fs_small=fs - 1,
        fs_head=fs + 1,
        fs_big=fs + 5,
        gap=fs + 10,  # 見出しの上は広く、下は狭く（見出しが下の中身に属して見えるように）
        pad_top=fs - 3,
        check_png=_check_png_path(),
    )


def opacity_label(pct: int) -> str:
    return f"{pct}%" + {0: t("opacity_none"), 100: t("opacity_solid")}.get(pct, "")


def _status_dot(color: str) -> str:
    """状態の丸（文字の「●」ではなく、角丸の箱で描く）。"""
    return f"background-color: {color}; border-radius: 5px; border: none;"


def _scroll_page(page: QWidget) -> QScrollArea:
    """タブの中身を縦スクロールで包む。窓を小さくしても部品が潰れず、はみ出た分はスクロールで見られる。"""
    page.setObjectName("tabPage")
    page.setStyleSheet("QWidget#tabPage { background: transparent; }")
    area = QScrollArea()
    area.setProperty("page", True)
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)  # 長い訳語でも右端へ届くように
    area.setWidget(page)
    area.viewport().setAutoFillBackground(False)
    return area


def _make_dot() -> QLabel:
    dot = QLabel()
    dot.setFixedSize(10, 10)
    return dot


def _step_text_size(display: Display, delta: int) -> None:
    cur = _ui_font_px(display)
    new = UI_FONT_DEFAULT if delta == 0 else max(UI_FONT_MIN, min(UI_FONT_MAX, cur + delta))
    if new == cur:
        return
    display.settings["ui_font_px"] = new
    display._schedule_save_settings()
    for dlg in list(_STYLED_DIALOGS):
        try:
            dlg.setStyleSheet(dialog_qss(new))
            if hasattr(dlg, "sync_text_size"):
                dlg.sync_text_size()
            if hasattr(dlg, "fit_width") and dlg.isVisible():
                dlg.fit_width()
        except RuntimeError:  # 破棄済み
            _STYLED_DIALOGS.remove(dlg)


def _handle_text_size_key(display: Display, ev) -> bool:
    """Ctrl+＋ / Ctrl+− / Ctrl+0 で設定画面の文字の大きさを変える。
    キーの見分け方はメイン画面の拡大（jiggy_display.Display.keyPressEvent）と同じにする。"""
    if not ev.modifiers() & Qt.KeyboardModifier.ControlModifier:
        return False
    key = ev.key()
    if key in (Qt.Key.Key_Plus, Qt.Key.Key_Semicolon, Qt.Key.Key_Equal):
        _step_text_size(display, +1)
    elif key == Qt.Key.Key_Minus:
        _step_text_size(display, -1)
    elif key == Qt.Key.Key_0:
        _step_text_size(display, 0)
    else:
        return False
    return True


class _WheelGuard(QObject):
    """スクロールするタブの中で、ホイールが通りがかりのスライダー・数値・選択欄を変えないようにする。
    フォーカスがある（クリックやキーで選んだ）ときだけホイールで変わり、それ以外はページのスクロールに回す。"""

    def eventFilter(self, obj, ev):
        if ev.type() == QEvent.Type.Wheel and isinstance(obj, QWidget) and not obj.hasFocus():
            ev.ignore()  # 無視して返すと、親（スクロール領域）へ渡る
            return True
        return super().eventFilter(obj, ev)


def _guard_wheel(guard: QObject, *widgets: QWidget) -> None:
    for w in widgets:
        w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        w.installEventFilter(guard)


def _apply_dark_style(dialog: QDialog, display: Display | None = None) -> None:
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
    dialog.setStyleSheet(dialog_qss(_ui_font_px(display)))
    if display is not None:
        _STYLED_DIALOGS.append(dialog)


def beside_pos(main: QRect, w: int, h: int, avail: QRect, gap: int = 8) -> QPoint:
    """main の横の空いている側（右を優先）に w×h の窓を置く左上の位置。
    どちら側にも入らないときは、広い側の画面の端に寄せて、重なりをなるべく小さくする。"""
    right = avail.x() + avail.width() - (main.x() + main.width()) - gap
    left = main.x() - avail.x() - gap
    if right >= w:
        x = main.x() + main.width() + gap
    elif left >= w:
        x = main.x() - gap - w
    elif right >= left:
        x = avail.x() + avail.width() - w
    else:
        x = avail.x()
    y = max(avail.y(), min(main.y(), avail.y() + avail.height() - h))
    return QPoint(max(avail.x(), x), y)


def _set_path_text(edit: QLineEdit, path: str, empty_text: str) -> None:
    """パスの欄に書く。未設定の説明は文頭から、パスはファイル名のある末尾を見せる。全文は吹き出しで読める。"""
    text = path or empty_text
    if edit.text() != text:
        edit.setText(text)
    edit.setToolTip(text)
    edit.setCursorPosition(len(text) if path else 0)


def _esc_amp(text: str) -> str:
    """Qt のタブ名・グループ見出しで '&' がショートカット下線にならないようエスケープする。"""
    return text.replace("&", "&&")


class _CopyButton(QPushButton):
    """押すと少しの間「コピーしました!」になるボタン。
    幅は常に長い方の文に合わせるので、押しても並びが動かない（言語・文字の大きさが変わっても追従する）。"""

    def __init__(self, get_text, key: str = "btn_copy"):
        super().__init__()
        self._get_text = get_text
        self._key = key
        self._flash = QTimer(self)
        self._flash.setSingleShot(True)
        self._flash.setInterval(1400)
        self._flash.timeout.connect(self.retranslate)
        self.clicked.connect(self._copy)
        self.retranslate()

    def _copy(self):
        cb = QApplication.clipboard()
        if cb is not None:
            cb.setText(self._get_text())
        self._flash.start()
        self.retranslate()

    def retranslate(self):
        self.setText(t("btn_copied" if self._flash.isActive() else self._key))
        self.updateGeometry()  # 「Copiar」のように文字が同じ言語どうしでも、もう一方の文の幅は違う

    def sizeHint(self):
        hint = super().sizeHint()
        fm = self.fontMetrics()
        widest = max(fm.horizontalAdvance(t(k)) for k in (self._key, "btn_copied"))
        hint.setWidth(hint.width() + max(0, widest - fm.horizontalAdvance(self.text())))
        return hint

    def minimumSizeHint(self):
        return self.sizeHint()


class _FocusTabBar(QTabBar):
    """キーボードで選んでいる間だけ、金色の枠（選択中）の内側に白い枠を重ねるタブ。
    スタイルシートの枠だと金色と置き換わってしまうので、上から描く。"""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.setDrawBase(False)  # 標準のタブと違い、既定では選んでいないタブの上に下地の線が出る
        self.keyboard_focus = False

    def _set_keyboard_focus(self, on: bool):
        if on != self.keyboard_focus:
            self.keyboard_focus = on
            self.update()

    def focusInEvent(self, ev):
        super().focusInEvent(ev)
        # 画面を開いた直後の自動のフォーカスでは出さない（キーで移ってきたときだけ）
        if ev.reason() in (Qt.FocusReason.TabFocusReason, Qt.FocusReason.BacktabFocusReason):
            self._set_keyboard_focus(self.window().isActiveWindow())

    def focusOutEvent(self, ev):
        super().focusOutEvent(ev)
        if ev.reason() != Qt.FocusReason.ActiveWindowFocusReason:  # 別の窓から戻ったら、また出す
            self._set_keyboard_focus(False)

    def keyPressEvent(self, ev):
        self._set_keyboard_focus(True)
        super().keyPressEvent(ev)

    def mousePressEvent(self, ev):
        self._set_keyboard_focus(False)
        super().mousePressEvent(ev)

    def paintEvent(self, ev):
        super().paintEvent(ev)
        if not (self.keyboard_focus and self.hasFocus()):
            return
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(QPen(QColor("#ffffff"), 2))
        # 右の 4px はタブどうしの間（QSS の margin-right）
        p.drawRoundedRect(self.tabRect(self.currentIndex()).adjusted(4, 4, -8, -4), 3, 3)
        p.end()


class SettingsDialog(QDialog):
    """表示・ステージ・詳細設定をまとめて扱えるモードレス設定ウィンドウ。"""

    def __init__(self, display: Display):
        super().__init__(display)
        self.display = display
        self._syncing = False
        self._stage_checks: dict[int, QCheckBox] = {}
        self._profile_files: list[str] = []
        self._icon_rows: dict[str, tuple[QLabel, QLabel, QLabel, QPushButton, QPushButton]] = {}
        self._first_show = True
        self._auto_pos: QPoint | None = None  # 自動で置いた位置。ここから動いていれば、ユーザーが決めた位置
        _apply_dark_style(self, display)
        self.setMinimumWidth(520)
        self.setMinimumHeight(460)
        self._build_ui()
        self._wheel_guard = _WheelGuard(self)
        _guard_wheel(
            self._wheel_guard,
            self.slider_zoom, self.spin_zoom, self.slider_opacity, self.spin_opacity,
            self.cmb_lang, self.cmb_profile,
        )
        self.retranslate()
        self.sync_from_display()

    def keyPressEvent(self, ev):
        if not _handle_text_size_key(self.display, ev):
            super().keyPressEvent(ev)

    def showEvent(self, ev):
        # 中身の推奨の高さ（アイコン一覧）に引っ張られて縦長に開かないよう、初回だけ大きさを決める
        if self._first_show:
            self._first_show = False
            screen = self.display.screen()
            room = screen.availableGeometry().height() - 48 if screen is not None else 740  # 48 = 題名の帯の分
            self.resize(max(self.minimumSizeHint().width(), 560), max(self.minimumHeight(), min(740, room)))
        super().showEvent(ev)
        if not ev.spontaneous():  # 最小化から戻しただけのときは動かさない
            self.fit_width()
            self._place_beside()

    def _place_beside(self):
        """メイン窓（プレビュー）を隠さない位置に置く。ユーザーが動かした後は、その位置のままにする。"""
        if self._auto_pos is not None and (self.pos() - self._auto_pos).manhattanLength() > 2:
            return
        screen = self.display.screen()
        if screen is None:
            return
        main = self.display.frameGeometry()
        # 開いた直後は自分の枠の大きさがまだ分からないので、メイン窓の枠と同じとみなす
        w = self.width() + main.width() - self.display.width()
        h = self.height() + main.height() - self.display.height()
        self.move(beside_pos(main, w, h, screen.availableGeometry()))
        self._auto_pos = self.pos()

    def fit_width(self):
        """スクロールで包んだタブの中身が横に収まる幅まで、窓を広げる（狭めはしない）。
        長い訳語や大きい文字で横スクロールが出るのを避ける。画面の幅は超えない。"""
        need = 0
        # まだ開いていないタブは文字の大きさが反映前で、必要な幅が小さく出る。先に反映させる
        for w in self.tabs.findChildren(QWidget):
            w.ensurePolished()
        names = [row[1] for row in self._icon_rows.values()]
        widest = max(120, *(lbl.sizeHint().width() for lbl in names))
        for lbl in names:
            lbl.setMinimumWidth(widest)
        for w in self.tabs.findChildren(QWidget):
            w.updateGeometry()  # 覚えている古い幅を捨てる（入れ子の並びは、下で別に捨てる）
        for lay in self.tabs.findChildren(QLayout):
            lay.invalidate()
        for i in range(self.tabs.count()):
            area = self.tabs.widget(i)
            page = area.widget() if isinstance(area, QScrollArea) else area  # ステージのタブは包んでいない
            if page is not None:
                need = max(need, page.minimumSizeHint().width())
        if not need:
            return
        extra = self.width() - self.tabs.currentWidget().width() + 16  # 枠・余白・縦スクロールの分
        target = max(need + extra, self.layout().minimumSize().width())  # 後ろは、いちばん下の行の分
        screen = self.screen()
        if screen is not None:
            target = min(target, screen.availableGeometry().width() - 40)
        grow = target - self.width()
        if grow > 0:
            self.resize(target, self.height())
            self._keep_side(grow, screen)

    def _keep_side(self, grow: int, screen):
        """言語や文字の大きさで広がったとき、メイン窓の同じ側に置いたままにする。
        置き直すと反対側へ飛んで、押していたボタンを見失うことがあるため。ユーザーが動かした窓には触らない。"""
        if self._auto_pos is None or screen is None or (self.pos() - self._auto_pos).manhattanLength() > 2:
            return
        avail = screen.availableGeometry()
        x = self.x()
        if x < self.display.x():  # 左側にあるときは、メイン窓と反対の左へ広げる
            x -= grow
        x = max(avail.x(), min(x, avail.x() + avail.width() - self.frameGeometry().width()))
        self.move(x, self.y())
        self._auto_pos = self.pos()

    def _build_ui(self):
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 12, 12, 12)
        root.setSpacing(10)

        self.tabs = QTabWidget()
        self.tabs.setTabBar(_FocusTabBar())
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
        self.spin_zoom.setFixedWidth(72)
        self.spin_zoom.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)  # 矢印は隣のスライダーと重複。↑↓キーは使える
        self.spin_zoom.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_zoom_reset = QPushButton()
        row_zoom.addWidget(self.lbl_zoom)
        row_zoom.addWidget(self.slider_zoom, 1)
        row_zoom.addWidget(self.spin_zoom)
        row_zoom.addWidget(self.btn_zoom_reset)
        sl.addLayout(row_zoom)
        row_obs = QHBoxLayout()
        self.lbl_obs_size = QLabel()
        self.lbl_obs_size.setProperty("info", True)
        self.lbl_obs_size.setWordWrap(True)
        self.lbl_obs_size.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.btn_copy_w = _CopyButton(lambda: str(self.display.content_size().width()), "btn_copy_width")
        self.btn_copy_h = _CopyButton(lambda: str(self.display.content_size().height()), "btn_copy_height")
        self.btn_copy_w.clicked.connect(lambda: self.display.mark_obs_copied(0))
        self.btn_copy_h.clicked.connect(lambda: self.display.mark_obs_copied(1))
        row_obs.addWidget(self.lbl_obs_size, 1)
        row_obs.addWidget(self.btn_copy_w)
        row_obs.addWidget(self.btn_copy_h)
        sl.addLayout(row_obs)
        # ふだんはヒント、サイズが変わった後は OBS の更新のお願いに入れ替える。
        # 高さは長い方に合わせたままなので、スライダーを動かした瞬間に下がずれない
        self.lbl_shortcut = QLabel()
        self.lbl_shortcut.setProperty("muted", True)
        self.lbl_obs_changed = QLabel()
        self.lbl_obs_changed.setProperty("count", True)
        self.size_note = QStackedWidget()
        for lbl in (self.lbl_shortcut, self.lbl_obs_changed):
            lbl.setWordWrap(True)
            self.size_note.addWidget(lbl)
        sl.addWidget(self.size_note)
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
        self.spin_opacity.setFixedWidth(72)
        self.spin_opacity.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.spin_opacity.setAlignment(Qt.AlignmentFlag.AlignCenter)
        row_op.addWidget(self.lbl_opacity)
        row_op.addWidget(self.slider_opacity, 1)
        row_op.addWidget(self.spin_opacity)
        bl.addLayout(row_op)
        row_op_presets = QHBoxLayout()
        # 今の濃さと同じプリセットは「選択中」の見た目にする（押した結果がボタンのそばでも分かる）
        self._op_presets: dict[int, QPushButton] = {}
        for pct in OPACITY_PRESETS:
            b = QPushButton()
            b.setCheckable(True)
            b.clicked.connect(lambda _=False, v=pct: self.display.choose_opacity(v))
            self._op_presets[pct] = b
            row_op_presets.addWidget(b)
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
        # 標準の文字の大きさなら、開いたままの高さでスクロールせずに全部見えるように詰める
        dl.setContentsMargins(9, 4, 9, 4)
        dl.setSpacing(8)
        for lay in (ll, sl, bl, wl):
            lay.setContentsMargins(9, 4, 9, 4)
            lay.setSpacing(6)
        self.tabs.addTab(_scroll_page(tab_disp), "")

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
        self.lbl_rom_dot = _make_dot()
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

        # 一覧は 9 行固定なので内側にスクロールを作らず、タブ全体の 1 本のスクロールにまとめる
        self.icon_host = QFrame()
        self.icon_host.setProperty("dimBox", True)
        icon_list_layout = QVBoxLayout(self.icon_host)
        icon_list_layout.setContentsMargins(8, 6, 8, 6)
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
        ill.addWidget(self.icon_host)
        il.addWidget(self.grp_icon_list)
        il.addStretch()
        self.tabs.addTab(_scroll_page(tab_icons), "")

        # ---- タブ 3: 表示するステージ ----
        tab_stages = QWidget()
        stl = QVBoxLayout(tab_stages)
        stl.setSpacing(8)
        self.lbl_stages_target = QLabel()
        self.lbl_stages_target.setProperty("target", True)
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
        # 「元に戻す」は出したり消したりせず、使えないときは薄くする（押した瞬間に並びがずれないように）
        row_stage_state = QHBoxLayout()
        self.lbl_stage_count = QLabel()
        self.lbl_stage_count.setProperty("count", True)
        self.btn_undo_levels = QPushButton()
        self.btn_undo_levels.clicked.connect(self.display.undo_levels)
        row_stage_state.addWidget(self.lbl_stage_count)
        row_stage_state.addStretch()
        row_stage_state.addWidget(self.btn_undo_levels)
        stl.addLayout(row_stage_state)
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
        self.tabs.addTab(_scroll_page(tab_adv), "")

        # ---- この画面の文字の大きさ（どのタブからも使える） ----
        # スクロールの外の左端に、文字の大きさで変わらない幅で並べる。続けて押しても、ポインターの下から逃げない
        row_text = QHBoxLayout()
        self.lbl_text_size = QLabel()
        self.lbl_text_keys = QLabel()
        self.lbl_text_keys.setProperty("muted", True)
        self.btn_text_smaller = QPushButton("−")
        self.btn_text_default = QPushButton()
        self.btn_text_default.setCheckable(True)  # 標準の大きさのときは「選択中」の見た目
        self.btn_text_larger = QPushButton("＋")
        for b, delta in ((self.btn_text_smaller, -1), (self.btn_text_default, 0), (self.btn_text_larger, +1)):
            b.setProperty("step", True)
            b.clicked.connect(lambda _=False, d=delta: self._on_text_size(d))
            row_text.addWidget(b)
        self.btn_text_smaller.setFixedWidth(40)
        self.btn_text_larger.setFixedWidth(40)
        row_text.addSpacing(6)
        row_text.addWidget(self.lbl_text_size)
        row_text.addWidget(self.lbl_text_keys)
        row_text.addStretch()
        root.addLayout(row_text)

        # ---- 設定を保存できなかったときだけ出る案内（どのタブからも見える） ----
        self.save_err_frame = QFrame()
        self.save_err_frame.setProperty("error", True)
        el = QHBoxLayout(self.save_err_frame)
        el.setContentsMargins(10, 8, 10, 8)
        el.setSpacing(10)
        self.lbl_save_err = QLabel()
        self.lbl_save_err.setWordWrap(True)
        self.lbl_save_err.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.btn_save_retry = QPushButton()
        self.btn_save_retry.clicked.connect(self._retry_save)
        el.addWidget(self.lbl_save_err, 1)
        el.addWidget(self.btn_save_retry)
        self.save_err_frame.setVisible(False)
        root.addWidget(self.save_err_frame)

        # ---- 下部ボタン ----
        bottom = QHBoxLayout()
        self.lbl_version = QLabel()
        self.lbl_version.setProperty("muted", True)
        bottom.addWidget(self.lbl_version)
        bottom.addSpacing(12)
        self.lbl_autosave = QLabel()
        self.lbl_autosave.setProperty("muted", True)
        bottom.addWidget(self.lbl_autosave)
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
        for pct, btn in self._op_presets.items():
            btn.setText(opacity_label(pct))
        self.btn_copy_w.retranslate()
        self.btn_copy_h.retranslate()
        self.lbl_obs_changed.setText(t("obs_size_changed"))
        self.grp_win.setTitle(_esc_amp(t("sec_window")))
        self.chk_on_top.setText(t("menu_on_top"))
        self.lbl_lang.setText(t("lbl_language"))
        self.lbl_text_size.setText(t("lbl_dialog_text_size"))
        self.lbl_text_keys.setText(t("dialog_text_size_keys"))
        self.btn_text_default.setText(t("btn_text_default"))
        for btn, key in ((self.btn_text_smaller, "tip_text_smaller"), (self.btn_text_larger, "tip_text_larger")):
            btn.setToolTip(t(key))
            btn.setAccessibleName(t(key))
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
        self.btn_undo_levels.setText(t("btn_undo_levels"))
        # 保存失敗の案内。パスは区切りの後で折り返せるように、幅のない空白を入れる
        self.lbl_save_err.setText(
            t("save_err_text", path=str(self.display.settings_dir()).replace("\\", "\\\u200b")))
        self.btn_save_retry.setText(t("btn_retry"))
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
        self.lbl_autosave.setText(t("autosave_note"))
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
        if self.isVisible():
            self.fit_width()

    def sync_save_state(self):
        self.save_err_frame.setVisible(self.display.save_failed)
        self.lbl_autosave.setVisible(not self.display.save_failed)  # 失敗の案内と矛盾しないように

    def sync_text_size(self):
        px = _ui_font_px(self.display)
        for spin in (self.spin_zoom, self.spin_opacity):  # 大きい文字でも「300%」が欠けないように
            spin.ensurePolished()
            spin.setFixedWidth(max(72, spin.fontMetrics().horizontalAdvance("300%") + 30))
        self.btn_text_default.ensurePolished()
        font = self.btn_text_default.font()
        font.setPixelSize(UI_FONT_MAX)
        self.btn_text_default.setFixedWidth(QFontMetrics(font).horizontalAdvance(self.btn_text_default.text()) + 20)
        self.btn_text_default.setChecked(px == UI_FONT_DEFAULT)
        for btn, other, on in ((self.btn_text_smaller, self.btn_text_larger, px > UI_FONT_MIN),
                               (self.btn_text_larger, self.btn_text_smaller, px < UI_FONT_MAX)):
            if not on and btn.hasFocus():  # 使えなくなる前に隣へ。放っておくと「閉じる」等へ飛ぶ
                other.setEnabled(True)
                other.setFocus()
            btn.setEnabled(on)

    def _on_text_size(self, delta: int):
        _step_text_size(self.display, delta)
        self.sync_text_size()  # 標準のまま「標準」を押したときも、選択中の見た目に戻す

    def _retry_save(self):
        # また失敗しても案内は同じなので、押したことが分かるように少しの間だけ薄くする
        self.btn_save_retry.setEnabled(False)
        QTimer.singleShot(400, self.btn_save_retry, lambda: self.btn_save_retry.setEnabled(True))
        self.display._save_now()

    def sync_from_display(self):
        self._syncing = True
        try:
            self.retranslate()
            self.sync_save_state()
            self.sync_text_size()
            mode = self.display.layout_mode()
            self.rb_layout[mode].setChecked(True)

            zoom_pct = round(self.display.zoom() * 100)
            self.slider_zoom.setValue(zoom_pct)
            self.spin_zoom.setValue(zoom_pct)
            size = self.display.content_size()
            # 見出しと数字の間（空白2つ）で改行し、「高さ」と数字が別の行に分かれないようにする
            self.lbl_obs_size.setText(t("lbl_obs_size", w=size.width(), h=size.height()).replace("  ", "\n"))
            self.size_note.setCurrentWidget(
                self.lbl_obs_changed if self.display.obs_size_changed() else self.lbl_shortcut)

            op = int(self.display.settings.get("bg_opacity", 0))
            self.slider_opacity.setValue(op)
            self.spin_opacity.setValue(op)
            for val, btn in self._op_presets.items():
                btn.setChecked(op == val)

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
                self.lbl_rom_dot.setStyleSheet(_status_dot("#3ddc84"))
                found = sum((ext_dir / f"{n}.png").is_file() for n in icon_extract.ICON_NAMES)
                self.lbl_rom_status.setText(t("icon_rom_ready", n=found, total=len(icon_extract.ICON_NAMES)))
            else:
                self.lbl_rom_dot.setStyleSheet(_status_dot("#8b95a5"))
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
                missing = imode == "custom" and name in self.display.custom_missing
                if bool(lbl_src.property("warn")) != missing:
                    lbl_src.setProperty("warn", missing)
                    lbl_src.setProperty("muted", not missing)
                    lbl_src.setWordWrap(missing)
                    lbl_src.style().unpolish(lbl_src)
                    lbl_src.style().polish(lbl_src)
                if imode == "builtin":
                    lbl_src.setText(t("icon_src_builtin"))
                    lbl_src.setToolTip("")
                elif imode == "rom":
                    has_file = (ext_dir / f"{name}.png").is_file()
                    lbl_src.setText(t("icon_src_rom") if has_file else t("icon_src_fallback"))
                    lbl_src.setToolTip("")
                else:
                    if custom_path:
                        lbl_src.setText(t("icon_src_missing") if missing else Path(custom_path).name)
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
            _set_path_text(self.edit_game_dir, gd, t("adv_game_dir_auto"))
            self.btn_game_dir_clear.setEnabled(bool(gd))

            sf = self.display.settings.get("save_file") or ""
            _set_path_text(self.edit_save, sf, t("adv_save_none"))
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
                cb.setProperty("stageRow", True)
                cb.toggled.connect(lambda checked, v=lv: self._on_stage_toggled(v, checked))
                self._stage_checks[lv] = cb
                self.stage_list_layout.addWidget(cb)
            self.stage_list_layout.addStretch()
        for lv, cb in self._stage_checks.items():
            cb.setText(self.display.level_name(lv))
            cb.setChecked(lv in shown)
        n_shown = sum(1 for lv in order if lv in shown)
        self.lbl_stage_count.setText(t("stages_count", shown=n_shown, total=len(order)))
        self.btn_undo_levels.setEnabled(self.display.can_undo_levels())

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
        _apply_dark_style(self, display)
        self.setMinimumWidth(520)
        self.setMinimumHeight(360)
        self.resize(560, 510)
        self._build_ui()
        self.sync_from_display()

    def keyPressEvent(self, ev):
        if not _handle_text_size_key(self.display, ev):
            super().keyPressEvent(ev)

    def showEvent(self, ev):
        super().showEvent(ev)
        if not ev.spontaneous():
            self.fit_width()

    def fit_width(self):
        """中身が収まる幅と高さまで窓を広げる（狭めはしない）。画面に入らない分はスクロールで見る。"""
        page = self.page_area.widget()
        self.layout().activate()
        extra_w = self.width() - self.page_area.viewport().width()
        extra_h = self.height() - self.page_area.height()
        target_w = max(self.width(), page.minimumSizeHint().width() + extra_w)
        screen = self.screen()
        avail = screen.availableGeometry() if screen is not None else None
        if avail is not None:
            target_w = min(target_w, avail.width() - 40)
        # 縦スクロールバーが出ていない幅で折り返したときの高さ
        need_h = page.layout().totalHeightForWidth(target_w - (self.width() - self.page_area.width()))
        target_h = max(self.height(), need_h + extra_h)
        if avail is not None:
            target_h = min(target_h, avail.height() - 48)
        if (target_w, target_h) == (self.width(), self.height()):
            return
        self.resize(target_w, target_h)
        if avail is not None:  # 広がった分で、下や右が画面の外に出ないように
            g = self.frameGeometry()
            x = max(avail.x(), min(g.x(), avail.x() + avail.width() - g.width()))
            y = max(avail.y(), min(g.y(), avail.y() + avail.height() - g.height()))
            if (x, y) != (g.x(), g.y()):
                self.move(x, y)

    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(14, 14, 14, 14)
        outer.setSpacing(10)
        page = QWidget()
        root = QVBoxLayout(page)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        self.page_area = _scroll_page(page)
        outer.addWidget(self.page_area, 1)

        # サーバー状態バー
        self.status_frame = QFrame()
        self.status_frame.setProperty("card", True)
        sl = QHBoxLayout(self.status_frame)
        sl.setContentsMargins(10, 8, 10, 8)
        self.lbl_server_dot = _make_dot()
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
        self.btn_copy_html = _CopyButton(self.edit_html.text)
        self.btn_open_html = QPushButton()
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
        self.lbl_w_val.setProperty("dimVal", True)
        self.btn_copy_w = _CopyButton(self.lbl_w_val.text)
        self.btn_copy_w.clicked.connect(lambda: self.display.mark_obs_copied(0))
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
        self.lbl_h_val.setProperty("dimVal", True)
        self.btn_copy_h = _CopyButton(self.lbl_h_val.text)
        self.btn_copy_h.clicked.connect(lambda: self.display.mark_obs_copied(1))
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

        # 便利アクション（長い訳語でも切れないように縦に並べる）
        row_tools = QVBoxLayout()
        row_tools.setSpacing(8)
        self.btn_sample = QPushButton()
        self.btn_sample.setProperty("accent", True)
        self.btn_sample.clicked.connect(lambda: self.display.toggle_sample(not self.display.sample_mode))
        self.btn_browser = QPushButton()
        self.btn_browser.clicked.connect(self._open_in_browser)
        row_tools.addWidget(self.btn_sample)
        row_tools.addWidget(self.btn_browser)
        root.addLayout(row_tools)
        root.addStretch()

        bottom = QHBoxLayout()
        bottom.addStretch()
        self.btn_close = QPushButton()
        self.btn_close.clicked.connect(self.close)
        bottom.addWidget(self.btn_close)
        outer.addLayout(bottom)

    def sync_from_display(self):
        self.setWindowTitle(t("obs_title"))
        ok = not self.display.server_failed and self.display.server is not None
        if ok:
            self.lbl_server_dot.setStyleSheet(_status_dot("#3ddc84"))
            self.lbl_server_text.setText(t("obs_server_ok", port=DEFAULT_PORT))
        else:
            self.lbl_server_dot.setStyleSheet(_status_dot("#ff6b6b"))
            self.lbl_server_text.setText(t("obs_server_err", port=DEFAULT_PORT))

        self.lbl_intro.setText(t("obs_intro"))
        self.lbl_step1.setText(t("obs_step1"))
        self.lbl_step2.setText(t("obs_step2"))
        self.lbl_step3.setText(t("obs_step3"))
        self.lbl_note.setText(t("obs_note"))

        html_path = self.display.overlay_html_path()
        self.edit_html.setText(str(html_path))
        self.btn_copy_html.retranslate()
        self.btn_open_html.setText(t("btn_open_html_folder"))

        size = self.display.content_size()
        self.lbl_w_cap.setText(t("obs_width"))
        self.lbl_h_cap.setText(t("obs_height"))
        self.lbl_w_val.setText(str(size.width()))
        self.lbl_h_val.setText(str(size.height()))
        self.btn_copy_w.retranslate()
        self.btn_copy_h.retranslate()

        self.btn_sample.setText(t("btn_sample_off" if self.display.sample_mode else "btn_sample_on"))
        self.btn_browser.setText(t("btn_open_browser"))
        self.btn_browser.setEnabled(ok)
        self.btn_close.setText(t("btn_close"))
        if self.isVisible():
            self.fit_width()

    def _open_html_folder(self):
        p: Path = self.display.overlay_html_path()
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(p.parent)))

    def _open_in_browser(self):
        QDesktopServices.openUrl(QUrl(f"http://127.0.0.1:{DEFAULT_PORT}/"))
