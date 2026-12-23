"""Banjo Displaie（試作）: バンカズのステージ別の取得状況を、配信画面向けに出す。

読み取り元（この順）:
  - Lighthouse（PC ポート）が動いていれば、そのメモリ（リアルタイム）
  - 無ければ Banjo Recompiled のメモリ（リアルタイム）
  - それも無ければ LUNA's Project64 のメモリ（リアルタイム）
  - どれも無ければ、選んだセーブ JSON（セーブした時点の値）
右クリックで設定。Ctrl+ホイール / Ctrl+＋− で大きさを変える。
表示モードは3つ: 横長（wide）/ 縦長（tall）/ VTuber（vtuber、下を空ける2列のカード）。
"""
from __future__ import annotations

import copy
import json
import math
import sys
import time
import traceback
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice, QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import (QAction, QActionGroup, QBrush, QColor, QFont, QFontDatabase, QFontMetricsF,
                           QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap,
                           QPolygonF)
from PySide6.QtWidgets import (QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QMenu,
                               QMessageBox, QPushButton, QVBoxLayout, QWidget)

import bkdata
import builtin_icons
import i18n
import icon_extract
from hackinfo import HackInfo, HackWatcher
from i18n import format_hack_label, friendly_error, t
from lighthouse import LighthouseReader
from mapdata import MAP_TO_LEVEL
from overlay_server import DEFAULT_PORT, OverlayServer
from pj64 import Pj64Reader
from retroarch import HINT_NETCMD, HINT_NOT_BK, RetroArchReader
from recomp import RecompReader
from recomp_data import MAP_FILE_SELECT
from ui_dialogs import OPACITY_PRESETS, ObsGuideDialog, SettingsDialog, opacity_label

APP_VERSION = "1.2.4"
RECOMP_ERROR_HOLD = 1.5  # 秒。検索は1秒に1回なので、その間もエラーを出したままにする（ちらつき防止）
# 読むだけの素材（profiles 等）。exe（PyInstaller）では展開先、開発中はこのフォルダ
HERE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
# 書き込むファイルの置き場。exe では exe の横、開発中はこのフォルダ
APP_DIR = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
SETTINGS_FILE = APP_DIR / "settings.json"
# OBS の「ブラウザ」ソースで読むページ（配布時は exe の横を優先して見つけやすくする）
OVERLAY_HTML = APP_DIR / "overlay.html" if (APP_DIR / "overlay.html").exists() else HERE / "overlay.html"
ICON_FILE = HERE / "icon_256.png" if (HERE / "icon_256.png").exists() else APP_DIR / "icon_256.png"
LAYOUT_CACHE = APP_DIR / "layout_cache.json"
ERROR_LOG = APP_DIR / "banjo_displaie_error.log"
PROFILE_DIR = HERE / "profiles"
# ROM / bk.o2r からローカル抽出したアイコンの保存先（開発版・配布版で共通）
EXTRACTED_ICON_DIR = APP_DIR / "extracted_icons"
TOOLBAR_H = 38
MIN_WINDOW_W = 450

TOOLBAR_QSS = """
QFrame#toolbar {
    background-color: #20242c;
    border-bottom: 1px solid #353b47;
}
QLabel#statusBadge {
    color: #e6ebf2;
    font-size: 12px;
    font-weight: 600;
}
QLabel#scaleNote {
    color: #9ba5b7;
    font-size: 11px;
}
QPushButton {
    background-color: #2f3542;
    color: #edf0f5;
    border: 1px solid #454e61;
    border-radius: 4px;
    padding: 4px 9px;
    font-size: 12px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #3c4455;
    border-color: #637089;
}
QPushButton:pressed {
    background-color: #262b36;
}
QPushButton:checked {
    background-color: #d99b1e;
    color: #14161a;
    border-color: #f5c242;
}
QPushButton:checked:hover {
    background-color: #ebb030;
}
QPushButton#saveError {
    background-color: #4a2427;
    color: #ffd9d9;
    border-color: #ff6b6b;
}
QPushButton#saveError:hover {
    background-color: #5e2d31;
}
"""
ICON_NAMES = icon_extract.ICON_NAMES
ICON_MODES = ("builtin", "rom", "custom")
CUSTOM_ICON_EXTS = (".png", ".webp", ".jpg", ".jpeg", ".bmp", ".gif")

PLATE_RGB = "#000000"  # 「背景の濃さ」で敷く板の色
JINJO_RGB = {"blue": "#3f7dff", "green": "#24a148", "orange": "#ff8a1f",
             "pink": "#ff6fb8", "yellow": "#ffd21f"}
JIGGY_RGB = "#ffc61a"        # そろった数の色（ステージ別と上の合計で共通。途中は白）
HONEY_RGB = "#ffb000"
JIG_COL = 92                 # 横長のジグソーの欄の幅（取った数だけなので狭い）
POLL_MS = 100
POLL_MS_ACTIVE = 50  # 実ゲーム接続中は 50ms 周期にして取得→表示の応答性を高める
SAVE_DEBOUNCE_MS = 250
PNG_QUALITY = 80  # Qt の PNG は大きいほど圧縮が軽い。既定より保存が速く、容量は1割増える程度
# trimmed() 用: alpha <= 40 を \x00、> 40 を \x01 へ一括変換する C テーブル
_TRIM_TABLE = bytes(1 if i > 40 else 0 for i in range(256))

DEFAULT_SETTINGS = {"profile": "vanilla.json", "zoom": 1.0, "layout": "wide",
                    "on_top": False, "save_file": "", "bg_opacity": 0, "game_dir": "",
                    "icon_mode": "builtin", "custom_icons": {}}
# "lang" は既定を持たない（無ければ OS の言語で決める）
# 大きさはモードごとに覚える: 横長は "zoom"、ほかは "zoom_tall" / "zoom_vtuber"（無ければ 1.0）
LAYOUTS = ("wide", "tall", "vtuber")

# 縦長と VTuber の寸法（大きさ 100% のときの単位。z() で画素にする）
TALL_W = 420                 # 縦長の幅。100% で 480px になるように拡大して使う
TALL_SCALE = 480 / TALL_W
TALL_HEAD = 62
TALL_ROW, TALL_ROW_ONE, TALL_GAP = 64, 34, 12  # 2段の行 / 1段の行 / 行の間
TALL_FOOT = 42               # 状態の2行
CARD_W, CARD_H = 240, 100    # VTuber のカード（2列）
VT_HEAD, VT_FOOT = 64, 42
STATUS_LINE = 16             # 状態の行の送り（縦長・VTuber）
MAX_HONEYCOMB_ICONS = 6      # 上限に合わせて灰色を足すのは、この数まで（行に入る数）


def total_colors(st: bkdata.GameState, rows: list[int]) -> list[str]:
    """上の合計（ジグソー, オンプ, ハニカム）の字の色。そろったら黄色、途中は白。"""
    return [JIGGY_RGB if full else "#ffffff" for full in st.totals_full(rows)]


def honeycomb_icons(ls: bkdata.LevelState) -> list[bool]:
    """ハニカムの絵の並び。上限が割り当ての数より多いときは、足りない分を灰色で足す。

    割り当てが無いステージには足さない（元のゲームの砦のように、置いていない所がある）。
    """
    got = list(ls.honeycombs)
    limit = ls.honeycomb_limit
    if got and limit and len(got) < limit <= MAX_HONEYCOMB_ICONS:
        got += [False] * (limit - len(got))
    return got


def token_label(ls: bkdata.LevelState) -> tuple[str, bool]:
    """ステージの Mumbo Token の (出す文字, そろったか)。出すのは取った数だけ。"""
    got = sum(ls.tokens)
    return f"{got}", got >= len(ls.token_ids)


def log_error(text: str) -> None:
    """起動の失敗など、画面に出せないエラーを exe の横のログに書く（同じ内容は続けて書かない）。"""
    if text == getattr(log_error, "last", None):
        return
    log_error.last = text  # type: ignore[attr-defined]
    try:
        with ERROR_LOG.open("a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')}\n{text}\n")
    except OSError:
        pass


def _excepthook(exc_type, exc, tb) -> None:
    log_error("".join(traceback.format_exception(exc_type, exc, tb)))
    sys.__excepthook__(exc_type, exc, tb)


def load_settings() -> dict:
    s = dict(DEFAULT_SETTINGS)
    try:
        s.update(json.loads(SETTINGS_FILE.read_text(encoding="utf-8")))
    except (OSError, ValueError):
        pass
    return s


def save_settings(s: dict) -> bool:
    """保存できたら True。"""
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps(s, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(SETTINGS_FILE)
    except OSError:  # 書き込めない場所でも、画面は止めない（失敗は操作バーと設定画面で知らせる）
        log_error(traceback.format_exc())
        return False
    return True


def port_in_use_box(parent: QWidget | None, port: int) -> tuple[QMessageBox, QPushButton]:
    """ポートが使えないときの確認。（ダイアログ, 「続ける」のボタン）を返す。
    標準の Yes / No は訳されず、何が起きるかも読み取れないので、ボタンに動作を書く。"""
    box = QMessageBox(QMessageBox.Icon.Warning, t("dlg_port_in_use_title"),
                      t("dlg_port_in_use_body", port=port), QMessageBox.StandardButton.NoButton, parent)
    go = box.addButton(t("btn_continue_window"), QMessageBox.ButtonRole.AcceptRole)
    quit_btn = box.addButton(t("menu_quit"), QMessageBox.ButtonRole.RejectRole)
    box.setDefaultButton(quit_btn)
    box.setEscapeButton(quit_btn)
    return box, go


def load_profile(name: str) -> dict:
    try:
        return json.loads((PROFILE_DIR / name).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return json.loads((PROFILE_DIR / "vanilla.json").read_text(encoding="utf-8"))


def profile_display_name(data: dict, fallback: str) -> str:
    lang = i18n.current()
    if lang == "ja" and data.get("name"):
        return str(data["name"])
    if data.get(f"name_{lang}"):
        return str(data[f"name_{lang}"])
    if data.get("name_en"):
        return str(data["name_en"])
    return str(data.get("name") or fallback)


def wrap_lines(text: str, fm: QFontMetricsF, width: float) -> list[str]:
    """幅に入るように行に分ける。空白かハイフンの後で折る。無ければ（日本語など）文字の間で折る。"""
    lines = []
    rest = " ".join(text.split())[:300]  # 読み取りエラーの文は長さに限りがないので、先頭だけ
    while rest:
        n = len(rest)
        while n > 1 and fm.horizontalAdvance(rest[:n]) > width:
            n -= 1
        if n < len(rest):
            cut = max(rest.rfind(" ", 0, n + 1), rest.rfind("-", 0, n) + 1)
            if cut > n // 2:
                n = cut
        lines.append(rest[:n].rstrip())
        rest = rest[n:].lstrip()
    return lines


def pretty_name(raw: str) -> str:
    """ゲームの大文字の名前を読みやすくする（MUMBO'S MOUNTAIN → Mumbo's Mountain）。"""
    if raw != raw.upper():
        return raw.strip()
    return " ".join(w[:1] + w[1:].lower() for w in raw.strip().split())


def dimmed(img: QImage) -> QPixmap:
    """まだ取っていない用: 灰色にして暗くする（透明度はそのまま）。Qt C++ 処理で高速化。"""
    src = img.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    gray = src.convertToFormat(QImage.Format.Format_Grayscale8).convertToFormat(
        QImage.Format.Format_ARGB32_Premultiplied
    )
    p = QPainter(gray)
    # 0.65 倍の暗さ（35% 黒を重ねる）
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceAtop)
    p.fillRect(gray.rect(), QColor(0, 0, 0, round(255 * 0.35)))
    # 元画像のアルファチャンネルをそのまま復元する
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
    p.drawImage(0, 0, src)
    p.end()
    return QPixmap.fromImage(gray)


def outlined(img: QImage) -> QImage:
    """黒い縁を付ける（ゲーム画面に重ねても形が分かるように）。"""
    src = img.convertToFormat(QImage.Format.Format_ARGB32)
    w, h = src.width(), src.height()
    t = max(2, round(max(w, h) * 0.05))
    out = QImage(w + 2 * t, h + 2 * t, QImage.Format.Format_ARGB32)
    out.fill(Qt.GlobalColor.transparent)
    sil = QImage(src)  # 形だけを黒くした絵
    p = QPainter(sil)
    p.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    p.fillRect(sil.rect(), QColor("#000000"))
    p.end()
    p = QPainter(out)
    for i in range(16):
        a = math.radians(i * 22.5)
        p.drawImage(QPointF(t + t * math.cos(a), t + t * math.sin(a)), sil)
    p.drawImage(QPointF(t, t), src)
    p.end()
    return out


def trimmed(img: QImage) -> QImage:
    """周りの透明な余白を切り落とす（素材ごとの余白の差で、大きさがずれないように）。"""
    src = img.convertToFormat(QImage.Format.Format_ARGB32)
    w, h = src.width(), src.height()
    if w <= 0 or h <= 0:
        return img
    bpl = src.bytesPerLine()
    raw = memoryview(src.constBits()).tobytes()
    top = -1
    bottom = -1
    left = w
    right = -1
    for y in range(h):
        # ARGB32（リトルエンディアン）の並びは B, G, R, A なので 3::4 がアルファ列
        row_start = y * bpl
        alpha_mask = raw[row_start + 3:row_start + w * 4:4].translate(_TRIM_TABLE)
        first = alpha_mask.find(1)
        if first != -1:
            if top == -1:
                top = y
            bottom = y
            if first < left:
                left = first
            last = alpha_mask.rfind(1)
            if last > right:
                right = last
    if top == -1:
        return img
    return img.copy(left, top, right - left + 1, bottom - top + 1)


def _encode_png(img: QImage) -> bytes | None:
    """QImage を PNG バイト列へ変換する（裏スレッドからも安全に呼べる）。"""
    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    if not img.save(buf, "PNG", PNG_QUALITY):
        return None
    return bytes(buf.data())


def _prepare_icon_pair(img: QImage, apply_outline: bool) -> tuple[QPixmap, QPixmap]:
    """アイコン画像を表示用に整え、(通常, 未取得の灰色) の QPixmap ペアを返す。"""
    if max(img.width(), img.height()) > 128:  # 表示は小さいので、読み込み時に縮めて軽くする
        img = img.scaled(128, 128, Qt.AspectRatioMode.KeepAspectRatio,
                         Qt.TransformationMode.SmoothTransformation)
    elif max(img.width(), img.height()) <= 64:  # ドット絵は、ぼけないように整数倍で拡大してから縁を付ける
        img = img.scaled(img.width() * 4, img.height() * 4, Qt.AspectRatioMode.IgnoreAspectRatio,
                         Qt.TransformationMode.FastTransformation)
    if apply_outline:
        img = outlined(img)
    img = trimmed(img)
    return QPixmap.fromImage(img), dimmed(img)


def _load_external_image(path: Path) -> QImage | None:
    if not path.is_file():
        return None
    img = QImage(str(path))
    return None if img.isNull() else img


def load_icons(
    mode: str = "builtin",
    custom_icons: dict[str, str] | None = None,
    extracted_dir: Path | None = None,
) -> dict[str, QPixmap]:
    """アイコン 3 モード（builtin / rom / custom）に従って 9 種＋_dim を用意する。

    どのモードでも欠けた枠は独自ベクターアイコン（builtin）で補完するため、表示崩れしない。
    """
    if mode not in ICON_MODES:
        mode = "builtin"
    ext_dir = EXTRACTED_ICON_DIR if extracted_dir is None else extracted_dir
    custom = custom_icons if isinstance(custom_icons, dict) else {}

    icons: dict[str, QPixmap] = {}
    for name in ICON_NAMES:
        img: QImage | None = None
        apply_outline = False
        if mode == "rom":
            img = _load_external_image(ext_dir / f"{name}.png")
            apply_outline = img is not None
        elif mode == "custom":
            raw_path = custom.get(name)
            if isinstance(raw_path, str) and raw_path.strip():
                img = _load_external_image(Path(raw_path))
                apply_outline = img is not None
        if img is None:
            img = builtin_icons.render_builtin_icon(name)
            apply_outline = False
        normal, dim = _prepare_icon_pair(img, apply_outline=apply_outline)
        icons[name] = normal
        icons[name + "_dim"] = dim
    return icons


def pick_font_family() -> str:
    fams = QFontDatabase.families()
    preferred = ("LINE Seed JP_OTF", "LINE Seed JP", "LINE Seed JP_OTF ExtraBold",
                 "Yu Gothic UI", "Segoe UI", "Meiryo UI", "Meiryo")
    for want in preferred:
        for f in fams:
            if f.lower().startswith(want.lower()):
                return f
    return "Segoe UI"


def _make_checker_brush(cell: int = 12) -> QBrush:
    """透過確認用の市松模様タイルブラシ（paintEvent での毎フレーム数千回ループを省く）。"""
    tile = QPixmap(cell * 2, cell * 2)
    p = QPainter(tile)
    p.fillRect(0, 0, cell * 2, cell * 2, QColor("#c4c4c4"))
    p.fillRect(cell, 0, cell, cell, QColor("#9a9a9a"))
    p.fillRect(0, cell, cell, cell, QColor("#9a9a9a"))
    p.end()
    return QBrush(tile)


class _OverlayCanvas(QWidget):
    """オーバーレイのプレビュー描画領域。画面に収まらない場合のみ表示を縮小する（OBS 出力は原寸）。"""

    def __init__(self, display: Display):
        super().__init__(display)
        self.display = display
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        self._checker = _make_checker_brush(12)

    def paintEvent(self, _ev):
        p = QPainter(self)
        if self.display.settings["bg_opacity"] < 100:  # 窓では、透ける分を市松模様で見せる
            p.fillRect(self.rect(), self._checker)
        img = self.display.get_overlay_image()
        if self.display._preview_scale != 1.0:
            p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            p.drawImage(QRectF(self.rect()), img, QRectF(img.rect()))
        else:
            p.drawImage(0, 0, img)
        p.end()


class Display(QWidget):
    def __init__(self):
        super().__init__()
        self.settings = load_settings()
        i18n.set_lang(self.settings.get("lang"))  # 無ければ OS の言語
        self.profile = load_profile(self.settings["profile"])
        self.reader = LighthouseReader(LAYOUT_CACHE)
        self.recomp = RecompReader()
        self.recomp_mode = ""  # 表示中の Recompiled のゲームモード（"" は通常のゲーム）
        self.pj64 = Pj64Reader()
        self.pj64_mode = ""  # 表示中の Project64 の ROM 名（分からなければ ""）
        self.retroarch = RetroArchReader()
        self.retroarch_mode = ""  # 表示中の RetroArch の ROM 名（GET_STATUS の名前）
        # Recompiled / Project64 の読み取りエラー: (状態の文, 出しておく期限)
        self.reader_error: tuple[str, float] | None = None
        gd = self.settings.get("game_dir")  # 未設定なら None（Lighthouse の起動中は exe の場所を使う）
        self.hack_watcher = HackWatcher(Path(gd) if gd else None)
        self.hack = HackInfo("", set())
        self.state: bkdata.GameState | None = None
        self.jinjo_memo = bkdata.JinjoMemo()
        self.status = t("preparing")
        self.sample_mode = False
        self._was_live = False
        self._preview_scale = 1.0
        self.last_view = ""  # 前に描いた内容（変わっていなければ、描き直さない）
        self.server: OverlayServer | None = None  # ブラウザソース用。ポートは main() だけが開く
        self.server_failed = False
        self.last_published: QImage | None = None
        self._cached_overlay: QImage | None = None
        self._cached_overlay_key: str = ""
        self._icon_rev = 0
        self._font_cache: dict[tuple[str, int, bool], QFont] = {}
        self._toolbar_sig: tuple | None = None
        self._save_cache: tuple[str, int, bkdata.GameState] | None = None
        self._settings_dirty = False
        self.save_failed = False  # 最後の設定保存に失敗したか
        # ステージの一括変更の前の状態（鍵は改造版。起動中だけ覚える。None は「設定なし＝自動」）
        self._level_undo: dict[str, list[dict | None]] = {}
        self._save_timer = QTimer(self)
        self._save_timer.setSingleShot(True)
        self._save_timer.timeout.connect(self._flush_settings)
        self._settings_dlg: SettingsDialog | None = None
        self._obs_dlg: ObsGuideDialog | None = None
        self.family = pick_font_family()
        self.icons = self._build_icons()
        self.setWindowTitle("Banjo Displaie")
        if ICON_FILE.exists():
            self.setWindowIcon(QIcon(str(ICON_FILE)))
        self._build_chrome()
        self._apply_on_top()
        self._restore_window_pos()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.poll)
        self.timer.start(POLL_MS)
        self._resize_to_content()
        size = self.content_size()
        # OBS に入っているはずの幅と高さ（起動中だけ覚える）。今の大きさと違えば、設定画面で更新を促す
        self._obs_ref = [size.width(), size.height()]
        self._update_toolbar()
        QTimer.singleShot(0, self.poll)

    def _build_chrome(self):
        """上部のコンパクトな操作バーと、下部のオーバーレイ描画領域を組み立てる（操作バーは OBS には映らない）。"""
        self.setStyleSheet("Display { background-color: #181b20; }")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        self._toolbar = QFrame(self)
        self._toolbar.setObjectName("toolbar")
        self._toolbar.setFixedHeight(TOOLBAR_H)
        self._toolbar.setStyleSheet(TOOLBAR_QSS)
        tb = QHBoxLayout(self._toolbar)
        tb.setContentsMargins(10, 4, 8, 4)
        tb.setSpacing(6)

        self._status_dot = QLabel("●")
        self._status_dot.setStyleSheet("color: #8b95a5; font-size: 11px;")
        self._status_badge = QLabel()
        self._status_badge.setObjectName("statusBadge")
        self._scale_note = QLabel()
        self._scale_note.setObjectName("scaleNote")
        self._scale_note.setVisible(False)
        tb.addWidget(self._status_dot)
        tb.addWidget(self._status_badge)
        tb.addWidget(self._scale_note)
        tb.addStretch(1)

        # 設定を保存できなかったときだけ出る（右クリックやショートカットで変えたときも気づけるように）
        self._btn_save_err = QPushButton()
        self._btn_save_err.setObjectName("saveError")
        self._btn_save_err.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._btn_save_err.setVisible(False)
        self._btn_save_err.clicked.connect(self.open_settings)
        tb.addWidget(self._btn_save_err)

        self._btn_obs = QPushButton()
        self._btn_obs.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._btn_obs.clicked.connect(self.open_obs_guide)
        self._btn_sample = QPushButton()
        self._btn_sample.setCheckable(True)
        self._btn_sample.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._btn_sample.clicked.connect(self.toggle_sample)
        self._btn_settings = QPushButton()
        self._btn_settings.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._btn_settings.clicked.connect(self.open_settings)
        tb.addWidget(self._btn_obs)
        tb.addWidget(self._btn_sample)
        tb.addWidget(self._btn_settings)
        root.addWidget(self._toolbar)

        self._canvas_host = QWidget(self)
        self._canvas_host.setStyleSheet("background-color: #181b20;")
        ch = QHBoxLayout(self._canvas_host)
        ch.setContentsMargins(0, 0, 0, 0)
        ch.setSpacing(0)
        ch.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._canvas = _OverlayCanvas(self)
        ch.addWidget(self._canvas)
        root.addWidget(self._canvas_host, 1)

    def update(self, *args):
        super().update(*args)
        if hasattr(self, "_canvas"):
            self._canvas.update()

    def app_dir(self) -> Path:
        return APP_DIR

    def overlay_html_path(self) -> Path:
        return OVERLAY_HTML

    def available_profiles(self) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        for f in sorted(PROFILE_DIR.glob("*.json")):
            data = load_profile(f.name)
            out.append((f.name, profile_display_name(data, f.stem)))
        return out

    def display_state(self) -> bkdata.GameState | None:
        return bkdata.sample_state() if self.sample_mode else self.state

    def display_status(self) -> str:
        if self.sample_mode:
            s = t("status_sample")
            if self.server_failed:
                s = (s + t("status_no_browser")).lstrip(" /／")
            return s
        return self.status

    def _update_toolbar(self):
        color = "#8b95a5"
        badge = t("tb_badge_waiting")
        tip = self.display_status() or badge
        if self.sample_mode:
            color = "#f5c242"
            badge = t("tb_badge_sample")
        elif self.state is not None:
            src = self.state.source
            if src == "lighthouse":
                color, badge = "#3ddc84", t("tb_badge_lighthouse")
            elif src == "recomp":
                color, badge = "#3ddc84", t("tb_badge_recomp")
            elif src == "pj64":
                color, badge = "#3ddc84", t("tb_badge_pj64")
            elif src == "retroarch":
                color, badge = "#3ddc84", t("tb_badge_retroarch")
            elif src == "save":
                color, badge = "#66b2ff", t("tb_badge_save")
            key = self.hack_key()
            if key:
                tip = format_hack_label(key)
        elif self.reader_error and time.monotonic() < self.reader_error[1]:
            color, badge = "#ff6b6b", t("tb_badge_error")
        elif self.status.startswith(t("status_error", err="").split(":")[0]):
            color, badge = "#ff6b6b", t("tb_badge_error")

        if self.server_failed:
            color = "#ff6b6b"
            tip = t("tb_server_err_tip")

        scaled = self._preview_scale < 0.999
        sz = self.content_size() if scaled else None
        sig = (i18n.current(), self.sample_mode, color, badge, tip, scaled, self.save_failed,
               (sz.width(), sz.height()) if sz is not None else None)
        if sig == self._toolbar_sig:
            return
        self._toolbar_sig = sig

        self._btn_obs.setText(t("tb_obs"))
        self._btn_obs.setToolTip(t("tb_obs_tip"))
        self._btn_sample.setText(t("tb_sample"))
        self._btn_sample.setToolTip(t("tb_sample_tip"))
        self._btn_sample.setChecked(self.sample_mode)
        self._btn_settings.setText(t("tb_settings"))
        self._btn_settings.setToolTip(t("tb_settings_tip"))
        self._btn_save_err.setText(t("tb_save_err"))
        self._btn_save_err.setToolTip(t("tb_save_err_tip"))
        self._btn_save_err.setVisible(self.save_failed)

        self._status_dot.setStyleSheet(f"color: {color}; font-size: 11px;")
        self._status_badge.setText(badge)
        self._status_badge.setToolTip(tip)
        self._status_dot.setToolTip(tip)

        self._scale_note.setVisible(scaled)
        if scaled and sz is not None:
            self._scale_note.setText(t("tb_badge_scaled"))
            self._scale_note.setToolTip(t("tb_scaled_tip", w=sz.width(), h=sz.height()))

    def _sync_dialogs(self):
        if self._settings_dlg is not None and self._settings_dlg.isVisible():
            self._settings_dlg.sync_from_display()
        if self._obs_dlg is not None and self._obs_dlg.isVisible():
            self._obs_dlg.sync_from_display()

    def obs_size_changed(self) -> bool:
        size = self.content_size()
        return self._obs_ref != [size.width(), size.height()]

    def mark_obs_copied(self, dim: int):
        """幅（0）か高さ（1）をコピーした。両方がそろったら、更新を促す文を消す。"""
        size = self.content_size()
        self._obs_ref[dim] = (size.width(), size.height())[dim]
        self._sync_dialogs()

    def _follow_obs_size(self, before: QSize):
        """ゲームの接続やサンプル表示など、ユーザーが大きさを変えたのではない変化では促さない。
        すでに促している幅・高さは、そのまま残す。"""
        after = self.content_size()
        for i, (old, new) in enumerate(((before.width(), after.width()), (before.height(), after.height()))):
            if self._obs_ref[i] == old:
                self._obs_ref[i] = new

    def open_settings(self):
        if self._settings_dlg is None:
            self._settings_dlg = SettingsDialog(self)
        self._settings_dlg.sync_from_display()
        self._settings_dlg.show()
        self._settings_dlg.raise_()
        self._settings_dlg.activateWindow()

    def open_obs_guide(self):
        if self._obs_dlg is None:
            self._obs_dlg = ObsGuideDialog(self)
        self._obs_dlg.sync_from_display()
        self._obs_dlg.show()
        self._obs_dlg.raise_()
        self._obs_dlg.activateWindow()

    def toggle_sample(self, enabled: bool):
        before = self.content_size()
        self.sample_mode = bool(enabled)
        self._follow_obs_size(before)
        self._resize_to_content()
        self._update_toolbar()
        self._sync_dialogs()
        self.update()
        self._publish_now()

    def _publish_now(self):
        view = self.view_key()
        if view != self.last_view and self.publish_overlay():
            self.last_view = view

    def _restore_window_pos(self):
        x, y = self.settings.get("win_x"), self.settings.get("win_y")
        if not isinstance(x, int) or not isinstance(y, int):
            return
        for screen in QApplication.screens():
            g = screen.availableGeometry()
            if g.left() - 40 <= x <= g.right() - 120 and g.top() <= y <= g.bottom() - 80:
                self.move(x, y)
                return

    def _schedule_save_settings(self):
        """スライダー連続操作時のディスク書き込み連打を防ぐためのデバウンス保存。"""
        self._settings_dirty = True
        self._save_timer.start(SAVE_DEBOUNCE_MS)

    def _save_now(self) -> bool:
        """設定を保存し、成否が変わったら操作バーと設定画面の表示を合わせる。"""
        failed = not save_settings(self.settings)
        if failed != self.save_failed:
            self.save_failed = failed
            self._update_toolbar()
            if self._settings_dlg is not None:
                self._settings_dlg.sync_save_state()
        return not failed

    def settings_dir(self) -> Path:
        return SETTINGS_FILE.parent

    def _flush_settings(self):
        if self._save_timer.isActive():
            self._save_timer.stop()
        if self._settings_dirty:
            self._settings_dirty = False
            self._save_now()

    def closeEvent(self, ev):
        if self._save_timer.isActive():
            self._save_timer.stop()
        self._settings_dirty = False
        pos = self.pos()
        self.settings["win_x"] = pos.x()
        self.settings["win_y"] = pos.y()
        self._save_now()
        if self.server is not None:
            self.server.stop()
        if self._settings_dlg is not None:
            self._settings_dlg.close()
        if self._obs_dlg is not None:
            self._obs_dlg.close()
        super().closeEvent(ev)

    # ------------------------------------------------------------ 表示するステージと名前
    def hack_key(self) -> str:
        source = self.state.source if self.state is not None else ""
        return bkdata.hack_key(source, self.hack.stem, self.recomp_mode, self.pj64_mode, self.retroarch_mode)

    def overrides(self) -> tuple[set[int], set[int]]:
        o = self.settings.setdefault("hacks", {}).get(self.hack_key(), {})
        return set(o.get("show", [])), set(o.get("hide", []))

    def rows(self) -> list[int]:
        order = [lv["level"] for lv in self.profile["levels"]]
        # 使っているステージが分かるのは Lighthouse の改造版だけ。Recompiled と Project64 は全部出す
        lighthouse = self.state is not None and self.state.source == "lighthouse"
        used = self.hack.used_levels if lighthouse and self.hack_key() else None
        show, hide = self.overrides()
        return bkdata.visible_levels(order, used, self.state, show, hide)

    def level_name(self, level: int) -> str:
        if self.state is not None and level in self.state.names:
            return pretty_name(self.state.names[level])
        for lv in self.profile["levels"]:
            if lv["level"] == level:
                return lv["name"]
        return f"Level {level}"

    def toggle_level(self, level: int, visible: bool):
        o = self.settings.setdefault("hacks", {}).setdefault(self.hack_key(), {"show": [], "hide": []})
        show, hide = set(o.get("show", [])), set(o.get("hide", []))
        (show.add if visible else show.discard)(level)
        (hide.discard if visible else hide.add)(level)
        o["show"], o["hide"] = sorted(show), sorted(hide)
        self._save_now()
        self._resize_to_content()
        self._sync_dialogs()
        self.update()
        self._publish_now()

    def _remember_levels(self):
        """一括変更の直前の状態を覚える。続けて押しても、1つずつ戻せる。"""
        key = self.hack_key()
        self._level_undo.setdefault(key, []).append(copy.deepcopy(self.settings.get("hacks", {}).get(key)))

    def can_undo_levels(self) -> bool:
        return bool(self._level_undo.get(self.hack_key()))

    def undo_levels(self):
        """今の改造版の、最後の一括変更（すべて表示・すべて隠す・自動に戻す）の前に戻す。"""
        key = self.hack_key()
        if not self._level_undo.get(key):
            return
        before = self._level_undo[key].pop()
        hacks = self.settings.setdefault("hacks", {})
        if before is None:
            hacks.pop(key, None)
        else:
            hacks[key] = before
        self._save_now()
        self._resize_to_content()
        self._sync_dialogs()
        self.update()
        self._publish_now()

    def set_all_levels(self, visible: bool):
        self._remember_levels()
        levels = [lv["level"] for lv in self.profile["levels"]]
        o = self.settings.setdefault("hacks", {}).setdefault(self.hack_key(), {"show": [], "hide": []})
        if visible:
            o["show"], o["hide"] = sorted(levels), []
        else:
            o["show"], o["hide"] = [], sorted(levels)
        self._save_now()
        self._resize_to_content()
        self._sync_dialogs()
        self.update()
        self._publish_now()

    def reset_levels(self):
        self._remember_levels()
        self.settings.setdefault("hacks", {}).pop(self.hack_key(), None)
        self._save_now()
        self._resize_to_content()
        self._sync_dialogs()
        self.update()
        self._publish_now()

    # ------------------------------------------------------------ 読み取り
    def _layout_sig(self) -> tuple:
        rows = self.rows()
        return (rows, [self.level_name(lv) for lv in rows], self.content_size())

    def poll(self):
        before = self._layout_sig()
        before_key = self.hack_key()
        try:
            self._read_source()
        except Exception as e:  # 読み取り失敗は表示に出して、次の周期で再試行
            self.reader.close()
            self.state = None  # 前の値は残さない
            self.status = t("status_error", err=friendly_error(e))
            traceback.print_exc()
        self.state = self.jinjo_memo.apply(self.state, self.hack_key())
        is_live = self.state is not None and self.state.source in ("lighthouse", "recomp", "pj64", "retroarch")
        if is_live and not self._was_live and self.sample_mode:
            # 実ゲームへ接続できた瞬間にサンプル表示を自動解除し、配信時の切り替え忘れを防ぐ
            self.sample_mode = False
        self._was_live = is_live
        # 実ゲーム接続中は 50ms 周期へ短縮し、待機中は 100ms にして省電力にする
        want_ms = POLL_MS_ACTIVE if is_live else POLL_MS
        if self.timer.isActive() and self.timer.interval() != want_ms:
            self.timer.setInterval(want_ms)
        if self.server_failed:
            self.status = (self.status + t("status_no_browser")).lstrip(" /／")
        after = self._layout_sig()
        if after != before:
            self._follow_obs_size(before[2])
            self._resize_to_content()
        self._update_toolbar()
        if self.hack_key() != before_key or after != before:
            self._sync_dialogs()
        view = self.view_key()
        if view != self.last_view:  # 描画は重いので、中身が変わったときだけ
            self._cached_overlay = None
            self.update()
            if self.publish_overlay():
                self.last_view = view  # 送れなかったときは、次の周期でやり直す

    def _read_source(self):
        """読み取り元を選んで、self.state と self.status を入れ替える。"""
        attached = self.reader.attach()
        if attached and self.reader.exe is not None:
            self.hack_watcher.game_dir = self.reader.exe.parent  # 起動中の Lighthouse のフォルダ
        self.hack = self.hack_watcher.poll()
        save_file = self.settings.get("save_file")
        source = bkdata.pick_source(attached, lambda: self._attach(self.recomp), save_file,
                                    lambda: self._attach(self.pj64), lambda: self._attach(self.retroarch))
        if source == "lighthouse":
            self.recomp.close()
            self.pj64.close()
            self.retroarch.close()
            self.reader_error = None
            self.state = self.reader.read_state()
            self.status = ""  # 読めているときは何も出さない（待ち・エラーだけ出す）
        elif source == "recomp":
            self.pj64.close()
            self.retroarch.close()
            self._read_recomp()
        elif source == "pj64":
            self.retroarch.close()
            self._read_pj64()
        elif source == "retroarch":
            self._read_retroarch()
        elif source == "save":
            p = Path(save_file)
            mtime = p.stat().st_mtime_ns
            if self._save_cache and self._save_cache[0] == save_file and self._save_cache[1] == mtime:
                self.state = self._save_cache[2]
            else:
                st = bkdata.from_save_json(json.loads(p.read_text(encoding="utf-8")))
                self._save_cache = (save_file, mtime, st)
                self.state = st
            self.status = t("status_save", name=f"{p.parent.name}/{p.name}")
        else:
            self.state = None
            if self.reader_error and time.monotonic() < self.reader_error[1]:
                self.status = self.reader_error[0]
            elif self.retroarch.hint == HINT_NETCMD:
                self.status = t("status_ra_netcmd", port=self.retroarch.port)
            elif self.retroarch.hint == HINT_NOT_BK:
                self.status = t("status_ra_not_bk")
            else:
                self.status = t("status_waiting")

    def _attach(self, reader) -> bool:
        """Recompiled / Project64 / RetroArch につなぐ。"""
        try:
            attached = reader.attach()
        except Exception as e:  # ここの失敗で、セーブの表示を止めない
            self._reader_failed(reader, e)
            return False
        if attached:
            self.reader_error = None
        return attached

    def _read_attached(self, reader) -> bkdata.GameState | None:
        """読めた状態を返す。None のときは、self.state と self.status は入れ替え済み。"""
        try:
            st = reader.read_state()
        except Exception as e:
            self._reader_failed(reader, e)
            self.state = None
            self.status = self.reader_error[0]
            return None
        if st is None:  # 値が確定するまで。Project64 は ROM を閉じた・別のゲームのときも
            self.state = None
            self.status = t("status_waiting")
        return st

    def _read_recomp(self):
        st = self._read_attached(self.recomp)
        if st is None:
            return
        self.recomp_mode = self.recomp.mode
        self.state = replace(st, limits_unknown=bool(self.recomp_mode))  # 改造版は上限が分からない
        self.status = ""

    def _read_pj64(self):
        st = self._read_attached(self.pj64)
        if st is None:
            return
        self.pj64_mode = self.pj64.mode  # close() で空になるので、読めたときに写す
        self.state = replace(st, limits_unknown=True)  # 無改造かどうか見分けられない
        self.status = ""

    def _read_retroarch(self):
        st = self._read_attached(self.retroarch)
        if st is None:
            return
        self.retroarch_mode = self.retroarch.mode  # close() で空になるので、読めたときに写す
        self.state = replace(st, limits_unknown=True)  # Project64 と同じく、無改造かどうか見分けない
        self.status = ""

    def _reader_failed(self, reader, e: Exception):
        reader.close()
        log_error(traceback.format_exc())
        self.reader_error = (t("status_error", err=friendly_error(e)), time.monotonic() + RECOMP_ERROR_HOLD)

    def view_key(self) -> str:
        """画面に出る内容をまとめた文字列。"""
        rows = self.rows()
        return repr((self.display_state(), self.display_status(), self.sample_mode, rows,
                     [self.level_name(lv) for lv in rows], self.settings, i18n.current(), self._icon_rev))

    # ------------------------------------------------------------ 大きさ
    def layout_mode(self) -> str:
        mode = self.settings.get("layout")
        return mode if mode in LAYOUTS else "wide"

    def zoom_key(self) -> str:
        mode = self.layout_mode()
        return "zoom" if mode == "wide" else f"zoom_{mode}"

    def zoom(self) -> float:
        return self.settings.get(self.zoom_key(), 1.0)

    def z(self, v: float) -> float:
        v = v * self.zoom()
        return v * TALL_SCALE if self.layout_mode() == "tall" else v

    def _font(self, px: float, bold=True) -> QFont:
        key = (self.family, max(6, int(self.z(px))), bool(bold))
        f = self._font_cache.get(key)
        if f is None:
            f = QFont(key[0])
            f.setPixelSize(key[1])
            f.setWeight(QFont.Weight.ExtraBold if key[2] else QFont.Weight.Normal)
            self._font_cache[key] = f
        return f

    def _name_width(self) -> float:
        fm = QFontMetricsF(self._font(22))
        return max([fm.horizontalAdvance(self.level_name(lv)) for lv in self.rows()] + [self.z(120)])

    def two_line(self, level: int) -> bool:
        """縦長で2段にするステージか。状態の有無で画像の高さが変わらないように、主にステージの種類で決める。"""
        st = self.display_state()
        ls = st.levels.get(level) if st else None
        if level != 6 or bool(ls and (ls.notes is not None or ls.honeycombs or ls.show_jinjos)):
            return True
        # ドクロしか増えないステージは、名前の横に空きがあれば1段のまま（全体の高さを変えない）
        name_w = QFontMetricsF(self._font(22)).horizontalAdvance(self.level_name(level))
        return bool(ls and ls.token_ids) and name_w > self.z(250)

    def _wide_columns(self) -> tuple[float, float, float]:
        """横長の (オンプ, ハニカム, ドクロ) の欄の幅。ドクロが無ければ (110, 100, 0) で、これまでと同じ。

        ドクロがあるときは、幅が広がりすぎないようにオンプとハニカムの欄を文字の分だけに詰める。
        数は取っている間に増えるので、出る最大の桁（オンプは 3 桁）で測る。
        """
        st = self.display_state()
        totals = [len(st.levels[lv].token_ids) for lv in self.rows() if st and lv in st.levels]
        if not any(totals):
            return self.z(110), self.z(100), 0.0
        fm = QFontMetricsF(self._font(24))
        note_col = self.z(24) + fm.horizontalAdvance("888") + self.z(18)
        token_col = self.z(26) + fm.horizontalAdvance("8" * len(str(max(totals)))) + self.z(18)
        return note_col, self.z(68), token_col

    def content_size(self) -> QSize:
        """中身の大きさ（画素）。OBS へ送る画像もこの大きさ。窓が画面に収まらず縮められても変わらない。"""
        mode = self.layout_mode()
        if mode == "tall":
            body = sum((TALL_ROW if self.two_line(lv) else TALL_ROW_ONE) + TALL_GAP for lv in self.rows())
            return QSize(round(self.z(TALL_W)), round(self.z(TALL_HEAD + body + TALL_FOOT)))
        if mode == "vtuber":
            lines = (len(self.rows()) + 1) // 2
            return QSize(round(self.z(CARD_W * 2)), round(self.z(VT_HEAD + lines * CARD_H + VT_FOOT)))
        rows = max(1, len(self.rows()))
        w = self.z(24) + self._name_width() + self.z(24 + JIG_COL + 110 + 100 + 170 + 16)
        note_col, hc_col, token_col = self._wide_columns()
        w += note_col - self.z(110) + hc_col - self.z(100) + token_col
        h = self.z(16 + 54 + rows * 40 + 30)
        return QSize(int(w), int(h))

    def _resize_to_content(self):
        content = self.content_size()
        scale = 1.0
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            max_w = max(MIN_WINDOW_W, int(avail.width() * 0.94))
            max_h = max(240, int(avail.height() * 0.88) - TOOLBAR_H)
            if content.width() > max_w or content.height() > max_h:
                scale = min(max_w / max(1, content.width()), max_h / max(1, content.height()))
        self._preview_scale = scale
        cw = max(1, round(content.width() * scale))
        ch = max(1, round(content.height() * scale))
        self._canvas.setFixedSize(cw, ch)
        self.setFixedSize(max(MIN_WINDOW_W, cw), TOOLBAR_H + ch)
        self._update_toolbar()

    def set_zoom(self, factor: float):
        self.settings[self.zoom_key()] = round(min(3.0, max(0.5, factor)), 2)
        self._schedule_save_settings()
        self._cached_overlay = None
        self._resize_to_content()
        self._sync_dialogs()
        self.update()
        self._publish_now()

    def wheelEvent(self, ev):
        if ev.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.set_zoom(self.zoom() * (1.1 if ev.angleDelta().y() > 0 else 1 / 1.1))

    def keyPressEvent(self, ev):
        if ev.modifiers() & Qt.KeyboardModifier.ControlModifier:
            if ev.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Semicolon, Qt.Key.Key_Equal):
                self.set_zoom(self.zoom() * 1.1)
            elif ev.key() == Qt.Key.Key_Minus:
                self.set_zoom(self.zoom() / 1.1)
            elif ev.key() == Qt.Key.Key_0:
                self.set_zoom(1.0)

    # ------------------------------------------------------------ 描画の部品
    def outlined_text(self, p: QPainter, x: float, y: float, text: str, font: QFont,
                      color="#ffffff", align_right_w: float | None = None):
        """縁取り文字。ゲーム画面に重ねても読めるよう、黒い縁を太めに付ける。"""
        fm = QFontMetricsF(font)
        if align_right_w is not None:
            x = x + align_right_w - fm.horizontalAdvance(text)
        path = QPainterPath()
        path.addText(QPointF(x, y + fm.ascent()), font, text)
        p.setPen(QPen(QColor("#000000"), self.z(5), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(color))
        p.drawPath(path)

    def hexagon(self, cx, cy, r) -> QPolygonF:
        return QPolygonF([QPointF(cx + r * math.cos(math.radians(60 * i + 30)),
                                  cy + r * math.sin(math.radians(60 * i + 30))) for i in range(6)])

    def draw_image(self, p: QPainter, key: str, cx, cy, r) -> bool:
        """icons の画像があれば、中心 (cx, cy)・長い辺が 2r になる大きさ（縦横比はそのまま）で描いて True を返す。"""
        pm = self.icons.get(key)
        if pm is None:
            return False
        p.save()
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        k = 2 * r / max(pm.width(), pm.height())
        w, h = pm.width() * k, pm.height() * k
        p.drawPixmap(QRectF(cx - w / 2, cy - h / 2, w, h), pm, QRectF(pm.rect()))
        p.restore()
        return True

    def jiggy_icon(self, p: QPainter, cx, cy, r):
        """ジグソーのピース（画像が無いときは単純な形を描く）"""
        # 凹凸の分だけ小さく見えるので、ほかのアイコンより枠を大きめにする
        if self.draw_image(p, "jiggy", cx, cy, r * 1.38):
            return
        path = QPainterPath()
        s = r * 0.8
        path.addRoundedRect(QRectF(cx - s, cy - s, 2 * s, 2 * s), r * 0.2, r * 0.2)
        k = r * 0.38
        path.addEllipse(QPointF(cx, cy - s), k, k)
        path.addEllipse(QPointF(cx + s, cy), k, k)
        path = path.simplified()
        p.setPen(QPen(QColor("#000000"), self.z(3)))
        p.setBrush(QColor(JIGGY_RGB))
        p.drawPath(path)

    def note_icon(self, p: QPainter, cx, cy, r):
        """オンプ（画像が無いときは、大きい八分音符を1つ描く）"""
        if self.draw_image(p, "note", cx, cy, r * 1.3):
            return
        head = QPainterPath()
        head.addEllipse(QPointF(cx - r * 0.3, cy + r * 0.62), r * 0.62, r * 0.48)
        stem = QPainterPath()
        stem.addRect(QRectF(cx + r * 0.02, cy - r * 1.1, r * 0.3, r * 1.72))
        flag = QPainterPath(QPointF(cx + r * 0.2, cy - r * 1.1))
        flag.cubicTo(cx + r * 0.4, cy - r * 0.6, cx + r * 1.15, cy - r * 0.55, cx + r * 0.82, cy + r * 0.15)
        flag.cubicTo(cx + r * 0.85, cy - r * 0.3, cx + r * 0.6, cy - r * 0.45, cx + r * 0.32, cy - r * 0.5)
        flag.closeSubpath()
        path = head.united(stem).united(flag)
        # 先に太い黒で縁取り、あとから塗る（内側に線が残らない）
        p.setPen(QPen(QColor("#000000"), self.z(4), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                      Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(JIGGY_RGB))
        p.drawPath(path)

    def honey_icon(self, p: QPainter, cx, cy, r, got: bool = True):
        """ハニカム。まだは同じ絵の灰色（画像が無いときは六角形）"""
        if self.draw_image(p, "honeycomb" if got else "honeycomb_dim", cx, cy, r):
            return
        p.setPen(QPen(QColor("#000000"), self.z(2.5)))
        p.setBrush(QColor(HONEY_RGB) if got else QColor(60, 60, 60))
        p.drawPolygon(self.hexagon(cx, cy, r))

    # ------------------------------------------------------------ 描画
    def background(self) -> QColor:
        c = QColor(PLATE_RGB)
        c.setAlpha(round(255 * self.settings["bg_opacity"] / 100))
        return c

    def render_overlay(self) -> QImage:
        """OBS 用: 背景の透明度をそのまま持つ画像。"""
        size = self.content_size()
        img = QImage(size, QImage.Format.Format_ARGB32_Premultiplied)
        img.fill(Qt.GlobalColor.transparent)
        p = QPainter(img)
        p.fillRect(img.rect(), self.background())
        self.paint_content(p, size)
        p.end()
        return img

    def get_overlay_image(self) -> QImage:
        """最新状態のオーバーレイ画像をキャッシュして返す（窓と OBS の二重描画を防ぐ）。"""
        key = self.view_key()
        if self._cached_overlay is None or self._cached_overlay_key != key:
            self._cached_overlay = self.render_overlay()
            self._cached_overlay_key = key
        return self._cached_overlay

    def attach_server(self, server: OverlayServer):
        self.server = server
        self.last_published = None
        self.last_view = ""  # 次の周期で、今の絵を必ず送る

    def publish_overlay(self) -> bool:
        """絵が変わったときだけ PNG にして、ブラウザソースへ送る。PNG 圧縮は裏スレッドで非同期実行。"""
        if self.server is None:
            return True
        img = self.get_overlay_image()
        if img == self.last_published:
            return True
        self.last_published = img
        # 独立したコピーを渡して裏スレッドで PNG 化（メイン UI スレッドを止めない）
        self.server.publish_async(img.copy(), _encode_png)
        return True

    def numbers_state(self) -> tuple[bkdata.GameState | None, str]:
        """数字を出すための状態と、代わりに出す文。
        ステージ以外（ファイル選択・オープニング等）では、選んでいないファイルの値が残っていることがあるので出さない。"""
        st = self.display_state()
        if st and st.current_map >= 0 and st.current_map not in MAP_TO_LEVEL:
            return None, t("file_select" if st.current_map == MAP_FILE_SELECT else "out_of_game")
        return st, ""

    def draw_current(self, p: QPainter, band: QRectF):
        """今いるステージ: 帯と左の印で大きく示す。"""
        p.setPen(QPen(QColor("#ffffff"), self.z(3)))
        p.setBrush(QColor(0, 0, 0, 200))
        p.drawRoundedRect(band, self.z(10), self.z(10))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#ffffff"))
        p.drawRoundedRect(QRectF(band.x(), band.y(), self.z(8), band.height()), self.z(4), self.z(4))

    def paint_content(self, p: QPainter, size: QSize):
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        mode = self.layout_mode()
        if mode == "tall":
            self.paint_tall(p, size)
        elif mode == "vtuber":
            self.paint_vtuber(p, size)
        else:
            self.paint_wide(p, size)

    def paint_wide(self, p: QPainter, size: QSize):
        pad = self.z(12)
        name_w = self._name_width()
        x_name = pad + self.z(12)
        x_jig = x_name + name_w + self.z(24)
        x_note = x_jig + self.z(JIG_COL)
        note_col, hc_col, token_col = self._wide_columns()
        x_hc = x_note + note_col
        x_token = x_hc + hc_col
        x_jin = x_token + token_col

        # 合計（いちばん上）
        y = pad
        big = self._font(30)
        rows = self.rows()
        st, msg = self.numbers_state()  # msg があるときは数字を出さない（名前だけ）
        if msg:
            self.outlined_text(p, x_name, y + self.z(4), msg, self._font(26), "#ffffff")
        elif st:
            jig_total, note_total, hc_total = st.totals(rows)  # 表示しているステージだけ
            jig_rgb, note_rgb, hc_rgb = total_colors(st, rows)
            self.jiggy_icon(p, x_name + self.z(14), y + self.z(22), self.z(13.5))
            self.outlined_text(p, x_name + self.z(36), y + self.z(2), f"{jig_total}", big, jig_rgb)
            nx = x_name + self.z(130)
            self.note_icon(p, nx + self.z(10), y + self.z(22), self.z(14.5))
            self.outlined_text(p, nx + self.z(30), y + self.z(2), f"{note_total}", big, note_rgb)
            hx = nx + self.z(130)
            self.honey_icon(p, hx + self.z(12), y + self.z(22), self.z(15))
            self.outlined_text(p, hx + self.z(32), y + self.z(2), f"{hc_total}", big, hc_rgb)
            token = st.token_total(rows)
            if token:
                tx = hx + self.z(130)
                self.draw_image(p, "token", tx + self.z(12), y + self.z(22), self.z(14))
                self.outlined_text(p, tx + self.z(32), y + self.z(2), f"{token[0]}", big,
                                   JIGGY_RGB if token[1] else "#ffffff")
        y += self.z(54)

        row_h = self.z(40)
        f_name = self._font(22)
        f_num = self._font(24)
        for level in rows:
            ls = st.levels.get(level) if st else None
            is_cur = bool(st and st.current_level == level)
            if is_cur:
                self.draw_current(p, QRectF(pad, y + self.z(2), size.width() - 2 * pad, row_h - self.z(4)))
            ty = y + (row_h - QFontMetricsF(f_name).height()) / 2
            self.outlined_text(p, x_name, ty, self.level_name(level), f_name, "#ffffff")
            if ls:
                ny = y + (row_h - QFontMetricsF(f_num).height()) / 2
                if ls.jiggies:
                    label, full = st.jiggy_label(ls.jiggy_count, ls.jiggy_limit)
                    self.jiggy_icon(p, x_jig + self.z(10), y + row_h / 2, self.z(11))
                    self.outlined_text(p, x_jig + self.z(26), ny, label, f_num, JIGGY_RGB if full else "#ffffff")
                if ls.notes is not None:
                    self.note_icon(p, x_note + self.z(8), y + row_h / 2, self.z(12))
                    label, full = st.note_label(ls.notes, ls.note_limit)
                    self.outlined_text(p, x_note + self.z(24), ny, label, f_num,
                                       JIGGY_RGB if full else "#ffffff")
                combs = honeycomb_icons(ls)
                if combs:
                    # ジンジョーの無いステージ（Spiral Mountain 等）は右が空くので、数が多くても同じ大きさ
                    roomy = len(combs) <= 2 or (not ls.show_jinjos and not ls.token_ids)
                    r = self.z(13) if roomy else self.z(8)
                    if not roomy and token_col:  # ドクロがあると欄が狭いので、収まる大きさにする
                        r = min(r, (hc_col - self.z(6)) / (2.1 * len(combs) - 0.1))
                    for i, got in enumerate(combs):
                        cx = x_hc + r + i * (r * 2.1)
                        self.honey_icon(p, cx, y + row_h / 2, r, got)
                if ls.token_ids:
                    label, full = token_label(ls)
                    self.draw_image(p, "token", x_token + self.z(10), y + row_h / 2, self.z(11))
                    self.outlined_text(p, x_token + self.z(26), ny, label, f_num,
                                       JIGGY_RGB if full else "#ffffff")
                if ls.show_jinjos:
                    self.draw_jinjos(p, x_jin, y + row_h / 2, ls.jinjos)
            y += row_h

        # 状態（いちばん下、小さく）
        self.outlined_text(p, pad, size.height() - self.z(26), self.display_status(), self._font(14, bold=False),
                           "#dddddd")

    # ------------------------------------------------------------ 描画（縦長・VTuber）
    def fit_text(self, text: str, width: float, px: int, min_px: int) -> tuple[str, QFont]:
        """幅（画素）に入る字の大きさにする。min_px でも入らなければ「…」で切る。"""
        for size in range(px, min_px - 1, -1):
            font = self._font(size)
            if QFontMetricsF(font).horizontalAdvance(text) <= width:
                return text, font
        return QFontMetricsF(font).elidedText(text, Qt.TextElideMode.ElideRight, width), font

    def fitted(self, p: QPainter, x: float, cy: float, width: float, text: str, px: int, min_px: int,
               color="#ffffff"):
        """x と幅と上下の中心（どれも単位）を指定して、はみ出さない縁取り文字を描く。"""
        text, font = self.fit_text(text, self.z(width), px, min_px)
        self.outlined_text(p, self.z(x), self.z(cy) - QFontMetricsF(font).height() / 2, text, font, color)

    def draw_header(self, p: QPainter, st, msg: str, xs: tuple, xs4: tuple, msg_x: float, msg_w: float):
        """上の合計。xs は ジグソー・オンプ・ハニカムの (絵の中心, 数字の左端)。

        Mumbo Token があるゲームでは 4 つ並べるので、xs4 の位置を使う。
        """
        z = self.z
        if msg:
            self.fitted(p, msg_x, 30, msg_w, msg, 26, 16)
            return
        if not st:
            return
        jig_total, note_total, hc_total = st.totals(self.rows())
        jig_rgb, note_rgb, hc_rgb = total_colors(st, self.rows())
        big = self._font(30)
        token = st.token_total(self.rows())
        if token:
            xs, (ti, tt) = xs4[:3], xs4[3]
            self.draw_image(p, "token", z(ti), z(30), z(14))
            self.outlined_text(p, z(tt), z(10), f"{token[0]}", big, JIGGY_RGB if token[1] else "#ffffff")
        (ji, jt), (ni, nt), (hi, ht) = xs
        self.jiggy_icon(p, z(ji), z(30), z(13.5))
        self.outlined_text(p, z(jt), z(10), f"{jig_total}", big, jig_rgb)
        self.note_icon(p, z(ni), z(30), z(14.5))
        self.outlined_text(p, z(nt), z(10), f"{note_total}", big, note_rgb)
        self.honey_icon(p, z(hi), z(30), z(15))
        self.outlined_text(p, z(ht), z(10), f"{hc_total}", big, hc_rgb)

    def draw_status(self, p: QPainter, x: float, y: float, width: float):
        """状態の文を2行以内で出す（単位で指定）。入らなければ字を小さくし、それでも長ければ「…」。"""
        status = self.display_status()
        for px in (13, 12, 11):
            font = self._font(px, bold=False)
            fm = QFontMetricsF(font)
            lines = wrap_lines(status, fm, self.z(width))
            if len(lines) <= 2:
                break
        else:
            lines = [lines[0], fm.elidedText(" ".join(lines[1:]), Qt.TextElideMode.ElideRight, self.z(width))]
        for i, line in enumerate(lines):
            self.outlined_text(p, self.z(x), self.z(y + i * STATUS_LINE), line, font, "#dddddd")

    def draw_jiggy_count(self, p: QPainter, st, ls, icon_x, x, cy, width, r=11.0):
        label, full = st.jiggy_label(ls.jiggy_count, ls.jiggy_limit)
        self.jiggy_icon(p, self.z(icon_x), self.z(cy), self.z(r))
        self.fitted(p, x, cy, width, label, 24, 13, JIGGY_RGB if full else "#ffffff")

    def draw_note_count(self, p: QPainter, st, ls, icon_x, x, cy, width, r=12.0):
        label, full = st.note_label(ls.notes, ls.note_limit)
        self.note_icon(p, self.z(icon_x), self.z(cy), self.z(r))
        self.fitted(p, x, cy, width, label, 24, 13, JIGGY_RGB if full else "#ffffff")

    def draw_token_count(self, p: QPainter, ls, icon_x, x, cy, width, r=11.0):
        label, full = token_label(ls)
        self.draw_image(p, "token", self.z(icon_x), self.z(cy), self.z(r))
        self.fitted(p, x, cy, width, label, 24, 13, JIGGY_RGB if full else "#ffffff")

    def paint_tall(self, p: QPainter, size: QSize):
        """1列。ステージごとに2段（名前とジグソー / オンプ・ハニカム・ジンジョー）。"""
        z = self.z
        st, msg = self.numbers_state()
        self.draw_header(p, st, msg, ((30, 52), (165, 185), (297, 317)),
                         ((24, 44), (118, 138), (228, 248), (328, 350)), 24, TALL_W - 38)
        y = TALL_HEAD
        for level in self.rows():
            ls = st.levels.get(level) if st else None
            h = TALL_ROW if self.two_line(level) else TALL_ROW_ONE
            p.setPen(QPen(QColor(255, 255, 255, 70), z(1.5)))
            p.drawLine(QPointF(z(14), z(y)), QPointF(z(TALL_W - 14), z(y)))
            if st and st.current_level == level:
                self.draw_current(p, QRectF(z(6), z(y + 3), z(TALL_W - 12), z(h + 5)))
            has_jig = bool(ls and ls.jiggies)
            self.fitted(p, 24, y + 22, 315, self.level_name(level), 22, 14)
            if ls:
                if has_jig:
                    self.draw_jiggy_count(p, st, ls, 358, 374, y + 23, TALL_W - 382)
                cy = y + 52
                if ls.notes is not None:
                    self.draw_note_count(p, st, ls, 40, 57, cy, 70)
                combs = honeycomb_icons(ls)
                jinjo_row = ls.show_jinjos
                # ドクロはハニカムとジンジョーの間。3個以上のハニカムは、間に入るように小さくする
                radius, step = 11.0, 23.1
                if ls.token_ids and jinjo_row and len(combs) > 2:
                    radius = 45 / (2.1 * len(combs))
                    step = 2.1 * radius
                for i, got in enumerate(combs):
                    self.honey_icon(p, z(131 + radius + i * step), z(cy), z(radius), got)
                if ls.token_ids:
                    if not self.two_line(level):  # 1段の行は、名前とジグソーの間
                        self.draw_token_count(p, ls, 290, 304, y + 23, 40)
                    else:  # ジンジョーの無いステージで3個以上並ぶときは、空いている右側へ
                        left = 280 if len(combs) > 2 and not jinjo_row else 183
                        self.draw_token_count(p, ls, left + 11, left + 26, cy, 44)
                if jinjo_row:
                    self.draw_jinjos(p, z(258), z(cy), ls.jinjos)
            y += h + TALL_GAP
        self.draw_status(p, 14, y + 1, TALL_W - 28)

    def paint_vtuber(self, p: QPainter, size: QSize):
        """2列のカード。表だけを描き、下には何も置かない。"""
        z = self.z
        st, msg = self.numbers_state()
        self.draw_header(p, st, msg, ((28, 50), (165, 185), (300, 320)),
                         ((28, 50), (146, 168), (270, 292), (378, 400)), 16, 408)
        rows = self.rows()
        # ドクロがあるときは2段目を3つに分ける（表示している全カードで同じ位置）
        tokens = bool(st) and any(st.levels[lv].token_ids for lv in rows if lv in st.levels)
        for i, level in enumerate(rows):
            ls = st.levels.get(level) if st else None
            x, y = (i % 2) * CARD_W, VT_HEAD + (i // 2) * CARD_H
            card = QRectF(z(x + 4), z(y + 3), z(CARD_W - 8), z(CARD_H - 6))
            if st and st.current_level == level:
                self.draw_current(p, card)
            else:
                p.setPen(QPen(QColor(255, 255, 255, 60), z(1.5)))
                p.setBrush(QColor(0, 0, 0, 45))
                p.drawRoundedRect(card, z(10), z(10))
            self.fitted(p, x + 18, y + 22, CARD_W - 30, self.level_name(level), 21, 15)
            if not ls:
                continue
            # 絵の左端は、今いるカードの左の帯（x+4〜12）より内側にする
            if ls.jiggies:
                self.draw_jiggy_count(p, st, ls, x + 28, x + 43, y + 50, 40 if tokens else 78)
            if ls.notes is not None:
                nx = 100 if tokens else 143
                self.draw_note_count(p, st, ls, x + nx, x + nx + 15, y + 50, 52 if tokens else 70)
            if ls.token_ids:
                self.draw_token_count(p, ls, x + 182, x + 197, y + 50, 36)
            for k, got in enumerate(honeycomb_icons(ls)):
                self.honey_icon(p, z(x + 26 + k * 20), z(y + 79), z(9.5), got)
            if ls.show_jinjos:
                self.draw_jinjos(p, z(x + 88), z(y + 79), ls.jinjos)
        end = VT_HEAD + ((len(rows) + 1) // 2) * CARD_H
        self.draw_status(p, 12, end, CARD_W * 2 - 24)

    def draw_jinjos(self, p: QPainter, x, cy, jinjos):
        """取ったジンジョー = 公式の絵、まだ = 同じ絵の灰色、不明 = 点線の丸。"""
        r = self.z(11)
        for i, color in enumerate(bkdata.JINJO_COLORS):
            cx = x + r + i * (r * 2.6)
            if jinjos is not None:
                key = f"jinjo_{color}" if jinjos[i] else f"jinjo_{color}_dim"
                if not self.draw_image(p, key, cx, cy, r * 1.2):  # 画像が無いときは丸
                    p.setPen(QPen(QColor("#000000"), self.z(3)))
                    p.setBrush(QColor(JINJO_RGB[color]) if jinjos[i] else QColor(70, 70, 70))
                    p.drawEllipse(QPointF(cx, cy), r, r)
            else:
                p.setBrush(Qt.BrushStyle.NoBrush)
                # 明るい点線（黒い板や暗いゲーム画面の上でも消えないように）
                width = self.z(2.6)
                pen = QPen(QColor("#d8d8d8"), width, Qt.PenStyle.CustomDashLine, Qt.PenCapStyle.RoundCap)
                pen.setDashPattern([0.01, self.z(4.2) / width])
                p.setPen(pen)
                p.drawEllipse(QPointF(cx, cy), r * 0.9, r * 0.9)

    # ------------------------------------------------------------ メニュー
    def _apply_on_top(self):
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, bool(self.settings.get("on_top")))

    def contextMenuEvent(self, ev):
        self._build_context_menu().exec(ev.globalPos())

    def _build_context_menu(self) -> QMenu:
        m = QMenu(self)
        act_set = QAction(t("menu_open_settings"), m)
        act_set.triggered.connect(self.open_settings)
        m.addAction(act_set)
        act_obs = QAction(t("menu_open_obs"), m)
        act_obs.triggered.connect(self.open_obs_guide)
        m.addAction(act_obs)
        act_smp = QAction(t("menu_sample"), m, checkable=True, checked=self.sample_mode)
        act_smp.triggered.connect(self.toggle_sample)
        m.addAction(act_smp)
        m.addSeparator()

        mode = self.layout_mode()
        vm = m.addMenu(t("menu_layout", name=t(f"layout_short_{mode}")))
        vgrp = QActionGroup(vm)
        for code in LAYOUTS:
            a = QAction(t(f"layout_{code}"), vm, checkable=True, checked=code == mode)
            a.triggered.connect(lambda _=False, c=code: self.choose_layout(c))
            vgrp.addAction(a)
            vm.addAction(a)
        key = self.hack_key()
        lm = m.addMenu(t("menu_stages") + (t("menu_hack_key", key=format_hack_label(key)) if key else t("menu_no_hack")))
        shown = set(self.rows())
        for lv in self.profile["levels"]:
            level = lv["level"]
            a = QAction(self.level_name(level), lm, checkable=True, checked=level in shown)
            a.triggered.connect(lambda checked, v=level: self.toggle_level(v, checked))
            lm.addAction(a)
        lm.addSeparator()
        ra = QAction(t("menu_reset_stages"), lm)
        ra.triggered.connect(self.reset_levels)
        lm.addAction(ra)
        om = m.addMenu(t("menu_opacity", pct=self.settings["bg_opacity"]))
        for pct in OPACITY_PRESETS:
            a = QAction(opacity_label(pct), om, checkable=True, checked=pct == self.settings["bg_opacity"])
            a.triggered.connect(lambda _=False, v=pct: self.choose_opacity(v))
            om.addAction(a)
        size = self.content_size()
        zm = m.addMenu(t("menu_zoom", pct=round(self.zoom() * 100), w=size.width(), h=size.height()))
        for pct in (50, 75, 100, 125, 150, 200):
            a = QAction(f"{pct}%", zm, checkable=True, checked=pct == round(self.zoom() * 100))
            a.triggered.connect(lambda _=False, v=pct: self.set_zoom(v / 100))
            zm.addAction(a)
        top = QAction(t("menu_on_top"), m, checkable=True, checked=bool(self.settings.get("on_top")))
        top.triggered.connect(self.toggle_on_top)
        m.addAction(top)
        m.addSeparator()

        adv = m.addMenu(t("menu_advanced"))
        sf = QAction(t("menu_save_file"), adv)
        sf.triggered.connect(self.choose_save)
        adv.addAction(sf)
        if self.settings.get("save_file"):
            cl = QAction(t("menu_clear_save"), adv)
            cl.triggered.connect(self.clear_save)
            adv.addAction(cl)
        gd = QAction(t("menu_game_dir"), adv)
        gd.triggered.connect(self.choose_game_dir)
        adv.addAction(gd)
        adv.addSeparator()
        pm = adv.addMenu(t("menu_profile"))
        grp = QActionGroup(pm)
        for fn, label in self.available_profiles():
            a = QAction(label, pm, checkable=True, checked=fn == self.settings["profile"])
            a.triggered.connect(lambda _=False, fn_=fn: self.choose_profile(fn_))
            grp.addAction(a)
            pm.addAction(a)

        lg = m.addMenu(t("menu_language"))
        lgrp = QActionGroup(lg)
        for code, label in i18n.LANG_LABELS:
            a = QAction(label, lg, checkable=True, checked=code == i18n.current())
            a.triggered.connect(lambda _=False, c=code: self.choose_lang(c))
            lgrp.addAction(a)
            lg.addAction(a)
        m.addSeparator()
        q = QAction(t("menu_quit"), m)
        q.triggered.connect(self.close)
        m.addAction(q)
        return m

    def choose_layout(self, mode: str):
        self.settings["layout"] = mode
        self._save_now()
        self._resize_to_content()
        self._sync_dialogs()
        self.update()
        self._publish_now()

    def choose_profile(self, fn: str):
        self.settings["profile"] = fn
        self.profile = load_profile(fn)
        self._save_now()
        self._resize_to_content()
        self._sync_dialogs()
        self.update()
        self._publish_now()

    def choose_opacity(self, pct: int):
        self.settings["bg_opacity"] = max(0, min(100, int(pct)))
        self._schedule_save_settings()
        self._cached_overlay = None
        self._sync_dialogs()
        self.update()
        self._publish_now()

    def toggle_on_top(self, checked: bool):
        self.settings["on_top"] = checked
        self._save_now()
        self._apply_on_top()
        self.show()
        self._sync_dialogs()

    def choose_save(self):
        gd = self.hack_watcher.game_dir
        start = str(gd / "saves") if gd else ""
        fn, _ = QFileDialog.getOpenFileName(self, t("dlg_save_title"), start, "JSON (*.json)")
        if fn:
            self.settings["save_file"] = fn
            self._save_now()
            self.poll()
            self._sync_dialogs()

    def choose_game_dir(self):
        gd = self.hack_watcher.game_dir
        d = QFileDialog.getExistingDirectory(self, t("dlg_game_dir_title"), str(gd) if gd else "")
        if d:
            self.settings["game_dir"] = d
            self._save_now()
            self.hack_watcher = HackWatcher(Path(d))  # ログの読み直しも兼ねる
            self.poll()
            self._sync_dialogs()

    def clear_game_dir(self):
        self.settings["game_dir"] = ""
        self._save_now()
        self.hack_watcher = HackWatcher(None)
        self.poll()
        self._sync_dialogs()

    def choose_lang(self, lang: str):
        i18n.set_lang(lang)
        self.settings["lang"] = lang
        self._save_now()
        self._update_toolbar()
        self.poll()  # 状態の文字も作り直して、すぐ描き直す
        self._sync_dialogs()

    def clear_save(self):
        self.settings["save_file"] = ""
        self._save_now()
        self.poll()
        self._sync_dialogs()

    # ------------------------------------------------------------ アイコン 3 モード
    def icon_mode(self) -> str:
        mode = self.settings.get("icon_mode", "builtin")
        return mode if mode in ICON_MODES else "builtin"

    def custom_icons_map(self) -> dict[str, str]:
        raw = self.settings.get("custom_icons")
        return dict(raw) if isinstance(raw, dict) else {}

    def extracted_icon_dir(self) -> Path:
        return EXTRACTED_ICON_DIR

    def has_extracted_icons(self) -> bool:
        return icon_extract.has_extracted_icons(self.extracted_icon_dir())

    def detected_bk_o2r(self) -> Path | None:
        """Lighthouse の実行フォルダまたは設定済みゲームフォルダに bk.o2r があれば返す。"""
        candidates: list[Path] = []
        if self.reader.exe is not None:
            candidates.append(self.reader.exe.parent / "bk.o2r")
        gd = self.settings.get("game_dir")
        if gd:
            candidates.append(Path(gd) / "bk.o2r")
        for p in candidates:
            if p.is_file():
                return p
        return None

    def _build_icons(self) -> dict[str, QPixmap]:
        cmap = self.custom_icons_map()
        # 読み込んだ時点で無かった画像（＝独自アイコンで表示中のもの）。設定画面のアイコン一覧に出す
        self.custom_missing = {n for n, p in cmap.items() if isinstance(p, str) and p.strip() and not Path(p).is_file()}
        return load_icons(
            mode=self.icon_mode(),
            custom_icons=cmap,
            extracted_dir=self.extracted_icon_dir(),
        )

    def reload_icons(self):
        self.icons = self._build_icons()
        self._icon_rev += 1
        self._cached_overlay = None
        self.last_published = None  # アイコン変更を必ず OBS へ送る
        self._sync_dialogs()
        self.update()
        self._publish_now()

    def choose_icon_mode(self, mode: str):
        if mode not in ICON_MODES:
            mode = "builtin"
        self.settings["icon_mode"] = mode
        self._save_now()
        self.reload_icons()

    def extract_game_icons_from(self, source_path: Path) -> icon_extract.ExtractResult:
        res = icon_extract.extract_icons_to_dir(source_path, self.extracted_icon_dir())
        self.settings["icon_mode"] = "rom"
        self._save_now()
        self.reload_icons()
        return res

    def _run_game_icon_extract(self, source_path: Path, parent: QWidget | None = None) -> bool:
        owner = parent or self
        try:
            self.extract_game_icons_from(source_path)
        except icon_extract.ExtractError as exc:
            log_error(f"Icon extract failed ({source_path}): {exc}")
            msg_key = f"icon_err_{exc.code}"
            QMessageBox.warning(owner, t("icon_extract_err_title"), t(msg_key))
            return False
        QMessageBox.information(owner, t("icon_extract_ok_title"), t("icon_extract_ok_body"))
        return True

    def import_game_icons(self, parent: QWidget | None = None) -> bool:
        owner = parent or self
        o2r = self.detected_bk_o2r()
        start = str(o2r.parent) if o2r else ""
        filt = "Banjo-Kazooie ROM / bk.o2r (*.z64 *.v64 *.n64 *.o2r);;All files (*.*)"
        fn, _ = QFileDialog.getOpenFileName(owner, t("dlg_extract_title"), start, filt)
        if not fn:
            return False
        return self._run_game_icon_extract(Path(fn), parent=owner)

    def import_game_icons_from_lighthouse(self, parent: QWidget | None = None) -> bool:
        o2r = self.detected_bk_o2r()
        if o2r is None:
            return False
        return self._run_game_icon_extract(o2r, parent=parent or self)

    def set_custom_icon(self, name: str, path: str, switch_mode: bool = True):
        if name not in ICON_NAMES:
            return
        cmap = self.custom_icons_map()
        if path:
            cmap[name] = path
            if switch_mode:
                self.settings["icon_mode"] = "custom"
        else:
            cmap.pop(name, None)
        self.settings["custom_icons"] = cmap
        self._save_now()
        self.reload_icons()

    def choose_custom_icon(self, name: str, parent: QWidget | None = None) -> bool:
        owner = parent or self
        cmap = self.custom_icons_map()
        cur = cmap.get(name, "")
        start = str(Path(cur).parent) if cur else ""
        filt = "Images (*.png *.webp *.jpg *.jpeg *.bmp *.gif);;All files (*.*)"
        fn, _ = QFileDialog.getOpenFileName(owner, t("dlg_custom_icon_title"), start, filt)
        if not fn:
            return False
        if QImage(fn).isNull():
            QMessageBox.warning(owner, t("icon_custom_err_title"), t("icon_custom_err_body"))
            return False
        self.set_custom_icon(name, fn, switch_mode=True)
        return True

    def import_custom_icon_folder(self, parent: QWidget | None = None) -> int:
        owner = parent or self
        d = QFileDialog.getExistingDirectory(owner, t("dlg_custom_folder_title"), "")
        if not d:
            return 0
        folder = Path(d)
        cmap = self.custom_icons_map()
        found = 0
        for name in ICON_NAMES:
            for ext in CUSTOM_ICON_EXTS:
                cand = folder / f"{name}{ext}"
                if cand.is_file() and not QImage(str(cand)).isNull():
                    cmap[name] = str(cand)
                    found += 1
                    break
        if found == 0:
            QMessageBox.information(owner, t("icon_folder_none_title"), t("icon_folder_none_body"))
            return 0
        self.settings["custom_icons"] = cmap
        self.settings["icon_mode"] = "custom"
        self._save_now()
        self.reload_icons()
        return found

    def clear_custom_icons(self):
        self.settings["custom_icons"] = {}
        self._save_now()
        self.reload_icons()


def main():
    sys.excepthook = _excepthook
    try:
        app = QApplication(sys.argv)
        if ICON_FILE.exists():
            app.setWindowIcon(QIcon(str(ICON_FILE)))
        i18n.set_lang(load_settings().get("lang"))  # 起動失敗のメッセージ用（Display が作り直す）
        w = Display()
        if "--sample" in sys.argv:
            w.toggle_sample(True)
        w.show()
    except Exception:  # 画面が出ずに落ちたとき用: ログに書いて、出せれば画面にも知らせる
        log_error(traceback.format_exc())
        if QApplication.instance() is not None:
            QMessageBox.critical(None, "Banjo Displaie", t("dlg_startup_failed", path=ERROR_LOG))
        sys.exit(1)
    if "--screenshot" in sys.argv:  # 確認用: 1回読んで画像に保存して終了
        out = sys.argv[sys.argv.index("--screenshot") + 1]
        QTimer.singleShot(1500, lambda: (w.grab().save(out), app.quit()))
    else:
        try:
            w.attach_server(OverlayServer(OVERLAY_HTML))
        except OSError:  # ポートが使えないときは、理由を案内して続行するか選べるようにする
            log_error(traceback.format_exc())
            w.server_failed = True
            w._update_toolbar()
            box, go = port_in_use_box(w, DEFAULT_PORT)
            box.exec()
            if box.clickedButton() is not go:
                w.close()
                sys.exit(0)
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
