import json
import os
import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import bkdata as b  # noqa: E402

# セーブとの突き合わせ用: 環境変数 BK_GAME_DIR（Lighthouse のフォルダ）。無ければ該当テストは飛ばす
SAVE_DIR = pathlib.Path(os.environ.get("BK_GAME_DIR", "")) / "saves" / "~romhacks"


def set_bit(buf: bytearray, n: int) -> None:
    buf[(n - 1) // 8] |= 1 << (n & 7)


def test_bit_quirk_uses_n_and_7():
    buf = bytearray(13)
    set_bit(buf, 8)  # バイト0 のビット0
    assert buf[0] == 0x01
    assert b.bit_is_set(bytes(buf), 8)
    assert not b.bit_is_set(bytes(buf), 1)  # ID1 はバイト0 のビット1
    set_bit(buf, 1)
    assert buf[0] == 0x03


def test_bit_out_of_range():
    assert not b.bit_is_set(b"\xff", 0)
    assert not b.bit_is_set(b"\xff", 9)


def test_jiggy_ranges_cover_1_to_100():
    ids = [i for lv in range(1, 11) for i in b.jiggy_ids(lv)]
    assert ids == list(range(1, 101))
    assert b.jiggy_ids(11) == []


def test_honeycomb_ranges_cover_1_to_24_without_overlap():
    ids = [i for lv in b.LEVEL_IDS for i in b.honeycomb_ids(lv)]
    assert sorted(ids) == list(range(1, 25))
    assert b.honeycomb_ids(6) == []
    assert b.honeycomb_ids(11) == [19, 20, 21, 22, 23, 24]
    assert b.honeycomb_ids(7) == [11, 12]


@pytest.mark.parametrize("source", ["pj64", "retroarch", "lighthouse", "recomp"])
def test_auto_hub_jinjos(source):
    memo = b.JinjoMemo()

    def read(level, bits, key="hack", map_id=-1):
        items = [0] * b.ITEM_COUNT
        items[b.ITEM_JINJOS] = bits
        st = b.from_raw(bytes(13), bytes(3), bytes(14), items, level, None)
        st.source, st.current_map = source, map_id
        return memo.apply(st, key).levels[6]

    assert not read(1, 31).show_jinjos
    assert not read(11, 31).show_jinjos
    assert not read(6, 31, map_id=b.MAP_FILE_SELECT).show_jinjos
    assert not read(6, 0x20).show_jinjos
    hub = read(6, 4)
    assert hub.show_jinjos and hub.jinjos == [False, False, True, False, False]
    assert read(1, 31).jinjos == hub.jinjos
    assert read(6, 0).jinjos == [False] * 5
    assert read(1, 0).show_jinjos
    assert not read(6, 0, key="other").show_jinjos


def test_jinjo_bits():
    assert b.jinjo_bits_to_list(0b00101) == [True, False, True, False, False]


def _encode(state: b.GameState):
    jig = bytearray(13)
    hc = bytearray(3)
    notes = bytearray(14)
    ret = bytearray(14)
    for lv, st in state.levels.items():
        for got, i in zip(st.jiggies, b.jiggy_ids(lv)):
            if got:
                set_bit(jig, i)
        for got, i in zip(st.honeycombs, b.honeycomb_ids(lv)):
            if got:
                set_bit(hc, i)
        if st.notes is not None:
            notes[lv] = st.notes
        if st.jinjos is not None:
            ret[lv] = sum(1 << k for k, v in enumerate(st.jinjos) if v)
    return bytes(jig), bytes(hc), bytes(notes), bytes(ret)


def test_raw_roundtrip_matches_save_json():
    files = sorted(SAVE_DIR.glob("*/file*.json")) if os.environ.get("BK_GAME_DIR") else []
    if not files:
        pytest.skip("BK_GAME_DIR が未設定、またはセーブが無い")
    for f in files:
        js = b.from_save_json(json.loads(f.read_text(encoding="utf-8")))
        jig, hc, notes, ret = _encode(js)
        raw = b.from_raw(jig, hc, notes, [0] * b.ITEM_COUNT, 0, ret)
        for lv in b.LEVEL_IDS:
            a, c = js.levels[lv], raw.levels[lv]
            assert a.jiggies == c.jiggies, (f, lv)
            assert a.honeycombs == c.honeycombs, (f, lv)
            assert (a.notes or 0) == (c.notes or 0), (f, lv)
            if a.jinjos is not None:
                assert a.jinjos == c.jinjos, (f, lv)


def test_current_level_items_override():
    items = [0] * b.ITEM_COUNT
    items[b.ITEM_NOTE] = 57
    items[b.ITEM_JINJOS] = 0b10010
    st = b.from_raw(bytes(13), bytes(3), bytes(14), items, 2, None)
    assert st.levels[2].notes == 57
    assert st.levels[2].jinjos == [False, True, False, False, True]
    assert st.levels[3].jinjos is None  # 保持データ無し・今いないステージは不明


def test_current_level_shows_held_notes_total_keeps_best():
    """ステージを出て入り直すと持っている音符は戻る。行は持っている数、合計は最高記録のまま。"""
    scores = bytearray(14)
    scores[1], scores[2] = 29, 5
    items = [0] * b.ITEM_COUNT
    items[b.ITEM_NOTE] = 15
    st = b.from_raw(bytes(13), bytes(3), bytes(scores), items, 1, None)
    assert st.levels[1].notes == 15 and st.levels[2].notes == 5
    assert st.totals([1, 2])[1] == 34 and st.note_total == 34

    items[b.ITEM_NOTE] = 0  # 入り直した直後。最高記録があるステージは、取ったことがある扱いのまま
    st = b.from_raw(bytes(13), bytes(3), bytes(scores), items, 1, None)
    assert st.levels[1].notes == 0 and st.totals([1, 2])[1] == 34
    assert b.has_progress(st.levels[1])


def test_lair_notes_only_when_the_game_has_them():
    """砦の位置に音符を置く改造版がある。元のゲームでは行に音符を出さない。"""
    assert b.from_raw(bytes(13), bytes(3), bytes(14), [0] * b.ITEM_COUNT, 6, None).levels[6].notes is None
    scores = bytearray(14)
    scores[6] = 10
    st = b.from_raw(bytes(13), bytes(3), bytes(scores), [0] * b.ITEM_COUNT, 1, None)
    assert st.levels[6].notes == 10 and st.levels[6].jinjos is None and st.note_total == 10
    items = [0] * b.ITEM_COUNT
    items[b.ITEM_NOTE] = 3  # 入り直して持っているのは 3、最高記録は 10
    st = b.from_raw(bytes(13), bytes(3), bytes(scores), items, 6, None)
    assert st.levels[6].notes == 3 and st.note_total == 10
    st = b.from_raw(bytes(13), bytes(3), bytes(14), items, 6, None)  # 記録が無ければ、持ち物の値は信じない
    assert st.levels[6].notes is None and st.note_total == 0
    assert st.levels[11].notes is None


def _empty_state():
    return b.from_raw(bytes(13), bytes(3), bytes(14), [0] * b.ITEM_COUNT, 0, None)


def test_visible_all_without_hack():
    order = [1, 2, 3, 6, 11]
    assert b.visible_levels(order, None, _empty_state(), set(), set()) == order


def test_visible_hack_used_progress_and_overrides():
    st = _empty_state()
    st.levels[8].jiggies[3] = True       # 使っていないステージでも、取っていれば出す
    st.hack_named.add(11)                # 改造版が名前を付けたステージは出す
    st.names[11] = "LOST WOODS"
    order = [1, 2, 3, 8, 6, 11]
    assert b.visible_levels(order, {1, 2}, st, set(), set()) == [1, 2, 8, 11]
    assert b.visible_levels(order, {1, 2}, st, {3}, {2, 8}) == [1, 3, 11]


def test_totals_jiggies_all_others_visible_only():
    st = _empty_state()
    st.levels[1].jiggies[0] = True
    st.levels[3].jiggies[0] = True       # 隠したステージのジグソーも合計に入る
    st.levels[3].notes = 40
    st.levels[3].honeycombs[0] = True
    assert st.totals([1]) == (2, 0, 0)
    assert st.totals([1, 3]) == (2, 40, 1)


def test_honeycomb_max_uses_hack_values():
    st = _empty_state()
    assert st.honeycomb_max(1) == 2 and st.honeycomb_max(11) == 6
    st.honeycombs_per_world = 3
    assert st.honeycomb_max(1) == 3 and st.honeycomb_max(11) == 6
    assert st.jiggy_max() == 10
    st.jiggies_per_world = 5
    assert st.jiggy_max() == 5


def test_unused_name_hides_even_with_progress():
    st = _empty_state()
    st.levels[8].jiggies[3] = True
    st.names.update({1: "CASCADE CLIFFS", 7: "UNUSED", 8: " unused "})
    st.hack_named.update({1, 7, 8})
    order = [1, 7, 8]
    assert b.visible_levels(order, {1, 7}, st, set(), set()) == [1]
    assert b.visible_levels(order, {1, 7}, st, {8}, set()) == [1, 8]  # 手動で出せる


def test_jinjo_memo_keeps_after_leaving_stage():
    def mk(level, item, ret=None):
        ret_b = bytes(ret) if ret is not None else None
        return b.from_raw(bytes(13), bytes(3), bytes(14), [0] * 0x2C if item is None else
                          [item if i == b.ITEM_JINJOS else 0 for i in range(0x2C)], level, ret_b)

    memo = b.JinjoMemo()
    st = memo.apply(mk(1, 0b10101), "k")
    assert st.levels[1].jinjos == [True, False, True, False, True]
    # ステージを出ると 0 に戻る → 覚えが残る
    st = memo.apply(mk(6, 0, [0] * 12), "k")
    assert st.levels[1].jinjos == [True, False, True, False, True]
    # 不明（None）でも、覚えがあれば出す
    st = memo.apply(mk(6, 0), "k")
    assert st.levels[1].jinjos == [True, False, True, False, True]
    # 別の鍵（改造版・読み取り元）では捨てる
    st = memo.apply(mk(6, 0, [0] * 12), "other")
    assert st.levels[1].jinjos == [False] * 5


def test_jinjo_memo_reset_on_reenter():
    def mk(level, item, ret=None):
        return b.from_raw(bytes(13), bytes(3), bytes(14),
                          [item if i == b.ITEM_JINJOS else 0 for i in range(0x2C)], level,
                          bytes(ret) if ret is not None else None)

    memo = b.JinjoMemo()
    memo.apply(mk(1, 0b00111), "k")
    st = memo.apply(mk(6, 0, [0] * 12), "k")
    assert st.levels[1].jinjos == [True, True, True, False, False]
    # 入り直す: ゲームは 0 から。覚えは捨てる
    st = memo.apply(mk(1, 0, [0] * 12), "k")
    assert st.levels[1].jinjos == [False] * 5
    # オートセーブ系: 入り直しても本物の値が残っていれば、そのまま出る
    memo.apply(mk(6, 0, [0] * 12), "k")
    st = memo.apply(mk(1, 0b00111, [0b00111] + [0] * 11), "k")
    assert st.levels[1].jinjos == [True, True, True, False, False]


def test_jinjo_memo_complete_stage_stays_full():
    def mk(level, item, jig=bytes(13)):
        return b.from_raw(jig, bytes(3), bytes(14),
                          [item if i == b.ITEM_JINJOS else 0 for i in range(0x2C)], level, bytes(12))

    memo = b.JinjoMemo()
    memo.apply(mk(1, 0b11111), "k")           # 5色そろえた
    memo.apply(mk(6, 0), "k")
    st = memo.apply(mk(1, 0), "k")            # 入り直して即出る: そろったまま
    assert st.levels[1].jinjos == [True] * 5
    st = memo.apply(mk(6, 0), "k")
    assert st.levels[1].jinjos == [True] * 5
    # ジグソー 10 個そろいの MM は、覚えが無くても全部そろい
    full = bytes([0xFF, 0x06]) + bytes(11)
    st = b.JinjoMemo().apply(mk(6, 0, full), "x")
    assert st.levels[1].jiggy_count == 10 and st.levels[1].jinjos == [True] * 5


@pytest.mark.parametrize("collected", [0b00001, 0b11111])
def test_jinjo_memo_uses_rewound_colors_in_same_stage(collected):
    def snapshot(level, bits):
        items = [0] * b.ITEM_COUNT
        items[b.ITEM_JINJOS] = bits
        state = b.from_raw(bytes(13), bytes(3), bytes(14), items, level, bytes(12))
        state.source = "pj64"
        state.limits_unknown = True
        return state

    memo = b.JinjoMemo()
    memo.apply(snapshot(1, collected), "pj64:")
    assert memo.apply(snapshot(1, 0), "pj64:").levels[1].jinjos == [False] * 5
    assert memo.apply(snapshot(6, 0), "pj64:").levels[1].jinjos == [False] * 5


def test_jinjo_memo_resets_when_vanilla_sources_share_hack_key():
    lighthouse = _empty_state()
    lighthouse.source = "lighthouse"
    lighthouse.levels[1].jinjos = b.jinjo_bits_to_list(1)
    recomp = _empty_state()
    recomp.source = "recomp"
    recomp.levels[1].jinjos = [False] * 5

    memo = b.JinjoMemo()
    for state in (lighthouse, recomp):
        key = b.hack_key(state.source, "", "")
        assert key == ""
        memo.apply(state, key)
    assert recomp.levels[1].jinjos == [False] * 5


def test_jinjo_memo_forgets_after_loading_other_data_from_file_select():
    """ファイル選択を通って別のデータ（別のファイル・古いセーブ）を読んだら、覚えを捨てる。

    ジグソーが減らないロードでも、前のデータのジンジョーの色を出さない（2026-12-10 仮想プレイで発見）。
    同じデータに戻っただけ（セーブして終了 → 同じファイル）なら、覚えは残す。
    """
    def mk(level, item, jig=bytes(13), map_=-1):
        st = b.from_raw(jig, bytes(3), bytes(14),
                        [item if i == b.ITEM_JINJOS else 0 for i in range(0x2C)], level, None)
        st.current_map = map_
        return st

    jig_a = bytes([0b00000110]) + bytes(12)   # MM 2 個
    jig_b = bytes([0b00000110, 0, 0b00000100]) + bytes(10)  # MM 2 個 + 別のステージ 1 個（減らない）
    memo = b.JinjoMemo()
    memo.apply(mk(1, 0b00101, jig_a), "k")
    st = memo.apply(mk(6, 0, jig_a), "k")
    assert st.levels[1].jinjos == [True, False, True, False, False]
    # 同じデータへ戻る: 覚えは残る
    memo.apply(mk(11, 0, jig_a, map_=b.MAP_FILE_SELECT), "k")
    st = memo.apply(mk(6, 0, jig_a), "k")
    assert st.levels[1].jinjos == [True, False, True, False, False]
    # 別のデータを読む（ジグソーは減っていない）: 捨てる
    memo.apply(mk(11, 0, jig_a, map_=b.MAP_FILE_SELECT), "k")
    st = memo.apply(mk(6, 0, jig_b), "k")
    assert st.levels[1].jinjos is None


def test_jinjo_memo_does_not_change_the_readers_state():
    """Recompiled / Project64 は、値が変わらない間は同じ GameState を返す。
    覚えで書き換えた色を、次の周期でゲームの値と取り違えない（2026-12-10 仮想プレイで発見）。"""
    def mk(level, item, notes=0):
        items = [0] * 0x2C
        items[b.ITEM_JINJOS], items[b.ITEM_NOTE] = item, notes
        return b.from_raw(bytes(13), bytes(3), bytes(14), items, level, None)

    memo = b.JinjoMemo()
    memo.apply(mk(2, 0b11111), "k")      # 5 色そろえた
    memo.apply(mk(6, 0), "k")
    cached = mk(2, 0)                     # 入り直し。読み取り元は同じ物を 2 回返す
    assert memo.apply(cached, "k").levels[2].jinjos == [True] * 5
    assert cached.levels[2].jinjos == [False] * 5  # 渡した物は書き換えない
    assert memo.apply(cached, "k").levels[2].jinjos == [True] * 5
    # オンプを取って値が変わっても、そろったまま
    assert memo.apply(mk(2, 0, notes=3), "k").levels[2].jinjos == [True] * 5
