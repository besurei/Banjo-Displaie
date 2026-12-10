"""Lighthouse で今読み込んでいる改造版と、その改造版が使っているステージを調べる（読むだけ）。

- 改造版の特定: logs/Lighthouse.log の最後の起動以降にある
  "Loading mod './mods/~romhacks/<名前>.o2r'" の行
- 使っているステージ: 改造版の .o2r（zip）に入っている配置データ assets/setup/ASSET_xxx。
  改造版は書き換えたマップの配置データだけを持つので、そのマップのステージを「使っている」とみなす。
"""
from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from pathlib import Path

from mapdata import MAP_TO_LEVEL

SETUP_ID_BASE = 0x71C  # 配置データの ID = マップ番号 + 0x71C（file_openMap）
_START = "Starting Lighthouse version"
_LOAD = re.compile(r"Loading mod '\./mods/~romhacks/([^']+)\.o2r'")


@dataclass
class HackInfo:
    stem: str                 # 例: cheatoschallenges-v1-0（"" = 改造版なし）
    used_levels: set[int]     # 書き換えられたマップのステージ


def current_hack_stem(log_path: Path) -> str:
    """最後の起動以降に読み込んだ改造版の名前。無ければ ""。"""
    try:
        text = log_path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    last = text.rfind(_START)
    if last >= 0:
        text = text[last:]
    found = _LOAD.findall(text)
    return found[-1] if found else ""


def used_levels(o2r_path: Path) -> set[int]:
    levels: set[int] = set()
    with zipfile.ZipFile(o2r_path) as z:
        for name in z.namelist():
            if not name.startswith("assets/setup/ASSET_"):
                continue
            try:
                asset_id = int(name.split("ASSET_")[1].split("_")[0], 16)
            except (IndexError, ValueError):
                continue
            lv = MAP_TO_LEVEL.get(asset_id - SETUP_ID_BASE)
            if lv:
                levels.add(lv)
    return levels


class HackWatcher:
    """ログの更新日時が変わったときだけ読み直す。"""

    def __init__(self, game_dir: Path | None):
        self.game_dir = game_dir  # None = ゲームフォルダ未設定（何も読まない）
        self._mtime = None
        self.info = HackInfo("", set())

    def poll(self) -> HackInfo:
        if self.game_dir is None:
            return self.info
        log = self.game_dir / "logs" / "Lighthouse.log"
        try:
            mtime = log.stat().st_mtime
        except OSError:
            return self.info
        if mtime == self._mtime:
            return self.info
        self._mtime = mtime
        stem = current_hack_stem(log)
        if stem != self.info.stem:
            levels: set[int] = set()
            if stem:
                try:
                    levels = used_levels(self.game_dir / "mods" / "~romhacks" / f"{stem}.o2r")
                except (OSError, zipfile.BadZipFile):
                    levels = set()
            self.info = HackInfo(stem, levels)
        return self.info
