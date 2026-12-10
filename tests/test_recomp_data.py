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


def block(level=1, note_item=0, jinjo_item=0, jiggy_ids=(), notes=None, noise=0, map=0) -> bytes:
    """0x803832C0 からのまとめ読み（ホストの並び）を作る。"""
    b = bytearray(r.BLOCK_SIZE)
    jig = bytearray(13)
    for n in jiggy_ids:
        set_bit(jig, n)
    b[0:13] = jig
    b[0x20] = 0x06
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
