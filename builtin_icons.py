"""Banjo Displaie の既定アイコン（コードによるオリジナルベクター描画）。

ゲーム由来データを一切含まず、PySide6 の QPainter でジグソー・連桁オンプ・
中抜きハニカム・5 色ジンジョーを高精細に生成する。
"""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QImage,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPolygonF,
    QRadialGradient,
)

# 128x128 で描画し、縮小表示・300% 拡大の両方でくっきり見せる
BUILTIN_SIZE = 128

# ジンジョー 5 色の配色: (ハイライト, ベース, 影, 鼻先の陰影)
JINJO_PALETTES: dict[str, tuple[str, str, str, str]] = {
    "yellow": ("#fff685", "#ffd51f", "#d98f00", "#bd6f00"),
    "green":  ("#8cf7a6", "#2ed15b", "#188f3b", "#126e2d"),
    "blue":   ("#94c8ff", "#3b84ff", "#1e52c2", "#163d96"),
    "pink":   ("#ffc7e5", "#ff6ab8", "#cc3182", "#9e2062"),
    "orange": ("#ffcb7a", "#ff881f", "#c95200", "#9e3b00"),
}

_OUTLINE = QColor("#121212")


def _new_canvas(size: int = BUILTIN_SIZE) -> QImage:
    img = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    img.fill(Qt.GlobalColor.transparent)
    return img


def _draw_googly_eyes(
    p: QPainter,
    left_center: QPointF,
    right_center: QPointF,
    rx: float,
    ry: float,
    pupil_dx: float = 0.16,
    pupil_dy: float = 0.24,
    iris_color: QColor | None = None,
) -> None:
    """2 つ並んだ愛嬌ある大きな目（白目の立体陰影＋瞳＋ハイライト）を描く。"""
    p.save()
    outline_w = max(2.2, rx * 0.22)
    # まず両目の外枠シルエットを黒で描く（2 つの目が重なる部分の黒線がきれいにつながる）
    eyes_path = QPainterPath()
    eyes_path.addEllipse(left_center, rx, ry)
    eyes_path.addEllipse(right_center, rx, ry)
    p.setPen(QPen(_OUTLINE, outline_w * 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(eyes_path)

    # 左目→右目の順に描く（右目がわずかに手前に見える立体感）
    for idx, center in enumerate((left_center, right_center)):
        r_x = rx * (0.96 if idx == 0 else 1.0)
        r_y = ry * (0.98 if idx == 0 else 1.0)
        # 白目の球体グラデーション
        grad = QRadialGradient(
            QPointF(center.x() - r_x * 0.28, center.y() - r_y * 0.32),
            max(r_x, r_y) * 1.45,
        )
        grad.setColorAt(0.0, QColor("#ffffff"))
        grad.setColorAt(0.68, QColor("#eef2f8"))
        grad.setColorAt(1.0, QColor("#b8c2d4"))
        p.setPen(QPen(QColor("#20242c"), max(1.6, outline_w * 0.75)))
        p.setBrush(grad)
        p.drawEllipse(center, r_x, r_y)

        # 瞳の中心
        px = center.x() + r_x * pupil_dx
        py = center.y() + r_y * pupil_dy
        prx = r_x * 0.44
        pry = r_y * 0.48

        if iris_color is not None:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(iris_color)
            p.drawEllipse(QPointF(px, py), prx * 1.24, pry * 1.20)
            prx *= 0.78
            pry *= 0.80

        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor("#0d0f14"))
        p.drawEllipse(QPointF(px, py), prx, pry)

        # キャッチライト（白い点）
        p.setBrush(QColor("#ffffff"))
        p.drawEllipse(QPointF(px - prx * 0.38, py - pry * 0.42), prx * 0.34, pry * 0.32)
    p.restore()


def _puzzle_edge(p: QPainterPath, x0: float, y0: float, x1: float, y1: float, kind: int) -> None:
    """(x0, y0) -> (x1, y1) に滑らかなジグソー辺を描く（kind: +1=外へ凸, -1=内へ凹, 0=直線）。"""
    if kind == 0:
        p.lineTo(x1, y1)
        return
    dx, dy = x1 - x0, y1 - y0
    # 時計回りパスに対して外側へ向かう法線 (dy, -dx)
    nx, ny = dy, -dx

    def pt(t: float, n: float) -> QPointF:
        return QPointF(x0 + dx * t + nx * (n * kind), y0 + dy * t + ny * (n * kind))

    p.cubicTo(pt(0.28, 0.0), pt(0.42, -0.04), pt(0.39, 0.08))
    p.cubicTo(pt(0.32, 0.25), pt(0.41, 0.34), pt(0.50, 0.34))
    p.cubicTo(pt(0.59, 0.34), pt(0.68, 0.25), pt(0.61, 0.08))
    p.cubicTo(pt(0.58, -0.04), pt(0.72, 0.0), pt(1.0, 0.0))


def _jiggy_piece_path() -> QPainterPath:
    """ベジェ曲線で描く対辺凸・対辺凹の正統派ジグソーピース形状（斜め配置用）。"""
    cx, cy, half = 64.0, 72.0, 29.0
    x0, x1, y0, y1 = cx - half, cx + half, cy - half, cy + half
    front = QPainterPath(QPointF(x0, y0))
    _puzzle_edge(front, x0, y0, x1, y0, -1)  # 上辺: 凹
    _puzzle_edge(front, x1, y0, x1, y1, +1)  # 右辺: 凸
    _puzzle_edge(front, x1, y1, x0, y1, -1)  # 下辺: 凹
    _puzzle_edge(front, x0, y1, x0, y0, +1)  # 左辺: 凸
    front.closeSubpath()
    return front


def render_jiggy(size: int = BUILTIN_SIZE) -> QImage:
    """黄金の立体ジグソーピース＋大きな目。"""
    img = _new_canvas(size)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 128.0
    p.scale(s, s)

    p.save()
    # 斜めに配置してパズルピース特有の立体シルエットを出す
    p.translate(64.0, 72.0)
    p.rotate(-32.0)
    p.translate(-64.0, -72.0)

    front = _jiggy_piece_path()
    # 3D の厚み（奥行きオフセット）
    depth = front.translated(-5.0, 7.5)
    silhouette = front.united(depth)

    # 太い黒アウトライン
    p.setPen(QPen(_OUTLINE, 9.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(silhouette)

    # 厚み（側面・底面の暗いゴールド）
    side_grad = QLinearGradient(20.0, 35.0, 108.0, 120.0)
    side_grad.setColorAt(0.0, QColor("#b87000"))
    side_grad.setColorAt(0.55, QColor("#8f4f00"))
    side_grad.setColorAt(1.0, QColor("#693500"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(side_grad)
    p.drawPath(depth)

    # 表面の黄金グラデーション
    face_grad = QLinearGradient(35.0, 43.0, 93.0, 101.0)
    face_grad.setColorAt(0.0, QColor("#fff7a8"))
    face_grad.setColorAt(0.32, QColor("#ffd829"))
    face_grad.setColorAt(0.76, QColor("#f2a608"))
    face_grad.setColorAt(1.0, QColor("#cc7800"))
    p.setPen(QPen(QColor("#804600"), 2.0))
    p.setBrush(face_grad)
    p.drawPath(front)

    # 内側の斜めハイライト帯（金属的なキラめき）
    p.save()
    p.setClipPath(front)
    shine = QPainterPath()
    shine.moveTo(25.0, 62.0)
    shine.lineTo(103.0, 27.0)
    shine.lineTo(113.0, 45.0)
    shine.lineTo(35.0, 84.0)
    shine.closeSubpath()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 235, 115))
    p.drawPath(shine)
    p.restore()
    p.restore()

    # 上部に愛嬌ある目
    _draw_googly_eyes(
        p,
        QPointF(58.0, 30.0),
        QPointF(79.0, 29.0),
        rx=13.0,
        ry=15.5,
        pupil_dx=0.14,
        pupil_dy=0.25,
    )

    p.end()
    return img


def _note_shape_path() -> QPainterPath:
    """連桁（2 つ繋がった）黄金の八分音符の形状。"""
    path = QPainterPath()
    # 左の音符の玉（少し下）
    path.addEllipse(QPointF(34.0, 100.0), 17.0, 13.5)
    # 右の音符の玉（少し上）
    path.addEllipse(QPointF(83.0, 90.0), 17.0, 13.5)

    # 左の棒・右の棒
    stems = QPainterPath()
    stems.addRoundedRect(QRectF(41.0, 42.0, 11.5, 58.0), 3.0, 3.0)
    stems.addRoundedRect(QRectF(89.5, 34.0, 11.5, 56.0), 3.0, 3.0)

    # 上の連桁（少し右上がりの太い梁）
    beam = QPainterPath()
    beam.moveTo(41.0, 41.0)
    beam.lineTo(101.0, 32.0)
    beam.lineTo(101.0, 48.0)
    beam.lineTo(41.0, 57.0)
    beam.closeSubpath()

    return path.united(stems).united(beam).simplified()


def render_note(size: int = BUILTIN_SIZE) -> QImage:
    """連桁の黄金オンプ＋大きな目。"""
    img = _new_canvas(size)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 128.0
    p.scale(s, s)

    front = _note_shape_path()
    depth = front.translated(-4.5, 6.0)
    silhouette = front.united(depth)

    p.setPen(QPen(_OUTLINE, 9.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(silhouette)

    # 厚みの影
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor("#8c4a00"))
    p.drawPath(depth)

    # 表面の黄金〜オレンジグラデーション
    grad = QLinearGradient(25.0, 32.0, 100.0, 112.0)
    grad.setColorAt(0.0, QColor("#fff380"))
    grad.setColorAt(0.35, QColor("#ffc81a"))
    grad.setColorAt(0.78, QColor("#f09405"))
    grad.setColorAt(1.0, QColor("#c76600"))
    p.setPen(QPen(QColor("#7d4000"), 1.8))
    p.setBrush(grad)
    p.drawPath(front)

    # 音符の玉の丸いハイライト
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 210, 130))
    p.drawEllipse(QPointF(29.0, 95.5), 6.5, 4.2)
    p.drawEllipse(QPointF(78.0, 85.5), 6.5, 4.2)

    # 連桁の上の目
    _draw_googly_eyes(
        p,
        QPointF(58.5, 29.0),
        QPointF(80.5, 25.5),
        rx=13.5,
        ry=15.5,
        pupil_dx=0.14,
        pupil_dy=0.26,
    )

    p.end()
    return img


def _hex_poly(cx: float, cy: float, r: float, angle_deg: float = 0.0) -> QPolygonF:
    return QPolygonF([
        QPointF(
            cx + r * math.cos(math.radians(60 * i + angle_deg)),
            cy + r * math.sin(math.radians(60 * i + angle_deg)),
        )
        for i in range(6)
    ])


def render_honeycomb(size: int = BUILTIN_SIZE) -> QImage:
    """中抜きの立体黄金ハニカムリング＋大きな目。"""
    img = _new_canvas(size)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 128.0
    p.scale(s, s)

    cx, cy = 62.0, 69.0
    outer_r, inner_r = 49.0, 29.5

    outer = QPainterPath()
    outer.addPolygon(_hex_poly(cx, cy, outer_r, 0.0))
    outer.closeSubpath()

    inner = QPainterPath()
    inner.addPolygon(_hex_poly(cx, cy, inner_r, 0.0))
    inner.closeSubpath()

    ring = outer.subtracted(inner)

    # 立体厚み（奥側リング）
    depth_outer = outer.translated(-3.5, 6.5)
    depth_inner = inner.translated(2.5, -2.5)
    depth_ring = depth_outer.subtracted(depth_inner)

    silhouette = ring.united(depth_ring)

    # 外縁と内縁の黒アウトライン
    p.setPen(QPen(_OUTLINE, 9.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(silhouette)

    # 内壁・底面の暗いハニー影
    wall_grad = QLinearGradient(20.0, 30.0, 100.0, 115.0)
    wall_grad.setColorAt(0.0, QColor("#b36c00"))
    wall_grad.setColorAt(0.5, QColor("#8f4e00"))
    wall_grad.setColorAt(1.0, QColor("#693500"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(wall_grad)
    p.drawPath(depth_ring)

    # 前面リングの黄金ハニーグラデーション
    face_grad = QLinearGradient(22.0, 28.0, 102.0, 110.0)
    face_grad.setColorAt(0.0, QColor("#fff699"))
    face_grad.setColorAt(0.30, QColor("#ffd024"))
    face_grad.setColorAt(0.75, QColor("#eba009"))
    face_grad.setColorAt(1.0, QColor("#c47100"))
    p.setPen(QPen(QColor("#804500"), 1.8))
    p.setBrush(face_grad)
    p.drawPath(ring)

    # 左上エッジの光沢ハイライト
    p.save()
    p.setClipPath(ring)
    p.setPen(QPen(QColor(255, 255, 225, 165), 4.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    pts = _hex_poly(cx, cy, (outer_r + inner_r) * 0.52, 0.0)
    p.drawLine(pts[3], pts[4])
    p.drawLine(pts[4], pts[5])
    p.restore()

    # 上辺右寄りの目
    _draw_googly_eyes(
        p,
        QPointF(68.0, 29.0),
        QPointF(89.5, 29.5),
        rx=13.5,
        ry=15.0,
        pupil_dx=0.10,
        pupil_dy=0.28,
    )

    p.end()
    return img


def _jinjo_head_path() -> QPainterPath:
    """トサカ＋丸い頬＋右へ長く伸びた鼻を持つジンジョーのシルエット。"""
    head = QPainterPath()
    # ベースとなる丸い頭・頬
    head.addEllipse(QPointF(46.0, 74.0), 31.0, 29.0)

    # 頭頂のツンツンした毛束（3 本のトサカ）
    tufts = QPainterPath()
    # 左後ろの大きなトサカ
    tufts.moveTo(22.0, 62.0)
    tufts.quadTo(17.0, 34.0, 25.0, 18.0)
    tufts.quadTo(35.0, 32.0, 40.0, 48.0)
    tufts.closeSubpath()
    # 中央のトサカ
    tufts.moveTo(35.0, 50.0)
    tufts.quadTo(41.0, 28.0, 49.0, 20.0)
    tufts.quadTo(54.0, 34.0, 54.0, 48.0)
    tufts.closeSubpath()
    # 前寄りの小さなトサカ
    tufts.moveTo(50.0, 49.0)
    tufts.quadTo(57.0, 34.0, 65.0, 30.0)
    tufts.quadTo(66.0, 42.0, 63.0, 52.0)
    tufts.closeSubpath()

    # 右斜め下へすっと伸びる長い鼻（くちばし風ノーズ）
    nose = QPainterPath()
    nose.moveTo(58.0, 64.0)
    nose.cubicTo(82.0, 72.0, 104.0, 82.0, 114.0, 96.0)
    nose.quadTo(116.5, 102.0, 108.0, 103.0)
    nose.cubicTo(90.0, 102.0, 72.0, 97.0, 54.0, 96.0)
    nose.closeSubpath()

    return head.united(tufts).united(nose).simplified()


def render_jinjo(color_name: str, size: int = BUILTIN_SIZE) -> QImage:
    """5 色のジンジョーアイコン（トサカ＋長い鼻＋大きな目）。"""
    hi_hex, mid_hex, dark_hex, tip_hex = JINJO_PALETTES[color_name]
    img = _new_canvas(size)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 128.0
    p.scale(s, s)

    body = _jinjo_head_path()

    # 太めの黒アウトライン
    p.setPen(QPen(_OUTLINE, 9.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(body)

    # 球体＋鼻先の立体グラデーション
    grad = QRadialGradient(QPointF(38.0, 60.0), 76.0)
    grad.setColorAt(0.0, QColor(hi_hex))
    grad.setColorAt(0.45, QColor(mid_hex))
    grad.setColorAt(0.82, QColor(dark_hex))
    grad.setColorAt(1.0, QColor(tip_hex))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawPath(body)

    # 頬と鼻筋のハイライト
    p.save()
    p.setClipPath(body)
    p.setBrush(QColor(255, 255, 255, 90))
    p.drawEllipse(QPointF(33.0, 72.0), 11.0, 9.0)
    nose_hi = QPainterPath()
    nose_hi.moveTo(68.0, 72.0)
    nose_hi.quadTo(88.0, 80.0, 106.0, 94.0)
    nose_hi.quadTo(87.0, 87.0, 66.0, 80.0)
    nose_hi.closeSubpath()
    p.setBrush(QColor(255, 255, 255, 75))
    p.drawPath(nose_hi)

    # 顎〜鼻下の影（立体感）
    p.setBrush(QColor(0, 0, 0, 52))
    p.drawEllipse(QPointF(62.0, 108.0), 48.0, 15.0)
    p.restore()

    # 大きな目（わずかに青みがかった虹彩でバンカズらしい表情）
    _draw_googly_eyes(
        p,
        QPointF(54.0, 56.0),
        QPointF(72.5, 55.0),
        rx=12.5,
        ry=15.0,
        pupil_dx=0.18,
        pupil_dy=0.12,
        iris_color=QColor("#2b6de0"),
    )

    p.end()
    return img


def render_token(size: int = BUILTIN_SIZE) -> QImage:
    """Mumbo Token（マジックドクロ）: 骨色の頭蓋と、角張ったあご。"""
    img = _new_canvas(size)
    p = QPainter(img)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    s = size / 128.0
    p.scale(s, s)

    cranium = QPainterPath()
    cranium.addEllipse(QPointF(64.0, 56.0), 52.0, 46.0)
    jaw = QPainterPath()
    jaw.addRoundedRect(QRectF(38.0, 78.0, 52.0, 40.0), 10.0, 10.0)
    body = cranium.united(jaw).simplified()

    p.setPen(QPen(_OUTLINE, 10.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPath(body)
    grad = QRadialGradient(QPointF(48.0, 38.0), 92.0)
    grad.setColorAt(0.0, QColor("#ffffff"))
    grad.setColorAt(0.55, QColor("#ece3cc"))
    grad.setColorAt(1.0, QColor("#b9ab8a"))
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(grad)
    p.drawPath(body)

    # 眼窩・鼻・歯の切れ目（小さく表示しても形が分かるように大きめ）
    p.setBrush(_OUTLINE)
    p.drawEllipse(QPointF(43.0, 60.0), 15.0, 17.0)
    p.drawEllipse(QPointF(85.0, 60.0), 15.0, 17.0)
    nose = QPainterPath(QPointF(64.0, 72.0))
    nose.lineTo(72.0, 87.0)
    nose.lineTo(56.0, 87.0)
    nose.closeSubpath()
    p.drawPath(nose)
    p.setPen(QPen(_OUTLINE, 6.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
    for x in (53.0, 64.0, 75.0):
        p.drawLine(QPointF(x, 101.0), QPointF(x, 115.0))

    p.end()
    return img


def render_builtin_icon(name: str, size: int = BUILTIN_SIZE) -> QImage:
    """指定名（jiggy / note / honeycomb / token / jinjo_*）の独自ベクターアイコンを QImage で返す。"""
    if name == "token":
        return render_token(size)
    if name == "jiggy":
        return render_jiggy(size)
    if name == "note":
        return render_note(size)
    if name == "honeycomb":
        return render_honeycomb(size)
    if name.startswith("jinjo_"):
        color = name[len("jinjo_"):]
        if color in JINJO_PALETTES:
            return render_jinjo(color, size)
    raise ValueError(f"Unknown builtin icon name: {name}")


def render_all_builtin_icons(size: int = BUILTIN_SIZE) -> dict[str, QImage]:
    """全 9 種の独自アイコンを生成して辞書で返す。"""
    names = (
        "jiggy",
        "note",
        "honeycomb",
        "token",
        "jinjo_blue",
        "jinjo_green",
        "jinjo_orange",
        "jinjo_pink",
        "jinjo_yellow",
    )
    return {name: render_builtin_icon(name, size) for name in names}
