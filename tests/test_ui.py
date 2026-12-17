"""操作バー・設定ダイアログ・OBS 連携ガイド・サンプル表示・エラー整形のテスト。"""
import os
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import QRect  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

import bkdata as b  # noqa: E402
import i18n  # noqa: E402
import jiggy_display as jd  # noqa: E402
from hackinfo import HackInfo  # noqa: E402


class _FakeReader:
    def __init__(self, attached=False, state=None, mode=""):
        self.attached, self.state, self.mode = attached, state, mode
        self.exe = None
        self.hint = ""
        self.port = 55355

    def attach(self):
        return self.attached

    def read_state(self):
        return self.state

    def close(self):
        pass


class _FakeWatcher:
    game_dir = None

    def poll(self):
        return HackInfo("", set())


@pytest.fixture
def display(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(jd, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(jd, "ERROR_LOG", tmp_path / "error.log")
    monkeypatch.setattr(jd, "LAYOUT_CACHE", tmp_path / "layout.json")
    monkeypatch.setattr(jd, "EXTRACTED_ICON_DIR", tmp_path / "extracted_icons")
    i18n.set_lang("ja")
    w = jd.Display()
    w.timer.stop()
    w.reader, w.recomp, w.pj64, w.hack_watcher = _FakeReader(), _FakeReader(), _FakeReader(), _FakeWatcher()
    w.retroarch = _FakeReader()
    yield w
    w.close()
    w.deleteLater()
    app.processEvents()


def test_sample_mode_and_auto_disable_on_live_connect(display):
    assert not display.sample_mode
    display.toggle_sample(True)
    assert display.sample_mode
    st = display.display_state()
    assert st is not None and st.source == "sample"
    assert display.state is None  # 実ゲーム状態は汚さない
    # OBS 出力は原寸のまま（ツールバーは含まない）
    img = display.render_overlay()
    assert img.size() == display.content_size()

    # 実ゲームに接続できた瞬間に自動でサンプル解除
    live = b.sample_state()
    live.source = "pj64"
    display.pj64 = _FakeReader(True, live, "TestHack")
    display.poll()
    assert not display.sample_mode
    assert display.state is not None and display.state.source == "pj64"


def test_settings_dialog_realtime_sync_and_batch_stages(display):
    display.open_settings()
    dlg = display._settings_dlg
    assert dlg is not None and dlg.isVisible()

    # レイアウト・拡大率・背景濃さの変更が即時反映される
    dlg.rb_layout["vtuber"].setChecked(True)
    assert display.layout_mode() == "vtuber"

    dlg.slider_zoom.setValue(140)
    assert display.zoom() == pytest.approx(1.4)
    assert dlg.spin_zoom.value() == 140

    dlg.slider_opacity.setValue(50)
    assert display.settings["bg_opacity"] == 50

    # ステージの連続オン/オフと一括操作（ダイアログは閉じない）
    dlg._stage_checks[1].setChecked(False)
    dlg._stage_checks[2].setChecked(False)
    assert 1 not in display.rows() and 2 not in display.rows()
    assert dlg.isVisible()

    dlg.btn_hide_all.click()
    assert display.rows() == []
    dlg.btn_show_all.click()
    assert len(display.rows()) == 11
    dlg.btn_reset_auto.click()
    assert len(display.rows()) == 11

    # 言語切り替え（ja -> en）
    en_idx = dlg.cmb_lang.findData("en")
    dlg.cmb_lang.setCurrentIndex(en_idx)
    assert i18n.current() == "en"
    assert dlg.windowTitle() == i18n.t("settings_title")
    # プロファイル名も英語に変わる
    assert any("Banjo-Kazooie" in label for _, label in display.available_profiles())


def test_settings_dialog_selection_states_and_text_size(display):
    import ui_dialogs

    display.open_settings()
    dlg = display._settings_dlg

    # 濃さのプリセットは今の値だけが選択中。同じものを押し直しても外れない
    dlg.btn_op_50.click()
    assert dlg.btn_op_50.isChecked() and not dlg.btn_op_0.isChecked()
    dlg.btn_op_50.click()
    assert dlg.btn_op_50.isChecked()
    dlg.slider_opacity.setValue(30)
    assert not any(b.isChecked() for b in (dlg.btn_op_0, dlg.btn_op_50, dlg.btn_op_100))

    # 表示中の数
    assert dlg.lbl_stage_count.text() == i18n.t("stages_count", shown=11, total=11)
    dlg._stage_checks[1].setChecked(False)
    assert dlg.lbl_stage_count.text() == i18n.t("stages_count", shown=10, total=11)

    # Ctrl+＋ / Ctrl+− / Ctrl+0 で設定画面の文字の大きさが変わり、保存される
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    ctrl = Qt.KeyboardModifier.ControlModifier
    assert ui_dialogs._ui_font_px(display) == ui_dialogs.UI_FONT_DEFAULT
    QTest.keyClick(dlg, Qt.Key.Key_Plus, ctrl)
    QTest.keyClick(dlg, Qt.Key.Key_Semicolon, ctrl)  # 日本語配列の「＋」のキー
    assert display.settings["ui_font_px"] == ui_dialogs.UI_FONT_DEFAULT + 2
    assert f"font-size: {ui_dialogs.UI_FONT_DEFAULT + 2}px" in dlg.styleSheet()
    QTest.keyClick(dlg, Qt.Key.Key_Minus, ctrl)
    assert display.settings["ui_font_px"] == ui_dialogs.UI_FONT_DEFAULT + 1
    display._flush_settings()
    assert jd.load_settings()["ui_font_px"] == ui_dialogs.UI_FONT_DEFAULT + 1
    QTest.keyClick(dlg, Qt.Key.Key_0, ctrl)
    assert display.settings["ui_font_px"] == ui_dialogs.UI_FONT_DEFAULT
    display.settings["ui_font_px"] = 99
    assert ui_dialogs._ui_font_px(display) == ui_dialogs.UI_FONT_MAX
    assert pathlib.Path(ui_dialogs._check_png_path()).is_file()

    # フォーカスの無いスライダーの上でホイールを回しても値は変わらない（ページのスクロールに回る）
    from PySide6.QtCore import QPoint, QPointF
    from PySide6.QtGui import QWheelEvent

    dlg.tabs.setCurrentIndex(0)
    dlg.slider_zoom.clearFocus()
    before = display.zoom()
    pos = QPointF(dlg.slider_zoom.rect().center())
    ev = QWheelEvent(pos, QPointF(dlg.slider_zoom.mapToGlobal(pos.toPoint())), QPoint(0, 0), QPoint(0, 120),
                     Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    QApplication.sendEvent(dlg.slider_zoom, ev)
    assert display.zoom() == before


def test_obs_guide_dialog_tracks_dimensions_and_sample(display):
    display.open_obs_guide()
    obs = display._obs_dlg
    assert obs is not None and obs.isVisible()

    sz1 = display.content_size()
    assert obs.lbl_w_val.text() == str(sz1.width())
    assert obs.lbl_h_val.text() == str(sz1.height())
    assert obs.edit_html.text().endswith("overlay.html")

    display.choose_layout("tall")
    sz2 = display.content_size()
    assert obs.lbl_w_val.text() == str(sz2.width())
    assert obs.lbl_h_val.text() == str(sz2.height())

    obs.btn_sample.click()
    assert display.sample_mode is True
    obs.btn_sample.click()
    assert display.sample_mode is False


def test_preview_scales_down_but_obs_output_stays_full_size(display, monkeypatch):
    class _SmallScreen:
        def availableGeometry(self):
            return QRect(0, 0, 800, 600)

    monkeypatch.setattr(display, "screen", lambda: _SmallScreen())
    display.choose_layout("tall")
    display.set_zoom(2.0)
    full = display.content_size()
    assert full.height() > 600
    assert display._preview_scale < 1.0
    assert display.height() <= 600
    assert display.render_overlay().size() == full


def test_friendly_error_and_hack_label():
    i18n.set_lang("ja")
    assert "管理者権限" in i18n.friendly_error(OSError("プロセスを開けない（エラー 5）"))
    assert "Lighthouse.pdb" in i18n.friendly_error(OSError("PDB の読み込みに失敗（debug/Lighthouse.pdb）"))
    assert i18n.friendly_error(OSError("custom error")) == "custom error"
    assert i18n.format_hack_label("pj64:BK4") == "LUNA's Project64 — BK4"
    assert i18n.format_hack_label("recomp:nostalgia") == "Banjo Recompiled — nostalgia"
    assert i18n.format_hack_label("cheato") == "Lighthouse — cheato"

    i18n.set_lang("en")
    assert "administrator" in i18n.friendly_error(OSError("プロセスを開けない（エラー 5）")).lower()
    assert "Lighthouse.pdb" in i18n.friendly_error(OSError("PDB の読み込みに失敗"))


def test_all_six_languages_complete_and_os_detection(display):
    assert i18n.LANGS == ("en", "ja", "fr", "es", "pt", "de")
    en_keys = set(i18n.STRINGS["en"])
    for code in i18n.LANGS:
        assert set(i18n.STRINGS[code]) == en_keys, f"Missing or extra keys in {code}"
        i18n.set_lang(code)
        assert i18n.t("obs_server_ok", port=47823)
        assert i18n.t("lbl_obs_size", w=849, h=540)
        assert i18n.t("dlg_port_in_use_body", port=47823)
        assert i18n.friendly_error(OSError("プロセスを開けない（エラー 5）")) != "プロセスを開けない（エラー 5）"

    # Windows LANGID からの自動判定（カナダ英/仏を含む）＋非対応言語は英語へフォールバック
    cases = [
        (0x1009, "en"),  # en-CA
        (0x0409, "en"),  # en-US
        (0x0C0C, "fr"),  # fr-CA (Quebec)
        (0x040C, "fr"),  # fr-FR
        (0x0411, "ja"),  # ja-JP
        (0x080A, "es"),  # es-MX
        (0x0C0A, "es"),  # es-ES
        (0x0416, "pt"),  # pt-BR
        (0x0407, "de"),  # de-DE
        (0x0412, "en"),  # ko-KR -> fallback to English
        (0x0419, "en"),  # ru-RU -> fallback to English
    ]
    for lid, expected in cases:
        assert i18n.detect_lang_from_id(lid) == expected

    display.open_settings()
    display.open_obs_guide()
    for code in i18n.LANGS:
        display.choose_lang(code)
        assert i18n.current() == code
        assert display._settings_dlg.cmb_lang.currentData() == code


def test_icon_three_modes_and_settings_tab(display, tmp_path):
    from PySide6.QtGui import QColor, QImage
    import icon_extract
    from tests.test_icon_extract import _make_fake_o2r

    # 1. 既定は builtin で 8 種＋_dim すべて揃う
    assert display.icon_mode() == "builtin"
    assert not display.has_extracted_icons()
    for name in icon_extract.ICON_NAMES:
        assert name in display.icons and (name + "_dim") in display.icons
    builtin_jiggy = display.icons["jiggy"].toImage()

    # 2. 設定ダイアログの「アイコン」タブが開き、バージョンも表示される
    display.open_settings()
    dlg = display._settings_dlg
    assert dlg.tabs.count() == 4
    assert dlg.rb_icon_mode["builtin"].isChecked()
    assert jd.APP_VERSION in dlg.lbl_version.text()

    # 3. bk.o2r からローカル抽出すると自動で rom モードへ切り替わる
    fake_o2r = tmp_path / "bk.o2r"
    _make_fake_o2r(fake_o2r)
    res = display.extract_game_icons_from(fake_o2r)
    assert res.source_kind == "o2r"
    assert display.icon_mode() == "rom"
    assert display.has_extracted_icons()
    assert dlg.rb_icon_mode["rom"].isChecked()
    assert display.icons["jiggy"].toImage() != builtin_jiggy

    # 4. カスタム画像を 1 枚設定すると自動で custom モードになり、他は builtin フォールバック
    custom_png = tmp_path / "my_note.png"
    img = QImage(32, 32, QImage.Format.Format_ARGB32)
    img.fill(QColor("#00ffaa"))
    assert img.save(str(custom_png), "PNG")

    display.set_custom_icon("note", str(custom_png))
    assert display.icon_mode() == "custom"
    assert dlg.rb_icon_mode["custom"].isChecked()
    assert display.custom_icons_map()["note"] == str(custom_png)
    # 未設定の jiggy は builtin と同じ絵へフォールバックする
    assert display.icons["jiggy"].toImage() == builtin_jiggy

    # 5. カスタムのリセットとモード保存の永続化
    display.clear_custom_icons()
    assert display.custom_icons_map() == {}
    saved = jd.load_settings()
    assert saved["icon_mode"] == "custom"
    assert saved["custom_icons"] == {}

    display.choose_icon_mode("builtin")
    assert jd.load_settings()["icon_mode"] == "builtin"


def test_async_overlay_server_http11_and_fast_image_ops(display):
    import http.client
    import time
    from PySide6.QtGui import QColor, QImage
    from overlay_server import OverlayServer

    # trimmed(): 透明余白が厳密に切り落とされること
    src = QImage(32, 32, QImage.Format.Format_ARGB32)
    src.fill(QColor(0, 0, 0, 0))
    for y in range(6, 20):
        for x in range(8, 26):
            src.setPixelColor(x, y, QColor(255, 200, 40, 255))
    tr = jd.trimmed(src)
    assert (tr.width(), tr.height()) == (18, 14)

    # dimmed(): 透明部分を維持しつつ不透明部分が暗い灰色になること
    dm = jd.dimmed(src).toImage()
    assert dm.pixelColor(0, 0).alpha() == 0
    c = dm.pixelColor(12, 12)
    assert c.alpha() == 255
    assert c.red() == c.green() == c.blue()
    assert 60 <= c.red() <= 160

    # OverlayServer: publish_async + HTTP/1.1 Keep-Alive 連続取得
    srv = OverlayServer(jd.OVERLAY_HTML, port=0)
    try:
        port = srv.server_address[1]
        display.attach_server(srv)
        display.toggle_sample(True)
        deadline = time.monotonic() + 2.0
        while srv.latest() is None and time.monotonic() < deadline:
            time.sleep(0.01)
        assert srv.latest() is not None

        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2.0)
        for _ in range(3):
            conn.request("GET", "/overlay.png")
            resp = conn.getresponse()
            body = resp.read()
            assert resp.status == 200
            assert body[:8] == b"\x89PNG\r\n\x1a\n"
        conn.close()
    finally:
        display.server = None
        srv.stop()


def test_adaptive_polling_interval(display):
    display.timer.start(jd.POLL_MS)
    assert display.timer.interval() == jd.POLL_MS

    # 実ゲーム接続中は POLL_MS_ACTIVE (50ms) に短縮される
    live = b.sample_state()
    live.source = "pj64"
    display.pj64 = _FakeReader(True, live, "Hack")
    display.poll()
    assert display.timer.interval() == jd.POLL_MS_ACTIVE

    # 切断後は POLL_MS (100ms) に戻って省電力
    display.pj64 = _FakeReader(False, None, "")
    display.poll()
    assert display.timer.interval() == jd.POLL_MS
    display.timer.stop()


def _without_tokens(st):
    for ls in st.levels.values():
        ls.token_ids, ls.tokens = [], []
    return st


@pytest.mark.parametrize("layout", jd.LAYOUTS)
def test_counts_only_for_notes_and_tokens_with_one_complete_colour(display, monkeypatch, layout):
    drawn = []
    monkeypatch.setattr(display, "outlined_text",
                        lambda p, x, y, text, font, color="#ffffff", align_right_w=None: drawn.append((text, color)))
    display.settings["layout"] = layout
    display.settings["token_numbers"] = True  # 消した機能の設定が残っていても何も起きない
    display.sample_mode = True
    display.render_overlay()
    # どれも取った数だけ。そろったら黄色、途中は白（上の合計も同じ）
    assert ("10", jd.JIGGY_RGB) in drawn and ("7", "#ffffff") in drawn
    assert ("100", jd.JIGGY_RGB) in drawn and ("84", "#ffffff") in drawn
    assert not any("/" in text or "21–" in text for text, _ in drawn)
    head = drawn[:4]  # 上の合計（マンボトークンは、描く順がモードで違う）
    assert sorted(head) == sorted([("36", "#ffffff"), ("392", "#ffffff"), ("11", "#ffffff"), ("39", "#ffffff")])
    st = display.display_state()
    assert jd.token_label(st.levels[1]) == ("10", True) and jd.token_label(st.levels[2]) == ("7", False)
    assert st.levels[11].token_ids == [] and st.levels[6].token_ids
    assert all(ls.notes is None or ls.notes <= ls.note_limit for ls in st.levels.values())


def test_tokens_add_wide_width_only(display, monkeypatch):
    # 砦の行は名前が長いと2段になる。試験の環境は字の幅が本物と違うので、短い名前にする
    monkeypatch.setattr(display, "level_name", lambda level: f"L{level}")
    st = b.sample_state()
    st.source = "pj64"
    display.pj64 = _FakeReader(True, _without_tokens(st), "Hack")
    display.poll()
    plain = {}
    for mode in jd.LAYOUTS:
        display.choose_layout(mode)
        plain[mode] = display.content_size()
    with_tokens = b.sample_state()
    with_tokens.source = "pj64"
    display.pj64 = _FakeReader(True, with_tokens, "Hack")
    display.poll()
    for mode in jd.LAYOUTS:
        display.choose_layout(mode)
        size = display.content_size()
        assert size.height() == plain[mode].height(), mode
        assert (size.width() > plain[mode].width()) == (mode == "wide"), mode
        assert not display.render_overlay().isNull()


def test_token_icon_in_every_mode_and_honeycomb_padding(display, tmp_path):
    for mode in jd.ICON_MODES:
        assert "token" in jd.load_icons(mode=mode, extracted_dir=tmp_path)
    assert "token" in jd.ICON_NAMES
    ls = b.LevelState(level=1, honeycombs=[True])
    assert jd.honeycomb_icons(ls) == [True]
    ls.honeycomb_limit = 2
    assert jd.honeycomb_icons(ls) == [True, False]
    ls.honeycombs = []  # 割り当てが無いステージには足さない
    assert jd.honeycomb_icons(ls) == []


def test_size_does_not_move_while_notes_and_tokens_go_up(display):
    st = b.sample_state()
    st.source = "pj64"
    ids = list(range(1, 11))
    for ls in st.levels.values():
        if ls.notes is not None:
            ls.note_limit = 125
    st.levels[4].token_ids = ids
    display.pj64 = _FakeReader(True, st, "Hack")
    seen = {}
    for notes, got in ((0, 0), (9, 1), (125, 10)):
        for ls in st.levels.values():
            if ls.notes is not None:
                ls.notes = notes
        st.levels[4].tokens = [i < got for i in range(10)]
        display.poll()
        for mode in jd.LAYOUTS:
            display.choose_layout(mode)
            seen.setdefault(mode, set()).add((display.content_size().width(), display.content_size().height()))
    assert all(len(sizes) == 1 for sizes in seen.values()), seen
