"""バンカズ US v1.0 ROM（.z64 / .v64 / .n64）および Lighthouse の bk.o2r から
HUD アイコン 9 種をローカル抽出して PNG 保存する純粋 Python モジュール。

配布パッケージにゲーム由来データを含めず、ユーザーが自分の手元データから
ローカルでアイコンを生成する用途に使う。元ファイルは読み取り専用で一切変更しない。
"""
from __future__ import annotations

import struct
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path

# 抽出対象 9 種: (出力ファイル名の語幹, BK アセット ID, bk.o2r のプレフィックス)
SPRITE_SPECS: tuple[tuple[str, int, str], ...] = (
    ("jiggy", 0x80D, "assets/sprite/ASSET_80D_LIVE_JIGGY"),
    ("note", 0x81B, "assets/sprite/ASSET_81B_LIVE_MUSIC_NOTE"),
    ("honeycomb", 0x81D, "assets/sprite/ASSET_81D_LIVE_EXTRA_HEALTH_MAX"),
    ("token", 0x808, "assets/sprite/ASSET_808_LIVE_MUMBO_TOKEN"),
    ("jinjo_yellow", 0x802, "assets/sprite/ASSET_802_JINJO_YELLOW"),
    ("jinjo_green", 0x803, "assets/sprite/ASSET_803_JINJO_GREEN"),
    ("jinjo_blue", 0x804, "assets/sprite/ASSET_804_JINJO_BLUE"),
    ("jinjo_pink", 0x805, "assets/sprite/ASSET_805_JINJO_PINK"),
    ("jinjo_orange", 0x806, "assets/sprite/ASSET_806_JINJO_ORANGE"),
)

ICON_NAMES: tuple[str, ...] = tuple(name for name, _, _ in SPRITE_SPECS)
# あとから足した枠。元データから取れなくても抽出は失敗させず、「抽出済み」の判定にも含めない
# （8 種だけ抽出した人の表示や、ドクロの絵が無い改造版の取り込みが壊れないように。欠けた枠は独自アイコン）
OPTIONAL_ICONS: tuple[str, ...] = ("token",)

# N64 ROM の先頭 4 バイトマジック
_MAGIC_Z64 = b"\x80\x37\x12\x40"  # ビッグエンディアン（標準）
_MAGIC_V64 = b"\x37\x80\x40\x12"  # 16bit バイトスワップ
_MAGIC_N64 = b"\x40\x12\x37\x80"  # 32bit リトルエンディアン
_MAGIC_ZIP = b"PK\x03\x04"

# Banjo-Kazooie US v1.0 アセットテーブルの標準オフセット
_BK_US10_TABLE_OFFSET = 0x5E90
_MIN_ASSET_COUNT = 0x820
_O2R_HEADER_SIZE = 80
_SPRITE_FMT_CI4 = 1


class ExtractError(Exception):
    """抽出失敗時の構造化エラー（UI 側で多言語メッセージへ変換する）。"""

    def __init__(self, code: str, detail: str = ""):
        super().__init__(f"{code}: {detail}" if detail else code)
        self.code = code
        self.detail = detail


@dataclass(frozen=True)
class ExtractResult:
    source_kind: str        # "rom" or "o2r"
    source_path: Path
    output_dir: Path
    written: tuple[str, ...]


def normalize_n64_rom(data: bytes) -> bytes:
    """N64 ROM バイト列をビッグエンディアン（.z64 形式）へ正規化する。"""
    if len(data) < 0x40:
        raise ExtractError("unsupported_format", "File is too small to be an N64 ROM.")
    magic = data[:4]
    if magic == _MAGIC_Z64:
        return data
    if magic == _MAGIC_V64:
        if len(data) % 2 != 0:
            raise ExtractError("unsupported_format", "Invalid .v64 ROM alignment.")
        buf = bytearray(data)
        buf[0::2], buf[1::2] = data[1::2], data[0::2]
        return bytes(buf)
    if magic == _MAGIC_N64:
        if len(data) % 4 != 0:
            raise ExtractError("unsupported_format", "Invalid .n64 ROM alignment.")
        buf = bytearray(data)
        buf[0::4], buf[1::4], buf[2::4], buf[3::4] = (
            data[3::4], data[2::4], data[1::4], data[0::4]
        )
        return bytes(buf)
    raise ExtractError("unsupported_format", f"Unrecognized header magic: {magic.hex()}")


def decode_rgba5551_palette(tlut: bytes) -> list[tuple[int, int, int, int]]:
    """32 バイト（16 色 × RGBA5551 ビッグエンディアン）のパレットを RGBA8888 へ変換する。"""
    if len(tlut) < 32:
        raise ExtractError("missing_sprites", f"TLUT too short: {len(tlut)} bytes")
    colors: list[tuple[int, int, int, int]] = []
    for i in range(16):
        val = struct.unpack_from(">H", tlut, i * 2)[0]
        r5 = (val >> 11) & 0x1F
        g5 = (val >> 6) & 0x1F
        b5 = (val >> 1) & 0x1F
        a = 255 if (val & 1) else 0
        # 5bit -> 8bit の標準ビット複製（0 -> 0, 31 -> 255）
        r = (r5 << 3) | (r5 >> 2)
        g = (g5 << 3) | (g5 >> 2)
        b = (b5 << 3) | (b5 >> 2)
        colors.append((r, g, b, a))
    return colors


def decode_ci4_rgba(ci4_data: bytes, tlut: bytes, width: int = 32, height: int = 32) -> bytes:
    """CI4 テクスチャと 16 色 RGBA5551 パレットから RGBA8888 バイト列を生成する。"""
    expected = (width * height) // 2
    if len(ci4_data) < expected:
        raise ExtractError("missing_sprites", f"CI4 data too short: {len(ci4_data)} < {expected}")
    palette = decode_rgba5551_palette(tlut)
    out = bytearray(width * height * 4)
    pos = 0
    for byte in ci4_data[:expected]:
        hi = palette[(byte >> 4) & 0x0F]
        lo = palette[byte & 0x0F]
        out[pos:pos + 4] = hi
        out[pos + 4:pos + 8] = lo
        pos += 8
    return bytes(out)


def encode_png_rgba(width: int, height: int, rgba: bytes) -> bytes:
    """標準ライブラリのみで RGBA8888 バイト列を PNG バイト列へエンコードする。"""
    if len(rgba) != width * height * 4:
        raise ValueError(f"RGBA length mismatch: {len(rgba)} != {width * height * 4}")

    def chunk(tag: bytes, payload: bytes) -> bytes:
        crc = zlib.crc32(tag + payload) & 0xFFFFFFFF
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", crc)

    stride = width * 4
    raw = bytearray((stride + 1) * height)
    for y in range(height):
        raw[y * (stride + 1)] = 0  # Filter type 0 (None)
        src = y * stride
        dst = y * (stride + 1) + 1
        raw[dst:dst + stride] = rgba[src:src + stride]

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)  # 8bit RGBA
    idat = zlib.compress(bytes(raw), level=9)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", idat)
        + chunk(b"IEND", b"")
    )


def _find_asset_table(rom: bytes) -> tuple[int, int, int]:
    """ROM 内の Banjo-Kazooie アセットテーブル (table_offset, count, data_base) を返す。"""
    def _valid_at(tbl: int) -> tuple[int, int, int] | None:
        if tbl + 16 > len(rom):
            return None
        count = struct.unpack_from(">I", rom, tbl)[0]
        if not (_MIN_ASSET_COUNT <= count <= 0x3000):
            return None
        data_base = tbl + 8 + count * 8
        if data_base + 16 >= len(rom):
            return None
        e0_off = struct.unpack_from(">I", rom, tbl + 8)[0]
        e1_off = struct.unpack_from(">I", rom, tbl + 16)[0]
        if e0_off != 0 or not (0 < e1_off < 0x20000):
            return None
        if rom[data_base:data_base + 2] != b"\x11\x72":
            return None
        return tbl, count, data_base

    hit = _valid_at(_BK_US10_TABLE_OFFSET)
    if hit is not None:
        return hit

    # 念のため周辺オフセットも軽く探索（改造版等でわずかに動いた場合）
    for off in range(0x4000, min(0x14000, len(rom) - 16), 4):
        hit = _valid_at(off)
        if hit is not None:
            return hit

    raise ExtractError("not_bk_rom", "Banjo-Kazooie US v1.0 asset table not found.")


def _decode_bksprite_frame0(blob: bytes) -> tuple[int, int, bytes]:
    """展開済み BKSprite バイナリからフレーム 0 の (width, height, rgba) をデコードする。"""
    if len(blob) < 0x14:
        raise ExtractError("missing_sprites", "BKSprite blob too short.")
    frame_cnt, fmt = struct.unpack_from(">hh", blob, 0)
    if frame_cnt <= 0 or fmt != _SPRITE_FMT_CI4:
        raise ExtractError("missing_sprites", f"Unsupported BKSprite header: frames={frame_cnt}, fmt={fmt}")

    table_end = 0x10 + frame_cnt * 4
    if table_end > len(blob):
        raise ExtractError("missing_sprites", "Truncated BKSprite frame offset table.")

    f0_rel = struct.unpack_from(">I", blob, 0x10)[0]
    f0 = table_end + f0_rel
    if f0 + 0x40 > len(blob):
        raise ExtractError("missing_sprites", "Truncated BKSprite frame 0 header.")

    w, h = struct.unpack_from(">HH", blob, f0 + 4)
    if w <= 0 or h <= 0 or w > 256 or h > 256:
        raise ExtractError("missing_sprites", f"Invalid sprite dimensions: {w}x{h}")

    tlut = blob[f0 + 0x18:f0 + 0x38]
    # フレームヘッダ(0x18) + TLUT(0x20) + チャンクヘッダ(0x08) = 0x40 の直後に CI4 ピクセル
    ci4_len = (w * h) // 2
    ci4 = blob[f0 + 0x40:f0 + 0x40 + ci4_len]
    return w, h, decode_ci4_rgba(ci4, tlut, w, h)


def _rom_sprite(rom: bytes, table: tuple[int, int, int], asset_id: int) -> bytes:
    """ROM のアセット 1 個を PNG にする。"""
    tbl, count, data_base = table
    if asset_id + 1 >= count:
        raise ExtractError("missing_sprites", f"Asset 0x{asset_id:03X} out of range.")
    off, _flags, _ = struct.unpack_from(">IHH", rom, tbl + 8 + asset_id * 8)
    next_off, _, _ = struct.unpack_from(">IHH", rom, tbl + 8 + (asset_id + 1) * 8)
    start = data_base + off
    end = data_base + next_off
    if end <= start or end > len(rom):
        raise ExtractError("missing_sprites", f"Invalid slice for asset 0x{asset_id:03X}.")
    raw = rom[start:end]
    if len(raw) < 6 or raw[:2] != b"\x11\x72":
        raise ExtractError("not_bk_rom", f"Asset 0x{asset_id:03X} is not Rare-compressed (0x1172).")
    try:
        blob = zlib.decompress(raw[6:], -15)
    except zlib.error as exc:
        raise ExtractError("missing_sprites", f"Failed to decompress asset 0x{asset_id:03X}: {exc}") from exc
    w, h, rgba = _decode_bksprite_frame0(blob)
    return encode_png_rgba(w, h, rgba)


def extract_pngs_from_rom_bytes(rom_bytes: bytes) -> dict[str, bytes]:
    """N64 ROM の生バイト列からアイコン PNG バイト列を抽出する（副作用なし）。"""
    rom = normalize_n64_rom(rom_bytes)
    table = _find_asset_table(rom)

    pngs: dict[str, bytes] = {}
    for name, asset_id, _ in SPRITE_SPECS:
        try:
            pngs[name] = _rom_sprite(rom, table, asset_id)
        except ExtractError:
            if name not in OPTIONAL_ICONS:
                raise
    return pngs


def _o2r_sprite(zf: zipfile.ZipFile, names: set[str], name: str, prefix: str) -> bytes:
    """bk.o2r のスプライト 1 個（先頭フレーム）を PNG にする。"""
    tex_entry = f"{prefix}_0_0"
    tlut_entry = f"{prefix}_0_TLUT"
    if tex_entry not in names or tlut_entry not in names:
        raise ExtractError("missing_sprites", f"Missing {tex_entry} or {tlut_entry} in bk.o2r.")
    tex_raw = zf.read(tex_entry)
    tlut_raw = zf.read(tlut_entry)
    if len(tex_raw) < _O2R_HEADER_SIZE + 512 or len(tlut_raw) < _O2R_HEADER_SIZE + 32:
        raise ExtractError("missing_sprites", f"Corrupted sprite entry for {name} in bk.o2r.")
    # o2r OTOX ヘッダ末尾付近: +68 に幅、+72 に高さ（uint32 LE）
    w, h = struct.unpack_from("<II", tex_raw, 68)
    if not (1 <= w <= 256 and 1 <= h <= 256):
        w, h = 32, 32
    rgba = decode_ci4_rgba(tex_raw[_O2R_HEADER_SIZE:], tlut_raw[_O2R_HEADER_SIZE:], w, h)
    return encode_png_rgba(w, h, rgba)


def extract_pngs_from_o2r(o2r_path: Path) -> dict[str, bytes]:
    """Lighthouse の bk.o2r（ZIP）からアイコン PNG バイト列を抽出する（副作用なし）。"""
    try:
        zf = zipfile.ZipFile(o2r_path, "r")
    except (OSError, zipfile.BadZipFile) as exc:
        raise ExtractError("unsupported_format", f"Not a valid .o2r archive: {exc}") from exc

    pngs: dict[str, bytes] = {}
    with zf:
        names = set(zf.namelist())
        for name, _aid, prefix in SPRITE_SPECS:
            try:
                pngs[name] = _o2r_sprite(zf, names, name, prefix)
            except ExtractError:
                if name not in OPTIONAL_ICONS:
                    raise
    return pngs


def extract_icons_to_dir(source_path: Path, output_dir: Path) -> ExtractResult:
    """ROM（.z64/.v64/.n64）または bk.o2r から 9 種を抽出し、output_dir へ PNG 保存する。

    必須の 8 枚のデコードに成功してから原子的に書き出すため、途中で失敗しても既存ファイルを壊さない。
    """
    source_path = Path(source_path)
    output_dir = Path(output_dir)
    if not source_path.is_file():
        raise ExtractError("file_not_found", str(source_path))

    try:
        with source_path.open("rb") as f:
            head = f.read(4)
    except OSError as exc:
        raise ExtractError("file_not_found", str(exc)) from exc

    if head == _MAGIC_ZIP:
        kind = "o2r"
        pngs = extract_pngs_from_o2r(source_path)
    elif head in (_MAGIC_Z64, _MAGIC_V64, _MAGIC_N64):
        kind = "rom"
        try:
            data = source_path.read_bytes()
        except OSError as exc:
            raise ExtractError("file_not_found", str(exc)) from exc
        pngs = extract_pngs_from_rom_bytes(data)
    else:
        raise ExtractError("unsupported_format", f"Unsupported file magic: {head.hex()}")

    try:
        output_dir.mkdir(parents=True, exist_ok=True)
        written: list[str] = []
        for name, png_bytes in pngs.items():
            dst = output_dir / f"{name}.png"
            tmp = output_dir / f".{name}.png.tmp"
            tmp.write_bytes(png_bytes)
            tmp.replace(dst)
            written.append(name)
    except OSError as exc:
        raise ExtractError("write_failed", str(exc)) from exc

    return ExtractResult(
        source_kind=kind,
        source_path=source_path,
        output_dir=output_dir,
        written=tuple(written),
    )


def has_extracted_icons(icon_dir: Path) -> bool:
    """抽出済みか。必須の 8 枚で判定する（ドクロは無くてよい。OPTIONAL_ICONS を見る）。"""
    icon_dir = Path(icon_dir)
    return all((icon_dir / f"{name}.png").is_file() for name in ICON_NAMES if name not in OPTIONAL_ICONS)
