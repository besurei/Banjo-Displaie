import pathlib
import struct
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import mapdata  # noqa: E402
import recomp_data as r  # noqa: E402

SIZE = r.EXE_SIZE_VERIFIED


def swapped(n64: bytes) -> bytes:
    """N64 の並び → ホストの並び（4 バイトごとに逆順）。テスト側の独立した実装。"""
    out = bytearray(len(n64))
    for a in range(len(n64)):
        out[a ^ 3] = n64[a]
    return bytes(out)


def set_bit(buf: bytearray, n: int) -> None:
    buf[(n - 1) // 8] |= 1 << (n & 7)


def block(level=1, note_item=0, jinjo_item=0, jiggy_ids=(), notes=None, noise=0, map=0,
          honeycomb_ids=None) -> bytes:
    """0x803832C0 からのまとめ読み（ホストの並び）を作る。"""
    b = bytearray(r.BLOCK_SIZE)
    jig = bytearray(13)
    for n in jiggy_ids:
        set_bit(jig, n)
    b[0:13] = jig
    if honeycomb_ids is None:
        b[0x20] = 0x06
    else:
        hc = bytearray(3)
        for n in honeycomb_ids:
            set_bit(hc, n)
        b[0x20:0x23] = hc
    b[0x41] = level
    items = [0] * 44
    items[0x0C], items[0x12], items[0x0E] = note_item, jinjo_item, noise
    b[0x2C70:0x2C70 + 176] = struct.pack(">44i", *items)
    for lv, v in (notes or {}).items():
        b[0x2D30 + lv] = v
    b[0x314:0x318] = struct.pack(">i", map)  # 0x803835D4: 今のマップ番号
    return swapped(bytes(b))


def ext(jinjo: dict[int, int] | None = None, pad_at: int | None = None) -> bytes:
    """拡張データ（ホストの並び）。jinjo は {jinjo_data の番号: 値}。"""
    b = bytearray(320)
    for i, v in (jinjo or {}).items():
        b[288 + i] = v
    if pad_at is not None:
        b[296 + pad_at] = 1
    return swapped(bytes(b))


def test_n64_slice_unaligned():
    n64 = bytes(range(16))
    host = swapped(n64)
    assert r.unswap(host) == n64
    for a in range(16):
        assert n64[a] == host[a ^ 3]
    start, length = r.aligned_range(5, 6)
    assert (start, length) == (4, 8)
    assert r.n64_slice(host[start:start + length], 5 - start, 6) == n64[5:11]


def test_witchless_wilds_jinjos():
    memo = r.bkdata.JinjoMemo()

    def read(level, bits):
        st = r.decode(block(level=level, jinjo_item=bits), None)
        st.source = "pj64"
        live = r.emulator_state(st, {6: "Witchless Wilds"})
        assert not st.levels[6].show_jinjos
        assert not live.levels[11].show_jinjos
        return memo.apply(live, "bk4").levels[6]

    unknown = read(1, 31)
    assert unknown.show_jinjos and unknown.jinjos is None
    assert read(6, 0).jinjos == [False] * 5
    colors = [True, False, False, True, False]
    assert read(6, 0x29).jinjos == colors
    assert read(1, 0).jinjos == colors
    assert read(6, 0).jinjos == [False] * 5
    assert read(6, 31).jinjos == [True] * 5
    assert read(1, 0).jinjos == [True] * 5
    st = r.decode(block(level=6, jinjo_item=31), None)
    assert not r.emulator_state(st, {6: "HUBB LANDS"}).levels[6].show_jinjos


def test_jinjo_real_values():
    assert r.jinjo_by_level(bytes([0x2F]) + bytes(7))[1] == 0x1F  # MM: 5 色全部
    assert r.jinjo_by_level(bytes([0x08]) + bytes(7))[1] == 0x08  # ピンクだけ


def test_jinjo_straddling_and_last_level():
    data = bytearray(8)
    for level, color in ((2, 0), (2, 4), (10, 1)):
        bit = (level - 1) * 6 + color
        data[bit >> 3] |= 1 << (bit & 7)
    got = r.jinjo_by_level(bytes(data))
    assert len(got) == 11
    assert got[2] == 0x11 and got[10] == 0x02
    assert got[1] == got[3] == got[9] == 0
    full = bytearray(8)
    full[59 >> 3] |= 1 << (59 & 7)  # レベル 10 の「全部そろった」
    assert r.jinjo_by_level(bytes(full))[10] == 0x1F


def test_extension_used_when_all_conditions_hold():
    ret = r.retention(ext({0: 0x2F}), SIZE, "On")
    assert ret is not None and ret[1] == 0x1F


def test_extension_rejected():
    good = ext({0: 0x2F})
    assert r.retention(good, SIZE + 1, "On") is None
    assert r.retention(good, SIZE, "Off") is None
    assert r.retention(good, SIZE, None) is None
    assert r.retention(ext({0: 0x2F}, pad_at=0), SIZE, "On") is None
    assert r.retention(ext({0: 0x2F}, pad_at=23), SIZE, "On") is None
    assert r.retention(good[:316], SIZE, "On") is None
    assert r.retention(None, SIZE, "On") is None


def test_decode_values():
    st = r.decode(block(level=2, note_item=7, jinjo_item=0x01, jiggy_ids=(1, 2, 11), notes={1: 100}),
                  r.retention(ext({0: 0x2F}), SIZE, "On"))
    assert st.source == "recomp"
    assert st.current_level == 2 and st.current_map == -1
    assert st.levels[1].jiggy_count == 2 and st.levels[2].jiggy_count == 1
    assert st.levels[1].notes == 100 and st.levels[2].notes == 7
    assert st.levels[1].honeycombs == [True, True]  # バイト0 = 0x06: ID 1, 2
    assert st.levels[1].jinjos == [True] * 5
    assert st.levels[2].jinjos == [True, False, False, False, False]
    assert st.levels[3].jinjos == [False] * 5


def test_decode_without_retention_other_levels_unknown():
    st = r.decode(block(level=2, jinjo_item=0x08), None)
    assert st.levels[2].jinjos == [False, False, False, True, False]
    assert all(st.levels[lv].jinjos is None for lv in (1, 3, 4, 5, 7, 8, 9, 10))


def test_decode_level_range():
    assert r.MAP_OUT >= 0 and r.MAP_OUT not in mapdata.MAP_TO_LEVEL
    for level in (0, 13):
        assert r.decode(block(level=level), None).current_map == r.MAP_OUT
    for level in (1, 12):
        assert r.decode(block(level=level), None).current_map == -1
    assert r.decode(block(level=14), None) is None
    assert r.decode(block(level=255), None) is None


@pytest.mark.parametrize("level", [11, 13])
def test_decode_file_select_map(level):
    assert 0x91 not in mapdata.MAP_TO_LEVEL  # 表に無いので、画面はファイル選択の扱いになる
    assert r.decode(block(level=level, map=0x91), None).current_map == 0x91


def test_decode_ignores_other_map_numbers():
    """0x91 以外は入れない（砦の場面で表に無い 0x87 が出るため、入れると数字が消える）。"""
    assert r.decode(block(level=6, map=0x87), None).current_map == -1


def test_stable_filter():
    f = r.StableFilter()
    a = r.decode(block(note_item=1), None)
    b = r.decode(block(note_item=2), None)
    assert f.push(a) is None                 # 1回目は出さない
    assert f.push(r.decode(block(note_item=1, noise=999), None)) == a  # 使わない値の変化は無視
    assert f.push(b) == a                    # 変わった直後は前の値
    assert f.push(None) == a                 # 捨てた読みで連続が切れる
    assert f.push(b) == a
    assert f.push(b) == b


def test_name_table():
    table = b"".join(struct.pack(">BBhI", 0, lv, 100, 0x80400001 + lv * 32) for lv in range(13))
    got = r.parse_name_table(table)
    assert sorted(got) == list(range(1, 12))
    assert got[1] == 0x80400021
    bad = struct.pack(">BBhI", 0, 1, 0, 0) + struct.pack(">BBhI", 0, 2, 0, 0xA0000000)
    assert r.parse_name_table(bad + bytes(8 * 11)) == {}


def test_decode_name():
    assert r.decode_name(b"  WHOMP'S FORTRESS \0junk") == "WHOMP'S FORTRESS"
    assert r.decode_name(b"\xe9\0") == "\xe9"


# ---------------------------------------------------------------- 改造版の集計フック解析
def _asm_j(target: int) -> int:
    return 0x08000000 | ((target >> 2) & 0x3FFFFFF)


def _asm_jal(target: int) -> int:
    return 0x0C000000 | ((target >> 2) & 0x3FFFFFF)


def build_table_hook_ram(
    jiggy_map: dict[int, list[int]],
    hc_map: dict[int, list[int]] | None = None,
) -> bytearray:
    """BK4 と同じテーブル走査型フック（0x803211AC / 0x803213F8）を N64 並びで 8MB RAM に配置する。"""
    ram = bytearray(0x800000)

    def put_words(va: int, words: list[int]) -> None:
        off = va - r.KSEG0
        struct.pack_into(f">{len(words)}I", ram, off, *words)

    def put_u16_table(va: int, mapping: dict[int, list[int]], delta: int) -> None:
        base = va - r.KSEG0
        for lv in range(1, 12):
            row = [x + delta for x in mapping.get(lv, [])] + [0xFFFF]
            row = (row + [0] * 12)[:12]
            struct.pack_into(">12H", ram, base + (lv - 1) * 24, *row)

    # ジグソー集計フック: 0x803211AC -> j 0x80783484; nop
    # テーブル 0x807911C8: u16[11][12]（値 = jiggy_id - 1、0xFFFF 終端）
    put_words(r.ADDR_JIGGY_LEVEL_TOTAL, [_asm_j(0x80783484), 0])
    put_words(0x80783484, [
        0x2484FFFF,  # addiu $a0, $a0, -1
        0x27BDFFE0,  # addiu $sp, $sp, -32
        0x2C82000B,  # sltiu $v0, $a0, 11
        0xAFBF001C,  # sw $ra, 0x1c($sp)
        0xAFB20018,  # sw $s2, 0x18($sp)
        0xAFB10014,  # sw $s1, 0x14($sp)
        0x10400018,  # beq $v0, $zero, ret0 (0x80783500)
        0xAFB00010,  # sw $s0, 0x10($sp)
        0x00041040,  # sll $v0, $a0, 1
        0x00441021,  # addu $v0, $v0, $a0
        0x3C108079,  # lui $s0, 0x8079
        0x000210C0,  # sll $v0, $v0, 3
        0x261011C8,  # addiu $s0, $s0, 0x11c8
        0x02028021,  # addu $s0, $s0, $v0
        0x00008825,  # or $s1, $zero, $zero
        0x3412FFFF,  # ori $s2, $zero, 0xffff
        0x96040000,  # loop: lhu $a0, 0($s0)
        0x10920006,  # beq $a0, $s2, done
        0x26100002,  # addiu $s0, $s0, 2
        0x24840001,  # addiu $a0, $a0, 1
        _asm_jal(r.ADDR_JIGGY_IS_COLLECTED),
        0x00000000,  # nop
        0x1000FFF9,  # b loop
        0x02228821,  # addu $s1, $s1, $v0
        0x02201025,  # done: move $v0, $s1
        0x8FBF001C,  # lw $ra, 0x1c($sp)
        0x8FB20018,  # lw $s2, 0x18($sp)
        0x8FB10014,  # lw $s1, 0x14($sp)
        0x8FB00010,  # lw $s0, 0x10($sp)
        0x03E00008,  # jr $ra
        0x27BD0020,  # addiu $sp, $sp, 32
        0x00001025,  # ret0: move $v0, $zero
        0x8FBF001C,  # lw $ra, 0x1c($sp)
        0x8FB20018,  # lw $s2, 0x18($sp)
        0x8FB10014,  # lw $s1, 0x14($sp)
        0x8FB00010,  # lw $s0, 0x10($sp)
        0x03E00008,  # jr $ra
        0x27BD0020,  # addiu $sp, $sp, 32
    ])
    put_u16_table(0x807911C8, jiggy_map, delta=-1)

    if hc_map is not None:
        # ハニカム集計フック: 0x803213F8 -> j 0x80783600; nop（BK4 と同じく jalr で 0x803212E4 を呼ぶ）
        put_words(r.ADDR_HC_LEVEL_TOTAL, [_asm_j(0x80783600), 0])
        put_words(0x80783600, [
            0x2484FFFF,  # addiu $a0, $a0, -1
            0x27BDFFE0,  # addiu $sp, $sp, -32
            0x2C82000B,  # sltiu $v0, $a0, 11
            0xAFBF001C,  # sw $ra, 0x1c($sp)
            0xAFB20018,  # sw $s2, 0x18($sp)
            0xAFB10014,  # sw $s1, 0x14($sp)
            0x10400019,  # beq $v0, $zero, ret0
            0xAFB00010,  # sw $s0, 0x10($sp)
            0x00041040,  # sll $v0, $a0, 1
            0x00441021,  # addu $v0, $v0, $a0
            0x3C108079,  # lui $s0, 0x8079
            0x000210C0,  # sll $v0, $v0, 3
            0x261010C0,  # addiu $s0, $s0, 0x10c0
            0x02028021,  # addu $s0, $s0, $v0
            0x3C118032,  # lui $s1, 0x8032
            0x263112E4,  # addiu $s1, $s1, 0x12e4 (honeycombscore_isCollected)
            0x3412FFFF,  # ori $s2, $zero, 0xffff
            0x96040000,  # loop: lhu $a0, 0($s0)
            0x10920005,  # beq $a0, $s2, done
            0x26100002,  # addiu $s0, $s0, 2
            0x0220F809,  # jalr $ra, $s1
            0x2484FF9D,  # addiu $a0, $a0, -99
            0x1000FFFA,  # b loop
            0x00000000,  # nop
            0x00001025,  # done: move $v0, $zero
            0x8FBF001C,  # lw $ra, 0x1c($sp)
            0x8FB20018,  # lw $s2, 0x18($sp)
            0x8FB10014,  # lw $s1, 0x14($sp)
            0x8FB00010,  # lw $s0, 0x10($sp)
            0x03E00008,  # jr $ra
            0x27BD0020,  # addiu $sp, $sp, 32
            0x00001025,  # ret0: move $v0, $zero
            0x8FBF001C,  # lw $ra, 0x1c($sp)
            0x8FB20018,  # lw $s2, 0x18($sp)
            0x8FB10014,  # lw $s1, 0x14($sp)
            0x8FB00010,  # lw $s0, 0x10($sp)
            0x03E00008,  # jr $ra
            0x27BD0020,  # addiu $sp, $sp, 32
        ])
        put_u16_table(0x807910C0, hc_map, delta=99)
    else:
        put_words(r.ADDR_HC_LEVEL_TOTAL, list(r.VANILLA_PROLOGUE))
    return ram


BK4_SAMPLE_JIGGY = {
    1: [1, 2, 3, 4, 5, 6, 7, 8, 46, 37],
    2: [11, 12, 13, 14, 15, 16, 17, 18, 19, 20],
    3: [],
    4: [31, 22, 23, 27, 30, 67, 85, 87, 88, 78],
    5: [41, 42, 43, 44, 48, 49, 50, 45, 36, 38],
    6: [51, 33, 54, 55, 53, 57, 59, 52, 56, 60],
    7: [61, 24, 72, 63, 64, 65, 25, 83, 29, 34],
    8: [71, 73, 76, 77, 26, 39, 98, 99, 58, 75],
    9: [81, 82, 84, 89, 68, 69, 62, 74, 9, 100],
    10: [91, 35, 92, 93, 94, 95, 32, 96, 97, 28],
    11: [21, 10, 40, 86, 90, 79, 80, 70],
}
BK4_SAMPLE_HC = {
    1: [1, 2], 2: [3, 4], 3: [], 4: [5, 6], 5: [9, 10], 6: [7, 8],
    7: [11, 16], 8: [13, 14], 9: [15, 12], 10: [17, 18], 11: [19, 20, 21, 22, 23, 24],
}


def _resolve_from_ram(ram: bytearray, entry: int, target_fn: int, max_id: int):
    pages: dict[int, bytes] = {}
    while len(pages) <= r.HOOK_MAX_PAGES:
        try:
            return r.resolve_level_map(pages, entry, target_fn, max_id)
        except r.MissingPageError as need:
            off = need.page - r.KSEG0
            pages[need.page] = bytes(ram[off:off + r.HOOK_PAGE_SIZE])
    return None


def test_hook_heads_and_detection():
    assert not r.is_custom_hook((0, 0))
    assert not r.is_custom_hook(r.VANILLA_PROLOGUE)
    assert r.is_custom_hook((_asm_j(0x80783484), 0))
    span = bytearray(r.HOOK_SPAN_SIZE)
    struct.pack_into(">2I", span, 0, _asm_j(0x80783484), 0)
    struct.pack_into(">2I", span, r.ADDR_HC_LEVEL_TOTAL - r.HOOK_SPAN_ADDR, *r.VANILLA_PROLOGUE)
    jh, hh = r.hook_heads(bytes(span))
    assert r.is_custom_hook(jh) and not r.is_custom_hook(hh)


def test_bk4_spiral_village_jiggy_and_honeycomb_mapping():
    """BK4 の Spiral Village（level 4）で ID 85 を取ったとき、level 9 ではなく level 4 に加算される。"""
    ram = build_table_hook_ram(BK4_SAMPLE_JIGGY, BK4_SAMPLE_HC)
    jmap = _resolve_from_ram(ram, r.ADDR_JIGGY_LEVEL_TOTAL, r.ADDR_JIGGY_IS_COLLECTED, r.MAX_JIGGY_ID)
    hmap = _resolve_from_ram(ram, r.ADDR_HC_LEVEL_TOTAL, r.ADDR_HC_IS_COLLECTED, r.MAX_HONEYCOMB_ID)
    assert jmap == BK4_SAMPLE_JIGGY
    assert hmap == BK4_SAMPLE_HC

    raw = block(level=4, jiggy_ids=(85, 21), honeycomb_ids=(5, 7, 16))
    # バニラ式のままだと ID 85 が level 9、ID 21 が level 3 にずれる（バグ再現）
    vanilla = r.decode(raw, None)
    assert vanilla.levels[4].jiggy_count == 0 and vanilla.levels[9].jiggy_count == 1
    assert vanilla.levels[11].jiggy_count == 0 and vanilla.levels[6].honeycomb_count == 0

    # フックから解決した表を使うと BK4 のポーズ画面と完全一致する
    fixed = r.decode(raw, None, jiggy_map=jmap, honeycomb_map=hmap)
    assert fixed.levels[4].jiggy_count == 1 and fixed.levels[9].jiggy_count == 0
    assert fixed.levels[11].jiggy_count == 1 and len(fixed.levels[11].jiggies) == 8
    assert fixed.levels[3].jiggies == [] and fixed.levels[3].honeycombs == []
    assert fixed.jiggy_total == 2
    assert fixed.levels[4].honeycomb_count == 1  # ID 5
    assert fixed.levels[6].honeycomb_count == 1  # ID 7（Witchless Wilds のハニカム）
    assert fixed.levels[7].honeycomb_count == 1 and fixed.levels[9].honeycomb_count == 0  # ID 16 は level 7


def test_resolve_level_map_invalid_hooks_fallback_to_none():
    # 1. 無限ループ
    loop_ram = bytearray(0x800000)
    struct.pack_into(">2I", loop_ram, r.ADDR_JIGGY_LEVEL_TOTAL - r.KSEG0, _asm_j(r.ADDR_JIGGY_LEVEL_TOTAL), 0)
    assert _resolve_from_ram(loop_ram, r.ADDR_JIGGY_LEVEL_TOTAL, r.ADDR_JIGGY_IS_COLLECTED, r.MAX_JIGGY_ID) is None

    # 2. 範囲外 ID（105）を含む
    bad_id = dict(BK4_SAMPLE_JIGGY)
    bad_id[1] = [1, 105]
    assert _resolve_from_ram(build_table_hook_ram(bad_id),
                             r.ADDR_JIGGY_LEVEL_TOTAL, r.ADDR_JIGGY_IS_COLLECTED, r.MAX_JIGGY_ID) is None

    # 3. 全ステージ空
    empty = {lv: [] for lv in range(1, 12)}
    assert _resolve_from_ram(build_table_hook_ram(empty),
                             r.ADDR_JIGGY_LEVEL_TOTAL, r.ADDR_JIGGY_IS_COLLECTED, r.MAX_JIGGY_ID) is None

    # 4. 未対応命令（例: 0xFC000000）
    bad_op = bytearray(0x800000)
    struct.pack_into(">I", bad_op, r.ADDR_JIGGY_LEVEL_TOTAL - r.KSEG0, 0xFC000000)
    assert _resolve_from_ram(bad_op, r.ADDR_JIGGY_LEVEL_TOTAL, r.ADDR_JIGGY_IS_COLLECTED, r.MAX_JIGGY_ID) is None
