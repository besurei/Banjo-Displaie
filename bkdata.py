"""バンカズの取得状況を、生のバイト列やセーブ JSON から読み解く（副作用なし）。

ビットの並びは BK decomp / Lighthouse と同じ:
  ジグソー・ハニカムの ID n は、バイト (n-1)//8 の ビット (n & 7)。
  （ (n-1)&7 ではない。元のゲームの癖をそのまま再現する）
"""
from __future__ import annotations

import copy
from collections.abc import Callable
from dataclasses import dataclass, field

# level_e（ステージ番号）。ジグソーは 1..10 に 10 個ずつ割り当てられる。
LEVEL_IDS = list(range(1, 12))  # 1..10 + 11(SM: ハニカムのみ)
LEVEL_KEYS = {
    1: "MM", 2: "TTC", 3: "CC", 4: "BGS", 5: "FP", 6: "LAIR",
    7: "GV", 8: "CCW", 9: "RBB", 10: "MMM", 11: "SM",
}
KEY_TO_LEVEL = {v: k for k, v in LEVEL_KEYS.items()}

# ITEM_12_JINJOS のビット（Lighthouse の jinjoBitFromActor と同じ）
JINJO_COLORS = ["blue", "green", "orange", "pink", "yellow"]

ITEM_NOTE = 0x0C
ITEM_JINJOS = 0x12
ITEM_COUNT = 0x2C  # D_80385F30 は s32 x 0x2C
MAP_FILE_SELECT = 0x91  # ファイル選択のマップ番号（recomp_data.MAP_FILE_SELECT と同じ）


def bit_is_set(buf: bytes, n: int) -> bool:
    """BK 方式のビット判定。範囲外は False。"""
    byte = (n - 1) // 8
    if n <= 0 or byte >= len(buf):
        return False
    return bool(buf[byte] & (1 << (n & 7)))


def jiggy_ids(level: int) -> list[int]:
    if not 1 <= level <= 10:
        return []
    start = (level - 1) * 10 + 1
    return list(range(start, start + 10))


def honeycomb_ids(level: int) -> list[int]:
    """honeycombscore_get_level_total と同じ範囲。LAIR は無し、SM は 6 個。"""
    if level <= 0 or level == 6 or level >= 12:
        return []
    v1 = level * 2 - 1
    if level >= 7:
        v1 -= 2
    end = v1 + 6 if level * 2 - 1 == 0x15 else v1 + 2
    return list(range(v1, end))


@dataclass
class LevelState:
    level: int
    jiggies: list[bool] = field(default_factory=list)
    honeycombs: list[bool] = field(default_factory=list)
    notes: int | None = None          # 行に出す数。None = そのステージに音符の記録が無い
    jinjos: list[bool] | None = None  # None = 不明（保持オフで今いないステージ等）
    notes_best: int | None = None     # 今いるステージだけ: 最高記録（合計に使う）
    # ステージ別の上限（limits.py がゲームのポーズ画面の関数から読めたときだけ。None = 分からない）
    jiggy_limit: int | None = None
    note_limit: int | None = None
    honeycomb_limit: int | None = None
    token_ids: list[int] = field(default_factory=list)  # このステージの Mumbo Token の番号
    tokens: list[bool] = field(default_factory=list)    # token_ids と同じ順の、取得したか
    hub_jinjos: bool = False
    hub_jinjo_bits: int | None = None  # 名前の確定前も連続読みの一致判定に含める

    @property
    def show_jinjos(self) -> bool:
        return self.hub_jinjos or self.level not in (6, 11) or self.jinjos is not None

    @property
    def note_score(self) -> int:
        """合計や「取ったことがある」の判定に使う数（最高記録）。"""
        return self.notes_best if self.notes_best is not None else self.notes or 0

    @property
    def jiggy_count(self) -> int:
        return sum(self.jiggies)

    @property
    def honeycomb_count(self) -> int:
        return sum(self.honeycombs)


@dataclass
class GameState:
    levels: dict[int, LevelState]
    current_level: int = 0
    source: str = ""
    current_map: int = -1  # -1 = 不明（セーブ表示など）
    names: dict[int, str] = field(default_factory=dict)  # ゲームから読んだステージ名
    hack_named: set[int] = field(default_factory=set)     # 改造版が名前を付けたステージ
    # 改造版の上限（-1 = 指定なし → 元のゲームの値）
    jiggies_per_world: int = -1
    notes_max: int = -1
    honeycombs_per_world: int = -1
    special_level: int = -1
    limits_unknown: bool = False  # True = 上限が分からない（Recompiled の改造版）。取った数だけ出す
    collected_jiggy_total: int | None = None  # 特殊な割り当てで、行の和と実取得数が異なる場合に使う

    def jiggy_max(self) -> int:
        return self.jiggies_per_world if self.jiggies_per_world > 0 else 10

    def note_max(self) -> int:
        return self.notes_max if self.notes_max > 0 else 100

    def jiggy_label(self, count: int, limit: int | None = None) -> tuple[str, bool]:
        """ステージのジグソーの (出す文字, そろったか)。出すのは取った数だけ。

        limit はステージ別の上限（limits_unknown より優先）。そろった色の判定に使う。
        """
        if limit is not None:
            return f"{count}", 0 < limit <= count
        return f"{count}", not self.limits_unknown and count >= self.jiggy_max()

    def note_label(self, notes: int, limit: int | None = None) -> tuple[str, bool]:
        """ステージのオンプの (出す文字, そろったか)。出すのは取った数だけで、上限はそろった色の判定に使う。"""
        return f"{notes}", 0 < limit <= notes if limit is not None else self.note_full(notes)

    def note_full(self, notes: int) -> bool:
        return not self.limits_unknown and notes >= self.note_max()

    def honeycomb_max(self, level: int) -> int:
        """表示用の上限。ビットの数（取得判定）は honeycomb_ids のまま。"""
        special = self.special_level if self.special_level > 0 else 11
        if level == special:
            return len(honeycomb_ids(11))
        return self.honeycombs_per_world if self.honeycombs_per_world > 0 else len(honeycomb_ids(level))

    def honeycomb_full(self, st: LevelState) -> bool:
        if st.honeycomb_limit is not None:
            return 0 < st.honeycomb_limit <= st.honeycomb_count
        return not self.limits_unknown and st.honeycomb_count >= self.honeycomb_max(st.level)

    def totals_full(self, visible: list[int]) -> tuple[bool, bool, bool]:
        """上の合計がそろったか（ジグソー, オンプ, ハニカム）。数える範囲は totals と同じ。

        その項目があるステージが 1 つ以上あり、すべてそろっていれば True。
        上限が 0 のステージは、その項目が無いものとして数えない。
        """
        shown = [self.levels[v] for v in visible if v in self.levels]
        jiggy = [self.jiggy_label(s.jiggy_count, s.jiggy_limit)[1]
                 for s in self.levels.values() if s.jiggies and s.jiggy_limit != 0]
        note = [self.note_label(s.note_score, s.note_limit)[1]
                for s in shown if s.notes is not None and s.note_limit != 0]
        comb = [self.honeycomb_full(s) for s in shown if s.honeycombs and s.honeycomb_limit != 0]
        return tuple(bool(f) and all(f) for f in (jiggy, note, comb))

    def token_total(self, visible: list[int]) -> tuple[int, bool] | None:
        """上の合計の Mumbo Token（取った数, 全部取ったか）。表示しているステージに無ければ None。"""
        shown = [self.levels[v] for v in visible if v in self.levels and self.levels[v].token_ids]
        if not shown:
            return None
        return sum(sum(s.tokens) for s in shown), all(sum(s.tokens) >= len(s.token_ids) for s in shown)

    def totals(self, visible: list[int]) -> tuple[int, int, int]:
        """合計（ジグソー, オンプ, ハニカム）。

        ジグソーは隠したステージの分も数える（改造版が使わないステージの番号を
        使い回していることがあるため。2026-12-04 ユーザー指定）。
        オンプとハニカムは表示しているステージだけ。
        オンプは最高記録の合計（今いるステージの行は、持っている数なので一致しないことがある）。
        """
        ls = [self.levels[v] for v in visible if v in self.levels]
        return (self.jiggy_total, sum(s.note_score for s in ls),
                sum(s.honeycomb_count for s in ls))

    @property
    def jiggy_total(self) -> int:
        if self.collected_jiggy_total is not None:
            return self.collected_jiggy_total
        return sum(s.jiggy_count for s in self.levels.values())

    @property
    def note_total(self) -> int:
        return sum(s.note_score for s in self.levels.values())

    @property
    def honeycomb_total(self) -> int:
        return sum(s.honeycomb_count for s in self.levels.values())


def jinjo_bits_to_list(bits: int) -> list[bool]:
    return [bool(bits & (1 << i)) for i in range(5)]


def from_raw(
    jiggy_bytes: bytes,
    honeycomb_bytes: bytes,
    note_scores: bytes,
    items: list[int],
    current_level: int,
    jinjo_retention: bytes | None,
    jiggy_map: dict[int, list[int]] | None = None,
    honeycomb_map: dict[int, list[int]] | None = None,
    limits=None,
    mumbo_bytes: bytes = b"",
) -> GameState:
    """メモリから読んだ生データを GameState にする。

    note_scores: itemscore の noteScores（ステージ番号で引く u8 配列）
    items: D_80385F30（s32 の配列）
    jinjo_retention: ステージ番号で引く u8 配列（Lighthouse の保持機能）。無ければ None
    jiggy_map / honeycomb_map: 改造版がステージ別の割り当てを書き換えているときの {level: [id, ...]}。無ければ元の式
    limits: limits.Limits（ステージ別の上限と Mumbo Token の割り当て）。無ければ付けない
    mumbo_bytes: Mumbo Token の取得ビット 16 バイト
    """
    levels: dict[int, LevelState] = {}
    for lv in LEVEL_IDS:
        st = LevelState(level=lv)
        j_ids = jiggy_map.get(lv, []) if jiggy_map is not None else jiggy_ids(lv)
        h_ids = honeycomb_map.get(lv, []) if honeycomb_map is not None else honeycomb_ids(lv)
        st.jiggies = [bit_is_set(jiggy_bytes, i) for i in j_ids]
        st.honeycombs = [bit_is_set(honeycomb_bytes, i) for i in h_ids]
        if lv != 11:
            n = note_scores[lv] if lv < len(note_scores) else 0
            held = items[ITEM_NOTE] if lv == current_level and len(items) > ITEM_NOTE else None
            # 砦（6）は元のゲームに音符が無い。置いている改造版（HUBB LANDS など）で、取った後だけ出す
            if lv != 6 or n:
                st.notes = n
                if held is not None:
                    # 今いるステージはゲームと同じ「持っている数」（出ると戻る）。最高記録は別に持つ
                    st.notes = held
                    st.notes_best = max(n, held)
        if lv == current_level == 6 and len(items) > ITEM_JINJOS:
            st.hub_jinjo_bits = items[ITEM_JINJOS] & 0x1F
        if lv not in (6, 11):
            bits = None
            if jinjo_retention is not None and lv < len(jinjo_retention):
                bits = jinjo_retention[lv]
            if lv == current_level and len(items) > ITEM_JINJOS:
                bits = (bits or 0) | (items[ITEM_JINJOS] & 0x1F)
            st.jinjos = jinjo_bits_to_list(bits) if bits is not None else None
        if limits is not None:
            _set_limits(st, limits, mumbo_bytes)
        levels[lv] = st
    return GameState(levels=levels, current_level=current_level, source="memory")


def _set_limits(st: LevelState, limits, mumbo_bytes: bytes) -> None:
    """上限と Mumbo Token を付ける。今の数が上限を超える項目は、当てにせず付けない。"""
    def pick(table, count):
        limit = table.get(st.level) if table else None
        return limit if limit is not None and count <= limit else None

    st.jiggy_limit = pick(limits.jiggy, st.jiggy_count)
    st.note_limit = pick(limits.note, st.notes or 0)
    st.honeycomb_limit = pick(limits.honeycomb, st.honeycomb_count)
    ids = limits.tokens.get(st.level, []) if limits.tokens else []
    st.token_ids = list(ids)
    st.tokens = [bit_is_set(mumbo_bytes, i) for i in ids]


def from_save_json(save: dict) -> GameState:
    """Lighthouse のセーブ（saves/.../fileN.json）から読む。セーブした時点の値。"""
    worlds = save.get("worlds", {})
    retention = save.get("ship", {}).get("jinjoRetention", {})
    levels: dict[int, LevelState] = {}
    for lv in LEVEL_IDS:
        w = worlds.get(LEVEL_KEYS[lv], {})
        st = LevelState(level=lv)
        st.jiggies = [bool(x) for x in w.get("jiggies", [])][:10] if lv <= 10 else []
        st.honeycombs = [bool(x) for x in w.get("honeycombs", [])]
        if "noteScore" in w:
            st.notes = int(w["noteScore"])
        if lv not in (6, 11):
            bits = retention.get(str(lv))
            st.jinjos = jinjo_bits_to_list(int(bits)) if bits is not None else None
        levels[lv] = st
    return GameState(levels=levels, current_level=0, source="save")


class JinjoMemo:
    """ジンジョーは、オンプと同じくステージを出ると 0 に戻る。取ったことがある色を覚えておく。

    滞在中はゲームから読んだ色を記録し、退出後も最後に読んだ色を表示する。
    セーブを読み直した・別のゲームに替えた（読み取り元や改造版が変わった、
    ジグソーが減った）ときは、覚えを捨てる。
    ステージに入り直したときは、5 色そろっていなければ、そのステージの覚えだけ捨てる。
    ファイル選択を通って別のデータに替わったとき（ジグソーが減らなくても）も捨てる。
    """

    def __init__(self):
        self.key = None
        self.hub_detected = False
        self.seen: dict[int, list[bool]] = {}
        self.jiggies: dict[int, int] = {}
        self.current = 0
        self.current_jinjos: list[bool] | None = None
        self.in_file_select = False
        self.data = None  # ファイル選択の前に遊んでいたデータ（替わったかの比べ用）

    @staticmethod
    def _data(state: GameState):
        """セーブに残る値。ジンジョーは本体が覚えている環境（今いないステージに値がある）だけ入る。"""
        return {lv: (tuple(s.jiggies), tuple(s.honeycombs), s.note_score,
                     tuple(s.jinjos) if s.jinjos is not None and lv != state.current_level else None)
                for lv, s in state.levels.items()}

    def apply(self, state: GameState | None, key: str) -> GameState | None:
        if state is None or state.source == "save":
            return state  # セーブの値はそのまま（覚えは捨てない。待ちの間も持ち越す）
        # 読み取り元は値が変わらない間、同じ物を返す。書き換えた色を次の周期でゲームの値と取り違えないよう写しに書く
        state = copy.deepcopy(state)
        identity = (state.source, key)
        if identity != self.key:
            self.hub_detected = False
        hub = state.levels.get(6)
        if hub is not None:
            # 配置の有無は作品単位。色の記憶とは別に、再入場・ロード後も欄を残す。
            bits = hub.hub_jinjo_bits if state.current_level == 6 and state.current_map != MAP_FILE_SELECT else None
            self.hub_detected |= bool(bits)
            hub.hub_jinjos |= self.hub_detected
            if hub.hub_jinjos and bits is not None:
                hub.jinjos = jinjo_bits_to_list(bits)
        if state.current_map == MAP_FILE_SELECT:
            # 選んでいないファイルの値が見えていることがあるので、覚えには入れない
            self.in_file_select = True
            return state
        data = self._data(state)
        jiggies = {lv: s.jiggy_count for lv, s in state.levels.items()}
        loaded_other = self.in_file_select and self.data is not None and data != self.data
        self.in_file_select = False
        if (identity != self.key or loaded_other
                or any(n < self.jiggies.get(lv, 0) for lv, n in jiggies.items())):
            self.seen = {}
            self.current_jinjos = None
        self.data = data
        self.key, self.jiggies = identity, jiggies
        cur = state.current_level
        current_stage = state.levels.get(cur)
        live = current_stage.jinjos if current_stage is not None else None
        if cur != self.current:
            if cur in self.seen and not all(self.seen[cur]):
                del self.seen[cur]
        elif live is not None and self.current_jinjos is not None:
            # ステージ内で取得済みの色が消えたら、巻き戻し後の値を採用する。
            if any(before and not now for before, now in zip(self.current_jinjos, live)):
                self.seen.pop(cur, None)
        self.current = cur
        self.current_jinjos = list(live) if live is not None else None
        for lv, s in state.levels.items():
            # ジグソーが全部そろっているステージは、ジンジョーも必ずそろえている
            # （上限が分かるときだけ。改造版で上限が分からないときは当てにしない）
            if (lv not in (6, 11) and not state.limits_unknown and len(s.jiggies) > 0
                    and s.jiggy_count >= state.jiggy_max()):
                s.jinjos = [True] * 5
                self.seen[lv] = [True] * 5
                continue
            if s.jinjos is None:
                old = self.seen.get(lv)
                if old is not None and any(old):
                    s.jinjos = list(old)
                continue
            old = self.seen.get(lv)
            if old is not None and (lv != cur or all(old)):
                s.jinjos = [a or b for a, b in zip(s.jinjos, old)]
            self.seen[lv] = list(s.jinjos)
        return state


def pick_source(lighthouse_attached: bool, recomp_attach: Callable[[], bool], save_file: str,
                pj64_attach: Callable[[], bool] | None = None,
                retroarch_attach: Callable[[], bool] | None = None) -> str:
    """読み取り元: "lighthouse" → "recomp" → "pj64" → "retroarch" → "save" → ""（待ち）。

    recomp_attach は Lighthouse につながっていないときだけ、pj64_attach は Recompiled にも
    つながらないときだけ、retroarch_attach は Project64 にもつながらないときだけ呼ぶ（検索を省く）。
    """
    if lighthouse_attached:
        return "lighthouse"
    if recomp_attach():
        return "recomp"
    if pj64_attach is not None and pj64_attach():
        return "pj64"
    if retroarch_attach is not None and retroarch_attach():
        return "retroarch"
    return "save" if save_file else ""


def hack_key(source: str, lighthouse_stem: str, recomp_mode: str, pj64_mode: str = "",
             retroarch_mode: str = "") -> str:
    """ステージの出し入れを保存する鍵。"" は改造版なし。読み取り元をまたいで持ち越さない。"""
    if source == "lighthouse":
        return lighthouse_stem
    if source == "recomp" and recomp_mode:
        return f"recomp:{recomp_mode}"
    if source == "pj64":  # 無改造かどうか見分けられないので、ROM 名が空でも鍵を持つ
        return f"pj64:{pj64_mode}"
    if source == "retroarch":  # 同じく、ROM 名（GET_STATUS の名前）が空でも鍵を持つ
        return f"retroarch:{retroarch_mode}"
    return ""


UNUSED_NAMES = {"", "UNUSED", "NOT USED", "UNUSED LEVEL", "-", "---", "N/A", "EMPTY"}


def is_unused_name(name: str) -> bool:
    return " ".join(name.split()).upper() in UNUSED_NAMES


def has_progress(st: LevelState) -> bool:
    return bool(any(st.jiggies) or any(st.honeycombs) or st.note_score > 0
                or (st.jinjos is not None and any(st.jinjos)))


def visible_levels(order: list[int], hack_used: set[int] | None, state: GameState | None,
                   show: set[int], hide: set[int]) -> list[int]:
    """表示するステージ。

    hack_used=None は改造版なし（全部出す）。改造版ありのときは、
    改造版がマップを書き換えた / 名前を付けた / 何か取ったことがある ステージを出す。
    ただし改造版が「UNUSED」などの名前を付けたステージは隠す（作者の明示を最優先）。
    show / hide は手動の指定で、自動判定より優先する。
    """
    out = []
    for lv in order:
        if lv in hide:
            continue
        auto = True
        if hack_used is not None:
            auto = lv in hack_used
            if state is not None:
                if lv in state.hack_named and is_unused_name(state.names.get(lv, "")):
                    auto = False
                else:
                    auto = auto or lv in state.hack_named
                    if lv in state.levels and has_progress(state.levels[lv]):
                        auto = True
        if auto or lv in show:
            out.append(lv)
    return out


def sample_state() -> GameState:
    """配信準備や OBS 配置確認用のサンプルデータ（実ゲームのデータには一切影響しない）。"""
    spec: dict[int, tuple[int, int | None, list[bool], list[bool] | None]] = {
        # ステージ別の上限は無改造の値（オンプ 100・ジグソー 10・ハニカム 2、11番は 6）。そろった項目と途中の項目を両方入れる
        1:  (10, 100, [True, True],  [True, True, True, True, True]),
        2:  (7,  84,  [True, False], [True, True, False, False, True]),
        3:  (4,  52,  [True, False], None),
        4:  (6,  73,  [True, True],  [True, True, True, True, False]),
        5:  (2,  35,  [False, False], [False, False, True, False, False]),
        7:  (3,  48,  [True, False], [True, False, False, True, False]),
        10: (0,  0,   [False, False], [False, False, False, False, False]),
        9:  (0,  0,   [False, False], [False, False, False, False, False]),
        8:  (0,  0,   [False, False], [False, False, False, False, False]),
        6:  (4,  None, [], None),
        11: (0,  None, [True, True, True, True, False, False], None),
    }
    tokens_got = {1: 10, 2: 7, 3: 4, 4: 8, 5: 3, 6: 2, 7: 5, 8: 0, 9: 0, 10: 0}  # 11番はドクロなし
    levels: dict[int, LevelState] = {}
    for lv in LEVEL_IDS:
        j_cnt, notes, hcs, jinjos = spec[lv]
        jigs = [i < j_cnt for i in range(10)] if lv <= 10 else []
        token_ids = list(range(lv * 10 - 9, lv * 10 + 1)) if lv in tokens_got else []
        levels[lv] = LevelState(
            level=lv,
            jiggies=jigs,
            honeycombs=list(hcs),
            notes=notes,
            jinjos=list(jinjos) if jinjos is not None else None,
            jiggy_limit=10 if jigs else None,
            note_limit=None if notes is None else 100,
            honeycomb_limit=(6 if lv == 11 else 2) if hcs else None,
            token_ids=token_ids,
            tokens=[i < tokens_got[lv] for i in range(len(token_ids))] if token_ids else [],
        )
    return GameState(levels=levels, current_level=4, source="sample")
