"""Direct fast vector PDF renderer for Gerber layers using ReportLab."""

from __future__ import annotations

import math
from typing import Any, Optional, Sequence, Tuple, Union

from .geometry import EPS, RenderLayer, arc_sweep_angle, regular_polygon_points

MM_TO_PT = 72.0 / 25.4  # Exact 1 mm in PDF points (2.834645669...)


def _add_arc_to_path(
    p: Any,
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    cx: float,
    cy: float,
    r: float,
    cw: bool,
    full: bool,
) -> None:
    """Approximate a circular arc with exact cubic Bezier segments (max 90 deg/segment)."""
    if r <= EPS:
        p.lineTo(x2, y2)
        return
    a1 = math.atan2(y1 - cy, x1 - cx)
    sweep = arc_sweep_angle(x1, y1, x2, y2, cx, cy, cw, full)
    if sweep <= 1e-9:
        p.lineTo(x2, y2)
        return
    n_seg = max(1, int(math.ceil(sweep / (0.5 * math.pi))))
    d_ang = (-sweep if cw else sweep) / n_seg
    k = (4.0 / 3.0) * math.tan(0.25 * d_ang)
    ang = a1
    sx, sy = x1, y1
    for i in range(n_seg):
        ang_next = ang + d_ang
        if i == n_seg - 1 and not full:
            ex, ey = x2, y2
        else:
            ex = cx + r * math.cos(ang_next)
            ey = cy + r * math.sin(ang_next)
        c1x = sx - k * (sy - cy)
        c1y = sy + k * (sx - cx)
        c2x = ex + k * (ey - cy)
        c2y = ey - k * (ex - cx)
        p.curveTo(c1x, c1y, c2x, c2y, ex, ey)
        sx, sy = ex, ey
        ang = ang_next


def _draw_ops_pdf(
    c: Any,
    ops: Sequence[Tuple[Any, ...]],
    fg_color: Any,
    bg_color: Any,
    masked_macros: dict,
) -> None:
    c.setLineCap(1)  # round
    c.setLineJoin(1)  # round

    for op in ops:
        kind = op[0]
        pol = op[-1]
        col = fg_color if pol == 1 else bg_color
        c.setFillColor(col)
        c.setStrokeColor(col)

        if kind == "line":
            _, x1, y1, x2, y2, diam, _ = op
            if diam <= EPS:
                continue
            c.setLineWidth(diam)
            c.line(x1, y1, x2, y2)

        elif kind == "arc":
            _, x1, y1, x2, y2, cx, cy, r, cw, full, diam, _ = op
            if diam <= EPS:
                continue
            c.setLineWidth(diam)
            p = c.beginPath()
            p.moveTo(x1, y1)
            _add_arc_to_path(p, x1, y1, x2, y2, cx, cy, r, cw, full)
            c.drawPath(p, stroke=1, fill=0)

        elif kind == "circle":
            _, x, y, diam, hw, hh, rot, _ = op
            if diam <= EPS:
                continue
            r = 0.5 * diam
            if hw <= EPS:
                c.circle(x, y, r, stroke=0, fill=1)
            else:
                c.saveState()
                if hh > EPS and abs(rot) > EPS:
                    c.translate(x, y)
                    c.rotate(rot)
                    c.translate(-x, -y)
                p = c.beginPath()
                p.circle(x, y, r)
                if hh > EPS:
                    p.rect(x - 0.5 * hw, y - 0.5 * hh, hw, hh)
                else:
                    p.circle(x, y, 0.5 * hw)
                c.drawPath(p, stroke=0, fill=1, fillMode=0)  # even-odd
                c.restoreState()

        elif kind == "rect":
            _, x, y, w, h, hw, hh, rot, _ = op
            if w <= EPS or h <= EPS:
                continue
            c.saveState()
            if abs(rot) > EPS:
                c.translate(x, y)
                c.rotate(rot)
                c.translate(-x, -y)
            if hw <= EPS:
                c.rect(x - 0.5 * w, y - 0.5 * h, w, h, stroke=0, fill=1)
            else:
                p = c.beginPath()
                p.rect(x - 0.5 * w, y - 0.5 * h, w, h)
                if hh > EPS:
                    p.rect(x - 0.5 * hw, y - 0.5 * hh, hw, hh)
                else:
                    p.circle(x, y, 0.5 * hw)
                c.drawPath(p, stroke=0, fill=1, fillMode=0)
            c.restoreState()

        elif kind == "obround":
            _, x, y, w, h, hw, hh, rot, _ = op
            if w <= EPS or h <= EPS:
                continue
            c.saveState()
            if abs(rot) > EPS:
                c.translate(x, y)
                c.rotate(rot)
                c.translate(-x, -y)
            rr = 0.5 * min(w, h)
            if hw <= EPS:
                c.roundRect(x - 0.5 * w, y - 0.5 * h, w, h, rr, stroke=0, fill=1)
            else:
                p = c.beginPath()
                p.roundRect(x - 0.5 * w, y - 0.5 * h, w, h, rr)
                if hh > EPS:
                    p.rect(x - 0.5 * hw, y - 0.5 * hh, hw, hh)
                else:
                    p.circle(x, y, 0.5 * hw)
                c.drawPath(p, stroke=0, fill=1, fillMode=0)
            c.restoreState()

        elif kind == "poly":
            _, x, y, diam, n, rot, hw, hh, _ = op
            if diam <= EPS:
                continue
            pts = regular_polygon_points(x, y, diam, n, rot)
            p = c.beginPath()
            p.moveTo(pts[0][0], pts[0][1])
            for px, py in pts[1:]:
                p.lineTo(px, py)
            p.close()
            if hw > EPS:
                if hh > EPS:
                    p.rect(x - 0.5 * hw, y - 0.5 * hh, hw, hh)
                else:
                    p.circle(x, y, 0.5 * hw)
                c.drawPath(p, stroke=0, fill=1, fillMode=0)
            else:
                c.drawPath(p, stroke=0, fill=1)

        elif kind == "polygon":
            _, pts, hcx, hcy, hw, hh, _, _ = op
            if len(pts) < 3:
                continue
            p = c.beginPath()
            p.moveTo(pts[0][0], pts[0][1])
            for px, py in pts[1:]:
                p.lineTo(px, py)
            p.close()
            if hw > EPS:
                if hh > EPS:
                    p.rect(hcx - 0.5 * hw, hcy - 0.5 * hh, hw, hh)
                else:
                    p.circle(hcx, hcy, 0.5 * hw)
                c.drawPath(p, stroke=0, fill=1, fillMode=0)
            else:
                c.drawPath(p, stroke=0, fill=1, fillMode=1)

        elif kind == "region":
            _, contours, _ = op
            for contour in contours:
                if not contour:
                    continue
                p = c.beginPath()
                first = contour[0]
                p.moveTo(first[1], first[2])
                lx, ly = first[1], first[2]
                for seg in contour:
                    if seg[0] == "L":
                        _, x1, y1, x2, y2 = seg
                        if abs(x1 - lx) > 1e-6 or abs(y1 - ly) > 1e-6:
                            p.moveTo(x1, y1)
                        p.lineTo(x2, y2)
                        lx, ly = x2, y2
                    else:
                        _, x1, y1, x2, y2, cx, cy, r, cw, full = seg
                        if abs(x1 - lx) > 1e-6 or abs(y1 - ly) > 1e-6:
                            p.moveTo(x1, y1)
                        _add_arc_to_path(p, x1, y1, x2, y2, cx, cy, r, cw, full)
                        lx, ly = (x1, y1) if full else (x2, y2)
                p.close()
                c.drawPath(p, stroke=0, fill=1, fillMode=1)

        elif kind == "macro_masked":
            _, fx, fy, a, b, cm, dm, macro_id, _ = op
            mdata = masked_macros.get(macro_id)
            if not mdata:
                continue
            c.saveState()
            c.transform(a, cm, b, dm, fx, fy)
            raw_ops = [mop for _, mop in mdata[1]]
            _draw_ops_pdf(c, raw_ops, col, bg_color if pol == 1 else fg_color, {})
            c.restoreState()


def render_layer_pdf(
    layer: RenderLayer,
    output_pdf_path: str,
    bbox: Optional[Tuple[float, float, float, float]] = None,
    color: str = "white",
    scale_compensation: Union[float, Tuple[float, float]] = 0.0,
    full_page: bool = False,
    mirrored: bool = False,
    offset: Tuple[float, float] = (0.0, 0.0),
) -> str:
    """Render a RenderLayer directly to a 1:1 physical-scale vector PDF."""
    from reportlab.lib import colors as rl_colors
    from reportlab.lib.pagesizes import A4
    from reportlab.pdfgen import canvas

    if bbox is None:
        bbox = layer.bbox if layer.bbox is not None else layer.compute_bbox()
    if bbox is None:
        bbox = (0.0, 0.0, 10.0, 10.0)

    if isinstance(scale_compensation, (int, float)):
        sx_comp = sy_comp = float(scale_compensation)
    else:
        sx_comp = float(scale_compensation[0])
        sy_comp = float(scale_compensation[1])

    min_x, min_y, max_x, max_y = bbox
    w_mm = max(1e-3, max_x - min_x)
    h_mm = max(1e-3, max_y - min_y)

    scale_x = MM_TO_PT * (1.0 + sx_comp)
    scale_y = MM_TO_PT * (1.0 + sy_comp)
    w_pt = w_mm * scale_x
    h_pt = h_mm * scale_y

    ox = float(offset[0])
    oy = float(offset[1])

    if full_page:
        pagesize = A4
    else:
        pagesize = (max(1.0, w_pt + abs(ox)), max(1.0, h_pt + abs(oy)))

    fg = rl_colors.toColor(color)
    bg_name = "black" if str(color).lower() == "white" else "white"
    bg = rl_colors.toColor(bg_name)

    c = canvas.Canvas(output_pdf_path, pagesize=pagesize)
    # Draw background box for board area
    c.setFillColor(bg)
    c.rect(ox, oy, w_pt, h_pt, stroke=0, fill=1)

    c.saveState()
    if mirrored:
        c.translate(ox + w_pt, oy)
        c.scale(-scale_x, scale_y)
    else:
        c.translate(ox, oy)
        c.scale(scale_x, scale_y)
    c.translate(-min_x, -min_y)

    if layer.image_polarity == 0:
        _draw_ops_pdf(c, layer.ops, bg, fg, layer.masked_macros)
    else:
        _draw_ops_pdf(c, layer.ops, fg, bg, layer.masked_macros)
    c.restoreState()
    c.showPage()
    c.save()
    return output_pdf_path
