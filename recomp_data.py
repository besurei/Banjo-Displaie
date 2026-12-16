"""Banjo Recompiled の生のメモリを読み解く（副作用なし）。番地と形式は SPEC.md「Banjo Recompiled の検証」。

N64 のメモリは 32 ビット単位でバイトが入れ替わってホストに入っている
（N64 の住所 a の 1 バイトは、ホストの a ^ 3）。
"""
from __future__ import annotations

import struct
from dataclasses import replace

import bkdata

RDRAM_SIZE = 0x20000000
KSEG0 = 0x80000000

# level_get の命令 3 ワード（ホストの並び）。RDRAM の先頭 + SIG_OFFSET にある
SIG_OFFSET = 0x321900
SIGNATURE = struct.pack("<3I", 0x3C028038, 0x03E00008, 0x90423301)

ADDR_JIGGY = 0x803832C0       # 13 バイト
ADDR_HONEYCOMB = 0x803832E0   # 3 バイト
ADDR_MUMBO = 0x803832F0       # 16 バイト: Mumbo Token（マジックドクロ）の取得ビット
MUMBO_SIZE = 16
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

# ステージ別のジグソー・ハニカム集計関数（改造版が割り当てを変えるとき、先頭をフックする）
ADDR_JIGGY_LEVEL_TOTAL = 0x803211AC   # jiggyscore_get_level_total(level)
ADDR_JIGGY_IS_COLLECTED = 0x80320FE0  # jiggyscore_isCollected(id)
ADDR_HC_LEVEL_TOTAL = 0x803213F8      # honeycombscore_get_level_total(level)
ADDR_HC_IS_COLLECTED = 0x803212E4     # honeycombscore_isCollected(id)
HOOK_SPAN_ADDR = ADDR_JIGGY_LEVEL_TOTAL
HOOK_SPAN_SIZE = (ADDR_HC_LEVEL_TOTAL + 8) - ADDR_JIGGY_LEVEL_TOTAL  # 0x254 (596 バイト、4 バイト境界)
VANILLA_PROLOGUE = (0x27BDFFD8, 0xAFBF0024)  # addiu $sp, $sp, -40; sw $ra, 0x24($sp)
HOOK_PAGE_SIZE = 0x1000
HOOK_MAX_PAGES = 16
HOOK_MAX_STEPS = 2000
MAX_JIGGY_ID = 104      # jiggyscore は 13 バイト
MAX_HONEYCOMB_ID = 24   # sHoneycombScore は 3 バイト
_STACK_INIT = 0x80FFFF00   # 実 RAM と重ならない仮想スタック（書き込みはサンドボックス内に閉じる）
_SENTINEL_RA = 0x80000004  # 関数の戻り先番兵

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


def decode(
    block: bytes,
    jinjo_retention: bytes | None,
    jiggy_map: dict[int, list[int]] | None = None,
    honeycomb_map: dict[int, list[int]] | None = None,
    limits: object | None = None,
) -> bkdata.GameState | None:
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
                         items, level, jinjo_retention,
                         jiggy_map=jiggy_map, honeycomb_map=honeycomb_map,
                         limits=limits, mumbo_bytes=at(ADDR_MUMBO, MUMBO_SIZE))
    st.source = "recomp"
    # ファイル選択中の level は 13 ではなく 11 のことがある。マップ番号は 0x91 だけを使う
    # （ほかの値は MAP_TO_LEVEL に無いことがあり、入れると数字が消える）
    if struct.unpack(">i", at(ADDR_MAP, 4))[0] == MAP_FILE_SELECT:
        st.current_map = MAP_FILE_SELECT
    else:
        st.current_map = MAP_OUT if level in (0, LEVEL_MENU) else -1
    return st


def emulator_state(st: bkdata.GameState, names: dict[int, str]) -> bkdata.GameState:
    """エミュレーターの確定値に名前と、配置を確認したハブのジンジョーを付ける。"""
    result = replace(st, names=names)
    if " ".join(names.get(6, "").upper().split()) == "WITCHLESS WILDS":
        hub = replace(st.levels[6], hub_jinjos=True)
        result.levels = {**st.levels, 6: hub}
    return result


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


# ---------------------------------------------------------------- 改造版の集計フック解析
class MissingPageError(Exception):
    """フック解析に必要な 4KB ページがまだキャッシュに無い。"""

    def __init__(self, page: int):
        super().__init__(f"missing page {page:#x}")
        self.page = page


def hook_heads(span_n64: bytes) -> tuple[tuple[int, int], tuple[int, int]]:
    """HOOK_SPAN_ADDR から読んだ N64 並びのバイト列 → (ジグソー集計の先頭 2 語, ハニカム集計の先頭 2 語)。"""
    if len(span_n64) < HOOK_SPAN_SIZE:
        return (0, 0), (0, 0)
    jig = struct.unpack_from(">2I", span_n64, 0)
    hc = struct.unpack_from(">2I", span_n64, ADDR_HC_LEVEL_TOTAL - HOOK_SPAN_ADDR)
    return jig, hc


def is_custom_hook(head: tuple[int, int]) -> bool:
    """未初期化ゼロでも元のゲームのプロローグでもないとき True。"""
    return head[0] != 0 and head != VANILLA_PROLOGUE


def _s32(x: int) -> int:
    x &= 0xFFFFFFFF
    return x - 0x100000000 if x & 0x80000000 else x


def _s16(x: int) -> int:
    x &= 0xFFFF
    return x - 0x10000 if x & 0x8000 else x


def _s8(x: int) -> int:
    x &= 0xFF
    return x - 0x100 if x & 0x80 else x


def trace_collectible_ids(
    pages: dict[int, bytes],
    entry: int,
    level: int,
    target_fn: int,
    ram_size: int = 0x800000,
    max_steps: int = HOOK_MAX_STEPS,
    reads: set[int] | None = None,
) -> list[int] | None:
    """フックされた集計関数をサンドボックス実行し、target_fn(id) に渡された ID 一覧を返す。

    pages に無い RAM ページが必要になったら MissingPageError(page) を投げる。
    未対応命令・範囲外参照・ステップ超過などの異常時は None（元のゲームの式へフォールバック）。
    """
    got = run_function(pages, entry, (level,), target_fn, ram_size, max_steps, reads=reads)
    return None if got is None else got[0]


def run_function(
    pages: dict[int, bytes],
    entry: int,
    args: tuple[int, ...],
    target_fn: int | None = None,
    ram_size: int = 0x800000,
    max_steps: int = HOOK_MAX_STEPS,
    overlay: tuple[int, bytes] | None = None,
    seed: dict[int, int] | None = None,
    reads: set[int] | None = None,
) -> tuple[list[int], dict[int, int]] | None:
    """MIPS の関数を 1 回だけサンドボックス実行する。(横取りした ID, 書き込んだバイト) を返す。異常時は None。

    target_fn を指定すると、その呼び出しは実行せず $a0 を控えて $v0 = 1 で戻る。None なら全部実行する。
    overlay は (N64 住所, N64 並びのバイト列) で、pages より先に使う（変わるデータを同じ回の読みに揃える）。
    seed は最初から書き込み済みにするバイト、reads には pages から読んだ住所が入る。
    """
    ram_end = KSEG0 + ram_size
    writes: dict[int, int] = dict(seed or {})
    over_at, over = overlay if overlay is not None else (0, b"")

    def get_byte(va: int) -> int:
        va &= 0xFFFFFFFF
        if va in writes:
            return writes[va]
        if over_at <= va < over_at + len(over):
            return over[va - over_at]
        if not (KSEG0 <= va < ram_end):
            raise ValueError("out of range")
        page = va & ~(HOOK_PAGE_SIZE - 1)
        data = pages.get(page)
        if data is None:
            raise MissingPageError(page)
        off = va - page
        if off >= len(data):
            raise ValueError("short page")
        if reads is not None:
            reads.add(va)
        return data[off]

    def u16(va: int) -> int:
        return (get_byte(va) << 8) | get_byte(va + 1)

    def u32(va: int) -> int:
        return ((get_byte(va) << 24) | (get_byte(va + 1) << 16)
                | (get_byte(va + 2) << 8) | get_byte(va + 3))

    def w8(va: int, val: int) -> None:
        writes[va & 0xFFFFFFFF] = val & 0xFF

    def w16(va: int, val: int) -> None:
        w8(va, val >> 8)
        w8(va + 1, val)

    def w32(va: int, val: int) -> None:
        w8(va, val >> 24)
        w8(va + 1, val >> 16)
        w8(va + 2, val >> 8)
        w8(va + 3, val)

    regs = [0] * 32
    for i, value in enumerate(args[:4]):  # $a0..$a3
        regs[4 + i] = value & 0xFFFFFFFF
    regs[29] = _STACK_INIT        # $sp
    regs[31] = _SENTINEL_RA       # $ra
    hi = lo = 0
    pc = entry
    ids: list[int] = []

    def exec_one(word: int, cur_pc: int) -> tuple[int | None, bool]:
        nonlocal hi, lo
        op = (word >> 26) & 0x3F
        rs = (word >> 21) & 0x1F
        rt = (word >> 16) & 0x1F
        rd = (word >> 11) & 0x1F
        sh = (word >> 6) & 0x1F
        fn = word & 0x3F
        imm = word & 0xFFFF
        simm = _s16(imm)
        next_target: int | None = None
        likely_skip = False

        if word == 0:
            pass
        elif op == 0x00:
            if fn == 0x00:
                regs[rd] = (regs[rt] << sh) & 0xFFFFFFFF
            elif fn == 0x02:
                regs[rd] = (regs[rt] & 0xFFFFFFFF) >> sh
            elif fn == 0x03:
                regs[rd] = (_s32(regs[rt]) >> sh) & 0xFFFFFFFF
            elif fn == 0x04:
                regs[rd] = (regs[rt] << (regs[rs] & 31)) & 0xFFFFFFFF
            elif fn == 0x06:
                regs[rd] = (regs[rt] & 0xFFFFFFFF) >> (regs[rs] & 31)
            elif fn == 0x07:
                regs[rd] = (_s32(regs[rt]) >> (regs[rs] & 31)) & 0xFFFFFFFF
            elif fn == 0x08:
                next_target = regs[rs]
            elif fn == 0x09:
                next_target = regs[rs]
                regs[rd] = (cur_pc + 8) & 0xFFFFFFFF
            elif fn == 0x10:
                regs[rd] = hi
            elif fn == 0x12:
                regs[rd] = lo
            elif fn == 0x18:
                prod = _s32(regs[rs]) * _s32(regs[rt])
                lo, hi = prod & 0xFFFFFFFF, (prod >> 32) & 0xFFFFFFFF
            elif fn == 0x19:
                prod = (regs[rs] & 0xFFFFFFFF) * (regs[rt] & 0xFFFFFFFF)
                lo, hi = prod & 0xFFFFFFFF, (prod >> 32) & 0xFFFFFFFF
            elif fn == 0x1A:
                b = _s32(regs[rt])
                if b == 0:
                    raise ValueError("div0")
                a = _s32(regs[rs])
                q = int(a / b)
                lo, hi = q & 0xFFFFFFFF, (a - q * b) & 0xFFFFFFFF
            elif fn == 0x1B:
                b = regs[rt] & 0xFFFFFFFF
                if b == 0:
                    raise ValueError("divu0")
                a = regs[rs] & 0xFFFFFFFF
                lo, hi = (a // b) & 0xFFFFFFFF, (a % b) & 0xFFFFFFFF
            elif fn in (0x20, 0x21):
                regs[rd] = (regs[rs] + regs[rt]) & 0xFFFFFFFF
            elif fn in (0x22, 0x23):
                regs[rd] = (regs[rs] - regs[rt]) & 0xFFFFFFFF
            elif fn == 0x24:
                regs[rd] = regs[rs] & regs[rt]
            elif fn == 0x25:
                regs[rd] = regs[rs] | regs[rt]
            elif fn == 0x26:
                regs[rd] = regs[rs] ^ regs[rt]
            elif fn == 0x27:
                regs[rd] = (~(regs[rs] | regs[rt])) & 0xFFFFFFFF
            elif fn == 0x2A:
                regs[rd] = 1 if _s32(regs[rs]) < _s32(regs[rt]) else 0
            elif fn == 0x2B:
                regs[rd] = 1 if (regs[rs] & 0xFFFFFFFF) < (regs[rt] & 0xFFFFFFFF) else 0
            else:
                raise ValueError(f"unsupported R-op {fn:#x}")
        elif op == 0x01:
            if rt in (0x00, 0x02):
                cond = _s32(regs[rs]) < 0
            elif rt in (0x01, 0x03):
                cond = _s32(regs[rs]) >= 0
            else:
                raise ValueError(f"unsupported REGIMM {rt:#x}")
            if cond:
                next_target = (cur_pc + 4 + simm * 4) & 0xFFFFFFFF
            elif rt in (0x02, 0x03):
                likely_skip = True
        elif op == 0x02:
            next_target = ((cur_pc + 4) & 0xF0000000) | ((word & 0x3FFFFFF) << 2)
        elif op == 0x03:
            next_target = ((cur_pc + 4) & 0xF0000000) | ((word & 0x3FFFFFF) << 2)
            regs[31] = (cur_pc + 8) & 0xFFFFFFFF
        elif op == 0x04:
            if regs[rs] == regs[rt]:
                next_target = (cur_pc + 4 + simm * 4) & 0xFFFFFFFF
        elif op == 0x05:
            if regs[rs] != regs[rt]:
                next_target = (cur_pc + 4 + simm * 4) & 0xFFFFFFFF
        elif op == 0x06:
            if _s32(regs[rs]) <= 0:
                next_target = (cur_pc + 4 + simm * 4) & 0xFFFFFFFF
        elif op == 0x07:
            if _s32(regs[rs]) > 0:
                next_target = (cur_pc + 4 + simm * 4) & 0xFFFFFFFF
        elif op in (0x08, 0x09):
            regs[rt] = (regs[rs] + simm) & 0xFFFFFFFF
        elif op == 0x0A:
            regs[rt] = 1 if _s32(regs[rs]) < simm else 0
        elif op == 0x0B:
            regs[rt] = 1 if (regs[rs] & 0xFFFFFFFF) < (simm & 0xFFFFFFFF) else 0
        elif op == 0x0C:
            regs[rt] = regs[rs] & imm
        elif op == 0x0D:
            regs[rt] = regs[rs] | imm
        elif op == 0x0E:
            regs[rt] = regs[rs] ^ imm
        elif op == 0x0F:
            regs[rt] = (imm << 16) & 0xFFFFFFFF
        elif op == 0x14:
            if regs[rs] == regs[rt]:
                next_target = (cur_pc + 4 + simm * 4) & 0xFFFFFFFF
            else:
                likely_skip = True
        elif op == 0x15:
            if regs[rs] != regs[rt]:
                next_target = (cur_pc + 4 + simm * 4) & 0xFFFFFFFF
            else:
                likely_skip = True
        elif op == 0x16:
            if _s32(regs[rs]) <= 0:
                next_target = (cur_pc + 4 + simm * 4) & 0xFFFFFFFF
            else:
                likely_skip = True
        elif op == 0x17:
            if _s32(regs[rs]) > 0:
                next_target = (cur_pc + 4 + simm * 4) & 0xFFFFFFFF
            else:
                likely_skip = True
        elif op == 0x20:
            regs[rt] = _s8(get_byte((regs[rs] + simm) & 0xFFFFFFFF)) & 0xFFFFFFFF
        elif op == 0x21:
            regs[rt] = _s16(u16((regs[rs] + simm) & 0xFFFFFFFF)) & 0xFFFFFFFF
        elif op == 0x23:
            regs[rt] = u32((regs[rs] + simm) & 0xFFFFFFFF)
        elif op == 0x24:
            regs[rt] = get_byte((regs[rs] + simm) & 0xFFFFFFFF)
        elif op == 0x25:
            regs[rt] = u16((regs[rs] + simm) & 0xFFFFFFFF)
        elif op == 0x28:
            w8((regs[rs] + simm) & 0xFFFFFFFF, regs[rt])
        elif op == 0x29:
            w16((regs[rs] + simm) & 0xFFFFFFFF, regs[rt])
        elif op == 0x2B:
            w32((regs[rs] + simm) & 0xFFFFFFFF, regs[rt])
        else:
            raise ValueError(f"unsupported op {op:#x}")
        regs[0] = 0
        return next_target, likely_skip

    try:
        for _ in range(max_steps):
            if pc == _SENTINEL_RA:
                return ids, writes
            if pc == target_fn:
                ids.append(_s32(regs[4]))
                regs[2] = 1  # $v0 = 1（取得済みとして次の項目へ進める）
                pc = regs[31]
                continue
            word = u32(pc)
            tgt, lskip = exec_one(word, pc)
            if tgt is not None:
                exec_one(u32(pc + 4), pc + 4)
                pc = tgt
            elif lskip:
                pc = (pc + 8) & 0xFFFFFFFF
            else:
                pc = (pc + 4) & 0xFFFFFFFF
    except ValueError:
        return None
    return None


def resolve_level_map(
    pages: dict[int, bytes],
    entry: int,
    target_fn: int,
    max_id: int,
    ram_size: int = 0x800000,
    reads: set[int] | None = None,
) -> dict[int, list[int]] | None:
    """全ステージ（1..11）の割り当て ID 表を解決する。不足ページがあれば MissingPageError。

    異常時や全ステージ空のときは None（元のゲームの式へフォールバック）。
    """
    out: dict[int, list[int]] = {}
    for lv in bkdata.LEVEL_IDS:
        ids = trace_collectible_ids(pages, entry, lv, target_fn, ram_size=ram_size, reads=reads)
        if ids is None:
            return None
        if any(not (1 <= i <= max_id) for i in ids):
            return None
        out[lv] = list(dict.fromkeys(ids))
    return out if any(out.values()) else None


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
