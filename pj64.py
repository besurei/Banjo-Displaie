"""LUNA's Project64 のメモリから取得状況を読む。読むだけで、エミュレータにもファイルにも書き込まない。

形は recomp.RecompReader と同じ（attach / read_state / close）。住所と解読も Recompiled と共通。
調べた内容は SPEC.md「LUNA's Project64 の検証」。
"""
from __future__ import annotations

import ctypes
import os
import struct
import time
from ctypes import wintypes as w
from dataclasses import replace
from pathlib import Path

import bkdata
import limits
import recomp
import recomp_data as rd

PROCESS_NAME = "project64.exe"
TITLE_MARK = " - Luna's Project64"
HOOK_RETRY_INTERVAL = 1.0

# 窓の題を読む関数。ctypes.windll.user32 の型は変えないように、別に持つ
_u32 = ctypes.WinDLL("user32", use_last_error=True)
_WNDENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
_u32.EnumWindows.argtypes = [_WNDENUMPROC, w.LPARAM]
_u32.IsWindowVisible.argtypes = [w.HWND]
_u32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
_u32.GetWindowTextLengthW.argtypes = [w.HWND]
_u32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]


def is_bk(handle, rdram: int) -> bool:
    """この先頭がバンカズ（US 1.0 ベース）の RAM か。

    まず署名。署名の命令を書き換える改造版（The Corrupted Jiggys v2.0 など）は、
    RAM の大きさの語と、ステージ名の表の形（1..11 がそろい、名前の住所が RAM の中）で見分ける。
    表が元の住所にあることは、本体のデータがずれていないことの手がかりにもなる。
    """
    if recomp._has_signature(handle, rdram):
        return True
    word = recomp._read(handle, rdram + rd.RAM_SIZE_ADDR - rd.KSEG0, 4)
    size = struct.unpack("<I", word)[0]
    if size not in (0x400000, 0x800000):
        return False
    raw = recomp._read(handle, rdram + rd.ADDR_NAME_TABLE - rd.KSEG0, rd.NAME_TABLE_SIZE)
    table = rd.parse_name_table(rd.unswap(raw))
    return set(table) == set(range(1, 12)) and all(p < rd.KSEG0 + size for p in table.values())


def find_rdram(handle) -> int:
    """N64 のメモリの先頭。確保の先頭（AllocationBase）の決まった位置だけを見る。見つからなければ 0。

    保護の違いで分かれた領域の始まりは使わない。全体の検索もしない（RAM でない場所にも当たる）。
    """
    addr, m = 0, recomp._MBI()
    seen: set[int] = set()
    while recomp._k32.VirtualQueryEx(handle, ctypes.c_void_p(addr), ctypes.byref(m), ctypes.sizeof(m)):
        base = m.AllocationBase or 0
        if m.State == recomp.MEM_COMMIT and base and base not in seen:
            seen.add(base)
            try:
                if is_bk(handle, base):
                    return base
            except OSError:
                pass  # この候補は読めない。次を見る
        addr = (m.BaseAddress or 0) + m.RegionSize
    return 0


def name_from_title(title: str) -> str:
    """「<ROM 名> - Luna's Project64 v3.7.3」→ ROM 名。ほかの形は ""。"""
    end = title.rfind(TITLE_MARK)
    return title[:end] if end > 0 else ""


def window_rom_name(pid: int) -> str:
    """そのプロセスの見えている窓の題から ROM 名を取る。取れなければ ""。"""
    names: list[str] = []

    def each(hwnd, _lparam):
        owner = w.DWORD()
        _u32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and _u32.IsWindowVisible(hwnd):
            buf = ctypes.create_unicode_buffer(_u32.GetWindowTextLengthW(hwnd) + 1)
            _u32.GetWindowTextW(hwnd, buf, len(buf))
            name = name_from_title(buf.value)
            if name:
                names.append(name)
        return True  # 次の窓へ

    _u32.EnumWindows(_WNDENUMPROC(each), 0)
    return names[0] if names else ""


class ConfigRomName:
    """設定ファイルの [Recent File] "Recent Rom 0" の ROM 名。更新日時が変わったときだけ読み直す。"""

    def __init__(self, path: Path):
        self.path = path
        self.value = ""
        self.mtime = None

    def get(self) -> str:
        try:
            mtime = self.path.stat().st_mtime_ns
            if mtime != self.mtime:
                self.value = self._parse(self.path.read_text(encoding="utf-8-sig", errors="replace"))
                self.mtime = mtime
        except OSError:  # 無い・書き換えの途中。前の値のまま、次の回に読み直す
            self.mtime = None
        return self.value

    @staticmethod
    def _parse(text: str) -> str:
        section = ""
        for line in text.splitlines():
            if line.startswith("["):
                section = line.strip()
            elif section == "[Recent File]":
                key, _, value = line.partition("=")
                if key.strip() == "Recent Rom 0":
                    return Path(value.strip()).stem
        return ""


class Pj64Reader(recomp.RecompReader):
    """使い方は RecompReader と同じ。mode は読み込んでいる ROM の名前（分からなければ ""）。

    is_bk() に当たらなくなったら（ほかのゲーム、ROM を閉じた、終了）、read_state() は接続を捨てて None を返す。
    署名は合うのに読めないときは OSError。
    """

    def __init__(self):
        super().__init__()
        self._configs: list[ConfigRomName] = []
        self._ram_size = 0x800000
        self._next_hook_retry = 0.0
        self._hook_pages: dict[int, bytes] = {}
        self._limits = limits.Tracker()  # ステージ別の上限と Mumbo Token

    def close(self):
        super().close()
        self._limits.reset()
        self._configs = []
        self._ram_size = 0x800000
        self._next_hook_retry = 0.0
        self._hook_pages.clear()

    def attach(self) -> bool:
        if self.handle and self._alive():
            return True
        self.close()
        now = time.monotonic()
        if now < self._next_search:  # 起動やゲームの開始を待つ間の検索は、1秒に1回
            return False
        self._next_search = now + 1.0
        found = recomp.find_process(PROCESS_NAME)
        if not found:
            return False
        pid, exe = found
        handle = recomp._k32.OpenProcess(recomp.PROCESS_VM_READ | recomp.PROCESS_QUERY_INFORMATION, False, pid)
        if not handle:
            raise OSError(f"プロセスを開けない（エラー {ctypes.get_last_error()}）")
        rdram = find_rdram(handle)
        if not rdram:  # ROM を読み込む前など
            recomp._k32.CloseHandle(handle)
            return False
        self.handle, self.pid, self.rdram, self.exe = handle, pid, rdram, exe
        self._ram_size = self._read_ram_size()
        self._set_configs(exe)
        self._update_mode()
        return True

    def _read_ram_size(self) -> int:
        try:
            word = recomp._read(self.handle, self.rdram + rd.RAM_SIZE_ADDR - rd.KSEG0, 4)
            size = struct.unpack("<I", word)[0]
            if size in (0x400000, 0x800000):
                return size
        except OSError:
            pass
        return 0x800000

    def _set_configs(self, exe: Path):
        """見る順: 本体の横の Config、次に %APPDATA%。"""
        tail = Path("Config") / "Project64.cfg"
        appdata = Path(os.environ.get("APPDATA", "")) / "Luna-Project64"
        self._configs = [ConfigRomName(exe.parent / tail), ConfigRomName(appdata / tail)]

    def _update_mode(self):
        """ROM 名を更新する。設定に無いときだけ窓の題を見る。どちらも取れなければ前の名前のまま。"""
        for config in self._configs:
            name = config.get()
            if name:
                self.mode = name
                return
        self.mode = window_rom_name(self.pid) or self.mode

    def _refresh_rom_hooks(self):
        try:
            heads = rd.hook_heads(self._read_n64(rd.HOOK_SPAN_ADDR, rd.HOOK_SPAN_SIZE))
        except OSError:
            return
        now = time.monotonic()
        changed = heads != self._hook_heads
        if not changed and (not self._next_hook_retry or now < self._next_hook_retry):
            return
        previous = self._hook_heads
        self._hook_heads = heads
        if not any(rd.is_custom_hook(head) for head in heads):
            self._jiggy_map = self._honeycomb_map = None
            self._hook_pages.clear()
            self._next_hook_retry = 0.0
            return
        self._next_hook_retry = now + HOOK_RETRY_INTERVAL
        pages: dict[int, bytes] = {}
        if not changed:
            self._ram_size = self._read_ram_size()
            # 同じジャンプ先でも表が後から完成する。解決済みなら参照ページだけ比較する。
            if self._hook_pages:
                try:
                    for addr, data in self._hook_pages.items():
                        if addr >= rd.KSEG0 + self._ram_size:
                            break
                        pages[addr] = self._read_n64(addr, len(data))
                    if pages == self._hook_pages:
                        return
                except OSError:
                    return
                pages.clear()
        complete = True

        def resolve(index, old, entry, target, limit):
            nonlocal complete
            if not rd.is_custom_hook(heads[index]):
                return None
            result = self._resolve_one_map(pages, entry, target, limit, self._ram_size)
            if result is None:
                complete = False
                if previous is not None and previous[index] == heads[index]:
                    return old
            return result

        self._jiggy_map = resolve(0, self._jiggy_map, rd.ADDR_JIGGY_LEVEL_TOTAL,
                                  rd.ADDR_JIGGY_IS_COLLECTED, rd.MAX_JIGGY_ID)
        self._honeycomb_map = resolve(1, self._honeycomb_map, rd.ADDR_HC_LEVEL_TOTAL,
                                      rd.ADDR_HC_IS_COLLECTED, rd.MAX_HONEYCOMB_ID)
        self._hook_pages = pages if complete else {}

    def _check_limit_watch(self):
        """上限を読むのに使ったコードと表が変わっていたら、捨てて読み直す。"""
        for addr, old in list(self._limits.watch):
            try:
                data = self._read_n64(addr, len(old))
            except OSError:  # 読めないときは当てにしない
                self._limits.reset()
                return
            if not self._limits.check(addr, data):
                return

    def _step_limits(self, st: bkdata.GameState | None, block: bytes):
        """照合を1回進める。足りないページは、その場で読む（取得数と同じ回の読みで照合する）。"""
        now = time.monotonic()
        while True:
            try:
                self._limits.step(st, block, self._ram_size, now)
                return
            except rd.MissingPageError as need:
                off = need.page - rd.KSEG0
                length = min(rd.HOOK_PAGE_SIZE, self._ram_size - off)
                if len(self._limits.pages) >= rd.HOOK_MAX_PAGES or off < 0 or length <= 0:
                    self._limits.give_up(now)
                    return
                try:
                    self._limits.pages[need.page] = self._read_n64(need.page, length)
                except OSError:
                    self._limits.give_up(now)
                    return

    def read_state(self) -> bkdata.GameState | None:
        if not self.handle:
            raise OSError("接続していない")
        try:
            found = is_bk(self.handle, self.rdram)
        except OSError:
            found = False
        if not found:
            self.close()
            return None
        old_mode = self.mode
        self._update_mode()
        if self.mode != old_mode:
            self._filter.reset()
            self._state = None
            self._hook_heads = self._jiggy_map = self._honeycomb_map = None
            self._hook_pages.clear()
            self._next_hook_retry = 0.0
            self._ram_size = self._read_ram_size()
            self._limits.reset()
        try:
            block = recomp._read(self.handle, self.rdram + rd.BLOCK_ADDR - rd.KSEG0, rd.BLOCK_SIZE)
        except OSError:
            self.close()
            raise
        self._refresh_rom_hooks()
        self._check_limit_watch()
        # 上限は、2 回続けて同じかを見るフィルタに入れる前に付ける
        st = rd.decode(block, None, jiggy_map=self._jiggy_map, honeycomb_map=self._honeycomb_map,
                       limits=self._limits.adopted)
        if st is not None:
            st.source = "pj64"
            if self._jiggy_map is not None:
                # 集計表から抜けた ID や複数行に載る ID も、全体では取得ビットを一度だけ数える。
                offset = rd.ADDR_JIGGY - rd.BLOCK_ADDR
                bits = rd.n64_slice(block[offset:offset + 16], 0, 13)
                st.collected_jiggy_total = sum(
                    bkdata.bit_is_set(bits, i) for i in range(1, rd.MAX_JIGGY_ID + 1)
                )
        self._step_limits(st, block)
        if self._filter.push(st) is st and st is not None:
            # 名前は写しに足す（フィルタが持つ値は、次の読みと比べるので変えない）
            self._state = replace(st, names=self._read_names())
        return self._state
