"""Direct, ultra-fast, zero-dependency, Ucamco-spec-accurate SVG 1.1 renderer."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Sequence, Tuple

try:
    from . import _fast as _native
except ImportError:
    _native = None

from .geometry import (
    EPS,
    RenderLayer,
    arc_sweep_angle,
    merge_bbox,
    regular_polygon_points,
)


def _f(v: float) -> str:
    """Compact float formatter (0.1 um precision, strips trailing zeros & -0)."""
    if abs(v) < 5e-7:
        return "0"
    s = f"{v:.6f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return "0" if s == "-0" else s


def _circle_subpath(cx: float, cy: float, r: float) -> str:
    rs = _f(r)
    cys = _f(cy)
    return f"M{_f(cx - r)} {cys}A{rs} {rs} 0 1 0 {_f(cx + r)} {cys}A{rs} {rs} 0 1 0 {_f(cx - r)} {cys}Z"


def _rect_subpath(cx: float, cy: float, w: float, h: float) -> str:
    hw = 0.5 * w
    hh = 0.5 * h
    x0, x1 = _f(cx - hw), _f(cx + hw)
    y0, y1 = _f(cy - hh), _f(cy + hh)
    return f"M{x0} {y0}H{x1}V{y1}H{x0}Z"


def _obround_subpath(cx: float, cy: float, w: float, h: float) -> str:
    if abs(w - h) <= 1e-7:
        return _circle_subpath(cx, cy, 0.5 * w)
    hw = 0.5 * w
    hh = 0.5 * h
    if w > h:
        r = hh
        rs = _f(r)
        lx = cx - (hw - r)
        rx = cx + (hw - r)
        by = cy - r
        ty = cy + r
        return (
            f"M{_f(lx)} {_f(by)}L{_f(rx)} {_f(by)}"
            f"A{rs} {rs} 0 0 1 {_f(rx)} {_f(ty)}"
            f"L{_f(lx)} {_f(ty)}"
            f"A{rs} {rs} 0 0 1 {_f(lx)} {_f(by)}Z"
        )
    r = hw
    rs = _f(r)
    by = cy - (hh - r)
    ty = cy + (hh - r)
    lx = cx - r
    rx = cx + r
    return (
        f"M{_f(rx)} {_f(by)}L{_f(rx)} {_f(ty)}"
        f"A{rs} {rs} 0 0 1 {_f(lx)} {_f(ty)}"
        f"L{_f(lx)} {_f(by)}"
        f"A{rs} {rs} 0 0 1 {_f(rx)} {_f(by)}Z"
    )


def _poly_subpath(pts: Sequence[Tuple[float, float]]) -> str:
    if not pts:
        return ""
    parts = [f"M{_f(pts[0][0])} {_f(pts[0][1])}"]
    for px, py in pts[1:]:
        parts.append(f"L{_f(px)} {_f(py)}")
    parts.append("Z")
    return "".join(parts)


def _hole_subpath(cx: float, cy: float, hw: float, hh: float) -> str:
    if hw <= EPS:
        return ""
    if hh > EPS:
        return _rect_subpath(cx, cy, hw, hh)
    return _circle_subpath(cx, cy, 0.5 * hw)


def _arc_path_cmd(
    x1: float, y1: float, x2: float, y2: float, cx: float, cy: float, r: float, cw: bool, full: bool
) -> str:
    """SVG arc path fragment assuming Gerber +Y-up coordinate system (inside scale(1,-1)).

    In Gerber +Y-up space:
      - CCW (G03, cw=False) increases angle from +X toward +Y => SVG sweep-flag = 1
      - CW  (G02, cw=True)  decreases angle                   => SVG sweep-flag = 0
    """
    sweep_flag = "0" if cw else "1"
    rs = _f(r)
    if full:
        # Split full 360-degree circle into two 180-degree arcs via opposite point
        mx = 2.0 * cx - x1
        my = 2.0 * cy - y1
        return f"A{rs} {rs} 0 0 {sweep_flag} {_f(mx)} {_f(my)}A{rs} {rs} 0 0 {sweep_flag} {_f(x1)} {_f(y1)}"
    sweep = arc_sweep_angle(x1, y1, x2, y2, cx, cy, cw, False)
    large_flag = "1" if sweep > math.pi + 1e-9 else "0"
    return f"A{rs} {rs} 0 {large_flag} {sweep_flag} {_f(x2)} {_f(y2)}"


def _contour_path(contour: Sequence[Tuple[Any, ...]]) -> str:
    if not contour:
        return ""
    first = contour[0]
    parts = [f"M{_f(first[1])} {_f(first[2])}"]
    last_x = first[1]
    last_y = first[2]
    for seg in contour:
        if seg[0] == "L":
            _, x1, y1, x2, y2 = seg
            if abs(x1 - last_x) > 1e-6 or abs(y1 - last_y) > 1e-6:
                parts.append(f"M{_f(x1)} {_f(y1)}")
            parts.append(f"L{_f(x2)} {_f(y2)}")
            last_x, last_y = x2, y2
        else:
            _, x1, y1, x2, y2, cx, cy, r, cw, full = seg
            if abs(x1 - last_x) > 1e-6 or abs(y1 - last_y) > 1e-6:
                parts.append(f"M{_f(x1)} {_f(y1)}")
            parts.append(_arc_path_cmd(x1, y1, x2, y2, cx, cy, r, cw, full))
            last_x, last_y = (x1, y1) if full else (x2, y2)
    parts.append("Z")
    return "".join(parts)


def _emit_ops(
    ops: Sequence[Tuple[Any, ...]],
    dark_color: str,
    clear_color: str,
    masked_macros: Dict[int, Any],
    id_prefix: str,
    out: List[str],
) -> None:
    """Emit SVG elements for a sequence of IR ops with stroke batching."""
    # Batch consecutive circular line/arc strokes sharing (diam, color)
    stroke_d: List[str] = []
    stroke_w = -1.0
    stroke_col = ""
    stroke_lx = float("nan")
    stroke_ly = float("nan")

    def flush_stroke() -> None:
        nonlocal stroke_w, stroke_col, stroke_lx, stroke_ly
        if stroke_d:
            out.append(
                f'<path d="{"".join(stroke_d)}" fill="none" stroke="{stroke_col}" '
                f'stroke-width="{_f(stroke_w)}" stroke-linecap="round" stroke-linejoin="round"/>'
            )
            stroke_d.clear()
            stroke_w = -1.0
            stroke_col = ""
            stroke_lx = float("nan")
            stroke_ly = float("nan")

    for op in ops:
        kind = op[0]
        pol = op[-1]
        col = dark_color if pol == 1 else clear_color

        if kind == "line":
            _, x1, y1, x2, y2, diam, _ = op
            if diam <= EPS:
                continue
            if diam != stroke_w or col != stroke_col:
                flush_stroke()
                stroke_w = diam
                stroke_col = col
            if not (abs(x1 - stroke_lx) <= 1e-7 and abs(y1 - stroke_ly) <= 1e-7):
                stroke_d.append(f"M{_f(x1)} {_f(y1)}")
            stroke_d.append(f"L{_f(x2)} {_f(y2)}")
            stroke_lx, stroke_ly = x2, y2
            continue

        if kind == "arc":
            _, x1, y1, x2, y2, cx, cy, r, cw, full, diam, _ = op
            if diam <= EPS:
                continue
            if diam != stroke_w or col != stroke_col:
                flush_stroke()
                stroke_w = diam
                stroke_col = col
            if not (abs(x1 - stroke_lx) <= 1e-7 and abs(y1 - stroke_ly) <= 1e-7):
                stroke_d.append(f"M{_f(x1)} {_f(y1)}")
            stroke_d.append(_arc_path_cmd(x1, y1, x2, y2, cx, cy, r, cw, full))
            stroke_lx, stroke_ly = (x1, y1) if full else (x2, y2)
            continue

        flush_stroke()

        if kind == "circle":
            _, x, y, diam, hw, hh, rot, _ = op
            if diam <= EPS:
                continue
            r = 0.5 * diam
            if hw <= EPS:
                out.append(f'<circle cx="{_f(x)}" cy="{_f(y)}" r="{_f(r)}" fill="{col}"/>')
            else:
                d = _circle_subpath(x, y, r) + _hole_subpath(x, y, hw, hh)
                xf = f' transform="rotate({_f(rot)} {_f(x)} {_f(y)})"' if hh > EPS and abs(rot) > EPS else ""
                out.append(f'<path d="{d}" fill="{col}" fill-rule="evenodd"{xf}/>')

        elif kind == "rect":
            _, x, y, w, h, hw, hh, rot, _ = op
            if w <= EPS or h <= EPS:
                continue
            xf = f' transform="rotate({_f(rot)} {_f(x)} {_f(y)})"' if abs(rot) > EPS else ""
            if hw <= EPS:
                out.append(
                    f'<rect x="{_f(x - 0.5 * w)}" y="{_f(y - 0.5 * h)}" '
                    f'width="{_f(w)}" height="{_f(h)}" fill="{col}"{xf}/>'
                )
            else:
                d = _rect_subpath(x, y, w, h) + _hole_subpath(x, y, hw, hh)
                out.append(f'<path d="{d}" fill="{col}" fill-rule="evenodd"{xf}/>')

        elif kind == "obround":
            _, x, y, w, h, hw, hh, rot, _ = op
            if w <= EPS or h <= EPS:
                continue
            xf = f' transform="rotate({_f(rot)} {_f(x)} {_f(y)})"' if abs(rot) > EPS else ""
            if hw <= EPS:
                if abs(w - h) <= 1e-7:
                    out.append(f'<circle cx="{_f(x)}" cy="{_f(y)}" r="{_f(0.5 * w)}" fill="{col}"/>')
                else:
                    rx = 0.5 * min(w, h)
                    out.append(
                        f'<rect x="{_f(x - 0.5 * w)}" y="{_f(y - 0.5 * h)}" '
                        f'width="{_f(w)}" height="{_f(h)}" rx="{_f(rx)}" ry="{_f(rx)}" fill="{col}"{xf}/>'
                    )
            else:
                d = _obround_subpath(x, y, w, h) + _hole_subpath(x, y, hw, hh)
                out.append(f'<path d="{d}" fill="{col}" fill-rule="evenodd"{xf}/>')

        elif kind == "poly":
            _, x, y, diam, n, rot, hw, hh, _ = op
            if diam <= EPS:
                continue
            pts = regular_polygon_points(x, y, diam, n, rot)
            if hw <= EPS:
                out.append(f'<path d="{_poly_subpath(pts)}" fill="{col}"/>')
            else:
                # Note: rect hole on rotated polygon rotates with polygon
                hole_d = _hole_subpath(x, y, hw, hh)
                if hh > EPS and abs(rot) > EPS:
                    # Rotate hole vertices explicitly
                    rad = math.radians(rot)
                    co, si = math.cos(rad), math.sin(rad)
                    rhw, rhh = 0.5 * hw, 0.5 * hh
                    hpts = [
                        (x + u * co - v * si, y + u * si + v * co)
                        for u, v in ((-rhw, -rhh), (rhw, -rhh), (rhw, rhh), (-rhw, rhh))
                    ]
                    hole_d = _poly_subpath(hpts)
                out.append(f'<path d="{_poly_subpath(pts)}{hole_d}" fill="{col}" fill-rule="evenodd"/>')

        elif kind == "polygon":
            _, pts, hcx, hcy, hw, hh, rot, _ = op
            if len(pts) < 3:
                continue
            if hw <= EPS:
                out.append(f'<path d="{_poly_subpath(pts)}" fill="{col}" fill-rule="nonzero"/>')
            else:
                hole_d = _hole_subpath(hcx, hcy, hw, hh)
                if hh > EPS and abs(rot) > EPS:
                    rad = math.radians(rot)
                    co, si = math.cos(rad), math.sin(rad)
                    rhw, rhh = 0.5 * hw, 0.5 * hh
                    hpts = [
                        (hcx + u * co - v * si, hcy + u * si + v * co)
                        for u, v in ((-rhw, -rhh), (rhw, -rhh), (rhw, rhh), (-rhw, rhh))
                    ]
                    hole_d = _poly_subpath(hpts)
                out.append(f'<path d="{_poly_subpath(pts)}{hole_d}" fill="{col}" fill-rule="evenodd"/>')

        elif kind == "region":
            _, contours, _ = op
            # Each contour is filled with nonzero winding independently so cut-in holes work
            # AND multiple overlapping contours take their union (Ucamco spec 4.10.2).
            for contour in contours:
                cd = _contour_path(contour)
                if cd:
                    out.append(f'<path d="{cd}" fill="{col}" fill-rule="nonzero"/>')

        elif kind == "macro_masked":
            _, fx, fy, a, b, c, d_m, macro_id, _ = op
            mdata = masked_macros.get(macro_id)
            if not mdata or mdata[0] is None:
                continue
            mbb = mdata[0]
            pad = 1e-3 * max(1.0, mbb[2] - mbb[0], mbb[3] - mbb[1])
            mx = mbb[0] - pad
            my = mbb[1] - pad
            mw = (mbb[2] - mbb[0]) + 2.0 * pad
            mh = (mbb[3] - mbb[1]) + 2.0 * pad
            mid = f"{id_prefix}m{macro_id}"
            out.append(
                f'<g transform="matrix({_f(a)} {_f(c)} {_f(b)} {_f(d_m)} {_f(fx)} {_f(fy)})">'
                f'<rect x="{_f(mx)}" y="{_f(my)}" width="{_f(mw)}" height="{_f(mh)}" '
                f'fill="{col}" mask="url(#{mid})"/></g>'
            )

    flush_stroke()


def _emit_layer_into(
    layer: RenderLayer,
    color: str,
    bbox: Tuple[float, float, float, float],
    layer_id: str,
    defs_out: List[str],
    body_out: List[str],
    opacity: float = 1.0,
) -> None:
    """Emit defs + body elements for one RenderLayer in Gerber millimeter coordinates."""
    if not layer.ops and layer.image_polarity == 1:
        return

    # Register any masked aperture macros in <defs>
    for mid, (mbb, items) in layer.masked_macros.items():
        if mbb is None:
            continue
        pad = 1e-3 * max(1.0, mbb[2] - mbb[0], mbb[3] - mbb[1])
        mx = mbb[0] - pad
        my = mbb[1] - pad
        mw = (mbb[2] - mbb[0]) + 2.0 * pad
        mh = (mbb[3] - mbb[1]) + 2.0 * pad
        defs_out.append(
            f'<mask id="{layer_id}m{mid}" maskUnits="userSpaceOnUse" '
            f'x="{_f(mx)}" y="{_f(my)}" width="{_f(mw)}" height="{_f(mh)}">'
            f'<rect x="{_f(mx)}" y="{_f(my)}" width="{_f(mw)}" height="{_f(mh)}" fill="black"/>'
        )
        raw_ops = [op for _, op in items]
        _emit_ops(raw_ops, "white", "black", {}, layer_id, defs_out)
        defs_out.append("</mask>")

    op_attr = f' opacity="{_f(opacity)}"' if opacity < 1.0 - 1e-6 else ""
    needs_mask = layer.has_clear or layer.image_polarity == 0

    if not needs_mask:
        if op_attr:
            body_out.append(f"<g{op_attr}>")
        _emit_ops(layer.ops, color, "none", layer.masked_macros, layer_id, body_out)
        if op_attr:
            body_out.append("</g>")
        return

    # Use SVG mask for exact dark/clear polarity compositing (including IPNEG)
    bx, by, bx2, by2 = bbox
    bw = max(1e-6, bx2 - bx)
    bh = max(1e-6, by2 - by)
    pad = 0.01 * max(bw, bh)
    vx, vy = bx - pad, by - pad
    vw, vh = bw + 2.0 * pad, bh + 2.0 * pad

    mask_id = f"{layer_id}_mask"
    init_fill = "white" if layer.image_polarity == 0 else "black"
    dark_col = "black" if layer.image_polarity == 0 else "white"
    clear_col = "white" if layer.image_polarity == 0 else "black"

    defs_out.append(
        f'<mask id="{mask_id}" maskUnits="userSpaceOnUse" '
        f'x="{_f(vx)}" y="{_f(vy)}" width="{_f(vw)}" height="{_f(vh)}">'
        f'<rect x="{_f(vx)}" y="{_f(vy)}" width="{_f(vw)}" height="{_f(vh)}" fill="{init_fill}"/>'
    )
    _emit_ops(layer.ops, dark_col, clear_col, layer.masked_macros, layer_id, defs_out)
    defs_out.append("</mask>")

    body_out.append(
        f'<rect x="{_f(vx)}" y="{_f(vy)}" width="{_f(vw)}" height="{_f(vh)}" '
        f'fill="{color}"{op_attr} mask="url(#{mask_id})"/>'
    )


def render_layers_svg_py(
    layers: Sequence[Tuple[Any, str, float]],
    bbox: Optional[Tuple[float, float, float, float]] = None,
    max_height: float = 500.0,
    background: Optional[str] = "white",
    margin_mm: float = 0.0,
    mirrored: bool = False,
    scale_override: Optional[float] = None,
) -> str:
    """Pure-Python fallback SVG 1.1 renderer for one or more RenderLayers."""
    if bbox is None:
        for lyr, _, _ in layers:
            lbb = lyr.bbox if lyr.bbox is not None else lyr.compute_bbox()
            bbox = merge_bbox(bbox, lbb)

    if bbox is None:
        # Empty layer fallback
        bbox = (0.0, 0.0, 10.0, 10.0)

    min_x = bbox[0] - margin_mm
    min_y = bbox[1] - margin_mm
    max_x = bbox[2] + margin_mm
    max_y = bbox[3] + margin_mm
    w_mm = max_x - min_x
    h_mm = max_y - min_y

    # Handle degenerate 0-width or 0-height layers (e.g. single horizontal/vertical line or point)
    if w_mm < 1e-6 and h_mm < 1e-6:
        min_x -= 0.5
        max_x += 0.5
        min_y -= 0.5
        max_y += 0.5
        w_mm = 1.0
        h_mm = 1.0
    elif w_mm < 1e-6:
        pad = 0.05 * h_mm
        min_x -= pad
        max_x += pad
        w_mm = max_x - min_x
    elif h_mm < 1e-6:
        pad = 0.05 * w_mm
        min_y -= pad
        max_y += pad
        h_mm = max_y - min_y

    if scale_override is not None:
        scale = scale_override
    else:
        scale = max_height / h_mm if h_mm > 0.0 else 1.0

    w_px = w_mm * scale
    h_px = h_mm * scale

    defs_out: List[str] = []
    body_out: List[str] = []

    eff_bbox = (min_x, min_y, max_x, max_y)
    for idx, (lyr, col, op) in enumerate(layers):
        _emit_layer_into(lyr, col, eff_bbox, f"L{idx}_", defs_out, body_out, opacity=op)

    # SVG viewBox is in Gerber mm coordinates with Y negated by scale(1, -1)
    vb_x = _f(min_x)
    vb_y = _f(-max_y)
    vb_w = _f(w_mm)
    vb_h = _f(h_mm)

    parts: List[str] = [
        '<?xml version="1.0" encoding="utf-8"?>',
        f'<svg xmlns="http://www.w3.org/2000/svg" version="1.1" '
        f'width="{_f(w_px)}" height="{_f(h_px)}" viewBox="{vb_x} {vb_y} {vb_w} {vb_h}">',
    ]
    if defs_out:
        parts.append("<defs>")
        parts.extend(defs_out)
        parts.append("</defs>")

    if background is not None:
        parts.append(
            f'<rect x="{vb_x}" y="{vb_y}" width="{vb_w}" height="{vb_h}" fill="{background}"/>'
        )

    if mirrored:
        cx_sum = _f(min_x + max_x)
        parts.append(f'<g transform="translate({cx_sum} 0) scale(-1 -1)">')
    else:
        parts.append('<g transform="scale(1 -1)">')
    parts.extend(body_out)
    parts.append("</g></svg>")
    return "".join(parts)


def _all_native(layers: Sequence[Tuple[Any, str, float]]) -> bool:
    if _native is None:
        return False
    nt = _native.NativeLayer
    for lyr, _, _ in layers:
        if not isinstance(lyr, nt):
            return False
    return True


def render_layers_svg(
    layers: Sequence[Tuple[Any, str, float]],
    bbox: Optional[Tuple[float, float, float, float]] = None,
    max_height: float = 500.0,
    background: Optional[str] = "white",
    margin_mm: float = 0.0,
    mirrored: bool = False,
    scale_override: Optional[float] = None,
) -> str:
    """Render one or more layers onto a single aligned SVG string (uses C11 `_fast` when available)."""
    if _all_native(layers):
        return _native.render_layers_svg(
            layers,
            bbox=bbox,
            max_height=max_height,
            background=background,
            margin_mm=margin_mm,
            mirrored=mirrored,
            scale_override=scale_override,
        )
    return render_layers_svg_py(
        layers,
        bbox=bbox,
        max_height=max_height,
        background=background,
        margin_mm=margin_mm,
        mirrored=mirrored,
        scale_override=scale_override,
    )


def render_layers_svg_bytes(
    layers: Sequence[Tuple[Any, str, float]],
    bbox: Optional[Tuple[float, float, float, float]] = None,
    max_height: float = 500.0,
    background: Optional[str] = "white",
    margin_mm: float = 0.0,
    mirrored: bool = False,
    scale_override: Optional[float] = None,
) -> bytes:
    """Render one or more layers directly to UTF-8 SVG bytes."""
    if _all_native(layers):
        return _native.render_layers_svg_bytes(
            layers,
            bbox=bbox,
            max_height=max_height,
            background=background,
            margin_mm=margin_mm,
            mirrored=mirrored,
            scale_override=scale_override,
        )
    return render_layers_svg_py(
        layers,
        bbox=bbox,
        max_height=max_height,
        background=background,
        margin_mm=margin_mm,
        mirrored=mirrored,
        scale_override=scale_override,
    ).encode("utf-8")


def render_layers_svg_file(
    layers: Sequence[Tuple[Any, str, float]],
    output_path: str,
    bbox: Optional[Tuple[float, float, float, float]] = None,
    max_height: float = 500.0,
    background: Optional[str] = "white",
    margin_mm: float = 0.0,
    mirrored: bool = False,
    scale_override: Optional[float] = None,
) -> int:
    """Render one or more layers directly to a file on disk (zero Python string copy when native)."""
    if _all_native(layers):
        return _native.render_layers_svg_file(
            layers,
            output_path,
            bbox=bbox,
            max_height=max_height,
            background=background,
            margin_mm=margin_mm,
            mirrored=mirrored,
            scale_override=scale_override,
        )
    data = render_layers_svg_py(
        layers,
        bbox=bbox,
        max_height=max_height,
        background=background,
        margin_mm=margin_mm,
        mirrored=mirrored,
        scale_override=scale_override,
    ).encode("utf-8")
    with open(output_path, "wb") as f:
        f.write(data)
    return len(data)


def render_layer_svg(
    layer: Any,
    color: str = "black",
    background: Optional[str] = "white",
    max_height: float = 500.0,
    margin_mm: float = 0.0,
    bbox: Optional[Tuple[float, float, float, float]] = None,
    mirrored: bool = False,
) -> str:
    """Render a single parsed layer to an SVG string."""
    return render_layers_svg(
        [(layer, color, 1.0)],
        bbox=bbox,
        max_height=max_height,
        background=background,
        margin_mm=margin_mm,
        mirrored=mirrored,
    )
