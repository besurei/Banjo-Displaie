"""Banjo Displaie のスタンドアロン EXE ビルド & GitHub Releases 用 ZIP 作成スクリプト。

生成物:
  dist/BanjoDisplaie/
    BanjoDisplaie.exe           <- ダブルクリックで起動（Python 不要）
    overlay.html                <- OBS のローカルファイルに指定（見つけやすいよう直下に配置）
    README.md
    LICENSE
    THIRD_PARTY_LICENSES.txt
    _internal/                  <- 実行用ファイル一式（ゲーム由来画像は一切含めない）
  dist/BanjoDisplaie_v<VERSION>_win64.zip
  dist/BanjoDisplaie_v<VERSION>_win64.zip.sha256
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

from icon_extract import ICON_NAMES
from jiggy_display import APP_VERSION

ROOT = Path(__file__).resolve().parent
DIST_APP = ROOT / "dist" / "BanjoDisplaie"
BUILD_DIR = ROOT / "build"
ZIP_OUT = ROOT / "dist" / f"BanjoDisplaie_v{APP_VERSION}_win64.zip"
SHA_OUT = ROOT / "dist" / f"BanjoDisplaie_v{APP_VERSION}_win64.zip.sha256"

# 配布パッケージに絶対に含めてはいけないファイル名（ゲーム由来スプライト・未使用個人ロゴ）
FORBIDDEN_ASSET_NAMES = {f"{name}.png" for name in ICON_NAMES} | {"besurei_logo.png"}

# 使っていない巨大な Qt モジュール・開発用ライブラリを除外して軽量化する
EXCLUDES = [
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineQuick",
    "PySide6.QtPdf",
    "PySide6.QtPdfWidgets",
    "PySide6.QtQml",
    "PySide6.QtQuick",
    "PySide6.QtQuickWidgets",
    "PySide6.QtQuick3D",
    "PySide6.Qt3DCore",
    "PySide6.Qt3DRender",
    "PySide6.QtMultimedia",
    "PySide6.QtMultimediaWidgets",
    "PySide6.QtSql",
    "PySide6.QtNetwork",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
    "PySide6.QtCharts",
    "PySide6.QtDataVisualization",
    "PySide6.QtGraphs",
    "PySide6.QtBluetooth",
    "PySide6.QtPositioning",
    "PySide6.QtLocation",
    "PySide6.QtSensors",
    "PySide6.QtSerialPort",
    "PySide6.QtTest",
    "PySide6.QtDesigner",
    "PySide6.QtHelp",
    "PySide6.QtPrintSupport",
    "PySide6.QtSvg",
    "PySide6.QtSvgWidgets",
    "PySide6.QtWebChannel",
    "PySide6.QtWebSockets",
    "PySide6.QtXml",
    "PIL",
    "pytest",
    "tkinter",
]

# ビルド後に誤って混入した重い未使用 DLL / Qt プラグインを削る安全リスト
PRUNE_PREFIXES = (
    "Qt6WebEngine",
    "Qt6Pdf",
    "Qt6Qml",
    "Qt6Quick",
    "Qt6Multimedia",
    "Qt6Sql",
    "Qt6Network",
    "Qt63D",
    "Qt6Designer",
    "Qt6Charts",
    "Qt6VirtualKeyboard",
    "Qt6OpenGL",
    "opengl32sw",
    "d3dcompiler_",
)


def make_ico(png_path: Path, ico_path: Path) -> Path:
    """icon_256.png からマルチサイズ ICO を生成する（Pillow が無ければ PNG をそのまま返す）。"""
    try:
        from PIL import Image
    except ImportError:
        return png_path
    ico_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.open(png_path).convert("RGBA")
    img.save(ico_path, format="ICO", sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return ico_path


def prune_unused_qt(app_dir: Path) -> None:
    internal = app_dir / "_internal"
    if not internal.exists():
        return
    for p in list(internal.rglob("*")):
        if not p.is_file():
            continue
        if any(p.name.startswith(pref) for pref in PRUNE_PREFIXES):
            try:
                p.unlink()
            except OSError:
                pass


def verify_no_forbidden_assets(app_dir: Path, zip_path: Path) -> None:
    """配布フォルダと ZIP にゲーム由来画像が 1 枚も混入していないことを保証する。"""
    bad_dir = [p for p in app_dir.rglob("*") if p.is_file() and p.name.lower() in FORBIDDEN_ASSET_NAMES]
    if bad_dir:
        raise RuntimeError(f"Forbidden asset(s) found in dist folder: {bad_dir}")
    with zipfile.ZipFile(zip_path, "r") as zf:
        bad_zip = [n for n in zf.namelist() if Path(n).name.lower() in FORBIDDEN_ASSET_NAMES]
    if bad_zip:
        raise RuntimeError(f"Forbidden asset(s) found in release ZIP: {bad_zip}")


def build() -> None:
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    if DIST_APP.exists():
        shutil.rmtree(DIST_APP)

    ico = make_ico(ROOT / "icon_256.png", BUILD_DIR / "icon_256.ico")

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onedir",
        "--windowed",
        "--noupx",  # UPX 圧縮による AV / SmartScreen 誤検知を軽減
        "--name", "BanjoDisplaie",
        "--icon", str(ico),
        "--add-data", f"{ROOT / 'profiles'};profiles",
        "--add-data", f"{ROOT / 'icon_256.png'};.",
        "--hidden-import", "PySide6.QtWidgets",
        "--hidden-import", "PySide6.QtGui",
        "--hidden-import", "PySide6.QtCore",
    ]
    for mod in EXCLUDES:
        cmd.extend(["--exclude-module", mod])
    cmd.append(str(ROOT / "jiggy_display.py"))

    print("Running:", " ".join(cmd))
    subprocess.run(cmd, cwd=ROOT, check=True)

    # ユーザーが見つけやすいよう、overlay.html とドキュメント類は EXE と同じトップ直下へ配置
    for name in ("overlay.html", "README.md", "LICENSE", "THIRD_PARTY_LICENSES.txt"):
        shutil.copy2(ROOT / name, DIST_APP / name)

    prune_unused_qt(DIST_APP)

    # 配布用 ZIP を作成（展開すると BanjoDisplaie/ フォルダになる構成）
    if ZIP_OUT.exists():
        ZIP_OUT.unlink()
    with zipfile.ZipFile(ZIP_OUT, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for file in sorted(DIST_APP.rglob("*")):
            if file.is_file():
                arc = Path("BanjoDisplaie") / file.relative_to(DIST_APP)
                zf.write(file, arc)

    verify_no_forbidden_assets(DIST_APP, ZIP_OUT)

    sha256 = hashlib.sha256(ZIP_OUT.read_bytes()).hexdigest()
    SHA_OUT.write_text(f"{sha256}  {ZIP_OUT.name}\n", encoding="utf-8")

    total_mb = sum(f.stat().st_size for f in DIST_APP.rglob("*") if f.is_file()) / (1024 * 1024)
    zip_mb = ZIP_OUT.stat().st_size / (1024 * 1024)
    print(f"\nBuild complete! (v{APP_VERSION})")
    print(f"  App folder : {DIST_APP} ({total_mb:.1f} MB)")
    print(f"  Release ZIP: {ZIP_OUT} ({zip_mb:.1f} MB)")
    print(f"  SHA-256    : {sha256}")


if __name__ == "__main__":
    build()
