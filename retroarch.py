"""RetroArch のネットワークコマンド（UDP）で、取得状況を読む。読むだけ（読み出しの命令しか送らない）。

形は recomp.RecompReader と同じ（attach / read_state / close / mode）。解読は Recompiled・Project64 と共通。
調べた内容は SPEC.md「RetroArch の検証」。

- 画面の周期（50〜100ms）の中で待たない。命令を1つ送り、返事は次の周期で受け取る（RetroArch は
  1 フレームに 1 回しか命令を見ないので、返事まで実測 0.2〜30ms かかる）
- 住所は N64 の物理住所（0 から）。RAM の大きさ（0x80000318 の語）を超える範囲は頼まない
  （1.22.2 の READ_CORE_RAM は範囲を確かめずに読むため）
- コアがメモリマップを持たない（ParallelN64）ときは、READ_CORE_MEMORY が "-1 no memory map defined"
  を返すので、READ_CORE_RAM に切り替える
"""
from __future__ import annotations

import socket
import struct
import time
from dataclasses import dataclass, replace

import bkdata
import limits
import recomp
import recomp_data as rd

PROCESS_NAME = "retroarch.exe"
DEFAULT_PORT = 55355
SYSTEM_ID = "nintendo_64"
READ_MEMORY = "READ_CORE_MEMORY"
READ_RAM = "READ_CORE_RAM"
ALLOWED = ("GET_STATUS", READ_MEMORY, READ_RAM)  # これ以外の命令は送らない

TIMEOUT = 0.5         # 返事を待つ長さ
GRACE = 3.0           # 遊んでいる間に返事が途切れても（RetroArch が詰まった）、前の値を出し続ける長さ
SEARCH_EVERY = 1.0    # プロセスの検索
BOOT_WAIT = 5.0       # RetroArch を見つけてから、返事が無くても「オンに」の案内を出さない長さ
NO_REPLY_RETRY = 3.0  # 返事が無かったあと、次に聞くまで
NOT_BK_RETRY = 2.0    # バンカズでなかったあと、次に聞くまで
STATUS_EVERY = 1.0    # 遊んでいる間に GET_STATUS で ROM の差し替えを見る間隔
WATCH_EVERY = 5       # まとめ読み何回ごとに、上限の見張りを 1 範囲読み直すか
RAM_SIZES = (0x400000, 0x800000)
SIZE_AT = rd.RAM_SIZE_ADDR - rd.KSEG0
SIG_AT = rd.SIG_OFFSET
TABLE_AT = rd.ADDR_NAME_TABLE - rd.KSEG0
BLOCK_AT = rd.BLOCK_ADDR - rd.KSEG0
HOOK_SPAN_AT = rd.HOOK_SPAN_ADDR - rd.KSEG0
RECV_MAX = 65535

HINT_NETCMD = "netcmd"  # RetroArch はあるが返事が無い（ネットワークコマンドが無効のことが多い）
HINT_NOT_BK = "not_bk"  # RetroArch で動いているのが、対応しているバンカズ（US 1.0）でない


# ------------------------------------------------------------------ 返事の解読（副作用なし）
@dataclass
class Status:
    state: str            # PLAYING / PAUSED / CONTENTLESS
    system: str = ""
    content: str = ""
    crc: str = ""


def parse_status(reply: str) -> Status | None:
    """GET_STATUS の返事。形が違えば None。"""
    head, _, rest = reply.strip().partition(" ")
    if head != "GET_STATUS" or not rest:
        return None
    state, _, info = rest.partition(" ")
    if state == "CONTENTLESS":
        return Status(state)
    if state not in ("PLAYING", "PAUSED"):
        return None
    system, _, tail = info.partition(",")
    content, crc = tail, ""
    mark = tail.rfind(",crc32=")
    if mark >= 0:
        content, crc = tail[:mark], tail[mark + len(",crc32="):]
    return Status(state, system, content, crc)


def parse_read(reply: str, command: str, offset: int, n: int):
    """読み出しの返事。

    返り値: bytes（n バイトそろったとき）／ str（"-1" の失敗。理由の文、無ければ ""）／
    None（この頼みへの返事ではない、または形が壊れている）。
    """
    parts = reply.split()
    if len(parts) < 3 or parts[0] != command:
        return None
    try:
        if int(parts[1], 16) != offset:
            return None
    except ValueError:
        return None
    if parts[2] == "-1":
        return " ".join(parts[3:])
    data = parts[2:]
    if len(data) != n or any(len(x) != 2 for x in data):
        return None
    try:
        return bytes(int(x, 16) for x in data)
    except ValueError:
        return None


def ram_size(word: bytes) -> int:
    """0x80000318 の語（ホストの並び 4 バイト）→ RAM の大きさ。合わなければ 0。"""
    size = struct.unpack("<I", word)[0]
    return size if size in RAM_SIZES else 0


def looks_like_bk(signature_ok: bool, size: int, table_raw: bytes) -> bool:
    """pj64.is_bk と同じ判定（署名、または RAM の大きさとステージ名の表の形）。"""
    if signature_ok:
        return True
    if not size:
        return False
    table = rd.parse_name_table(rd.unswap(table_raw))
    return set(table) == set(range(1, 12)) and all(p < rd.KSEG0 + size for p in table.values())


def clamp_read(offset: int, n: int, size: int) -> tuple[int, int] | None:
    """4 バイト境界にそろえ、RAM の大きさに収めた (開始, 長さ)。収まらなければ None。"""
    if size <= 0 or offset < 0 or offset >= size:
        return None
    start, length = rd.aligned_range(offset, n)
    length = min(length, size - start)
    return (start, length) if length > 0 else None


# ------------------------------------------------------------------ UDP
class UdpLink:
    """127.0.0.1 の RetroArch と話す。送る・届いている返事を全部受け取る、だけ（待たない）。"""

    def __init__(self, port: int):
        self.port = port
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setblocking(False)
        self.sock.bind(("127.0.0.1", 0))

    def send(self, text: str):
        """送れなければ OSError。"""
        self.sock.sendto(text.encode("ascii"), ("127.0.0.1", self.port))

    def receive(self) -> tuple[list[str], bool]:
        """(届いている返事, 相手のポートが閉じていたか)。

        Windows の UDP は、閉じたポートへ送ったあとの受け取りで ConnectionResetError になる。
        """
        replies: list[str] = []
        closed = False
        while True:
            try:
                data = self.sock.recv(RECV_MAX)
            except (BlockingIOError, InterruptedError):
                break
            except ConnectionResetError:
                closed = True
                continue
            except OSError:
                closed = True
                break
            replies.append(data.decode("ascii", errors="replace"))
        return replies, closed

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


# ------------------------------------------------------------------ 読み取り
@dataclass
class _Ask:
    kind: str          # status / size / sig / table / name / hook_span / hook_page / block / limit_page / watch
    command: str
    offset: int = 0
    n: int = 0
    level: int = 0     # kind == "name" のとき
    skip: int = 0      # そろえた開始から、欲しい所までのバイト数
    want: int = 0      # 欲しいバイト数
    page: int = 0      # kind == "hook_page" / "limit_page" / "watch" のとき（N64 仮想アドレス）
    sent: float = 0.0
    retried: bool = False

    def text(self) -> str:
        if self.command == "GET_STATUS":
            return "GET_STATUS"
        return f"{self.command} {self.offset:X} {self.n}"


class RetroArchReader:
    """使い方は RecompReader と同じ。mode は読み込んでいる ROM の名前（GET_STATUS から）。

    attach() は、RetroArch が見つかり、バンカズ（US 1.0 の住所）と分かるまで False を返す。
    数回の周期にまたがって確かめるので、すぐには True にならない。
    hint は、つながっていないときの案内（HINT_NETCMD / HINT_NOT_BK / ""）。
    """

    link_factory = UdpLink  # 試験で差し替える

    def __init__(self, port: int = DEFAULT_PORT):
        self.port = port
        self.link: UdpLink | None = None
        self.mode = ""
        self.hint = ""
        self.pid = 0
        self.replied_pid = 0  # 返事をくれたことがある RetroArch（詰まっただけなら、有効にする案内は出さない）
        self._misses = 0      # 続けてバンカズと確かめられなかった回数
        self._pid_seen = 0.0  # 今の RetroArch を初めて見つけた時刻
        self._next_search = 0.0
        self._filter = rd.StableFilter()
        self._reset()

    def _reset(self):
        self.phase = "idle"      # idle / status / ident / live
        self.mode = ""
        self.crc = ""
        self.size = 0
        self.command = READ_MEMORY
        self.signature_ok = False
        self.names: dict[int, str] = {}
        self.jiggy_map: dict[int, list[int]] | None = None
        self.honeycomb_map: dict[int, list[int]] | None = None
        self._hook_heads: tuple[tuple[int, int], tuple[int, int]] | None = None
        self._hook_pages: dict[int, bytes] = {}
        self._hook_pending: list[str] = []
        self._hook_due = False
        self._name_asks: list[_Ask] = []
        self._ask: _Ask | None = None
        self._state: bkdata.GameState | None = None
        self._last_ok = 0.0
        self._last_status = 0.0
        self._filter.reset()
        self._limits = limits.Tracker()  # ステージ別の上限と Mumbo Token
        self._blocks = 0                 # 見張りを挟む間隔を数える
        self._watch_next = 0

    # ---- 外から使うもの
    def close(self):
        """接続と状態を捨てる。案内も消す（ほかの読み取り元を表示しているとき）。"""
        self._reset()
        self.hint = ""
        self.pid = 0
        self._misses = 0
        if self.link is not None:
            self.link.close()
            self.link = None

    def attach(self) -> bool:
        if self.phase == "live":
            self._pump()
            return self.phase == "live"
        if self.phase == "idle":
            if not self._start():
                return False
        self._pump()
        return self.phase == "live"

    def read_state(self) -> bkdata.GameState | None:
        if self.phase != "live":
            raise OSError("接続していない")
        self._pump()
        if self.phase != "live":
            return None
        return self._state

    # ---- 内側
    def _start(self) -> bool:
        """プロセスがあれば、GET_STATUS を送って確かめ始める。"""
        now = time.monotonic()
        if now < self._next_search:
            return False
        self._next_search = now + SEARCH_EVERY
        found = recomp.find_process(PROCESS_NAME)
        if not found:
            self.hint = ""
            self.pid = 0
            return False
        if found[0] != self.pid:
            self._pid_seen = now  # 起動し始めた RetroArch（まだポートを開いていないことがある）
        self.pid = found[0]
        if self.link is None:
            try:
                self.link = self.link_factory(self.port)
            except OSError:
                self.link = None
                return False
        else:
            self.link.receive()  # 前の確かめの、遅れて届いた返事を捨てる
        self.phase = "status"
        return self._send(_Ask("status", "GET_STATUS"))

    def _send(self, ask: _Ask) -> bool:
        if ask.command not in ALLOWED:  # 読み出し以外は、どんな形でも送らない
            raise ValueError(ask.command)
        ask.sent = time.monotonic()
        try:
            self.link.send(ask.text())
        except OSError:
            self._drop("", NO_REPLY_RETRY)
            return False
        self._ask = ask
        return True

    def _drop(self, hint: str, retry: float):
        """接続を捨てて待ちに戻る。retry 秒は聞き直さない。"""
        link, pid = self.link, self.pid
        self._reset()
        self.link, self.pid = link, pid
        self.hint = hint
        self._next_search = time.monotonic() + retry

    def _pump(self):
        """届いた返事を1つ使い、次の頼みを1つ送る。"""
        ask = self._ask
        if ask is None or self.link is None:
            return
        replies, closed = self.link.receive()
        # 同じ頼みへの返事が一度に複数届いたら（詰まったあとにまとめて届いた）、最後＝いちばん新しいものを使う
        for reply in reversed(replies):
            if self._take(ask, reply):
                return
        if closed and self.phase == "live":
            self._ask = None
            self._drop("", SEARCH_EVERY)  # ポートが閉じた: RetroArch を終了した（詰まりとは違うので待たない）
        elif closed or time.monotonic() - ask.sent >= TIMEOUT:
            self._ask = None
            self._timeout(ask)

    def _take(self, ask: _Ask, reply: str) -> bool:
        """この頼みへの返事なら使って True。違えば捨てて False。"""
        if ask.kind == "status":
            st = parse_status(reply)
            if st is None:
                return False
            self._ask = None
            self._on_status(st)
            return True
        got = parse_read(reply, ask.command, ask.offset, ask.n)
        if got is None:
            return False
        self._ask = None
        if isinstance(got, str):
            self._on_read_error(ask, got)
        else:
            self._last_ok = time.monotonic()
            self._on_read(ask, got)
        return True

    def _timeout(self, ask: _Ask):
        if self.phase == "status":
            if self.pid and self.pid == self.replied_pid:
                self._drop("", SEARCH_EVERY)  # さっきまで答えていた: 詰まっているだけ
            elif time.monotonic() - self._pid_seen < BOOT_WAIT:
                self._drop("", SEARCH_EVERY)  # 起動の途中（ポートを開く前）。まだ案内しない
            else:
                self._drop(HINT_NETCMD, NO_REPLY_RETRY)
        elif self.phase == "live":
            if time.monotonic() - self._last_ok > GRACE:
                self._drop("", 0.0)
            else:
                if ask.kind in ("hook_span", "hook_page"):
                    self._hook_heads = None
                    self._hook_pending.clear()
                self._send(self._next_live())
        elif ask.command == READ_MEMORY and not ask.retried:
            # GET_STATUS には返事があったのに、読み出しに返事が無い: もう一方の命令で聞き直す
            self.command = READ_RAM
            self._send(replace(ask, command=READ_RAM, retried=True))
        else:
            self._drop("", SEARCH_EVERY)

    def _on_status(self, st: Status):
        now = time.monotonic()
        self.hint = ""  # 返事は来ている（ネットワークコマンドは有効）
        self.replied_pid = self.pid
        if st.state == "CONTENTLESS":
            self._drop("", SEARCH_EVERY)
            return
        if st.system != SYSTEM_ID:
            self._drop(HINT_NOT_BK, NOT_BK_RETRY)
            return
        if self.phase == "live":
            if (st.content, st.crc) != (self.mode, self.crc):  # ROM を差し替えた: 覚えを捨てて確かめ直す
                self._drop("", 0.0)
                return
            self._last_status = now
            self._last_ok = now
            self._hook_due = True
            self._send(self._next_live())
            return
        self.mode, self.crc = st.content, st.crc
        self._last_status = now
        self.phase = "ident"
        self._send(_Ask("size", self.command, SIZE_AT, 4))

    def _on_read_error(self, ask: _Ask, reason: str):
        if ask.command == READ_MEMORY and not ask.retried and self.phase != "live":
            # "no memory map defined"（ParallelN64）など: READ_CORE_RAM で聞き直す
            self.command = READ_RAM
            self._send(replace(ask, command=READ_RAM, retried=True))
            return
        if self.phase == "live":
            self._drop("", 0.0)  # ゲームを閉じた・コアが替わった
        elif ask.kind == "name":
            self._next_name()  # 名前は読めなくても、取得状況の表示は止めない
        elif ask.kind in ("hook_span", "hook_page"):
            self._hook_pending.clear()
            self._enter_live()  # フック確認に失敗しても、元の式で表示を続ける
        else:
            self._not_bk()

    def _not_bk(self):
        """バンカズと確かめられなかった。起動の途中のこともあるので、2 回続いたときだけ案内する。"""
        self._misses += 1
        self._drop(HINT_NOT_BK if self._misses >= 2 else "", NOT_BK_RETRY if self._misses >= 2 else SEARCH_EVERY)

    def _on_read(self, ask: _Ask, data: bytes):
        if ask.kind == "size":
            self.size = ram_size(data)
            if not self.size:
                if data == bytes(4):  # 起動した直後で、まだゲームが RAM に入っていない。案内は出さない
                    self._drop("", SEARCH_EVERY)
                else:
                    self._not_bk()
                return
            self._send(_Ask("sig", self.command, SIG_AT, len(rd.SIGNATURE)))
        elif ask.kind == "sig":
            self.signature_ok = data == rd.SIGNATURE
            self._send(_Ask("table", self.command, TABLE_AT, rd.NAME_TABLE_SIZE))
        elif ask.kind == "table":
            if not looks_like_bk(self.signature_ok, self.size, data):
                # BK4 では起動時、RAM サイズだけ先に入り、署名と名前の表がまだ空のことがある。
                if data == bytes(rd.NAME_TABLE_SIZE) and time.monotonic() - self._pid_seen < BOOT_WAIT:
                    self._drop("", SEARCH_EVERY)
                else:
                    self._not_bk()
                return
            table = rd.parse_name_table(rd.unswap(data))
            if not table:
                # 起動の途中は、署名が入ってから名前の表が入るまで約 0.8 秒あく（実測 Mupen64Plus-Next）。
                # ここでつなぐと名前を読み直さないので、表が入るまで待つ。案内は出さない
                self._drop("", SEARCH_EVERY)
                return
            self._name_asks = []
            for level, ptr in sorted(table.items()):
                rng = clamp_read(ptr - rd.KSEG0, rd.NAME_LIMIT, self.size)
                if rng is None:
                    continue
                start, length = rng
                skip = (ptr - rd.KSEG0) - start
                self._name_asks.append(_Ask("name", self.command, start, length, level=level,
                                            skip=skip, want=min(rd.NAME_LIMIT, length - skip)))
            self._next_name()
        elif ask.kind == "name":
            self.names[ask.level] = rd.decode_name(rd.n64_slice(data, ask.skip, ask.want))
            self._next_name()
        elif ask.kind == "hook_span":
            self._on_hook_span(data)
        elif ask.kind == "hook_page":
            self._hook_pages[ask.page] = rd.unswap(data)
            self._step_hooks()
        elif ask.kind == "block":
            self._on_block(data)
        elif ask.kind == "limit_page":
            self._limits.pages[ask.page] = rd.unswap(data)
            self._send(self._next_live())
        elif ask.kind == "watch":
            self._limits.check(ask.page, rd.n64_slice(data, ask.skip, ask.want))
            self._send(self._next_live())

    def _next_name(self):
        """名前を1つずつ読む。読み終えたら集計フックの確認へ。"""
        if self._name_asks:
            ask = self._name_asks.pop(0)
            self._send(replace(ask, command=self.command))
            return
        if HOOK_SPAN_AT + rd.HOOK_SPAN_SIZE <= self.size:
            self._send(_Ask("hook_span", self.command, HOOK_SPAN_AT, rd.HOOK_SPAN_SIZE))
            return
        self._enter_live()

    def _enter_live(self):
        self.phase = "live"
        self.hint = ""
        self._misses = 0
        self._last_ok = time.monotonic()
        self._send(self._next_live())

    def _on_hook_span(self, data: bytes):
        heads = rd.hook_heads(rd.unswap(data))
        if heads == self._hook_heads:
            if self.phase != "live":
                self._enter_live()
            else:
                self._send(self._next_live())
            return
        self._hook_heads = heads
        self._hook_pages = {}
        self.jiggy_map = None
        self.honeycomb_map = None
        self._hook_pending = []
        if rd.is_custom_hook(heads[0]):
            self._hook_pending.append("jiggy")
        if rd.is_custom_hook(heads[1]):
            self._hook_pending.append("hc")
        self._step_hooks()

    def _step_hooks(self):
        while self._hook_pending:
            kind = self._hook_pending[0]
            if kind == "jiggy":
                entry, target, max_id = rd.ADDR_JIGGY_LEVEL_TOTAL, rd.ADDR_JIGGY_IS_COLLECTED, rd.MAX_JIGGY_ID
            else:
                entry, target, max_id = rd.ADDR_HC_LEVEL_TOTAL, rd.ADDR_HC_IS_COLLECTED, rd.MAX_HONEYCOMB_ID
            try:
                resolved = rd.resolve_level_map(self._hook_pages, entry, target, max_id, ram_size=self.size)
            except rd.MissingPageError as need:
                if len(self._hook_pages) >= rd.HOOK_MAX_PAGES:
                    self._hook_pending.pop(0)
                    continue
                rng = clamp_read(need.page - rd.KSEG0, rd.HOOK_PAGE_SIZE, self.size)
                if rng is None:
                    self._hook_pending.pop(0)
                    continue
                start, length = rng
                self._send(_Ask("hook_page", self.command, start, length, page=need.page))
                return
            if kind == "jiggy":
                self.jiggy_map = resolved
            else:
                self.honeycomb_map = resolved
            self._hook_pending.pop(0)
        if self.phase != "live":
            self._enter_live()
        else:
            self._send(self._next_live())

    def _next_live(self) -> _Ask:
        if time.monotonic() - self._last_status >= STATUS_EVERY:
            return _Ask("status", "GET_STATUS")
        if self._hook_due and HOOK_SPAN_AT + rd.HOOK_SPAN_SIZE <= self.size:
            self._hook_due = False
            return _Ask("hook_span", self.command, HOOK_SPAN_AT, rd.HOOK_SPAN_SIZE)
        return _Ask("block", self.command, BLOCK_AT, rd.BLOCK_SIZE)

    def _on_block(self, block: bytes):
        st = rd.decode(block, None, jiggy_map=self.jiggy_map, honeycomb_map=self.honeycomb_map,
                       limits=self._limits.adopted)
        if st is not None:
            st.source = "retroarch"
        side = self._limit_ask(st, block)
        if self._filter.push(st) is st and st is not None:
            # 名前は写しに足す（フィルタが持つ値は、次の読みと比べるので変えない）
            self._state = rd.emulator_state(st, dict(self.names))
        ask = self._next_live()
        if side is not None and ask.kind == "block":  # まとめ読みの合間に 1 つだけ挟む
            ask = side
        self._send(ask)

    def _limit_ask(self, st: bkdata.GameState | None, block: bytes) -> _Ask | None:
        """上限の照合を進め、次に挟みたい読み（足りないページ・見張り）を返す。"""
        self._blocks += 1
        now = time.monotonic()
        try:
            self._limits.step(st, block, self.size, now)
        except rd.MissingPageError as need:
            rng = clamp_read(need.page - rd.KSEG0, rd.HOOK_PAGE_SIZE, self.size)
            if rng is None or len(self._limits.pages) >= rd.HOOK_MAX_PAGES:
                self._limits.give_up(now)
                return None
            return _Ask("limit_page", self.command, *rng, page=need.page)
        watch = self._limits.watch
        if not watch or self._blocks % WATCH_EVERY:
            return None
        addr, old = watch[self._watch_next % len(watch)]
        self._watch_next += 1
        offset = addr - rd.KSEG0
        rng = clamp_read(offset, len(old), self.size)
        if rng is None:
            return None
        return _Ask("watch", self.command, *rng, skip=offset - rng[0], want=len(old), page=addr)
