"""RetroArch のネットワークコマンドの読み取りの試験。

本物の UDP（127.0.0.1 の空き番号）で、偽の RetroArch（1.22.2 の返事の形）と話させる。
時計とプロセスの検索だけ差し替える。
"""
import pathlib
import socket
import struct
import sys
import time as real_time

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

import bkdata  # noqa: E402
import recomp  # noqa: E402
import recomp_data as rd  # noqa: E402
import retroarch as ra  # noqa: E402
from test_recomp_data import BK4_SAMPLE_HC, BK4_SAMPLE_JIGGY, build_table_hook_ram  # noqa: E402

RAM8 = 0x800000
NAMES = {1: "MUMBO'S MOUNTAIN", 2: "TREASURE TROVE COVE", 3: "CLANKER'S CAVERN", 4: "BUBBLEGLOOP SWAMP",
         5: "FREEZEEZY PEAK", 6: "GRUNTILDA'S LAIR", 7: "GOBI'S VALLEY", 8: "CLICK CLOCK WOOD",
         9: "RUSTY BUCKET BAY", 10: "MAD MONSTER MANSION", 11: "SPIRAL MOUNTAIN"}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def monotonic(self):
        return self.t


class FakeRetroArch:
    """RetroArch 1.22.2 の返事の形をまねる。core="mupen"（メモリマップあり）／"parallel"（なし）。"""

    def __init__(self, core="mupen", signature=True, names=NAMES):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.setblocking(False)
        self.port = self.sock.getsockname()[1]
        self.core = core
        self.mem = bytearray(RAM8)
        self.size = RAM8
        self.silent = False
        self.status = "GET_STATUS PLAYING nintendo_64,Banjo-Kazooie (USA),crc32=ad429961"
        self.commands: list[str] = []
        self.violations: list[str] = []
        self.before_reply: list[bytes] = []  # 次の返事の前に送る、関係ない返事
        self.drop = 0                        # この数だけ黙る
        self.short = False                   # バイト数の足りない返事を返す
        if signature:
            self.mem[rd.SIG_OFFSET:rd.SIG_OFFSET + 12] = rd.SIGNATURE
        self.w(rd.RAM_SIZE_ADDR, struct.pack(">I", RAM8))
        table, at = b"", 0x80300000
        for lv in range(1, 12):
            s = names.get(lv, "").encode("latin-1") + b"\0"
            self.w(at, s)
            table += struct.pack(">BBhI", 1, lv, 0, at)
            at += (len(s) + 7) & ~3
        self.w(rd.ADDR_NAME_TABLE, table + bytes(16))
        self.set_level(13, 0x91)

    def w(self, va, data):
        off = va - rd.KSEG0
        for i, b in enumerate(data):
            self.mem[(off + i) ^ 3] = b

    def set_level(self, level, map_id):
        self.w(rd.ADDR_LEVEL, bytes([level]))
        self.w(rd.ADDR_MAP, struct.pack(">i", map_id))

    def set_jiggy(self, jig_id):
        off = rd.ADDR_JIGGY - rd.KSEG0 + (jig_id - 1) // 8
        self.mem[off ^ 3] |= 1 << (jig_id & 7)

    def set_honeycomb(self, hc_id):
        off = rd.ADDR_HONEYCOMB - rd.KSEG0 + (hc_id - 1) // 8
        self.mem[off ^ 3] |= 1 << (hc_id & 7)

    def install_bk4_hooks(self):
        hooked = build_table_hook_ram(BK4_SAMPLE_JIGGY, BK4_SAMPLE_HC)
        for va, n in ((rd.HOOK_SPAN_ADDR, rd.HOOK_SPAN_SIZE), (0x80783000, 0x1000), (0x80791000, 0x1000)):
            off = va - rd.KSEG0
            self.w(va, bytes(hooked[off:off + n]))

    def serve(self):
        if self.sock.fileno() == -1:  # 終了した RetroArch
            return
        while True:
            try:
                data, addr = self.sock.recvfrom(4096)
            except (BlockingIOError, ConnectionResetError):
                return
            text = data.decode()
            self.commands.append(text)
            if self.silent:
                continue
            if self.drop:
                self.drop -= 1
                continue
            reply = self.answer(text)
            for extra in self.before_reply:
                self.sock.sendto(extra, addr)
            self.before_reply = []
            if reply is not None:
                self.sock.sendto(reply.encode(), addr)

    def answer(self, text):
        parts = text.split()
        cmd = parts[0]
        if cmd not in ra.ALLOWED:
            self.violations.append(f"命令 {text}")
            return None
        if cmd == "GET_STATUS":
            return self.status
        if "CONTENTLESS" in self.status:
            return f"{cmd} {int(parts[1], 16):x} -1"
        addr, n = int(parts[1], 16), int(parts[2])
        if addr % 4 or n % 4 or addr + n > self.size:
            self.violations.append(f"範囲 {text}")  # 1.22.2 の READ_CORE_RAM は、はみ出して読んでしまう
        if cmd == ra.READ_MEMORY and self.core == "parallel":
            return f"{cmd} {addr:x} -1 no memory map defined"
        if addr >= self.size:
            return f"{cmd} {addr:x} -1" + (" no descriptor for address" if cmd == ra.READ_MEMORY else "")
        if self.short:
            n -= 4
        data = self.mem[addr:addr + n]
        return f"{cmd} {addr:x} " + " ".join(f"{b:02X}" for b in data)

    def close(self):
        self.sock.close()


@pytest.fixture
def env(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(ra, "time", clock)
    proc = {"found": (4321, pathlib.Path("C:/RetroArch/retroarch.exe"))}
    monkeypatch.setattr(recomp, "find_process", lambda name=None: proc["found"] if name == ra.PROCESS_NAME else None)
    servers = []

    def make(**kw):
        s = FakeRetroArch(**kw)
        servers.append(s)
        r = ra.RetroArchReader(port=s.port)
        return s, r

    yield clock, proc, make
    for s in servers:
        s.close()


def step(clock, reader, server, n=1, dt=0.05):
    """画面の周期 n 回分。attach と read_state を画面と同じ順で呼ぶ。返り値は最後の状態。"""
    st = None
    for _ in range(n):
        if reader.attach():
            st = reader.read_state()
        else:
            st = None
        real_time.sleep(0.002)  # ループバックで返事が届く間
        server.serve()
        real_time.sleep(0.002)
        clock.t += dt
    return st


def live(clock, reader, server, limit=60):
    for _ in range(limit):
        st = step(clock, reader, server)
        if st is not None:
            return st
    raise AssertionError(f"つながらない phase={reader.phase} hint={reader.hint} cmds={server.commands[-5:]}")


# ---------------------------------------------------------------- 返事の解読
@pytest.mark.parametrize("reply, want", [
    ("GET_STATUS PLAYING nintendo_64,Banjo-Kazooie (USA),crc32=ad429961",
     ra.Status("PLAYING", "nintendo_64", "Banjo-Kazooie (USA)", "ad429961")),
    ("GET_STATUS PAUSED nintendo_64,BK, hack, v1,crc32=1", ra.Status("PAUSED", "nintendo_64", "BK, hack, v1", "1")),
    ("GET_STATUS PLAYING nintendo_64,Old Build", ra.Status("PLAYING", "nintendo_64", "Old Build", "")),
    ("GET_STATUS CONTENTLESS", ra.Status("CONTENTLESS")),
    ("GET_STATUS\n", None), ("READ_CORE_MEMORY 318 00", None), ("GET_STATUS SLEEPING x", None), ("", None),
])
def test_parse_status(reply, want):
    assert ra.parse_status(reply) == want


@pytest.mark.parametrize("reply, want", [
    ("READ_CORE_MEMORY 318 00 00 80 00\n", bytes([0, 0, 0x80, 0])),
    ("READ_CORE_MEMORY 318 -1 no memory map defined", "no memory map defined"),
    ("READ_CORE_RAM 318 -1", None),                     # 命令が違う
    ("READ_CORE_MEMORY 31c 00 00 80 00", None),         # 住所が違う（遅れて届いた別の返事）
    ("READ_CORE_MEMORY 318 00 00 80", None),            # バイト数が足りない
    ("READ_CORE_MEMORY 318 00 00 80 0", None),          # 形が壊れている
    ("READ_CORE_MEMORY 318 00 00 80 ZZ", None),
    ("READ_CORE_MEMORY xyz 00 00 80 00", None),
    ("READ_CORE_MEMORY 318", None),
])
def test_parse_read(reply, want):
    got = ra.parse_read(reply, "READ_CORE_MEMORY", 0x318, 4)
    assert got == (want if want != "no memory map defined" else "no memory map defined")


def test_parse_read_error_without_reason():
    assert ra.parse_read("READ_CORE_RAM 318 -1", "READ_CORE_RAM", 0x318, 4) == ""


def test_clamp_read_never_leaves_ram():
    assert ra.clamp_read(0x300000, 64, RAM8) == (0x300000, 64)
    assert ra.clamp_read(0x300001, 64, RAM8) == (0x300000, 68)
    assert ra.clamp_read(RAM8 - 10, 64, RAM8) == (RAM8 - 12, 12)
    assert ra.clamp_read(RAM8, 4, RAM8) is None
    assert ra.clamp_read(-4, 4, RAM8) is None
    assert ra.clamp_read(0x10, 4, 0) is None


def test_ram_size_and_looks_like_bk():
    assert ra.ram_size(struct.pack("<I", 0x800000)) == 0x800000
    assert ra.ram_size(struct.pack("<I", 0x400000)) == 0x400000
    assert ra.ram_size(struct.pack("<I", 0x123)) == 0
    assert ra.looks_like_bk(True, 0, b"")
    assert not ra.looks_like_bk(False, 0, bytes(rd.NAME_TABLE_SIZE))
    assert not ra.looks_like_bk(False, RAM8, bytes(rd.NAME_TABLE_SIZE))


# ---------------------------------------------------------------- つながるまで
@pytest.mark.parametrize("core, command", [("mupen", ra.READ_MEMORY), ("parallel", ra.READ_RAM)])
def test_attach_reads_state_names_and_mode(env, core, command):
    clock, _, make = env
    server, reader = make(core=core)
    server.set_level(1, 0x02)
    server.set_jiggy(1)
    st = live(clock, reader, server)
    assert reader.command == command
    assert st.source == "retroarch" and reader.mode == "Banjo-Kazooie (USA)"
    assert st.current_level == 1 and st.levels[1].jiggy_count == 1
    assert st.names[3] == "CLANKER'S CAVERN" and len(st.names) == 11
    assert server.violations == []
    assert {c.split()[0] for c in server.commands} <= set(ra.ALLOWED)


def test_signature_rewritten_hack_found_by_name_table(env):
    clock, _, make = env
    server, reader = make(signature=False, names={lv: f"HACK {lv}" for lv in range(1, 12)})
    st = live(clock, reader, server)
    assert st.names[1] == "HACK 1" and server.violations == []


def test_name_near_end_of_ram_is_clamped(env):
    clock, _, make = env
    server, reader = make()
    # 名前の住所を RAM の終わりの近くへ（1.22.2 の READ_CORE_RAM は、はみ出して読んでしまう）
    tail = rd.KSEG0 + RAM8 - 6
    server.w(tail, b"END\0\0\0")
    raw = bytearray(rd.unswap(bytes(server.mem[rd.ADDR_NAME_TABLE - rd.KSEG0:][:rd.NAME_TABLE_SIZE])))
    struct.pack_into(">I", raw, 4, tail)
    server.w(rd.ADDR_NAME_TABLE, bytes(raw))
    st = live(clock, reader, server)
    assert st.names[1] == "END" and server.violations == []


def test_no_process_no_traffic_and_no_hint(env):
    clock, proc, make = env
    server, reader = make()
    proc["found"] = None
    for _ in range(40):
        assert step(clock, reader, server) is None
    assert server.commands == [] and reader.hint == "" and reader.link is None


def test_netcmd_off_hint_and_backoff(env):
    clock, _, make = env
    server, reader = make()
    server.silent = True
    step(clock, reader, server, 15)   # 0.5 秒待って返事なし。でも起動の途中かもしれない
    assert reader.hint == ""
    for _ in range(200):              # 見つけてから 5 秒を過ぎても黙っていたら案内する
        step(clock, reader, server)
        if reader.hint:
            break
    assert reader.hint == ra.HINT_NETCMD and reader.phase == "idle"
    assert 5.0 <= clock.t - 1000.0 <= 7.0
    sent = len(server.commands)
    step(clock, reader, server, 40)   # 2 秒: 聞き直さない
    assert len(server.commands) == sent
    step(clock, reader, server, 30)   # 3 秒を過ぎたら、もう一度だけ聞く
    assert len(server.commands) == sent + 1
    server.silent = False
    for _ in range(120):              # 黙っていた分の待ちと、次に聞くまでの間
        step(clock, reader, server)
        if reader.hint == "":
            break
    assert reader.phase in ("ident", "live")  # 返事が来た時点で案内は消える（確かめ終わる前でも）
    live(clock, reader, server)
    assert reader.hint == ""


@pytest.mark.parametrize("status, hint", [
    ("GET_STATUS PLAYING super_nintendo,Some Game,crc32=1", ra.HINT_NOT_BK),
    ("GET_STATUS CONTENTLESS", ""),
])
def test_other_system_or_no_content(env, status, hint):
    clock, _, make = env
    server, reader = make()
    server.status = status
    step(clock, reader, server, 30)
    assert reader.phase == "idle" and reader.hint == hint
    assert all(c == "GET_STATUS" for c in server.commands)


def test_other_n64_game_is_not_bk(env):
    clock, _, make = env
    server, reader = make(signature=False)
    server.mem[:] = bytes(RAM8)
    server.w(rd.RAM_SIZE_ADDR, struct.pack(">I", RAM8))
    server.status = "GET_STATUS PLAYING nintendo_64,Super Mario 64 (USA),crc32=3ce60709"
    step(clock, reader, server, 10)
    assert reader.hint == ""  # 1 回目は起動の途中かもしれないので、まだ案内しない
    step(clock, reader, server, 140)
    assert reader.phase == "idle" and reader.hint == ra.HINT_NOT_BK and server.violations == []


def test_booting_game_gets_no_hint_then_connects(env):
    """ROM を読み込んだ直後（RAM がまだ空）は案内を出さず、ゲームが立ち上がったらつながる。"""
    clock, _, make = env
    server, reader = make()
    real_mem = bytes(server.mem)
    server.mem[:] = bytes(RAM8)
    for _ in range(80):
        step(clock, reader, server)
        assert reader.hint == ""
    server.mem[:] = real_mem
    assert live(clock, reader, server) is not None


def test_booting_ram_size_before_signature_and_names_does_not_show_hint(env):
    """BK4 は RAM サイズが読めても、署名と名前の表がまだ空のことがある。"""
    clock, _, make = env
    server, reader = make(names={lv: f"BK4 STAGE {lv}" for lv in range(1, 12)})
    ready = bytes(server.mem)
    server.mem[:] = bytes(RAM8)
    server.w(rd.RAM_SIZE_ADDR, struct.pack(">I", RAM8))
    for _ in range(80):
        assert step(clock, reader, server) is None
        assert reader.hint == ""
    server.mem[:] = ready
    st = live(clock, reader, server)
    assert len(st.names) == 11 and st.names[1] == "BK4 STAGE 1"


def test_booting_signature_before_name_table_waits_for_names(env):
    """署名は入ったが名前の表がまだ空（実測で約 0.8 秒）のときはつながず、表が入ってから名前ごと読む。"""
    clock, _, make = env
    server, reader = make()
    real_mem = bytes(server.mem)
    server.w(rd.ADDR_NAME_TABLE, bytes(rd.NAME_TABLE_SIZE))
    for _ in range(60):
        assert step(clock, reader, server) is None
        assert reader.hint == ""
    server.mem[:] = real_mem
    st = live(clock, reader, server)
    assert len(st.names) == 11 and st.names[1] == "MUMBO'S MOUNTAIN"


def test_read_memory_silent_falls_back_to_read_ram(env):
    """GET_STATUS には答えるのに READ_CORE_MEMORY に答えない版でも、案内を出さずに READ_CORE_RAM で読む。"""
    clock, _, make = env
    server, reader = make()
    original = server.answer
    server.answer = lambda text: None if text.startswith(ra.READ_MEMORY) else original(text)
    st = live(clock, reader, server, limit=80)
    assert reader.command == ra.READ_RAM and st is not None and reader.hint == ""


# ---------------------------------------------------------------- つながったあと
def test_stale_and_foreign_replies_are_ignored(env):
    clock, _, make = env
    server, reader = make()
    server.set_level(1, 0x02)
    live(clock, reader, server)
    junk = rd.BLOCK_ADDR - rd.KSEG0
    bad = bytearray(server.mem[junk:junk + rd.BLOCK_SIZE])
    bad[(rd.ADDR_LEVEL - rd.BLOCK_ADDR) ^ 3] = 9
    for _ in range(10):
        server.before_reply = [  # 遅れて届いた別の住所の返事・前の GET_STATUS の返事・壊れた返事
            f"READ_CORE_MEMORY {junk + 4:x} " + " ".join(f"{b:02X}" for b in bad[:16]),
            server.status,
            "READ_CORE_MEMORY 3832c0 00",
            "READ_CORE_RAM 3832c0 " + " ".join(f"{b:02X}" for b in bad),
        ]
        server.before_reply = [x.encode() for x in server.before_reply]
        st = step(clock, reader, server)
    assert st.current_level == 1 and reader.mode == "Banjo-Kazooie (USA)"


def test_short_reply_is_not_used(env):
    clock, _, make = env
    server, reader = make()
    server.set_level(1, 0x02)
    live(clock, reader, server)
    server.short = True
    server.set_level(2, 0x07)
    for _ in range(8):
        st = step(clock, reader, server)
        assert st is not None and st.current_level == 1  # 足りない返事では変えない（前の値のまま）


def test_brief_silence_keeps_values_then_drops(env):
    clock, _, make = env
    server, reader = make()
    server.set_level(1, 0x02)
    live(clock, reader, server)
    server.silent = True
    kept = [step(clock, reader, server) for _ in range(50)]  # 2.5 秒（RetroArch が詰まった）
    assert all(s is not None and s.current_level == 1 for s in kept)
    for _ in range(30):
        st = step(clock, reader, server)
    assert reader.hint == ""  # さっきまで答えていた相手には「有効にして」の案内を出さない
    assert st is None and reader.phase == "idle" and reader._state is None
    server.silent = False
    assert live(clock, reader, server, limit=200).current_level == 1


def test_one_dropped_packet_does_not_flicker(env):
    clock, _, make = env
    server, reader = make()
    server.set_level(1, 0x02)
    live(clock, reader, server)
    for _ in range(5):
        server.drop = 1
        for _ in range(12):
            assert step(clock, reader, server) is not None


def test_rom_swap_drops_memory_and_rereads(env):
    clock, _, make = env
    server, reader = make()
    server.set_level(1, 0x02)
    live(clock, reader, server)
    server.status = "GET_STATUS PLAYING nintendo_64,BK Nostalgia 64,crc32=12345678"
    server.w(rd.ADDR_NAME_TABLE + 4, struct.pack(">I", 0x80300000))
    dropped = False
    for _ in range(40):
        st = step(clock, reader, server)
        dropped |= st is None
        if st is not None and reader.mode == "BK Nostalgia 64":
            break
    assert dropped and reader.mode == "BK Nostalgia 64"


def test_content_closed_drops_to_waiting(env):
    clock, _, make = env
    server, reader = make()
    live(clock, reader, server)
    server.status = "GET_STATUS CONTENTLESS"
    for _ in range(30):
        st = step(clock, reader, server)
    assert st is None and reader.phase == "idle" and reader.mode == ""


def test_retroarch_quit_port_closed(env):
    clock, proc, make = env
    server, reader = make()
    live(clock, reader, server)
    server.close()  # RetroArch を終了した（Windows では受け取りが ConnectionResetError になる）
    proc["found"] = None
    for _ in range(40):
        st = step(clock, reader, server)
    assert st is None and reader.phase == "idle" and reader.hint == ""


def test_close_resets_and_reattaches(env):
    clock, _, make = env
    server, reader = make()
    live(clock, reader, server)
    reader.close()
    assert reader.phase == "idle" and reader.mode == "" and reader.link is None
    with pytest.raises(OSError):
        reader.read_state()
    clock.t += 2
    assert live(clock, reader, server) is not None


def test_calls_never_wait_on_the_network(env):
    clock, _, make = env
    server, reader = make()
    server.silent = True
    worst = 0.0
    for _ in range(60):
        t0 = real_time.perf_counter()
        if reader.attach():
            reader.read_state()
        worst = max(worst, real_time.perf_counter() - t0)
        server.serve()
        clock.t += 0.05
    assert worst < 0.02


def test_only_read_commands_are_ever_sent(env):
    clock, _, make = env
    server, reader = make()
    live(clock, reader, server)
    step(clock, reader, server, 60)
    assert server.violations == []
    with pytest.raises(ValueError):
        reader._send(ra._Ask("x", "WRITE_CORE_MEMORY", 0x318, 4))


def test_state_needs_two_equal_reads(env):
    """切り替え途中の1回だけの読みは出さない（Recompiled / Project64 と同じ）。"""
    clock, _, make = env
    server, reader = make()
    server.set_level(1, 0x02)
    live(clock, reader, server)
    seen = []
    for i in range(30):
        if i == 10:
            server.set_jiggy(5)
            orig = server.answer
            # 1 回だけ、ステージ番号が崩れた読みを返す
            once = {"done": False}

            def answer(text, orig=orig, once=once):
                r = orig(text)
                if not once["done"] and text.startswith(ra.READ_MEMORY + " 3832C0"):
                    once["done"] = True
                    parts = r.split()
                    idx = 2 + ((rd.ADDR_LEVEL - rd.BLOCK_ADDR) ^ 3)
                    parts[idx] = "EE"
                    return " ".join(parts)
                return r
            server.answer = answer
        st = step(clock, reader, server)
        seen.append(st.current_level if st else None)
    assert set(seen) == {1}
    assert st.levels[1].jiggy_count == 1 and bkdata.bit_is_set(bytes(13), 1) is False


@pytest.mark.parametrize("core", ["mupen", "parallel"])
def test_bk4_hook_mapping_mupen_and_parallel(env, core):
    """RetroArch（Mupen / ParallelN64）でも BK4 フックを非同期解決し、正しいステージへ加算する。"""
    clock, _, make = env
    server, reader = make(core=core)
    server.install_bk4_hooks()
    server.set_level(4, 0x0D)
    server.set_jiggy(85)     # Spiral Village（level 4）の Kurkoin（バニラでは level 9 枠）
    server.set_jiggy(21)     # Honeycomb Land（level 11）の Kurkoin
    server.set_honeycomb(7)  # Witchless Wilds（level 6）のハニカム
    st = live(clock, reader, server, limit=80)
    assert server.violations == []
    assert st.levels[4].jiggy_count == 1 and st.levels[9].jiggy_count == 0
    assert st.levels[11].jiggy_count == 1 and st.jiggy_total == 2
    assert st.levels[6].honeycomb_count == 1


def test_bk4_late_hook_detected_after_live(env):
    """起動直後はバニラで接続し、後から BK4 フックが入った場合も 1 秒周期の確認で自動反映される。"""
    clock, _, make = env
    server, reader = make()
    server.w(rd.ADDR_JIGGY_LEVEL_TOTAL, struct.pack(">2I", *rd.VANILLA_PROLOGUE))
    server.w(rd.ADDR_HC_LEVEL_TOTAL, struct.pack(">2I", *rd.VANILLA_PROLOGUE))
    server.set_level(4, 0x0D)
    server.set_jiggy(85)
    before = live(clock, reader, server)
    assert before.levels[4].jiggy_count == 0 and before.levels[9].jiggy_count == 1

    server.install_bk4_hooks()
    after = None
    for _ in range(60):
        st = step(clock, reader, server)
        if st is not None and st.levels[4].jiggy_count == 1:
            after = st
            break
    assert after is not None and after.levels[9].jiggy_count == 0 and server.violations == []


def test_stage_limits_interleaved_with_block_reads_and_dropped_on_change(env):
    from test_limits import build

    clock, _proc, make = env
    server, reader = make()
    ram = build()

    def copy(*pages):
        for page in pages:
            off = page - rd.KSEG0
            server.w(page, bytes(ram[off:off + 0x1000]))

    copy(0x80311000, 0x80321000, 0x80400000, 0x80401000)
    server.set_level(1, -1)
    live(clock, reader, server)
    st = step(clock, reader, server, 60)
    assert st.levels[1].note_limit == 125 and st.levels[1].jiggy_limit == 10
    assert st.levels[1].token_ids == [1, 2, 9]
    block_cmd = f"{reader.command} {ra.BLOCK_AT:X} {rd.BLOCK_SIZE}"
    sent = server.commands
    pages = [i for i, c in enumerate(sent) if c.endswith(" 4096")]
    assert pages and all(sent[i - 1] == block_cmd for i in pages)  # 続けてページを読まない

    struct.pack_into(">I", ram, 0x80400100 - rd.KSEG0 + 16, 0x240A0064)  # li $t2, 100
    copy(0x80400000)
    st = step(clock, reader, server, 120)
    assert st.levels[1].note_limit == 100

    server.status = "GET_STATUS PLAYING nintendo_64,Other Hack,crc32=1"  # ROM の差し替え
    copy_zero = bytes(0x1000)
    server.w(0x80311000, copy_zero)
    step(clock, reader, server, 40)
    st = live(clock, reader, server)
    assert st.levels[1].note_limit is None and st.levels[1].token_ids == []
    assert server.violations == []
