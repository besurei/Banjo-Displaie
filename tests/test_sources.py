"""読み取り元の切り替えと、上限不明（改造版モード）の表示の試験。ゲームの読み取りは偽物に差し替える。"""
import json
import os
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

import bkdata as b  # noqa: E402
import jiggy_display as jd  # noqa: E402
from hackinfo import HackInfo  # noqa: E402


def make_state(source="recomp", **kw) -> b.GameState:
    levels = {lv: b.LevelState(level=lv, jiggies=[True] * 10 if lv <= 10 else [], notes=None) for lv in b.LEVEL_IDS}
    for lv in b.LEVEL_IDS:
        if lv not in (6, 11):
            levels[lv].notes = 100
    return b.GameState(levels=levels, source=source, **kw)


# ---------------------------------------------------------------- 純粋な判定
def test_limits_known_by_default():
    st = make_state()
    assert st.limits_unknown is False
    assert st.jiggy_label(3) == ("3", False)
    assert st.jiggy_label(10) == ("10", True)
    assert st.note_full(100) and not st.note_full(99)


def test_limits_unknown_shows_count_only():
    st = make_state(limits_unknown=True)
    assert st.jiggy_label(3) == ("3", False)
    assert st.jiggy_label(10) == ("10", False)
    assert not st.note_full(100) and not st.note_full(500)


def test_pick_source_priority_and_no_recomp_scan_under_lighthouse():
    scans = []

    def attach(result):
        def f():
            scans.append(result)
            return result
        return f

    assert b.pick_source(True, attach(True), True) == "lighthouse"
    assert scans == []
    assert b.pick_source(False, attach(True), True) == "recomp"
    assert b.pick_source(False, attach(False), True) == "save"
    assert b.pick_source(False, attach(False), False) == ""


def test_hack_key_per_source():
    assert b.hack_key("lighthouse", "cheato", "bk_nostalgia_64") == "cheato"
    assert b.hack_key("recomp", "cheato", "bk_nostalgia_64") == "recomp:bk_nostalgia_64"
    assert b.hack_key("recomp", "cheato", "") == ""
    assert b.hack_key("save", "cheato", "x") == ""
    assert b.hack_key("", "cheato", "x") == ""


def test_pick_source_pj64_after_recomp_and_scanned_only_then():
    scans = []

    def attach(name, result):
        def f():
            scans.append(name)
            return result
        return f

    assert b.pick_source(True, attach("rc", True), "s", attach("pj", True)) == "lighthouse"
    assert b.pick_source(False, attach("rc", True), "s", attach("pj", True)) == "recomp"
    assert scans == ["rc"]
    assert b.pick_source(False, attach("rc", False), "s", attach("pj", True)) == "pj64"
    assert scans == ["rc", "rc", "pj"]
    assert b.pick_source(False, attach("rc", False), "s", attach("pj", False)) == "save"
    assert b.pick_source(False, attach("rc", False), "", attach("pj", False)) == ""


def test_hack_key_pj64():
    assert b.hack_key("pj64", "cheato", "recomp_mode", "BK Nostalgia 64") == "pj64:BK Nostalgia 64"
    assert b.hack_key("pj64", "cheato", "x", "") == "pj64:"
    assert b.hack_key("recomp", "cheato", "", "rom") == ""
    assert b.hack_key("save", "cheato", "x", "rom") == ""


# ---------------------------------------------------------------- 画面とのつなぎ
class FakeReader:
    def __init__(self, attached=False, state=None, mode=""):
        self.attached, self.state, self.mode = attached, state, mode
        self.exe = None
        self.attach_error = self.read_error = None
        self.attach_calls = self.close_calls = 0
        self.hint = ""   # RetroArch の案内（ほかの読み取り元では使わない）
        self.port = 55355

    def attach(self):
        self.attach_calls += 1
        if self.attach_error:
            raise self.attach_error
        return self.attached

    def read_state(self):
        if self.read_error:
            raise self.read_error
        return self.state

    def close(self):
        self.close_calls += 1


class FakeWatcher:
    game_dir = None

    def poll(self):
        return HackInfo("cheato", {1, 2})


@pytest.fixture
def display(tmp_path, monkeypatch):
    app = QApplication.instance() or QApplication([])
    monkeypatch.setattr(jd, "SETTINGS_FILE", tmp_path / "settings.json")
    monkeypatch.setattr(jd, "ERROR_LOG", tmp_path / "error.log")
    monkeypatch.setattr(jd, "LAYOUT_CACHE", tmp_path / "layout.json")
    w = jd.Display()
    w.timer.stop()
    w.reader, w.recomp, w.hack_watcher = FakeReader(), FakeReader(), FakeWatcher()
    w.pj64 = FakeReader()  # 差し替えないと、この PC の本物の Project64 を探す
    w.retroarch = FakeReader()  # 同じく、本物の RetroArch に UDP で聞きに行かない
    yield w
    w.deleteLater()
    app.processEvents()


def test_lighthouse_wins_and_recomp_is_closed_not_scanned(display):
    display.reader = FakeReader(True, make_state("lighthouse"))
    display.recomp = FakeReader(True, make_state(), "bk_nostalgia_64")
    display.poll()
    assert display.state.source == "lighthouse" and display.hack_key() == "cheato"
    assert display.recomp.attach_calls == 0 and display.recomp.close_calls == 1


def test_recomp_hack_mode_ignores_lighthouse_hack_info(display):
    display.recomp = FakeReader(True, make_state(), "bk_nostalgia_64")
    display.poll()
    assert display.state.source == "recomp" and display.state.limits_unknown
    assert display.hack_key() == "recomp:bk_nostalgia_64"
    assert len(display.rows()) == 11 and display.status == ""
    display.toggle_level(5, False)
    assert 5 not in display.rows()
    assert display.settings["hacks"]["recomp:bk_nostalgia_64"]["hide"] == [5]


def test_recomp_vanilla_has_limits_and_no_hack_key(display):
    display.recomp = FakeReader(True, make_state(), "")
    display.poll()
    assert display.hack_key() == "" and not display.state.limits_unknown
    assert len(display.rows()) == 11


def test_recomp_not_stable_yet_shows_waiting_without_values(display):
    display.reader = FakeReader(True, make_state("lighthouse"))
    display.poll()
    display.reader = FakeReader()
    display.recomp = FakeReader(True, None)
    display.settings["save_file"] = "unused.json"
    display.poll()
    assert display.state is None and display.status == jd.t("status_waiting")


def test_read_failures_clear_values(display):
    display.reader = FakeReader(True, make_state("lighthouse"))
    display.poll()
    display.reader.read_error = OSError("lh gone")
    display.poll()
    assert display.state is None and "lh gone" in display.status

    display.reader = FakeReader()
    display.recomp = FakeReader(True, make_state(), "m")
    display.poll()
    display.recomp.read_error = OSError("rc gone")
    display.poll()
    assert display.state is None and "rc gone" in display.status and display.hack_key() == ""
    display.recomp.attached = False  # 次の回（検索を控えている間）も、理由を出したままにする
    display.poll()
    assert "rc gone" in display.status


def test_recomp_failure_keeps_save_and_lighthouse_working(display, tmp_path):
    save = tmp_path / "file0.json"
    save.write_text("{}", encoding="utf-8")
    display.settings["save_file"] = str(save)
    display.recomp.attach_error = OSError("denied")
    display.poll()
    assert display.state.source == "save" and not display.state.limits_unknown
    display.reader = FakeReader(True, make_state("lighthouse"))
    display.poll()
    assert display.state.source == "lighthouse" and display.status == ""


def test_pj64_not_scanned_under_lighthouse_or_recomp_and_closed(display):
    display.pj64 = FakeReader(True, make_state("pj64"), "rom")
    display.reader = FakeReader(True, make_state("lighthouse"))
    display.poll()
    assert display.pj64.attach_calls == 0 and display.pj64.close_calls == 1
    display.reader = FakeReader()
    display.recomp = FakeReader(True, make_state(), "")
    display.poll()
    assert display.state.source == "recomp"
    assert display.pj64.attach_calls == 0 and display.pj64.close_calls == 2


def test_pj64_limits_unknown_and_stage_hide_saved_per_rom(display):
    rom = "BK ハック v1.1"
    display.pj64 = FakeReader(True, make_state("pj64"), rom)
    display.poll()
    assert display.state.source == "pj64" and display.state.limits_unknown and display.status == ""
    assert display.hack_key() == f"pj64:{rom}" and len(display.rows()) == 11
    display.toggle_level(5, False)
    assert 5 not in display.rows()
    saved = json.loads(jd.SETTINGS_FILE.read_text(encoding="utf-8"))
    assert saved["hacks"][f"pj64:{rom}"]["hide"] == [5]


def test_pj64_unknown_rom_name_still_has_key_and_no_limits(display):
    display.pj64 = FakeReader(True, make_state("pj64"), "")
    display.poll()
    assert display.hack_key() == "pj64:" and display.state.limits_unknown


def test_pj64_key_does_not_survive_source_change_or_lost_values(display):
    display.pj64 = FakeReader(True, make_state("pj64"), "rom")
    display.poll()
    display.recomp = FakeReader(True, make_state(), "")
    display.poll()
    assert display.hack_key() == ""

    display.recomp = FakeReader()
    display.poll()
    display.pj64.state = None  # 値が確定する前・ROM を閉じた
    display.settings["save_file"] = "unused.json"
    display.poll()
    assert display.state is None and display.status == jd.t("status_waiting") and display.hack_key() == ""

    display.pj64.state = make_state("pj64")
    display.poll()
    display.pj64.read_error = OSError("pj gone")
    display.recomp.close_calls = display.pj64.close_calls = 0
    display.poll()
    assert display.state is None and "pj gone" in display.status and display.hack_key() == ""
    assert display.pj64.close_calls == 1 and display.recomp.close_calls == 0
    assert "pj gone" in jd.ERROR_LOG.read_text(encoding="utf-8")
    display.settings["save_file"] = ""
    display.pj64.attached = False  # 次の回（検索を控えている間）も、理由を出したままにする
    display.poll()
    assert "pj gone" in display.status


@pytest.mark.parametrize("failing", ["attach_error", "read_error"])
def test_pj64_failure_keeps_save_and_lighthouse_working(display, tmp_path, failing):
    save = tmp_path / "file0.json"
    save.write_text("{}", encoding="utf-8")
    display.settings["save_file"] = str(save)
    display.pj64 = FakeReader(True, make_state("pj64"), "rom")
    setattr(display.pj64, failing, OSError("denied"))
    display.poll()
    assert display.pj64.close_calls == 1 and display.recomp.close_calls == 0
    if failing == "read_error":  # 読みで失敗した回はエラーを出し、次の回からセーブ
        assert display.state is None and "denied" in display.status
        display.pj64.attached = False
        display.poll()
    assert display.state.source == "save" and not display.state.limits_unknown
    display.reader = FakeReader(True, make_state("lighthouse"))
    display.poll()
    assert display.state.source == "lighthouse" and display.status == ""


@pytest.mark.parametrize("layout", jd.LAYOUTS)
def test_no_denominator_or_complete_colour_when_limits_unknown(display, monkeypatch, layout):
    drawn = []
    monkeypatch.setattr(display, "outlined_text",
                        lambda p, x, y, text, font, color="#ffffff", align_right_w=None: drawn.append((text, color)))
    display.settings["layout"] = layout
    display.status = ""

    display.state = make_state()
    display.render_overlay()
    assert ("10", jd.JIGGY_RGB) in drawn and ("100", jd.JIGGY_RGB) in drawn

    drawn.clear()
    display.state = make_state(limits_unknown=True)
    display.render_overlay()
    assert not any("/" in text for text, _ in drawn)
    assert ("10", "#ffffff") in drawn and ("100", "#ffffff") in drawn
    assert ("10", jd.JIGGY_RGB) not in drawn
    assert ("100", jd.JIGGY_RGB) not in drawn  # 上限が分からないので、上の合計も白


# ---------------------------------------------------------------- RetroArch
def test_pick_source_retroarch_last_and_scanned_only_then():
    scans = []

    def attach(name, result):
        def f():
            scans.append(name)
            return result
        return f

    assert b.pick_source(False, attach("rc", False), "s", attach("pj", True), attach("ra", True)) == "pj64"
    assert scans == ["rc", "pj"]
    assert b.pick_source(False, attach("rc", False), "s", attach("pj", False), attach("ra", True)) == "retroarch"
    assert scans == ["rc", "pj", "rc", "pj", "ra"]
    assert b.pick_source(False, attach("rc", False), "s", attach("pj", False), attach("ra", False)) == "save"
    assert b.pick_source(True, attach("rc", True), "s", attach("pj", True), attach("ra", True)) == "lighthouse"
    assert scans == ["rc", "pj", "rc", "pj", "ra", "rc", "pj", "ra"]


def test_hack_key_retroarch():
    assert b.hack_key("retroarch", "cheato", "m", "pj", "Banjo-Kazooie (USA)") == "retroarch:Banjo-Kazooie (USA)"
    assert b.hack_key("retroarch", "cheato", "m", "pj", "") == "retroarch:"
    assert b.hack_key("pj64", "cheato", "m", "pj", "ra") == "pj64:pj"
    assert jd.format_hack_label("retroarch:BK ハック") == "RetroArch — BK ハック"
    assert jd.format_hack_label("retroarch:") == "RetroArch"


def test_retroarch_limits_unknown_and_stage_hide_saved_per_rom(display):
    rom = "BK ハック, v1.1"
    display.retroarch = FakeReader(True, make_state("retroarch"), rom)
    display.poll()
    assert display.state.source == "retroarch" and display.state.limits_unknown and display.status == ""
    assert display.hack_key() == f"retroarch:{rom}" and len(display.rows()) == 11
    display.toggle_level(5, False)
    assert 5 not in display.rows()
    saved = json.loads(jd.SETTINGS_FILE.read_text(encoding="utf-8"))
    assert saved["hacks"][f"retroarch:{rom}"]["hide"] == [5]


def test_retroarch_not_scanned_under_other_sources_and_closed(display):
    display.retroarch = FakeReader(True, make_state("retroarch"), "rom")
    for name in ("reader", "recomp", "pj64"):
        setattr(display, name, FakeReader(True, make_state("lighthouse" if name == "reader" else name), "m"))
        display.retroarch.attach_calls = display.retroarch.close_calls = 0
        display.poll()
        assert display.retroarch.attach_calls == 0 and display.retroarch.close_calls == 1, name
        setattr(display, name, FakeReader())
    display.poll()
    assert display.state.source == "retroarch" and display.retroarch.attach_calls == 1


def test_retroarch_hints_shown_only_while_waiting(display):
    display.retroarch = FakeReader(False, None, "")
    display.retroarch.hint = "netcmd"
    display.poll()
    assert display.state is None and display.status == jd.t("status_ra_netcmd", port=55355)
    display.retroarch.hint = "not_bk"
    display.poll()
    assert display.status == jd.t("status_ra_not_bk")
    display.reader = FakeReader(True, make_state("lighthouse"))
    display.poll()
    assert display.status == ""
    display.reader = FakeReader()
    display.retroarch.hint = ""
    display.poll()
    assert display.status == jd.t("status_waiting")


def test_retroarch_key_and_values_dropped_when_lost(display):
    display.retroarch = FakeReader(True, make_state("retroarch"), "rom")
    display.poll()
    assert display.hack_key() == "retroarch:rom"
    display.retroarch.state = None  # 値が確定する前・ゲームを閉じた
    display.poll()
    assert display.state is None and display.hack_key() == "" and display.status == jd.t("status_waiting")
    display.retroarch.state = make_state("retroarch")
    display.poll()
    display.retroarch.read_error = OSError("ra gone")
    display.poll()
    assert display.state is None and "ra gone" in display.status and display.retroarch.close_calls == 1
