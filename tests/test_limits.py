"""limits.py（ステージ別の上限と Mumbo Token）の試験。命令の列は、この試験のために自分で組んだ小さいもの。"""
import pathlib
import struct
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import bkdata as b  # noqa: E402
import limits as lm  # noqa: E402
import recomp_data as r  # noqa: E402

ZERO, V0, A0, A1, A2, T0, T1, T2, S0, S1, S2, SP, RA = 0, 2, 4, 5, 6, 8, 9, 10, 16, 17, 18, 29, 31
NOTE_FN, JIGGY_FN, HONEY_FN = 0x80400100, 0x80400200, 0x80400300
WRAPPER, AGG, TABLE = 0x80400400, 0x80400500, 0x80401000


def op(code, rs, rt, imm):
    return (code << 26) | (rs << 21) | (rt << 16) | (imm & 0xFFFF)


def reg(rs, rt, rd, fn, sh=0):
    return (rs << 21) | (rt << 16) | (rd << 11) | (sh << 6) | fn


def li(rt, value):
    return op(9, ZERO, rt, value)


def sw(rt, off, base):
    return op(0x2B, base, rt, off)


def lw(rt, off, base):
    return op(0x23, base, rt, off)


def jal(target):
    return 0x0C000000 | ((target >> 2) & 0x3FFFFFF)


def j(target):
    return 0x08000000 | ((target >> 2) & 0x3FFFFFF)


JR_RA = reg(RA, 0, 0, 8)
NOP = 0


def constant_fn(limit, zero_at_3=False, got=0):
    """f(level, &got, &limit): got と limit を定数で書く。zero_at_3 なら 3 番だけ上限 0。"""
    return [li(T0, 3), li(T1, limit),
            op(5, A0, T0, 2), NOP,               # bne a0, 3 → 次の次
            li(T1, 0) if zero_at_3 else NOP,
            sw(T1, 0, A2), li(T2, got), JR_RA, sw(T2, 0, A1)]


def note_fn(limit, write_limit=True):
    """オンプ: 取得数は noteScores[level]（本物と同じ番地）。"""
    return [op(0x0F, 0, T0, 0x8038), reg(T0, A0, T0, 0x21), op(0x24, T0, T1, 0x5FF0),
            sw(T1, 0, A1), li(T2, limit), JR_RA, sw(T2, 0, A2) if write_limit else NOP]


IS_COLLECTED = [  # mumboscore_get(id): byte[(id-1)//8] >> (id & 7) & 1
    op(9, A0, T0, -1), reg(0, T0, T0, 2, 3), op(0x0F, 0, T1, 0x8038), reg(T1, T0, T1, 0x21),
    op(0x24, T1, T1, 0x32F0), op(0x0C, A0, T2, 7), reg(T2, T1, T1, 6), JR_RA, op(0x0C, T1, V0, 1),
]

AGGREGATE = [  # f(level, &got, &total): TABLE + level*8 の u16 x 4（0 で終わり）を数える
    op(9, SP, SP, -32), sw(RA, 28, SP), sw(S0, 24, SP), sw(S1, 20, SP), sw(S2, 16, SP),
    reg(A1, 0, S1, 0x25), reg(A2, 0, S2, 0x25), sw(ZERO, 0, S1), sw(ZERO, 0, S2),
    op(0x0F, 0, S0, 0x8040), op(0x0D, S0, S0, 0x1000), reg(0, A0, T0, 0, 3), reg(S0, T0, S0, 0x21),
    op(0x25, S0, A0, 0),                          # loop: lhu a0, 0(s0)
    op(4, A0, ZERO, 11), op(9, S0, S0, 2),        # beq a0, zero, done
    jal(lm.ADDR_TOKEN_IS_COLLECTED), NOP,
    lw(T0, 0, S1), reg(T0, V0, T0, 0x21), sw(T0, 0, S1),
    lw(T0, 0, S2), op(9, T0, T0, 1), sw(T0, 0, S2),
    op(4, ZERO, ZERO, -12), NOP,
    lw(RA, 28, SP), lw(S0, 24, SP), lw(S1, 20, SP), lw(S2, 16, SP), JR_RA, op(9, SP, SP, 32),
]

TOKENS = {1: [1, 2, 9], 2: [8, 10], 4: [21, 22, 125]}


def build(note=None, jiggy=None, honey=None, tokens=TOKENS, head=lm.PAUSE_HEAD, note_site=None):
    """N64 並びの 8MB。"""
    ram = bytearray(0x800000)

    def put(va, words):
        struct.pack_into(f">{len(words)}I", ram, va - r.KSEG0, *words)

    put(lm.PAUSE_ITEM_FN, [head])
    put(lm.CALL_SITES["note"], [jal(NOTE_FN) if note_site is None else note_site])
    put(lm.CALL_SITES["jiggy"], [jal(JIGGY_FN)])
    put(lm.CALL_SITES["honeycomb"], [jal(HONEY_FN)])
    put(NOTE_FN, note or note_fn(125))
    put(JIGGY_FN, jiggy or constant_fn(10, zero_at_3=True))
    put(HONEY_FN, honey or constant_fn(2))
    if tokens is None:
        put(lm.TOKEN_JUMP_AT, [JR_RA])
    else:
        put(lm.TOKEN_JUMP_AT, [j(WRAPPER)])
        put(WRAPPER, [op(9, SP, SP, -32), jal(AGG), NOP, JR_RA, NOP])
        put(AGG, AGGREGATE)
        put(lm.ADDR_TOKEN_IS_COLLECTED, IS_COLLECTED)
        for level, ids in tokens.items():
            row = (list(ids) + [0] * 4)[:4]
            struct.pack_into(">4H", ram, TABLE - r.KSEG0 + level * 8, *row)
    return ram


def block_of(ram, notes=None, token_ids=(), jiggy_ids=()):
    """まとめ読み（N64 の並び）。ram にも同じ値を書く。"""
    for level, n in (notes or {}).items():
        ram[r.ADDR_NOTES - r.KSEG0 + level] = n
    for base, ids in ((r.ADDR_MUMBO, token_ids), (r.ADDR_JIGGY, jiggy_ids)):
        for i in ids:
            ram[base - r.KSEG0 + (i - 1) // 8] |= 1 << (i & 7)
    return bytes(ram[r.BLOCK_ADDR - r.KSEG0:r.BLOCK_ADDR - r.KSEG0 + r.BLOCK_SIZE])


def serve(pages, ram, run):
    while True:
        try:
            return run()
        except r.MissingPageError as need:
            off = need.page - r.KSEG0
            pages[need.page] = bytes(ram[off:off + r.HOOK_PAGE_SIZE])


def evaluate(ram, block):
    state = r.decode(r.unswap(block), None)
    pages = {}
    return serve(pages, ram, lambda: lm.evaluate(pages, block, lm.expected_counts(state, block)))


@pytest.mark.parametrize("note", [125, 100, 20])
def test_limits_from_callees(note):
    ram = build(note=note_fn(note))
    got, watch = evaluate(ram, block_of(ram, notes={1: 7}))
    assert got.note == {lv: note for lv in range(1, 12)}
    assert got.jiggy == {lv: 10 for lv in range(1, 12) if lv != 3}  # 上限 0 のステージは入れない
    assert got.honeycomb == {lv: 2 for lv in range(1, 12)}
    assert got.complete and watch
    assert all(a not in lm.VARIABLE_DATA for a, _ in watch)


def test_count_mismatch_drops_only_that_item():
    ram = build()
    got, _ = evaluate(ram, block_of(ram, jiggy_ids=(1,)))  # こちらは 1 個、呼び先は 0 個
    assert got.jiggy is None and got.note is not None and got.honeycomb is not None
    assert not got.complete


def test_note_over_limit_or_bad_limit_drops_item():
    ram = build(note=note_fn(20))
    assert evaluate(ram, block_of(ram, notes={2: 21}))[0].note is None
    ram = build(note=note_fn(1000))
    assert evaluate(ram, block_of(ram))[0].note is None
    ram = build(note=note_fn(125, write_limit=False))
    assert evaluate(ram, block_of(ram))[0].note is None


def test_call_site_not_jal_gives_no_limits():
    ram = build(note_site=NOP)
    got, _ = evaluate(ram, block_of(ram))
    assert got.jiggy is None and got.note is None and got.honeycomb is None
    assert got.tokens is not None  # ドクロの表示は別


def test_other_pause_function_is_not_read():
    ram = build(head=0x27BDFFE0)
    assert evaluate(ram, block_of(ram)) is None


def test_token_map_and_duplicates():
    ram = build()
    got, _ = evaluate(ram, block_of(ram, token_ids=(1, 9, 125)))
    assert got.tokens[1] == [1, 2, 9] and got.tokens[2] == [8, 10] and got.tokens[4] == [21, 22, 125]
    assert got.tokens[3] == [] and got.token_hook
    state = r.decode(r.unswap(block_of(ram)), None, limits=got)
    assert state.levels[1].tokens == [True, False, True] and state.levels[4].tokens == [False, False, True]

    dup = build(tokens={1: [1, 2], 2: [2, 3]})  # ステージ間で重複
    got, _ = evaluate(dup, block_of(dup))
    assert got.tokens is None and got.note is not None
    assert build(tokens=None) and evaluate(build(tokens=None), block_of(build(tokens=None)))[0].token_hook is False


# ---------------------------------------------------------------- 2 回読み・見張り
class Game:
    def __init__(self, ram):
        self.ram = ram
        self.tracker = lm.Tracker()
        self.now = 0.0
        self.runs = 0

    def poll(self, **kw):
        block = block_of(self.ram, **kw)
        state = r.decode(r.unswap(block), None)
        for addr, old in list(self.tracker.watch):
            self.tracker.check(addr, bytes(self.ram[addr - r.KSEG0:addr - r.KSEG0 + len(old)]))
        serve(self.tracker.pages, self.ram,
              lambda: self.tracker.step(state, r.unswap(block), 0x800000, self.now))
        return self.tracker.adopted


def in_level(ram):
    ram[r.ADDR_LEVEL - r.KSEG0] = 1
    return Game(ram)


def test_tracker_adopts_after_two_reads_and_reread_on_code_change():
    game = in_level(build())
    assert game.poll() is None  # 1 回目の読み（まだ 2 回続いていない）
    assert game.poll() is None  # 照合 1 回目
    assert game.poll().note[1] == 125
    assert game.poll().note[1] == 125
    struct.pack_into(">I", game.ram, NOTE_FN - r.KSEG0 + 16, li(T2, 100))  # 起動後の書き換え
    assert game.poll() is None
    for _ in range(3):
        got = game.poll()
    assert got.note[1] == 100


def test_tracker_skips_file_select_and_menu():
    ram = build()
    game = in_level(ram)
    struct.pack_into(">i", ram, r.ADDR_MAP - r.KSEG0, r.MAP_FILE_SELECT)
    for _ in range(5):
        assert game.poll() is None
    struct.pack_into(">i", ram, r.ADDR_MAP - r.KSEG0, 0)
    ram[r.ADDR_LEVEL - r.KSEG0] = 0
    for _ in range(5):
        assert game.poll() is None


def test_tracker_retries_after_one_second():
    game = in_level(build(head=0))
    for _ in range(3):
        assert game.poll() is None
    struct.pack_into(">I", game.ram, lm.PAUSE_ITEM_FN - r.KSEG0, lm.PAUSE_HEAD)
    for _ in range(3):
        assert game.poll() is None  # 1 秒たつまで読まない
    game.now = 1.0
    game.poll()
    assert game.poll() is not None


def test_tracker_fills_missing_item_later_and_keeps_the_rest():
    game = in_level(build())
    for _ in range(3):
        got = game.poll(jiggy_ids=(1,))
    assert got.jiggy is None and got.note is not None
    game.ram[r.ADDR_JIGGY - r.KSEG0] = 0
    game.now = 2.0
    for _ in range(3):
        got = game.poll()
    assert got.jiggy[1] == 10 and got.note[1] == 125


# ---------------------------------------------------------------- データへの反映
def test_from_raw_drops_limit_below_current_count():
    lim = lm.Limits(jiggy={1: 1}, note={1: 20}, honeycomb={1: 2})
    jig = bytes([0b0110]) + bytes(12)  # ID 1, 2
    st = b.from_raw(jig, bytes(3), bytes([0, 30] + [0] * 12), [0] * b.ITEM_COUNT, 0, None, limits=lim)
    assert st.levels[1].jiggy_limit is None and st.levels[1].note_limit is None
    assert st.levels[1].honeycomb_limit == 2


def test_stage_limit_labels_and_jinjo_memo_unchanged():
    lim = lm.Limits(jiggy={1: 2}, note={1: 125})
    jig = bytes([0b0110]) + bytes(12)
    st = b.from_raw(jig, bytes(3), bytes(14), [0] * b.ITEM_COUNT, 0, None, limits=lim)
    st.source, st.limits_unknown = "pj64", True
    assert st.jiggy_label(2, st.levels[1].jiggy_limit) == ("2", True)
    assert st.note_label(125, 125) == ("125", True)
    assert st.note_label(5, None) == ("5", False)
    out = b.JinjoMemo().apply(st, "x")
    assert out.levels[1].jinjos is None  # 上限が分からない版では、ジグソー全部でもジンジョー全部にしない


def _full_clear() -> b.GameState:
    """無改造の全部そろい（ジグソー 100・オンプ 900・ハニカム 24）。"""
    levels = {}
    for lv in b.LEVEL_IDS:
        notes = None if lv in (6, 11) else 100
        combs = {6: 0, 11: 6}.get(lv, 2)
        levels[lv] = b.LevelState(level=lv, jiggies=[True] * 10 if lv <= 10 else [], notes=notes,
                                  honeycombs=[True] * combs)
    return b.GameState(levels=levels)


def test_totals_turn_complete_only_when_every_stage_is():
    st = _full_clear()
    rows = list(b.LEVEL_IDS)
    assert st.totals(rows) == (100, 900, 24) and st.totals_full(rows) == (True, True, True)
    st.levels[1].jiggies[0] = False
    st.levels[2].notes = 99
    st.levels[3].honeycombs[0] = False
    assert st.totals_full(rows) == (False, False, False)


def test_totals_stay_white_when_limits_are_unknown_or_zero():
    st = _full_clear()
    rows = list(b.LEVEL_IDS)
    st.limits_unknown = True
    assert st.totals_full(rows) == (False, False, False)
    st.limits_unknown = False
    for ls in st.levels.values():
        ls.jiggy_limit, ls.note_limit, ls.honeycomb_limit = 0, 0, 0
    assert st.totals_full(rows) == (False, False, False)
    assert st.jiggy_label(0, 0) == ("0", False) and st.note_label(0, 0) == ("0", False)


def test_token_total_counts_shown_stages_and_turns_complete():
    st = _full_clear()
    assert st.token_total(list(b.LEVEL_IDS)) is None
    for lv in (1, 2):
        st.levels[lv].token_ids = [lv * 2 - 1, lv * 2]
        st.levels[lv].tokens = [True, True]
    assert st.token_total([1, 2, 3]) == (4, True)
    st.levels[2].tokens = [True, False]
    assert st.token_total([1, 2]) == (3, False) and st.token_total([1]) == (2, True)


def test_watch_with_same_start_and_different_length_does_not_reset():
    tracker = lm.Tracker()
    tracker.watch = [(0x80311D74, b"abcd"), (0x80311D74, b"abcdefgh")]
    assert tracker.check(0x80311D74, b"abcd") and tracker.check(0x80311D74, b"abcdefgh")
    assert not tracker.check(0x80311D74, b"abcX")
    assert tracker.watch == []
