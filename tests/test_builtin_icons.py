"""builtin_icons.py（独自ベクターアイコン描画）のテスト。"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

import builtin_icons  # noqa: E402
import icon_extract  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def test_render_all_builtin_icons(qapp):
    icons = builtin_icons.render_all_builtin_icons(128)
    assert set(icons.keys()) == set(icon_extract.ICON_NAMES)
    for name, img in icons.items():
        assert not img.isNull(), name
        assert (img.width(), img.height()) == (128, 128)
        # 透明以外のピクセルが十分描かれていること
        opaque = sum(
            1
            for y in range(0, 128, 4)
            for x in range(0, 128, 4)
            if img.pixelColor(x, y).alpha() > 200
        )
        assert opaque > 150, f"{name} looks unexpectedly empty: {opaque}"


def test_jinjo_colors_are_distinct(qapp):
    icons = builtin_icons.render_all_builtin_icons(64)
    # 中心付近の代表色（平均 RGB）が 5 色すべて異なること
    means = {}
    for color in ("blue", "green", "orange", "pink", "yellow"):
        img = icons[f"jinjo_{color}"]
        rs, gs, bs = [], [], []
        for y in range(28, 52):
            for x in range(12, 34):
                c = img.pixelColor(x, y)
                if c.alpha() > 200 and (c.red() + c.green() + c.blue()) > 60:
                    rs.append(c.red())
                    gs.append(c.green())
                    bs.append(c.blue())
        assert rs, color
        means[color] = (round(sum(rs) / len(rs), -1), round(sum(gs) / len(gs), -1), round(sum(bs) / len(bs), -1))
    assert len(set(means.values())) == 5, means


def test_unknown_icon_raises(qapp):
    with pytest.raises(ValueError):
        builtin_icons.render_builtin_icon("unknown_item")
