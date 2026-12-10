"""Banjo Recompiled の生のメモリを読み解く（副作用なし）。番地と形式は SPEC.md「Banjo Recompiled の検証」。

N64 のメモリは 32 ビット単位でバイトが入れ替わってホストに入っている
（N64 の住所 a の 1 バイトは、ホストの a ^ 3）。
"""
from __future__ import annotations

import struct

import bkdata

RDRAM_SIZE = 0x20000000
KSEG0 = 0x80000000

# level_get の命令 3 ワード（ホストの並び）。RDRAM の先頭 + SIG_OFFSET にある
SIG_OFFSET = 0x321900
SIGNATURE = struct.pack("<3I", 0x3C028038, 0x03E00008, 0x90423301)

ADDR_JIGGY = 0x803832C0       # 13 バイト
ADDR_HONEYCOMB = 0x803832E0   # 3 バイト
ADDR_LEVEL = 0x80383301       # u8
ADDR_MAP = 0x803835D4         # s32: 今のマップ番号（ファイル選択の見分けにだけ使う）
ADDR_ITEMS = 0x80385F30       # s32 x 0x2C
ADDR_NOTES = 0x80385FF0       # u8 x 14
# 上の全部を 1 回で読む範囲（4 バイト境界）
BLOCK_ADDR = ADDR_JIGGY
BLOCK_SIZE = 0x80386000 - BLOCK_ADDR

ADDR_NAME_TABLE = 0x8036C58C  # 8 バイト x 13: u8 (1), u8 level, s16 幅, u32 char*
NAME_TABLE_SIZE = 8 * 13
RAM_SIZE_ADDR = 0x80000318    # N64 の起動時に入る RAM の大きさ（pj64.py の見分けに使う）
NAME_LIMIT = 64

# 本体の拡張データ: u8 level_notes[9][32], u8 jinjo_data[8], u8 padding[24]
ADDR_EXTENSION = 0x80ACE880
EXTENSION_SIZE = 320
_JINJO_AT = 9 * 32
_PADDING_AT = _JINJO_AT + 8
EXE_SIZE_VERIFIED = 19106304  # 拡張データの番地を確かめた版（v1.0.2）の本体の大きさ

LEVEL_MENU = 13  # ムービー・メニュー系
MAP_OUT = 0      # current_map に入れる「ステージ外」（mapdata.MAP_TO_LEVEL に無い番号）
MAP_FILE_SELECT = 0x91


def aligned_range(offset: int, n: int) -> tuple[int, int]:
    """offset から n バイトを含む、4 バイト境界の (開始, 長さ)。"""
    start = offset & ~3
    return start, ((offset + n + 3) & ~3) - start


def unswap(raw: bytes) -> bytes:
    """ホストの並び → N64 の並び。raw は 4 バイト境界から、長さも 4 の倍数。"""
    n = len(raw) // 4
    return struct.pack(f">{n}I", *struct.unpack(f"<{n}I", raw))


def n64_slice(raw: bytes, skip: int, n: int) -> bytes:
    """aligned_range で読んだ raw から、N64 の並びで skip バイト目からの n バイトを返す。"""
    return unswap(raw)[skip:skip + n]


def jinjo_by_level(jinjo_data: bytes) -> bytes:
    """jinjo_data（8 バイト）を、ステージ番号 0..10 で引く 5 色のビットの配列にする。

    1 ステージ 6 ビットで番号は level-1。6 ビット目は「全部そろった」。
    """
    bits = int.from_bytes(jinjo_data, "little")  # bit = byte*8 + 下から数えた位置
    out = bytearray(11)
    for level in range(1, 11):
        six = (bits >> ((level - 1) * 6)) & 0x3F
        out[level] = 0x1F if six & 0x20 else six
    return bytes(out)


def retention(extension: bytes | None, exe_size: int, note_saving_mode: str | None) -> bytes | None:
    """拡張データ（ホストの並び）からジンジョーの保持データを取り出す。使えないときは None。

    None だと、今いるステージ以外のジンジョーは不明になる。
    """
    if exe_size != EXE_SIZE_VERIFIED or note_saving_mode != "On":
        return None
    if extension is None or len(extension) != EXTENSION_SIZE:
        return None
    data = unswap(extension)
    if any(data[_PADDING_AT:]):
        return None
    return jinjo_by_level(data[_JINJO_AT:_PADDING_AT])


def decode(block: bytes, jinjo_retention: bytes | None) -> bkdata.GameState | None:
    """まとめ読み（BLOCK_ADDR から BLOCK_SIZE バイト、ホストの並び）を GameState にする。

    ステージ番号が 0..13 の外なら、崩れた読みとして None。ステージ名は入れない。
    """
    data = unswap(block)

    def at(addr: int, n: int) -> bytes:
        return data[addr - BLOCK_ADDR:addr - BLOCK_ADDR + n]

    level = at(ADDR_LEVEL, 1)[0]
    if level > LEVEL_MENU:
        return None
    items = list(struct.unpack(f">{bkdata.ITEM_COUNT}i", at(ADDR_ITEMS, 4 * bkdata.ITEM_COUNT)))
    st = bkdata.from_raw(at(ADDR_JIGGY, 13), at(ADDR_HONEYCOMB, 3), at(ADDR_NOTES, 14),
                         items, level, jinjo_retention)
    st.source = "recomp"
    # ファイル選択中の level は 13 ではなく 11 のことがある。マップ番号は 0x91 だけを使う
    # （ほかの値は MAP_TO_LEVEL に無いことがあり、入れると数字が消える）
    if struct.unpack(">i", at(ADDR_MAP, 4))[0] == MAP_FILE_SELECT:
        st.current_map = MAP_FILE_SELECT
    else:
        st.current_map = MAP_OUT if level in (0, LEVEL_MENU) else -1
    return st


def parse_name_table(table: bytes) -> dict[int, int]:
    """ステージ名の表（N64 の並び）→ {ステージ番号 1..11: 名前の N64 住所}。"""
    out = {}
    for i in range(len(table) // 8):
        _pad, level, _width, ptr = struct.unpack_from(">BBhI", table, i * 8)
        if 1 <= level <= 11 and KSEG0 <= ptr < KSEG0 + RDRAM_SIZE:
            out[level] = ptr
    return out


def decode_name(raw: bytes) -> str:
    return raw.split(b"\0", 1)[0].decode("latin-1").strip()


class StableFilter:
    """2 回続けて同じ値になったものだけを出す（切り替え中の値を出さない）。"""

    def __init__(self):
        self.reset()

    def reset(self):
        self._candidate = None
        self.published = None

    def push(self, state):
        """state=None は捨てた読み（連続が切れる）。まだ一度も確定していなければ None を返す。"""
        if state is not None and state == self._candidate:
            self.published = state
        self._candidate = state
        return self.published
