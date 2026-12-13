"""icon_extract.py の単体テストおよび実データ（ROM / bk.o2r）突き合わせテスト。"""
from __future__ import annotations

import os
import struct
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import icon_extract  # noqa: E402

_GAME_DIR_ENV = os.environ.get("BK_GAME_DIR", "")
GAME_DIR = Path(_GAME_DIR_ENV) if _GAME_DIR_ENV else None
REAL_ROM = (GAME_DIR / "Banjo-Kazooie (USA).z64") if GAME_DIR else None
REAL_O2R = (GAME_DIR / "bk.o2r") if GAME_DIR else None


def _make_fake_o2r(path: Path, omit: str | None = None) -> None:
    """32x32 のダミー CI4 スプライトを詰めた偽 bk.o2r を作る。"""
    # 16色パレット: index 0 は透明、index 1 は不透明な純赤 (R=31, G=0, B=0, A=1)
    tlut_payload = struct.pack(">HH", 0x0000, 0xF801) + b"\x00" * 28
    # 32x32 CI4 (512 bytes): 全て index 1 (0x11)
    ci4_payload = b"\x11" * 512
    # 80 バイト OTOX 風ヘッダ (+68=32, +72=32)
    tex_hdr = bytearray(80)
    struct.pack_into("<II", tex_hdr, 68, 32, 32)
    tlut_hdr = bytes(80)

    with zipfile.ZipFile(path, "w") as zf:
        for name, _aid, prefix in icon_extract.SPRITE_SPECS:
            if name == omit:
                continue
            zf.writestr(f"{prefix}_0_0", bytes(tex_hdr) + ci4_payload)
            zf.writestr(f"{prefix}_0_TLUT", tlut_hdr + tlut_payload)


def test_normalize_n64_rom_all_byte_orders():
    z64 = b"\x80\x37\x12\x40" + bytes(range(60))
    # v64: 16bit swap
    v64 = bytearray(len(z64))
    v64[0::2], v64[1::2] = z64[1::2], z64[0::2]
    # n64: 32bit reverse
    n64 = bytearray(len(z64))
    n64[0::4], n64[1::4], n64[2::4], n64[3::4] = z64[3::4], z64[2::4], z64[1::4], z64[0::4]

    assert icon_extract.normalize_n64_rom(z64) == z64
    assert icon_extract.normalize_n64_rom(bytes(v64)) == z64
    assert icon_extract.normalize_n64_rom(bytes(n64)) == z64

    with pytest.raises(icon_extract.ExtractError) as exc:
        icon_extract.normalize_n64_rom(b"\x00\x00\x00\x00" * 20)
    assert exc.value.code == "unsupported_format"


def test_decode_ci4_and_encode_png():
    # index 0 = transparent, index 1 = red(255,0,0,255), index 2 = green(0,255,0,255)
    red = (31 << 11) | 1
    green = (31 << 6) | 1
    tlut = struct.pack(">HHH", 0x0000, red, green) + b"\x00" * 26
    # 2x2 image: [0, 1] / [2, 1] -> bytes: 0x01, 0x21
    rgba = icon_extract.decode_ci4_rgba(b"\x01\x21", tlut, width=2, height=2)
    assert rgba == bytes([
        0, 0, 0, 0,
        255, 0, 0, 255,
        0, 255, 0, 255,
        255, 0, 0, 255,
    ])
    png = icon_extract.encode_png_rgba(2, 2, rgba)
    assert png[:8] == b"\x89PNG\r\n\x1a\n"
    # IHDR width/height check
    w, h = struct.unpack_from(">II", png, 16)
    assert (w, h) == (2, 2)


def test_extract_fake_o2r_to_japanese_dir(tmp_path: Path):
    o2r = tmp_path / "テスト用 bk.o2r"
    out_dir = tmp_path / "出力 フォルダ" / "extracted_icons"
    _make_fake_o2r(o2r)

    res = icon_extract.extract_icons_to_dir(o2r, out_dir)
    assert res.source_kind == "o2r"
    assert set(res.written) == set(icon_extract.ICON_NAMES)
    assert icon_extract.has_extracted_icons(out_dir)
    for name in icon_extract.ICON_NAMES:
        raw = (out_dir / f"{name}.png").read_bytes()
        assert raw[:8] == b"\x89PNG\r\n\x1a\n"


def test_extract_error_does_not_clobber_existing_files(tmp_path: Path):
    out_dir = tmp_path / "icons"
    out_dir.mkdir()
    sentinel = out_dir / "jiggy.png"
    sentinel.write_bytes(b"KEEP_ME")

    broken_o2r = tmp_path / "broken.o2r"
    _make_fake_o2r(broken_o2r, omit="jinjo_orange")

    with pytest.raises(icon_extract.ExtractError) as exc:
        icon_extract.extract_icons_to_dir(broken_o2r, out_dir)
    assert exc.value.code == "missing_sprites"
    # 途中失敗しても既存ファイルが壊されていないこと
    assert sentinel.read_bytes() == b"KEEP_ME"


def test_extract_error_cases(tmp_path: Path):
    with pytest.raises(icon_extract.ExtractError) as exc1:
        icon_extract.extract_icons_to_dir(tmp_path / "missing.z64", tmp_path / "out")
    assert exc1.value.code == "file_not_found"

    bad = tmp_path / "not_a_rom.bin"
    bad.write_bytes(b"hello world" * 10)
    with pytest.raises(icon_extract.ExtractError) as exc2:
        icon_extract.extract_icons_to_dir(bad, tmp_path / "out")
    assert exc2.value.code == "unsupported_format"

    other_rom = tmp_path / "other.z64"
    other_rom.write_bytes(b"\x80\x37\x12\x40" + b"\x00" * 0x20000)
    with pytest.raises(icon_extract.ExtractError) as exc3:
        icon_extract.extract_icons_to_dir(other_rom, tmp_path / "out")
    assert exc3.value.code == "not_bk_rom"


@pytest.mark.skipif(
    not (REAL_ROM and REAL_ROM.is_file() and REAL_O2R and REAL_O2R.is_file()),
    reason="BK_GAME_DIR with Banjo-Kazooie (USA).z64 and bk.o2r not set",
)
def test_real_rom_and_o2r_match_byte_for_byte(tmp_path: Path):
    assert REAL_ROM is not None and REAL_O2R is not None
    rom_dir = tmp_path / "from_rom"
    o2r_dir = tmp_path / "from_o2r"

    res_rom = icon_extract.extract_icons_to_dir(REAL_ROM, rom_dir)
    res_o2r = icon_extract.extract_icons_to_dir(REAL_O2R, o2r_dir)
    assert res_rom.source_kind == "rom"
    assert res_o2r.source_kind == "o2r"

    for name in icon_extract.ICON_NAMES:
        b_rom = (rom_dir / f"{name}.png").read_bytes()
        b_o2r = (o2r_dir / f"{name}.png").read_bytes()
        assert b_rom == b_o2r, f"Mismatch between ROM and bk.o2r for {name}"

    # .v64（バイトスワップ）でも完全一致すること
    raw_z64 = REAL_ROM.read_bytes()
    v64 = bytearray(len(raw_z64))
    v64[0::2], v64[1::2] = raw_z64[1::2], raw_z64[0::2]
    pngs_v64 = icon_extract.extract_pngs_from_rom_bytes(bytes(v64))
    for name in icon_extract.ICON_NAMES:
        assert pngs_v64[name] == (rom_dir / f"{name}.png").read_bytes()


def test_token_is_optional(tmp_path: Path):
    """ドクロが取れない元でも他の 8 種は取り込め、8 枚だけの extracted_icons も「抽出済み」のまま。"""
    o2r = tmp_path / "bk.o2r"
    _make_fake_o2r(o2r, omit="token")
    out_dir = tmp_path / "icons"
    res = icon_extract.extract_icons_to_dir(o2r, out_dir)
    assert "token" not in res.written and len(res.written) == 8
    assert icon_extract.has_extracted_icons(out_dir)
    assert "token" in icon_extract.ICON_NAMES
