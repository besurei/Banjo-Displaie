"""Banjo Recompiled のメモリから取得状況を読む。読むだけで、ゲームにも本体のファイルにも書き込まない。

形は lighthouse.LighthouseReader と同じ（attach / read_state / close）。解読は recomp_data.py。
"""
from __future__ import annotations

import ctypes
import json
import os
import time
from ctypes import wintypes as w
from dataclasses import replace
from pathlib import Path

import bkdata
import recomp_data as rd
from lighthouse import INVALID, _MODULEENTRY32W, _PROCESSENTRY32W  # 構造体の定義を借りる

PROCESS_NAME = "banjorecompiled.exe"
PROCESS_VM_READ = 0x10
PROCESS_QUERY_INFORMATION = 0x400  # VirtualQueryEx に要る
TH32CS_SNAPPROCESS = 0x2
TH32CS_SNAPMODULE = 0x8 | 0x10
STILL_ACTIVE = 259
MEM_COMMIT = 0x1000
PAGE_READWRITE = 0x04

# lighthouse の kernel32 とは別に持つ（そちらの関数の型を変えないため）
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateToolhelp32Snapshot.restype = w.HANDLE
_k32.OpenProcess.restype = w.HANDLE
_k32.CloseHandle.argtypes = [w.HANDLE]
_k32.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
_k32.ReadProcessMemory.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                   ctypes.POINTER(ctypes.c_size_t)]
_k32.VirtualQueryEx.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t]
_k32.VirtualQueryEx.restype = ctypes.c_size_t


class _MBI(ctypes.Structure):
    _fields_ = [("BaseAddress", ctypes.c_void_p), ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", w.DWORD), ("PartitionId", w.WORD), ("RegionSize", ctypes.c_size_t),
                ("State", w.DWORD), ("Protect", w.DWORD), ("Type", w.DWORD)]


def find_process(name: str = PROCESS_NAME) -> tuple[int, Path] | None:
    """(pid, exe のパス)。動いていなければ None。name は小文字のプロセス名。"""
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID:
        return None
    pid = 0
    try:
        e = _PROCESSENTRY32W(dwSize=ctypes.sizeof(_PROCESSENTRY32W))
        ok = _k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.szExeFile.lower() == name:
                pid = e.th32ProcessID
                break
            ok = _k32.Process32NextW(snap, ctypes.byref(e))
    finally:
        _k32.CloseHandle(snap)
    if not pid:
        return None
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPMODULE, pid)
    if snap == INVALID:
        return None
    try:
        m = _MODULEENTRY32W(dwSize=ctypes.sizeof(_MODULEENTRY32W))
        if _k32.Module32FirstW(snap, ctypes.byref(m)):
            return pid, Path(m.szExePath)
    finally:
        _k32.CloseHandle(snap)
    return None


def _read(handle, addr: int, n: int) -> bytes:
    buf = (ctypes.c_char * n)()
    got = ctypes.c_size_t()
    if not _k32.ReadProcessMemory(handle, ctypes.c_void_p(addr), buf, n, ctypes.byref(got)) or got.value != n:
        raise OSError(f"読み取り失敗 {addr:#x}（エラー {ctypes.get_last_error()}）")
    return bytes(buf)


def _has_signature(handle, rdram: int) -> bool:
    return _read(handle, rdram + rd.SIG_OFFSET, len(rd.SIGNATURE)) == rd.SIGNATURE


def find_rdram(handle) -> int:
    """N64 のメモリの先頭。候補の領域の決まった位置だけを見る。見つからなければ 0。"""
    addr, m = 0, _MBI()
    while _k32.VirtualQueryEx(handle, ctypes.c_void_p(addr), ctypes.byref(m), ctypes.sizeof(m)):
        base = m.BaseAddress or 0
        if m.State == MEM_COMMIT and m.Protect == PAGE_READWRITE and m.RegionSize >= rd.RDRAM_SIZE:
            try:
                if _has_signature(handle, base):
                    return base
            except OSError:
                pass  # この候補は読めない。次を見る
        addr = base + m.RegionSize
    return 0


def data_folder(exe: Path) -> Path:
    """本体の設定の場所。exe の横に portable.txt があればそこ。"""
    if (exe.parent / "portable.txt").exists():
        return exe.parent
    return Path(os.environ.get("LOCALAPPDATA", "")) / "BanjoRecompiled"


class _JsonValue:
    """JSON の 1 項目。更新日時が変わったときだけ読み直す。"""

    def __init__(self, path: Path, key: str, default, keep_on_error: bool):
        self.path, self.key, self.default = path, key, default
        self.keep_on_error = keep_on_error
        self.value = default
        self.mtime = None

    def get(self, force: bool = False):
        try:
            mtime = self.path.stat().st_mtime_ns
            if force or mtime != self.mtime:
                self.value = json.loads(self.path.read_text(encoding="utf-8-sig")).get(self.key, self.default)
                self.mtime = mtime
        except (OSError, ValueError, AttributeError):  # 無い・書いている途中・形が違う
            self.mtime = None  # 次の回に読み直す
            if not self.keep_on_error:
                self.value = self.default
        return self.value


class RecompReader:
    """使い方: attach() が True の間、read_state() を繰り返し呼ぶ。

    read_state() は、2 回続けて同じ値が読めるまで None を返す（呼び出し側は「待ち」として扱う）。
    その後は、最後に確定した状態を返す。読み取りに失敗したら、状態と接続を捨てて OSError を投げる。
    mode は遊んでいるゲームモード（"" は通常のゲーム）。
    """

    def __init__(self):
        self.handle = None
        self.pid = 0
        self.rdram = 0
        self.exe: Path | None = None
        self.exe_size = 0
        self.mode = ""
        self._next_search = 0.0
        self._filter = rd.StableFilter()
        self._state: bkdata.GameState | None = None
        self._mods: _JsonValue | None = None
        self._general: _JsonValue | None = None
        self._level = None
        self._hook_heads: tuple[tuple[int, int], tuple[int, int]] | None = None
        self._jiggy_map: dict[int, list[int]] | None = None
        self._honeycomb_map: dict[int, list[int]] | None = None

    def close(self):
        if self.handle:
            _k32.CloseHandle(self.handle)
        self.handle = None
        self.pid = self.rdram = self.exe_size = 0
        self.exe = None
        self.mode = ""
        self._filter.reset()
        self._state = self._mods = self._general = self._level = None
        self._hook_heads = self._jiggy_map = self._honeycomb_map = None

    def _alive(self) -> bool:
        code = w.DWORD()
        ok = _k32.GetExitCodeProcess(self.handle, ctypes.byref(code))
        return bool(ok) and code.value == STILL_ACTIVE

    def attach(self) -> bool:
        if self.handle and self._alive():
            return True
        self.close()
        now = time.monotonic()
        if now < self._next_search:  # 起動やゲームの開始を待つ間の検索は、1秒に1回
            return False
        self._next_search = now + 1.0
        found = find_process()
        if not found:
            return False
        pid, exe = found
        handle = _k32.OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_INFORMATION, False, pid)
        if not handle:
            raise OSError(f"プロセスを開けない（エラー {ctypes.get_last_error()}）")
        rdram = find_rdram(handle)
        if not rdram:  # ランチャーのメニュー中など
            _k32.CloseHandle(handle)
            return False
        self.handle, self.pid, self.rdram, self.exe = handle, pid, rdram, exe
        try:
            self.exe_size = exe.stat().st_size
        except OSError:
            self.exe_size = 0  # 版が分からないので、拡張データは使わない
        folder = data_folder(exe)
        self._mods = _JsonValue(folder / "mods.json", "latest_game_mode", "", keep_on_error=True)
        self._general = _JsonValue(folder / "general.json", "note_saving_mode", None, keep_on_error=False)
        self.mode = str(self._mods.get() or "")
        return True

    def _read_n64(self, va: int, n: int) -> bytes:
        """N64 の住所から n バイトを、N64 の並びで読む。"""
        offset = va - rd.KSEG0
        start, length = rd.aligned_range(offset, n)
        length = min(length, rd.RDRAM_SIZE - start)
        return rd.n64_slice(_read(self.handle, self.rdram + start, length), offset - start, n)

    def _read_names(self) -> dict[int, str]:
        """ステージ名。読めないものは入れない（取得状況の表示は止めない）。"""
        names: dict[int, str] = {}
        try:
            table = rd.parse_name_table(self._read_n64(rd.ADDR_NAME_TABLE, rd.NAME_TABLE_SIZE))
        except OSError:
            return names
        for level, ptr in table.items():
            try:
                names[level] = rd.decode_name(self._read_n64(ptr, rd.NAME_LIMIT))
            except OSError:
                pass
        return names

    def _resolve_one_map(
        self,
        pages: dict[int, bytes],
        entry: int,
        target_fn: int,
        max_id: int,
        ram_size: int,
    ) -> dict[int, list[int]] | None:
        while True:
            try:
                return rd.resolve_level_map(pages, entry, target_fn, max_id, ram_size=ram_size)
            except rd.MissingPageError as need:
                if len(pages) >= rd.HOOK_MAX_PAGES:
                    return None
                off = need.page - rd.KSEG0
                length = min(rd.HOOK_PAGE_SIZE, ram_size - off)
                if off < 0 or length <= 0:
                    return None
                try:
                    pages[need.page] = self._read_n64(need.page, length)
                except OSError:
                    return None

    def _refresh_hooks(self, ram_size: int = 0x800000) -> None:
        """集計関数（0x803211AC / 0x803213F8）が改造版にフックされていたら、割り当て表を解決する。"""
        try:
            span = self._read_n64(rd.HOOK_SPAN_ADDR, rd.HOOK_SPAN_SIZE)
        except OSError:
            return
        heads = rd.hook_heads(span)
        if heads == self._hook_heads:
            return
        self._hook_heads = heads
        jig_head, hc_head = heads
        pages: dict[int, bytes] = {}
        self._jiggy_map = (
            self._resolve_one_map(pages, rd.ADDR_JIGGY_LEVEL_TOTAL, rd.ADDR_JIGGY_IS_COLLECTED,
                                  rd.MAX_JIGGY_ID, ram_size)
            if rd.is_custom_hook(jig_head) else None
        )
        self._honeycomb_map = (
            self._resolve_one_map(pages, rd.ADDR_HC_LEVEL_TOTAL, rd.ADDR_HC_IS_COLLECTED,
                                  rd.MAX_HONEYCOMB_ID, ram_size)
            if rd.is_custom_hook(hc_head) else None
        )

    def read_state(self) -> bkdata.GameState | None:
        if not self.handle:
            raise OSError("接続していない")
        try:
            if not _has_signature(self.handle, self.rdram):
                raise OSError("ゲームのメモリが見つからなくなった（署名の不一致）")
            block = _read(self.handle, self.rdram + rd.BLOCK_ADDR - rd.KSEG0, rd.BLOCK_SIZE)
            extension = _read(self.handle, self.rdram + rd.ADDR_EXTENSION - rd.KSEG0, rd.EXTENSION_SIZE)
        except OSError:
            self.close()
            raise
        self._refresh_hooks()
        ret = rd.retention(extension, self.exe_size, self._general.get())
        st = rd.decode(block, ret, jiggy_map=self._jiggy_map, honeycomb_map=self._honeycomb_map)
        entered_menu = False
        if st is not None:
            entered_menu = st.current_level == rd.LEVEL_MENU and self._level != rd.LEVEL_MENU
            self._level = st.current_level
        self.mode = str(self._mods.get(force=entered_menu) or "")
        if self._filter.push(st) is st and st is not None:
            # 名前は写しに足す（フィルタが持つ値は、次の読みと比べるので変えない）
            self._state = replace(st, names=self._read_names())
        return self._state
