"""ステージ別の上限と Mumbo Token（マジックドクロ）の割り当てを、ゲームのポーズ画面の関数から読む。

副作用なし（メモリは読み取り元が読んで渡す）。調べた内容は SPEC.md「Mumbo Token（マジックドクロ）の調査」。
ポーズ画面の「ステージの項目」は、項目ごとに f(level, &取得数, &上限) を呼ぶ。その呼び先を
recomp_data のサンドボックスで実行する。取得数がこちらの値と合わない項目は、当てにしない。
"""
from __future__ import annotations

import struct
from dataclasses import dataclass, replace

import bkdata
import recomp_data as rd

PAUSE_ITEM_FN = 0x80311D74
PAUSE_HEAD = 0x27BDFFC8        # 元のゲームの先頭の命令（違う作りの版は、読まない）
CALL_SITES = {"note": 0x80311DA4, "jiggy": 0x80311DFC, "honeycomb": 0x80311E4C}  # 呼び先は jal から取る
TOKEN_JUMP_AT = 0x80311EC8     # 改造版が Mumbo Token の表示へ跳ぶ j
EXTENDED_RAM = 0x80400000
ADDR_TOKEN_IS_COLLECTED = 0x80321544  # mumboscore_get(id)
MAX_TOKEN_ID = 125
TOKEN_SCAN_WORDS = 64          # 跳び先の最初の jal を探す長さ
MAX_LIMIT = 999
RETRY_INTERVAL = 1.0
# 遊ぶと変わる値のある範囲。見張らない（取得ビットと noteScores は、同じ回のまとめ読みを使う）
VARIABLE_DATA = range(0x80383000, rd.BLOCK_ADDR + rd.BLOCK_SIZE)
WATCH_GAP = 64                 # 見張る住所がこれ以下の間なら、1 つの範囲にまとめる
_OUT_GOT = rd._STACK_INIT + 0x40    # 呼び先に書かせる 2 つの置き場（呼び先の枠より上）
_OUT_LIMIT = rd._STACK_INIT + 0x44


@dataclass(frozen=True)
class Limits:
    """読めた上限と割り当て。None の項目は、分からない（出さない）。"""

    jiggy: dict[int, int] | None = None      # {ステージ: 上限}（上限 0 のステージは入れない）
    note: dict[int, int] | None = None
    honeycomb: dict[int, int] | None = None
    tokens: dict[int, list[int]] | None = None  # {ステージ: [番号, ...]}
    token_hook: bool = False                 # Mumbo Token の表示がある版

    @property
    def empty(self) -> bool:
        return self.jiggy is None and self.note is None and self.honeycomb is None and self.tokens is None

    @property
    def complete(self) -> bool:
        return (self.jiggy is not None and self.note is not None and self.honeycomb is not None
                and (self.tokens is not None or not self.token_hook))

    def filled_from(self, other: Limits) -> Limits:
        """自分に無い項目だけを other から足す。"""
        return replace(self, **{k: getattr(other, k) for k in ("jiggy", "note", "honeycomb", "tokens")
                                if getattr(self, k) is None and getattr(other, k) is not None})


def _word(pages: dict[int, bytes], va: int, reads: set[int]) -> int:
    page = va & ~(rd.HOOK_PAGE_SIZE - 1)
    data = pages.get(page)
    if data is None:
        raise rd.MissingPageError(page)
    off = va - page
    if off + 4 > len(data):
        raise ValueError("short page")
    reads.update(range(va, va + 4))
    return struct.unpack_from(">I", data, off)[0]


def _jump_target(word: int) -> int:
    return rd.KSEG0 | ((word & 0x3FFFFFF) << 2)


def _call_pair(pages, entry: int, level: int, overlay, ram_size: int, reads: set[int]) -> tuple[int, int] | None:
    """f(level, &取得数, &上限) を実行して (取得数, 上限)。書かれなければ (-1, -1) のまま。"""
    seed = {a + i: 0xFF for a in (_OUT_GOT, _OUT_LIMIT) for i in range(4)}
    run = rd.run_function(pages, entry, (level, _OUT_GOT, _OUT_LIMIT), ram_size=ram_size,
                          overlay=overlay, seed=seed, reads=reads)
    if run is None:
        return None
    writes = run[1]

    def value(addr: int) -> int:
        return int.from_bytes(bytes(writes[addr + i] for i in range(4)), "big", signed=True)

    return value(_OUT_GOT), value(_OUT_LIMIT)


def _item_limits(pages, entry: int, expected: dict[int, int], overlay, ram_size: int,
                 reads: set[int]) -> dict[int, int] | None:
    """1 項目の全ステージの上限。取得数が 1 ステージでも合わなければ None。"""
    out = {}
    for level in bkdata.LEVEL_IDS:
        pair = _call_pair(pages, entry, level, overlay, ram_size, reads)
        if pair is None:
            return None
        got, limit = pair
        if got != expected[level] or not 0 <= limit <= MAX_LIMIT or not 0 <= got <= limit:
            return None
        if limit:
            out[level] = limit
    return out or None


def _token_map(pages, jump: int, overlay, token_bytes: bytes, ram_size: int,
               reads: set[int]) -> dict[int, list[int]] | None:
    """Mumbo Token の割り当て。跳び先の最初の jal を集計関数とみなす。"""
    entry = 0
    for i in range(TOKEN_SCAN_WORDS):
        word = _word(pages, jump + i * 4, reads)
        if word >> 26 == 3:
            entry = _jump_target(word)
            break
        if word == 0x03E00008:  # jr $ra
            break
    if not entry:
        return None
    table = rd.resolve_level_map(pages, entry, ADDR_TOKEN_IS_COLLECTED, MAX_TOKEN_ID,
                                 ram_size=ram_size, reads=reads)
    if table is None:
        return None
    every = [i for ids in table.values() for i in ids]
    if len(every) != len(set(every)):
        return None
    for level, ids in table.items():  # ゲームの数え方と、こちらの数え方が合うか
        if _call_pair(pages, entry, level, overlay, ram_size, reads) != (
                sum(bkdata.bit_is_set(token_bytes, i) for i in ids), len(ids)):
            return None
    return table


def evaluate(pages: dict[int, bytes], block: bytes, expected: dict[str, dict[int, int]],
             ram_size: int = 0x800000) -> tuple[Limits, list[tuple[int, bytes]]] | None:
    """(読めた上限, 見張る範囲)。この作りの版でないときは None。ページが足りなければ MissingPageError。

    block はまとめ読み（N64 の並び、BLOCK_ADDR から）。expected はこちらで数えた取得数
    {"jiggy" / "note" / "honeycomb": {ステージ: 数}}。
    """
    reads: set[int] = set()
    overlay = (rd.BLOCK_ADDR, block)
    token_at = rd.ADDR_MUMBO - rd.BLOCK_ADDR
    token_bytes = block[token_at:token_at + rd.MUMBO_SIZE]
    try:
        if _word(pages, PAUSE_ITEM_FN, reads) != PAUSE_HEAD:
            return None
        calls = {name: _word(pages, at, reads) for name, at in CALL_SITES.items()}
        items: dict = {}
        if all(word >> 26 == 3 for word in calls.values()):
            for name, word in calls.items():
                items[name] = _item_limits(pages, _jump_target(word), expected[name], overlay, ram_size, reads)
        jump = _word(pages, TOKEN_JUMP_AT, reads)
        hook = jump >> 26 == 2 and EXTENDED_RAM <= _jump_target(jump) < rd.KSEG0 + ram_size
        if hook:
            items["tokens"] = _token_map(pages, _jump_target(jump), overlay, token_bytes, ram_size, reads)
    except ValueError:
        return None
    return Limits(token_hook=hook, **items), _watch_ranges(pages, reads)


def _watch_ranges(pages: dict[int, bytes], reads: set[int]) -> list[tuple[int, bytes]]:
    """読んだ住所（変わるデータを除く）を、4 バイト境界の範囲にまとめ、今の中身を付ける。"""
    spans: list[list[int]] = []
    for word in sorted({a & ~3 for a in reads if a not in VARIABLE_DATA}):
        if (spans and word - spans[-1][1] <= WATCH_GAP
                and word // rd.HOOK_PAGE_SIZE == spans[-1][0] // rd.HOOK_PAGE_SIZE):
            spans[-1][1] = word + 4
        else:
            spans.append([word, word + 4])
    out = []
    for start, end in spans:
        page = start & ~(rd.HOOK_PAGE_SIZE - 1)
        out.append((start, pages[page][start - page:end - page]))
    return out


def expected_counts(state: bkdata.GameState, block: bytes) -> dict[str, dict[int, int]]:
    """照合に使う取得数。オンプは、持っている数ではなく noteScores（block は N64 の並び）。"""
    at = rd.ADDR_NOTES - rd.BLOCK_ADDR
    return {
        "jiggy": {lv: state.levels[lv].jiggy_count for lv in bkdata.LEVEL_IDS},
        "note": {lv: block[at + lv] for lv in bkdata.LEVEL_IDS},
        "honeycomb": {lv: state.levels[lv].honeycomb_count for lv in bkdata.LEVEL_IDS},
    }


class Tracker:
    """読み取り元ごとに 1 つ持つ。2 回続けて同じ結果になったら採用し、見張りが変わるまで固定する。

    使い方: 毎回 step()（ページが足りなければ MissingPageError。read して pages に入れる）。
    watch の範囲を読み直して check() に渡す。adopted が採用した上限（無ければ None）。
    """

    def __init__(self):
        self.reset()

    def reset(self):
        self.adopted: Limits | None = None
        self.watch: list[tuple[int, bytes]] = []
        self.pages: dict[int, bytes] = {}
        self._candidate: tuple[Limits, list[tuple[int, bytes]]] | None = None
        self._previous: bkdata.GameState | None = None
        self._next_try = 0.0

    def step(self, state: bkdata.GameState | None, block: bytes, ram_size: int, now: float) -> None:
        """state は上限を付ける前の今回の読み、block はその元になったまとめ読み（ホストの並び）。"""
        previous, self._previous = self._previous, state
        if self.adopted is not None and self.adopted.complete:
            return
        # ファイル選択中・ゲーム外・2 回続けて同じ値になっていない間は、照合しない
        if state is None or state != previous or state.current_map in (rd.MAP_FILE_SELECT, rd.MAP_OUT):
            return
        if now < self._next_try:
            return
        data = rd.unswap(block)
        result = evaluate(self.pages, data, expected_counts(state, data), ram_size)
        self.pages = {}  # 次の照合は、読み直したページで行う
        if result is None or result[0].empty:
            self._candidate = None
            self._next_try = now + RETRY_INTERVAL
            return
        if result != self._candidate:
            self._candidate = result
            return
        self._candidate = None
        limits, watch = result
        if self.adopted is not None:  # 前に読めた項目は固定したまま、足りない分だけ足す
            limits = self.adopted.filled_from(limits)
            watch = self.watch + [w for w in watch if w not in self.watch]
        self.adopted, self.watch = limits, watch
        if not limits.complete:
            self._next_try = now + RETRY_INTERVAL

    def give_up(self, now: float):
        """ページが読めない・多すぎる。今の照合をやめて、あとでやり直す。"""
        self.pages = {}
        self._candidate = None
        self._next_try = now + RETRY_INTERVAL

    def check(self, addr: int, data: bytes) -> bool:
        """見張りの 1 範囲を読み直した結果。変わっていたら全部捨てて False。

        後から足した範囲は、同じ先頭で長さが違うことがあるので、同じ長さのものと比べる。
        """
        if any(start == addr and len(old) == len(data) and old != data for start, old in self.watch):
            self.reset()
            return False
        return True
