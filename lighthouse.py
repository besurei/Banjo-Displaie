"""Lighthouse（バンカズ PC ポート）のメモリから取得状況を読む。読むだけで、書き込みはしない。

読む場所は、起動時に exe と同梱の PDB（debug/Lighthouse.pdb）から割り出す:
  - 名前のある変数: jiggyscore, sHoneycombScore, D_80385F30 → PDB から
  - 名前の無い static: 名前のある取得関数の機械語（RIP 相対の参照）から
結果は exe の大きさと更新日時をキーにキャッシュする。
"""
from __future__ import annotations

import ctypes
import json
import os
import struct
import time
from ctypes import wintypes as w
from dataclasses import dataclass, asdict
from pathlib import Path

import bkdata

PROCESS_NAME = "lighthouse.exe"
PREFERRED_BASE = 0x140000000

# ---------------------------------------------------------------- PDB


class _SYMBOL_INFOW(ctypes.Structure):
    _fields_ = [
        ("SizeOfStruct", w.ULONG), ("TypeIndex", w.ULONG), ("Reserved", ctypes.c_uint64 * 2),
        ("Index", w.ULONG), ("Size", w.ULONG), ("ModBase", ctypes.c_uint64), ("Flags", w.ULONG),
        ("Value", ctypes.c_uint64), ("Address", ctypes.c_uint64), ("Register", w.ULONG),
        ("Scope", w.ULONG), ("Tag", w.ULONG), ("NameLen", w.ULONG), ("MaxNameLen", w.ULONG),
        ("Name", w.WCHAR * 1),
    ]


def pdb_lookup(exe: Path, names: list[str]) -> dict[str, tuple[int, int]]:
    """名前 → (RVA, サイズ)。見つからない名前は入らない。"""
    dbg = ctypes.WinDLL("dbghelp.dll")
    h = w.HANDLE(0x4A44)  # 実プロセスでなくてよい（任意の識別値）
    dbg.SymSetOptions(0x2 | 0x4)  # UNDNAME | DEFERRED_LOADS
    if not dbg.SymInitializeW(h, ctypes.c_wchar_p(str(exe.parent / "debug")), False):
        raise OSError("SymInitialize に失敗")
    try:
        dbg.SymLoadModuleExW.restype = ctypes.c_uint64
        dbg.SymLoadModuleExW.argtypes = [w.HANDLE, w.HANDLE, w.LPCWSTR, w.LPCWSTR,
                                         ctypes.c_uint64, w.DWORD, ctypes.c_void_p, w.DWORD]
        base = dbg.SymLoadModuleExW(h, None, str(exe), None, PREFERRED_BASE, 0, None, 0)
        if not base:
            raise OSError("PDB の読み込みに失敗（debug/Lighthouse.pdb があるか確認）")
        found: dict[str, tuple[int, int]] = {}
        CB = ctypes.WINFUNCTYPE(w.BOOL, ctypes.POINTER(_SYMBOL_INFOW), w.ULONG, ctypes.c_void_p)

        def cb(p, _size, _ctx):
            s = p.contents
            name = ctypes.wstring_at(ctypes.addressof(s) + _SYMBOL_INFOW.Name.offset, s.NameLen)
            name = name.rstrip("\0")  # NameLen に終端が含まれることがある
            if name in names and name not in found:
                found[name] = (s.Address - base, s.Size)
            return True

        fn = CB(cb)
        dbg.SymEnumSymbolsW.argtypes = [w.HANDLE, ctypes.c_uint64, w.LPCWSTR, CB, ctypes.c_void_p]
        for n in names:
            dbg.SymEnumSymbolsW(h, base, n, fn, None)
        return found
    finally:
        dbg.SymCleanup(h)


# ---------------------------------------------------------------- exe の機械語


class PeImage:
    def __init__(self, path: Path):
        self.data = path.read_bytes()
        pe = struct.unpack_from("<I", self.data, 0x3C)[0]
        nsec = struct.unpack_from("<H", self.data, pe + 6)[0]
        optsz = struct.unpack_from("<H", self.data, pe + 20)[0]
        sec = pe + 24 + optsz
        self.sections = []
        for i in range(nsec):
            _n, vsz, va, rsz, rptr = struct.unpack_from("<8sIIII", self.data, sec + i * 40)
            self.sections.append((va, max(vsz, rsz), rptr))

    def read(self, rva: int, n: int) -> bytes:
        for va, size, rptr in self.sections:
            if va <= rva < va + size:
                off = rptr + rva - va
                return self.data[off:off + n]
        raise ValueError(f"RVA {rva:#x} が exe の範囲外")


# RIP 相対で変数を参照する命令の形: (先頭バイト列, disp32 の位置, 命令長)
_RIP_PATTERNS = [
    (b"\x0f\xb6\x05", 3, 7),      # movzx eax, byte [rip+d]
    (b"\x48\x8d\x05", 3, 7),      # lea rax, [rip+d]
    (b"\x48\x8d\x0d", 3, 7),      # lea rcx, [rip+d]
    (b"\x8b\x05", 2, 6),          # mov eax, [rip+d]
    (b"\x66\x83\x3d", 3, 8),      # cmp word [rip+d], imm8
    (b"\x48\x0f\xbf\x05", 4, 8),  # movsx rax, word [rip+d]
]


def rip_refs(code: bytes, func_rva: int) -> list[tuple[int, bytes]]:
    """関数の機械語から、RIP 相対の参照先 RVA を出てくる順に返す。"""
    out = []
    i = 0
    while i < len(code):
        for head, dpos, length in _RIP_PATTERNS:
            if code.startswith(head, i) and i + length <= len(code):
                disp = struct.unpack_from("<i", code, i + dpos)[0]
                out.append((func_rva + i + length + disp, head))
                i += length - 1
                break
        if code[i:i + 1] == b"\xc3" and i > 0 and code[i - 1:i] != b"\x00":
            pass
        i += 1
    return out


def find_call_target(code: bytes, func_rva: int) -> int:
    i = code.index(b"\xe8")
    disp = struct.unpack_from("<i", code, i + 1)[0]
    return func_rva + i + 5 + disp


@dataclass
class Layout:
    jiggyscore: int
    honeycomb: int
    items: int
    level: int
    note_scores: int
    note_scores_size: int
    save_slot: int        # s16: 今のファイル番号
    save_array: int       # ファイルごとの保存データの先頭
    save_stride: int
    jinjo_offset: int     # 保存データの中の jinjoRetention の位置
    # 改造版の設定（見つからなければ 0）
    map_var: int = 0              # 今のマップ番号（gsworld_getMap の参照先、s32）
    level_table: int = 0          # D_8036C58C: 一時停止画面の {level, x, char*} x 13
    hack_names: int = 0           # sLevelNames: char* x 13（改造版のステージ名、無ければ NULL）
    hack_loaded: int = 0          # sGameConfigLoaded
    jiggies_per_world: int = 0    # 以下 s32、-1 = 改造版の指定なし
    notes_max: int = 0
    honeycombs_per_world: int = 0
    special_level: int = 0


def resolve_layout(exe: Path) -> Layout:
    syms = pdb_lookup(exe, [
        "jiggyscore", "sHoneycombScore", "D_80385F30", "level_get",
        "itemscore_noteScores_get", "itemscore_noteScores_getSizeAndPtr",
        "port_jinjoRetention_getSizeAndPtr", "gsworld_getMap", *_OPTIONAL_SYMS.values(),
    ])
    need = ["jiggyscore", "sHoneycombScore", "D_80385F30", "level_get",
            "itemscore_noteScores_get", "itemscore_noteScores_getSizeAndPtr"]
    missing = [n for n in need if n not in syms]
    if missing:
        raise LookupError("PDB に見つからない名前: " + ", ".join(missing))
    img = PeImage(exe)

    lv_rva = syms["level_get"][0]
    level = rip_refs(img.read(lv_rva, 16), lv_rva)[0][0]

    ns_rva = syms["itemscore_noteScores_get"][0]
    note_scores = rip_refs(img.read(ns_rva, 16), ns_rva)[0][0]
    sz_rva = syms["itemscore_noteScores_getSizeAndPtr"][0]
    sz_code = img.read(sz_rva, 24)
    k = sz_code.index(b"\xc7\x01")  # mov dword [rcx], imm32
    note_size = struct.unpack_from("<I", sz_code, k + 2)[0]
    if rip_refs(sz_code, sz_rva)[0][0] != note_scores:
        raise LookupError("noteScores の位置が2つの関数で食い違う")

    save_slot = save_array = save_stride = jinjo_offset = 0
    if "port_jinjoRetention_getSizeAndPtr" in syms:
        jr = syms["port_jinjoRetention_getSizeAndPtr"][0]
        jr_code = img.read(jr, 64)
        target = find_call_target(jr_code, jr)
        k = jr_code.index(b"\x4c\x8d\x80")  # lea r8, [rax+imm32]
        jinjo_offset = struct.unpack_from("<I", jr_code, k + 3)[0]
        t_code = img.read(target, 64)
        refs = rip_refs(t_code, target)
        slots = [r for r, h in refs if h in (b"\x66\x83\x3d", b"\x48\x0f\xbf\x05")]
        arrays = [r for r, h in refs if h == b"\x48\x8d\x0d"]
        k = t_code.index(b"\x48\x69\xc0")  # imul rax, rax, imm32
        save_stride = struct.unpack_from("<I", t_code, k + 3)[0]
        if slots and arrays and len(set(slots)) == 1:
            save_slot, save_array = slots[0], arrays[0]

    optional = {field: syms[name][0] for field, name in _OPTIONAL_SYMS.items() if name in syms}
    if "gsworld_getMap" in syms:
        gm = syms["gsworld_getMap"][0]
        refs = rip_refs(img.read(gm, 8), gm)
        if refs:
            optional["map_var"] = refs[0][0]
    return Layout(
        jiggyscore=syms["jiggyscore"][0], honeycomb=syms["sHoneycombScore"][0],
        items=syms["D_80385F30"][0], level=level, note_scores=note_scores,
        note_scores_size=note_size, save_slot=save_slot, save_array=save_array,
        save_stride=save_stride, jinjo_offset=jinjo_offset, **optional,
    )


# Layout の欄 → PDB の名前（無い版の Lighthouse でも動くよう、任意扱い）
_OPTIONAL_SYMS = {
    "level_table": "D_8036C58C", "hack_names": "sLevelNames", "hack_loaded": "sGameConfigLoaded",
    "jiggies_per_world": "sJiggiesPerWorld", "notes_max": "sNotesMax",
    "honeycombs_per_world": "sHoneycombsPerWorld", "special_level": "sSpecialLevel",
}


def cached_layout(exe: Path, cache_file: Path) -> Layout:
    st = exe.stat()
    key = f"v3-{st.st_size}-{int(st.st_mtime)}"  # v2: 改造版の設定、v3: マップ番号
    try:
        data = json.loads(cache_file.read_text(encoding="utf-8"))
        if data.get("key") == key:
            return Layout(**data["layout"])
    except (OSError, ValueError, KeyError, TypeError):
        pass
    lay = resolve_layout(exe)
    cache_file.write_text(json.dumps({"key": key, "layout": asdict(lay)}, indent=1), encoding="utf-8")
    return lay


# ---------------------------------------------------------------- プロセス

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
TH32CS_SNAPPROCESS = 0x2
TH32CS_SNAPMODULE = 0x8 | 0x10
PROCESS_VM_READ = 0x10
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", w.DWORD), ("cntUsage", w.DWORD), ("th32ProcessID", w.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", w.DWORD),
                ("cntThreads", w.DWORD), ("th32ParentProcessID", w.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", w.DWORD),
                ("szExeFile", w.WCHAR * 260)]


class _MODULEENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", w.DWORD), ("th32ModuleID", w.DWORD), ("th32ProcessID", w.DWORD),
                ("GlblcntUsage", w.DWORD), ("ProccntUsage", w.DWORD),
                ("modBaseAddr", ctypes.c_void_p), ("modBaseSize", w.DWORD),
                ("hModule", w.HMODULE), ("szModule", w.WCHAR * 256), ("szExePath", w.WCHAR * 260)]


_k32.CreateToolhelp32Snapshot.restype = w.HANDLE
_k32.OpenProcess.restype = w.HANDLE
_k32.ReadProcessMemory.argtypes = [w.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                   ctypes.POINTER(ctypes.c_size_t)]
INVALID = w.HANDLE(-1).value


def find_process() -> tuple[int, int, Path] | None:
    """(pid, モジュールの基点, exe のパス)。動いていなければ None。"""
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if snap == INVALID:
        return None
    pid = 0
    try:
        e = _PROCESSENTRY32W(dwSize=ctypes.sizeof(_PROCESSENTRY32W))
        ok = _k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.szExeFile.lower() == PROCESS_NAME:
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
            return pid, m.modBaseAddr, Path(m.szExePath)
    finally:
        _k32.CloseHandle(snap)
    return None


class LighthouseReader:
    def __init__(self, cache_file: Path):
        self.cache_file = cache_file
        self.handle = None
        self.base = 0
        self.pid = 0
        self._next_search = 0.0
        self.layout: Layout | None = None
        self.exe: Path | None = None

    def close(self):
        if self.handle:
            _k32.CloseHandle(self.handle)
        self.handle = None
        self.pid = 0

    def _alive(self) -> bool:
        """開いているプロセスがまだ動いているか。"""
        code = w.DWORD()
        ok = _k32.GetExitCodeProcess(w.HANDLE(self.handle), ctypes.byref(code))
        return bool(ok) and code.value == STILL_ACTIVE

    def attach(self) -> bool:
        if self.handle and self._alive():  # つながっている間は、全プロセスの検索を省く
            return True
        now = time.monotonic()
        if now < self._next_search:  # 起動を待つ間の検索は、1秒に1回で足りる
            return False
        self._next_search = now + 1.0
        found = find_process()
        if not found:
            self.close()
            return False
        pid, base, exe = found
        if pid == self.pid and self.handle:
            return True
        self.close()
        h = _k32.OpenProcess(PROCESS_VM_READ | PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not h:
            raise OSError(f"プロセスを開けない（エラー {ctypes.get_last_error()}）")
        if self.exe != exe or self.layout is None:
            self.layout = cached_layout(exe, self.cache_file)
            self.exe = exe
        self.handle, self.base, self.pid = h, base, pid
        return True

    def _read(self, rva: int, n: int) -> bytes:
        return self._read_abs(self.base + rva, n)

    def _read_abs(self, addr: int, n: int) -> bytes:
        buf = (ctypes.c_char * n)()
        got = ctypes.c_size_t()
        if not _k32.ReadProcessMemory(self.handle, ctypes.c_void_p(addr), buf, n, ctypes.byref(got)) \
                or got.value != n:
            raise OSError(f"読み取り失敗 {addr:#x}（エラー {ctypes.get_last_error()}）")
        return bytes(buf)

    def read_state(self) -> bkdata.GameState:
        lay = self.layout
        assert lay is not None
        jig = self._read(lay.jiggyscore, 13)
        hc = self._read(lay.honeycomb, 3)
        notes = self._read(lay.note_scores, lay.note_scores_size)
        items = list(struct.unpack(f"<{bkdata.ITEM_COUNT}i", self._read(lay.items, 4 * bkdata.ITEM_COUNT)))
        level = self._read(lay.level, 1)[0]
        ret = None
        if lay.save_slot and lay.save_stride:
            slot = struct.unpack("<h", self._read(lay.save_slot, 2))[0]
            if 0 <= slot <= 3:
                addr = self.base + lay.save_array + slot * lay.save_stride + lay.jinjo_offset
                ret = self._read_abs(addr, 16)
        st = bkdata.from_raw(jig, hc, notes, items, level, ret)
        st.source = "lighthouse"
        if lay.map_var:
            st.current_map = self._read_s32(lay.map_var)
        self._read_hack_meta(st)
        return st

    def _read_cstr(self, addr: int, limit: int = 64) -> str:
        raw = self._read_abs(addr, limit)
        return raw.split(b"\0", 1)[0].decode("latin-1", errors="replace")

    def _read_s32(self, rva: int) -> int:
        return struct.unpack("<i", self._read(rva, 4))[0]

    def _read_hack_meta(self, st: bkdata.GameState) -> None:
        """ステージ名と、改造版の上限値を読む。失敗しても本体の表示は止めない。"""
        lay = self.layout
        if not lay.level_table:
            return
        table = self._read(lay.level_table, 16 * 13)
        hack_ptrs = self._read(lay.hack_names, 8 * 13) if lay.hack_names else bytes(8 * 13)
        for i in range(13):
            # struct1Cs_1: u8 level, (1), s16 幅, (4), char* name … exe の生バイトで確認済み
            level = table[i * 16]
            name_ptr = struct.unpack_from("<Q", table, i * 16 + 8)[0]
            if not 1 <= level <= 11:
                continue
            hack_ptr = struct.unpack_from("<Q", hack_ptrs, i * 8)[0]
            try:
                if hack_ptr:
                    st.names[level] = self._read_cstr(hack_ptr)
                    st.hack_named.add(level)
                elif name_ptr:
                    st.names[level] = self._read_cstr(name_ptr)
            except OSError:
                pass
        loaded = bool(lay.hack_loaded and self._read(lay.hack_loaded, 1)[0])
        if loaded:
            for field in ("jiggies_per_world", "notes_max", "honeycombs_per_world", "special_level"):
                rva = getattr(lay, field)
                if rva:
                    setattr(st, field, self._read_s32(rva))

    def debug_dump(self) -> dict:
        lay = self.layout
        assert lay is not None
        out = {"pid": self.pid, "base": hex(self.base), "layout": {k: hex(v) for k, v in asdict(lay).items()}}
        out["jiggyscore"] = self._read(lay.jiggyscore, 26).hex(" ")
        out["honeycomb"] = self._read(lay.honeycomb, 3).hex(" ")
        out["note_scores"] = list(self._read(lay.note_scores, lay.note_scores_size))
        out["items"] = list(struct.unpack(f"<{bkdata.ITEM_COUNT}i", self._read(lay.items, 4 * bkdata.ITEM_COUNT)))
        out["level"] = self._read(lay.level, 1)[0]
        if lay.save_slot:
            slot = struct.unpack("<h", self._read(lay.save_slot, 2))[0]
            out["save_slot"] = slot
            if 0 <= slot <= 3:
                addr = self.base + lay.save_array + slot * lay.save_stride + lay.jinjo_offset
                out["jinjo_retention"] = list(self._read_abs(addr, 16))
        return out


if __name__ == "__main__":
    import sys
    # 使い方: python lighthouse.py <Lighthouse.exe>（省略時は環境変数 BK_GAME_DIR の下の Lighthouse.exe）
    if len(sys.argv) > 1:
        exe = Path(sys.argv[1])
    elif os.environ.get("BK_GAME_DIR"):
        exe = Path(os.environ["BK_GAME_DIR"]) / "Lighthouse.exe"
    else:
        sys.exit("Lighthouse.exe のパスを引数で渡すか、環境変数 BK_GAME_DIR を設定してください")
    lay = resolve_layout(exe)
    print({k: hex(v) for k, v in asdict(lay).items()})
    r = LighthouseReader(Path(os.environ.get("TEMP", ".")) / "jiggy_layout_test.json")
    if r.attach():
        print(json.dumps(r.debug_dump(), indent=1))
    else:
        print("Lighthouse は起動していない")
