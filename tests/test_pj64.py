import pathlib
import struct
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import pj64  # noqa: E402
import recomp  # noqa: E402
import recomp_data as r  # noqa: E402
from test_recomp_data import (  # noqa: E402
    BK4_SAMPLE_HC, BK4_SAMPLE_JIGGY, block, build_table_hook_ram, swapped,
)

RAM = 0x20000000
BLOCK_AT = r.BLOCK_ADDR - r.KSEG0
ROM = r"C:\Games\日本語フォルダ\BK Nostalgia 64 (v1.1).z64"


def write_cfg(path: pathlib.Path, rom: str | None) -> pathlib.Path:
    """本物と同じ形（CRLF、BOM なし、ほかの節あり）の設定ファイル。"""
    lines = ["[Settings]", "Recent Rom 0=wrong.z64", "[Recent File]"]
    if rom is not None:
        lines.append(f"Recent Rom 0={rom}")
    lines += [r"Recent Rom 1=E:\other.z64", "[14A697D8-F5652B12-C:45]", "x=100%"]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes("\r\n".join(lines).encode("utf-8"))
    return path


def test_rom_name_from_config(tmp_path):
    cfg = write_cfg(tmp_path / "設定" / "Project64.cfg", ROM)
    assert pj64.ConfigRomName(cfg).get() == "BK Nostalgia 64 (v1.1)"
    write_cfg(cfg, r"E:\ハック\Banjo Kazooie-The Jiggies of Time v1_3.z64.ext.z64")
    assert pj64.ConfigRomName(cfg).get() == "Banjo Kazooie-The Jiggies of Time v1_3.z64.ext"


def test_rom_name_config_missing(tmp_path):
    assert pj64.ConfigRomName(write_cfg(tmp_path / "a.cfg", None)).get() == ""
    assert pj64.ConfigRomName(tmp_path / "none.cfg").get() == ""


def test_rom_name_config_kept_when_unreadable(tmp_path):
    cfg = write_cfg(tmp_path / "a.cfg", ROM)
    reader = pj64.ConfigRomName(cfg)
    first = reader.get()
    cfg.unlink()
    assert reader.get() == first


@pytest.mark.parametrize("title, name", [
    ("BK_Nostalgia 64 - Luna's Project64 v3.7.3", "BK_Nostalgia 64"),
    ("A - B - Luna's Project64", "A - B"),
    ("", ""),
    ("Luna's Project64 v3.7.3", ""),
    ("Banjo-Kazooie - Project64 3.0", ""),
])
def test_name_from_title(title, name):
    assert pj64.name_from_title(title) == name


def test_rom_name_priority(tmp_path, monkeypatch):
    """本体の横の設定 → %APPDATA% → 窓の題 → 前の値。"""
    monkeypatch.setenv("APPDATA", str(tmp_path / "appdata"))
    titles = ["Title ROM"]
    monkeypatch.setattr(pj64, "window_rom_name", lambda pid: titles[0])
    reader = pj64.Pj64Reader()
    reader._set_configs(tmp_path / "本体" / "Project64.exe")
    reader._update_mode()
    assert reader.mode == "Title ROM"
    titles[0] = ""
    reader._update_mode()
    assert reader.mode == "Title ROM"
    write_cfg(tmp_path / "appdata" / "Luna-Project64" / "Config" / "Project64.cfg", r"E:\app.z64")
    reader._update_mode()
    assert reader.mode == "app"
    write_cfg(tmp_path / "本体" / "Config" / "Project64.cfg", r"E:\portable.z64")
    reader._update_mode()
    assert reader.mode == "portable"


class FakeK32:
    """領域は (始まり, 確保の先頭, 状態, 大きさ)。本物のハンドル操作はしない。"""

    def __init__(self, regions):
        self.regions = sorted(regions)
        self.closed = 0

    def VirtualQueryEx(self, handle, addr, mbi_ref, size):
        at = addr.value or 0
        for base, alloc, state, length in self.regions:
            if at < base + length:
                m = mbi_ref._obj
                if at < base:  # 空き
                    m.BaseAddress, m.AllocationBase, m.State, m.RegionSize = at, None, 0x10000, base - at
                else:
                    m.BaseAddress, m.AllocationBase, m.State, m.RegionSize = base, alloc, state, length
                return size
        return 0

    def OpenProcess(self, *args):
        return 1234

    def CloseHandle(self, handle):
        self.closed += 1


def test_rdram_only_at_allocation_base(monkeypatch):
    decoy, real, bad = 0x10000000, 0x50000000, 0x02000000
    commit = recomp.MEM_COMMIT
    k32 = FakeK32([(bad, bad, commit, 0x1000),               # 読めない候補は飛ばす
                   (decoy, decoy, commit, 0x1000),
                   (decoy + 0x1000, decoy, commit, 0x800000),  # 保護で分かれた領域の始まりに偽の当たり
                   (real, real, commit, 0x800000)])
    hits = {decoy + 0x1000 + r.SIG_OFFSET, real + r.SIG_OFFSET}

    def read(handle, addr, n):
        if addr == bad + r.SIG_OFFSET:
            raise OSError("読めない")
        return r.SIGNATURE if addr in hits else bytes(n)

    monkeypatch.setattr(recomp, "_k32", k32)
    monkeypatch.setattr(recomp, "_read", read)
    assert pj64.find_rdram(1) == real
    hits.discard(real + r.SIG_OFFSET)
    assert pj64.find_rdram(1) == 0


def name_table(levels=range(1, 12), ptr=0x80700000) -> bytes:
    """ステージ名の表（ホストの並び）。13 項目で、levels に無い項目は 0。"""
    raw = b"".join(struct.pack(">BBhI", 1, lv, 100, ptr + lv * 32) for lv in levels)
    return r.unswap(raw.ljust(r.NAME_TABLE_SIZE, b"\0"))


@pytest.mark.parametrize("size, table, found", [
    (0x800000, name_table(), True),                          # 署名を書き換える改造版
    (0x400000, name_table(ptr=0x80370000), True),
    (0, name_table(), False),                                # RAM の大きさの語が無い
    (0x800000, bytes(r.NAME_TABLE_SIZE), False),             # ほかのゲーム
    (0x800000, name_table(levels=range(1, 11)), False),      # ステージが足りない
    (0x800000, name_table(ptr=0x80900000), False),           # 名前の住所が RAM の外
])
def test_hooked_rom_found_by_name_table(monkeypatch, size, table, found):
    base = 0x50000000
    values = {base + r.RAM_SIZE_ADDR - r.KSEG0: struct.pack("<I", size),
              base + r.ADDR_NAME_TABLE - r.KSEG0: table}
    monkeypatch.setattr(recomp, "_k32", FakeK32([(base, base, recomp.MEM_COMMIT, 0x800000)]))
    monkeypatch.setattr(recomp, "_read", lambda h, addr, n: values.get(addr, bytes(n)))
    assert pj64.find_rdram(1) == (base if found else 0)


def test_hooked_rom_stays_attached(monkeypatch, tmp_path):
    """署名が無くても、名前の表で見分けたまま読み続ける。"""
    game = Game(monkeypatch, tmp_path)
    game.signature = bytes(12)
    game.table = name_table()
    reader = pj64.Pj64Reader()
    assert reader.attach()
    reader.read_state()
    assert reader.read_state().levels[1].notes == 7 and reader.handle


class Game:
    """偽のエミュレータ。blocks を順に返す（最後の値は出し続ける）。"""

    def __init__(self, monkeypatch, tmp_path):
        self.signature = r.SIGNATURE
        self.table = bytes(r.NAME_TABLE_SIZE)
        self.blocks = [block(level=1, note_item=7)]
        self.block_error = False
        self.k32 = FakeK32([(RAM, RAM, recomp.MEM_COMMIT, 0x800000)])
        monkeypatch.setenv("APPDATA", str(tmp_path))
        monkeypatch.setattr(recomp, "_k32", self.k32)
        monkeypatch.setattr(recomp, "_read", self.read)
        monkeypatch.setattr(recomp, "find_process", lambda name: (7, tmp_path / name))
        monkeypatch.setattr(pj64.Pj64Reader, "_alive", lambda s: True)
        monkeypatch.setattr(pj64, "window_rom_name", lambda pid: "ROM")

    def read(self, handle, addr, n):
        if addr == RAM + r.SIG_OFFSET:
            return self.signature[:n]
        if addr == RAM + r.RAM_SIZE_ADDR - r.KSEG0:
            return struct.pack("<I", 0x800000)
        if addr == RAM + r.ADDR_NAME_TABLE - r.KSEG0 and n == r.NAME_TABLE_SIZE:
            return self.table
        if addr == RAM + BLOCK_AT and n == r.BLOCK_SIZE:
            if self.block_error:
                raise OSError("まとめ読み失敗")
            return self.blocks.pop(0) if len(self.blocks) > 1 else self.blocks[0]
        return bytes(n)


def test_publishes_after_two_reads(monkeypatch, tmp_path):
    Game(monkeypatch, tmp_path)
    reader = pj64.Pj64Reader()
    assert reader.attach() and reader.mode == "ROM"
    assert reader.read_state() is None
    st = reader.read_state()
    assert st.source == "pj64" and st.levels[1].notes == 7


def test_signature_mismatch_detaches_quietly(monkeypatch, tmp_path):
    game = Game(monkeypatch, tmp_path)
    reader = pj64.Pj64Reader()
    assert reader.attach()
    reader.read_state()
    game.signature = bytes(12)
    assert reader.read_state() is None
    assert reader.handle is None and reader.mode == "" and game.k32.closed == 1


def test_signature_read_failure_detaches_quietly(monkeypatch, tmp_path):
    """エミュレータの終了などで署名自体が読めないときも、例外を出さない。"""
    game = Game(monkeypatch, tmp_path)
    reader = pj64.Pj64Reader()
    assert reader.attach()

    def gone(handle, addr, n):
        raise OSError("プロセスが無い")

    monkeypatch.setattr(recomp, "_read", gone)
    assert reader.read_state() is None
    assert reader.handle is None and game.k32.closed == 1


def test_block_read_failure_raises(monkeypatch, tmp_path):
    game = Game(monkeypatch, tmp_path)
    reader = pj64.Pj64Reader()
    assert reader.attach()
    game.block_error = True
    with pytest.raises(OSError):
        reader.read_state()
    assert reader.handle is None


def test_flicker_never_published(monkeypatch, tmp_path):
    game = Game(monkeypatch, tmp_path)
    a = block(level=1, note_item=7)
    game.blocks = [a, a, block(level=0), block(level=11), a, a]
    reader = pj64.Pj64Reader()
    assert reader.attach()
    seen = [reader.read_state() for _ in range(6)]
    assert [s.current_level for s in seen if s is not None] == [1] * 5


def test_search_once_per_second(monkeypatch, tmp_path):
    game = Game(monkeypatch, tmp_path)
    game.signature = bytes(12)
    calls = []
    monkeypatch.setattr(recomp, "find_process", lambda name: calls.append(name) or (7, tmp_path / name))
    reader = pj64.Pj64Reader()
    assert not reader.attach() and not reader.attach()
    assert calls == ["project64.exe"] and game.k32.closed == 1


@pytest.mark.parametrize("early_jump", [False, True])
def test_bk4_hook_mapping_and_late_install(monkeypatch, tmp_path, early_jump):
    """起動直後はバニラ、後から BK4 フックが入った場合も自動で検知して正しいステージへ加算する。"""
    game = Game(monkeypatch, tmp_path)
    ram_n64 = bytearray(0x800000)
    struct.pack_into(">2I", ram_n64, r.ADDR_JIGGY_LEVEL_TOTAL - r.KSEG0, *r.VANILLA_PROLOGUE)
    struct.pack_into(">2I", ram_n64, r.ADDR_HC_LEVEL_TOTAL - r.KSEG0, *r.VANILLA_PROLOGUE)
    hooked = swapped(bytes(build_table_hook_ram(BK4_SAMPLE_JIGGY, BK4_SAMPLE_HC)))
    if early_jump:
        start = r.HOOK_SPAN_ADDR - r.KSEG0
        end = start + r.HOOK_SPAN_SIZE
        ram_host = bytearray(len(ram_n64))
        ram_host[start:end] = hooked[start:end]
    else:
        ram_host = bytearray(swapped(bytes(ram_n64)))
    now = [12.0]
    monkeypatch.setattr(pj64.time, "monotonic", lambda: now[0])
    game.blocks = [block(level=4, jiggy_ids=(85, 21), honeycomb_ids=(5, 7))]
    orig_read = game.read

    def read_with_ram(handle, addr, n):
        off = addr - RAM
        if off == r.SIG_OFFSET or off == r.RAM_SIZE_ADDR - r.KSEG0 or off == BLOCK_AT:
            return orig_read(handle, addr, n)
        if 0 <= off and off + n <= len(ram_host):
            return bytes(ram_host[off:off + n])
        return bytes(n)

    monkeypatch.setattr(recomp, "_read", read_with_ram)
    reader = pj64.Pj64Reader()
    assert reader.attach()
    reader.read_state()
    before = reader.read_state()
    assert before.levels[4].jiggy_count == 0 and before.levels[9].jiggy_count == 1  # フック前はバニラ式

    # ジャンプ命令が先に入っている場合は、再試行の時刻まで進める。
    ram_host[:] = hooked
    if early_jump:
        assert reader.read_state().levels[4].jiggy_count == 0
        assert reader._jiggy_map is None
        now[0] += 1.0
    reader.read_state()  # 1 回目はフィルタ待ち
    after = reader.read_state()
    assert after.levels[4].jiggy_count == 1 and after.levels[9].jiggy_count == 0
    assert after.levels[11].jiggy_count == 1 and after.jiggy_total == 2
    assert after.levels[4].honeycomb_count == 1 and after.levels[6].honeycomb_count == 1

    # 同じプロセスで、同じジャンプ先に別の割り当て表を持つ ROM へ切り替える。
    monkeypatch.setattr(pj64, "window_rom_name", lambda pid: "別の ROM")
    ram_host[:] = swapped(bytes(build_table_hook_ram({2: [85, 21]}, {3: [5, 7]})))
    assert reader.read_state() is None
    switched = reader.read_state()
    assert reader.mode == "別の ROM"
    assert switched.levels[2].jiggy_count == 2 and switched.levels[4].jiggy_count == 0
    assert switched.levels[3].honeycomb_count == 2

    # 取得済み ID 21 がどの行にも無く、85 が二つの行にあっても、合計は実取得数。
    monkeypatch.setattr(pj64, "window_rom_name", lambda pid: "重複する ROM")
    game.blocks = [block(level=4, jiggy_ids=(21, 47, 85))]
    ram_host[:] = swapped(bytes(build_table_hook_ram({2: [85], 4: [85]}, {3: [5, 7]})))
    assert reader.read_state() is None
    duplicate = reader.read_state()
    assert duplicate.levels[2].jiggy_count == duplicate.levels[4].jiggy_count == 1
    assert duplicate.totals([4])[0] == 3

    # 先頭命令と ROM 名はそのまま。先に解決できた疎な表が後で完成する。
    ram_host[:] = hooked
    now[0] += 1.0
    reader.read_state()
    complete = reader.read_state()
    assert complete.levels[2].jiggy_count == 0 and complete.levels[11].jiggy_count == 1
    assert complete.jiggy_total == 3


def test_stage_limits_read_refreshed_on_code_change_and_dropped_on_rom_change(monkeypatch, tmp_path):
    import limits as lm
    from test_limits import build

    game = Game(monkeypatch, tmp_path)
    ram = build()
    ram[r.ADDR_LEVEL - r.KSEG0] = 1
    host = bytearray(swapped(bytes(ram)))
    orig = game.read

    def read(handle, addr, n):
        off = addr - RAM
        if off in (r.SIG_OFFSET, r.RAM_SIZE_ADDR - r.KSEG0, r.ADDR_NAME_TABLE - r.KSEG0):
            return orig(handle, addr, n)
        return bytes(host[off:off + n])

    monkeypatch.setattr(recomp, "_read", read)
    now = [12.0]
    monkeypatch.setattr(pj64.time, "monotonic", lambda: now[0])
    reader = pj64.Pj64Reader()
    assert reader.attach()
    for _ in range(6):
        st = reader.read_state()
    assert st.levels[1].note_limit == 125 and st.levels[1].jiggy_limit == 10
    assert st.levels[1].token_ids == [1, 2, 9]

    struct.pack_into(">I", ram, 0x80400100 - r.KSEG0 + 16, 0x240A0064)  # li $t2, 100
    host[:] = swapped(bytes(ram))
    seen = [reader.read_state() for _ in range(8)]
    assert [s.levels[1].note_limit for s in seen[-2:]] == [100, 100]
    assert any(s.levels[1].note_limit is None for s in seen)  # 古い値を出し続けず、一度捨てる

    struct.pack_into(">I", ram, lm.PAUSE_ITEM_FN - r.KSEG0, 0)  # 別の作りの版に差し替え
    host[:] = swapped(bytes(ram))
    monkeypatch.setattr(pj64, "window_rom_name", lambda pid: "別の ROM")
    for _ in range(6):
        st = reader.read_state()
    assert st.levels[1].note_limit is None and st.levels[1].token_ids == []
