"""Complete Excellon NC Drill parser (hits, G85/G87 slots, G32/G33 circles, routing, repeats, M70/M80/M90)."""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Tuple, Union

try:
    from . import _fast as _native
except ImportError:
    _native = None

from .geometry import EPS, RenderLayer, solve_g75_arc

_TOOL_DEF_RE = re.compile(r"^T0*(\d+)(?:[FSHBZ][+-]?[\d.]*)*C([+-]?[\d.]+)")
_TOOL_SEL_RE = re.compile(r"^T0*(\d+)$")
_COORD_TOKEN_RE = re.compile(r"([XYIJAR])([+-]?[\d.]+)")
_FILE_FMT_RE = re.compile(r"FILE_FORMAT\s*=\s*(\d+)\s*:\s*(\d+)", re.IGNORECASE)
_KICAD_FMT_RE = re.compile(r"FORMAT\s*=\s*\{([^}]+)\}", re.IGNORECASE)
_HEADER_FMT_COMMENT_RE = re.compile(r"Format\s*:\s*(\d+)\.(\d+)", re.IGNORECASE)


def _solve_arc_from_radius(
    x1: float, y1: float, x2: float, y2: float, radius: float, cw: bool
) -> Tuple[float, float, float, bool]:
    """Solve circular arc center from start, end, and radius (Excellon G02/G03 A<r>)."""
    dx = x2 - x1
    dy = y2 - y1
    dist = math.hypot(dx, dy)
    r = abs(radius)
    if dist <= 1e-12:
        return x1, y1, r, False
    half = 0.5 * dist
    if r < half:
        r = half
    h = math.sqrt(max(0.0, r * r - half * half))
    mx = 0.5 * (x1 + x2)
    my = 0.5 * (y1 + y2)
    ux = -dy / dist
    uy = dx / dist
    side = -1.0 if cw else 1.0
    if radius < 0.0:
        side = -side
    cx = mx + side * h * ux
    cy = my + side * h * uy
    return cx, cy, r, False


def _parse_excellon_coord(
    raw: str, int_digits: int, dec_digits: int, zero_mode: str, unit_scale: float
) -> float:
    """Parse an Excellon coordinate string into millimeters.

    Excellon naming convention (opposite of Gerber):
      - 'TZ' = Trailing Zeros included -> Leading zeros omitted ('12' in 2:4 -> 0.0012).
      - 'LZ' = Leading Zeros included -> Trailing zeros omitted ('12' in 2:4 -> 12.0000).
    """
    raw = raw.strip()
    if "." in raw:
        return float(raw) * unit_scale
    sign = 1.0
    digits = raw
    if digits.startswith("-"):
        sign = -1.0
        digits = digits[1:]
    elif digits.startswith("+"):
        digits = digits[1:]
    if not digits:
        return 0.0
    if zero_mode == "LZ":
        total = int_digits + dec_digits
        if len(digits) < total:
            digits = digits + "0" * (total - len(digits))
        elif len(digits) > total:
            extra = len(digits) - total
            val = int(digits[:total]) + int(digits[total:]) / (10 ** extra)
            return sign * (val / (10 ** dec_digits)) * unit_scale
        return sign * (int(digits) / (10 ** dec_digits)) * unit_scale
    return sign * (int(digits) / (10 ** dec_digits)) * unit_scale


def parse_excellon_py(
    source: Union[str, bytes],
    reference_bbox: Optional[Tuple[float, float, float, float]] = None,
) -> RenderLayer:
    """Pure-Python Excellon NC Drill parser into a RenderLayer in millimeters."""
    if isinstance(source, (bytes, bytearray, memoryview)):
        source = bytes(source).decode("latin1")
    layer = RenderLayer()
    # Store raw tool diameter strings so we can rescale cleanly if M71/M72 appears after '%'
    raw_tools: Dict[int, str] = {}
    tools: Dict[int, float] = {}  # tool_id -> diameter in mm

    unit_scale = 25.4  # Excellon default is INCH unless METRIC / M71 specified
    unit_explicit = False
    int_digits = 2
    dec_digits = 4
    format_explicit = False
    zero_mode = "TZ"
    zero_explicit = False
    incremental = False

    # Pre-scan lines: clean comments, detect header hints, M15/M16 presence, and LZ heuristic
    raw_lines = source.splitlines()
    clean_lines: List[str] = []
    uses_m15_m16 = False
    has_leading_zero_coord = False
    max_int_coord_len = 0

    for ln_idx, raw_ln in enumerate(raw_lines):
        semi = raw_ln.find(";")
        if semi != -1:
            comment = raw_ln[semi + 1 :]
            if ln_idx < 80:
                m_ff = _FILE_FMT_RE.search(comment)
                if m_ff:
                    int_digits = int(m_ff.group(1))
                    dec_digits = int(m_ff.group(2))
                    format_explicit = True
                m_kf = _KICAD_FMT_RE.search(comment)
                if m_kf:
                    info = m_kf.group(1).lower()
                    if "metric" in info:
                        unit_scale = 1.0
                        unit_explicit = True
                        layer.unit = "mm"
                    elif "inch" in info:
                        unit_scale = 25.4
                        unit_explicit = True
                        layer.unit = "in"
                    m_dig = re.search(r"(\d+)\s*:\s*(\d+)", info)
                    if m_dig:
                        int_digits = int(m_dig.group(1))
                        dec_digits = int(m_dig.group(2))
                        format_explicit = True
                    if "keep_zeros" in info or "suppress_leading" in info:
                        zero_mode = "TZ"
                        zero_explicit = True
                    elif "suppress_trailing" in info:
                        zero_mode = "LZ"
                        zero_explicit = True
                m_hf = _HEADER_FMT_COMMENT_RE.search(comment)
                if m_hf and not format_explicit:
                    int_digits = int(m_hf.group(1))
                    dec_digits = int(m_hf.group(2))
                    format_explicit = True
            raw_ln = raw_ln[:semi]
        s = raw_ln.strip()
        if not s:
            continue
        u = s.upper().replace(" ", "").replace("\t", "")
        if not u:
            continue
        if u in ("M15", "M16", "M17"):
            uses_m15_m16 = True
        clean_lines.append(u)

    # Detect explicit units/zero-mode in pre-scan so LZ heuristic only triggers when unspecified
    pre_zero_explicit = zero_explicit
    for u in clean_lines[:100]:
        if u.startswith(("METRIC", "INCH")):
            if "TZ" in u or "LZ" in u:
                pre_zero_explicit = True
    if not pre_zero_explicit:
        coord_lens = set()
        for u in clean_lines:
            if u.startswith(("X", "Y", "G00", "G01", "G02", "G03", "G32", "G33", "G87")) or "G85" in u:
                for ltr, val in _COORD_TOKEN_RE.findall(u):
                    if ltr in ("X", "Y") and "." not in val:
                        d = val.lstrip("+-")
                        if len(d) >= 2:
                            coord_lens.add(len(d))
                            if len(d) > max_int_coord_len:
                                max_int_coord_len = len(d)
                            if d[0] == "0":
                                has_leading_zero_coord = True
        if has_leading_zero_coord and len(coord_lens) >= 2:
            zero_mode = "LZ"
            zero_explicit = True

    def rebuild_tools() -> None:
        tools.clear()
        layer.drill_diameters_mm.clear()
        for tid, raw_diam in raw_tools.items():
            if "." in raw_diam:
                diam_mm = float(raw_diam) * unit_scale
            else:
                diam_mm = _parse_excellon_coord(raw_diam, int_digits, dec_digits, zero_mode, unit_scale)
            tools[tid] = diam_mm
            if diam_mm > 0.0:
                layer.drill_diameters_mm.append(diam_mm)

    in_header = False
    cur_tool: Optional[int] = None
    cur_x = 0.0
    cur_y = 0.0
    has_cur_pos = False
    origin_x = 0.0
    origin_y = 0.0

    # Axis transform toggles (M70 swap XY, M80 mirror X, M90 mirror Y)
    swap_xy = False
    mirror_x = False
    mirror_y = False

    # Routing state
    routing = False
    route_down = False
    route_mode = 1  # 1=G01, 2=G02, 3=G03

    # Pattern repeat state (M25 ... M01 ... M02X..Y.. ... M08)
    recording_pattern = False
    pattern_ops: List[Tuple[Any, ...]] = []

    def apply_axis_xform(x: float, y: float) -> Tuple[float, float]:
        if swap_xy:
            x, y = y, x
        if mirror_x:
            x = -x
        if mirror_y:
            y = -y
        return x + origin_x, y + origin_y

    def emit_drill(op: Tuple[Any, ...]) -> None:
        if recording_pattern:
            pattern_ops.append(op)
        layer.ops.append(op)

    def replay_pattern(ox: float, oy: float) -> None:
        for op in pattern_ops:
            kind = op[0]
            if kind == "circle":
                layer.ops.append(("circle", op[1] + ox, op[2] + oy) + op[3:])
            elif kind == "line":
                layer.ops.append(
                    ("line", op[1] + ox, op[2] + oy, op[3] + ox, op[4] + oy) + op[5:]
                )
            elif kind == "arc":
                layer.ops.append(
                    ("arc", op[1] + ox, op[2] + oy, op[3] + ox, op[4] + oy, op[5] + ox, op[6] + oy) + op[7:]
                )

    def parse_raw_xy(raw_x: Optional[str], raw_y: Optional[str], prev_x: float, prev_y: float) -> Tuple[float, float]:
        nx = prev_x
        ny = prev_y
        if raw_x is not None:
            px = _parse_excellon_coord(raw_x, int_digits, dec_digits, zero_mode, unit_scale)
            nx = (prev_x + px) if incremental else px
        if raw_y is not None:
            py = _parse_excellon_coord(raw_y, int_digits, dec_digits, zero_mode, unit_scale)
            ny = (prev_y + py) if incremental else py
        return nx, ny

    n_lines = len(clean_lines)
    raw_cur_x = 0.0
    raw_cur_y = 0.0

    for idx, u in enumerate(clean_lines):
        if u == "M48":
            in_header = True
            continue
        if u == "%" or u == "M95":
            if in_header:
                in_header = False
            continue
        if u in ("M30", "M00"):
            break

        # Units & format directives
        if u.startswith("METRIC") or u == "M71":
            unit_scale = 1.0
            unit_explicit = True
            layer.unit = "mm"
            if not format_explicit:
                int_digits, dec_digits = 3, 3
            if "TZ" in u:
                zero_mode = "TZ"
                zero_explicit = True
            elif "LZ" in u:
                zero_mode = "LZ"
                zero_explicit = True
            m_zeros = re.search(r"(0+)\.(0+)", u)
            if m_zeros:
                int_digits = len(m_zeros.group(1))
                dec_digits = len(m_zeros.group(2))
                format_explicit = True
            if raw_tools:
                rebuild_tools()
            continue

        if u.startswith("INCH") or u == "M72":
            unit_scale = 25.4
            unit_explicit = True
            layer.unit = "in"
            if not format_explicit:
                int_digits, dec_digits = 2, 4
            if "TZ" in u:
                zero_mode = "TZ"
                zero_explicit = True
            elif "LZ" in u:
                zero_mode = "LZ"
                zero_explicit = True
            m_zeros = re.search(r"(0+)\.(0+)", u)
            if m_zeros:
                int_digits = len(m_zeros.group(1))
                dec_digits = len(m_zeros.group(2))
                format_explicit = True
            if raw_tools:
                rebuild_tools()
            continue

        if u.startswith("FMAT"):
            continue
        if u == "ICI,ON":
            incremental = True
            continue
        if u == "ICI,OFF":
            incremental = False
            continue
        if u == "G90":
            incremental = False
            continue
        if u == "G91":
            incremental = True
            continue
        if u == "G71":
            unit_scale = 1.0
            unit_explicit = True
            layer.unit = "mm"
            if raw_tools:
                rebuild_tools()
            continue
        if u == "G72":
            unit_scale = 25.4
            unit_explicit = True
            layer.unit = "in"
            if raw_tools:
                rebuild_tools()
            continue
        if u.startswith("G93"):
            toks = dict(_COORD_TOKEN_RE.findall(u[3:]))
            origin_x = _parse_excellon_coord(toks["X"], int_digits, dec_digits, zero_mode, unit_scale) if "X" in toks else 0.0
            origin_y = _parse_excellon_coord(toks["Y"], int_digits, dec_digits, zero_mode, unit_scale) if "Y" in toks else 0.0
            continue

        # Tool definition
        m_tdef = _TOOL_DEF_RE.match(u)
        if m_tdef:
            tid = int(m_tdef.group(1))
            raw_diam = m_tdef.group(2)
            raw_tools[tid] = raw_diam
            if "." in raw_diam:
                diam_mm = float(raw_diam) * unit_scale
            else:
                diam_mm = _parse_excellon_coord(raw_diam, int_digits, dec_digits, zero_mode, unit_scale)
            tools[tid] = diam_mm
            if diam_mm > 0.0:
                layer.drill_diameters_mm.append(diam_mm)
            if not in_header:
                cur_tool = tid
            continue

        if in_header:
            if (
                u.startswith(("G00", "G01", "G02", "G03", "G05", "G5", "G32", "G33", "G87", "X", "Y", "R", "M15", "M16", "M17", "M25"))
                or "G85" in u
                or _TOOL_SEL_RE.match(u)
            ):
                in_header = False
            else:
                continue

        # Axis transform toggles
        if u == "M70":
            swap_xy = not swap_xy
            continue
        if u == "M80":
            mirror_x = not mirror_x
            continue
        if u == "M90":
            mirror_y = not mirror_y
            continue

        # Pattern repeat commands
        if u == "M25":
            recording_pattern = True
            pattern_ops = []
            continue
        if u == "M01":
            recording_pattern = False
            continue
        if u == "M08":
            continue
        if u.startswith("M02"):
            toks = dict(_COORD_TOKEN_RE.findall(u[3:]))
            if toks and pattern_ops:
                ox = _parse_excellon_coord(toks["X"], int_digits, dec_digits, zero_mode, unit_scale) if "X" in toks else 0.0
                oy = _parse_excellon_coord(toks["Y"], int_digits, dec_digits, zero_mode, unit_scale) if "Y" in toks else 0.0
                replay_pattern(ox, oy)
            continue

        # Routing Z-axis & mode commands
        if u == "M15":
            route_down = True
            continue
        if u in ("M16", "M17"):
            route_down = False
            continue
        if u in ("G05", "G5"):
            routing = False
            route_down = False
            continue
        if u in ("G40", "G41", "G42"):
            continue

        # Tool selection
        m_tsel = _TOOL_SEL_RE.match(u)
        if m_tsel:
            tid = int(m_tsel.group(1))
            cur_tool = None if tid == 0 else tid
            continue
        m_tprefix = re.match(r"^T0*(\d+)(.*)$", u)
        if m_tprefix and m_tprefix.group(2) and not m_tprefix.group(2)[0].isdigit():
            tid = int(m_tprefix.group(1))
            cur_tool = None if tid == 0 else tid
            u = m_tprefix.group(2)

        # Repeat command: R<count>[X<dx>][Y<dy>]
        if u.startswith("R") and len(u) > 1 and u[1].isdigit():
            toks = dict(_COORD_TOKEN_RE.findall(u))
            count = int(float(toks.get("R", "0")))
            dx = _parse_excellon_coord(toks["X"], int_digits, dec_digits, zero_mode, unit_scale) if "X" in toks else 0.0
            dy = _parse_excellon_coord(toks["Y"], int_digits, dec_digits, zero_mode, unit_scale) if "Y" in toks else 0.0
            diam = tools.get(cur_tool, 0.0) if cur_tool is not None else 0.0
            if diam > EPS and count > 0 and has_cur_pos:
                for _ in range(count):
                    raw_cur_x += dx
                    raw_cur_y += dy
                    cur_x, cur_y = apply_axis_xform(raw_cur_x, raw_cur_y)
                    emit_drill(("circle", cur_x, cur_y, diam, 0.0, 0.0, 0.0, 1))
            continue

        # Drilled / routed slot: [X1][Y1]G85[X2][Y2] or [X1][Y1]G87[X2][Y2]
        if "G85" in u or "G87" in u:
            sep = "G85" if "G85" in u else "G87"
            left, right = u.split(sep, 1)
            ltoks = dict(_COORD_TOKEN_RE.findall(left))
            rtoks = dict(_COORD_TOKEN_RE.findall(right))
            if ltoks:
                raw_cur_x, raw_cur_y = parse_raw_xy(ltoks.get("X"), ltoks.get("Y"), raw_cur_x, raw_cur_y)
                cur_x, cur_y = apply_axis_xform(raw_cur_x, raw_cur_y)
            sx, sy = cur_x, cur_y
            raw_cur_x, raw_cur_y = parse_raw_xy(rtoks.get("X"), rtoks.get("Y"), raw_cur_x, raw_cur_y)
            ex, ey = apply_axis_xform(raw_cur_x, raw_cur_y)
            cur_x, cur_y = ex, ey
            has_cur_pos = True
            diam = tools.get(cur_tool, 0.0) if cur_tool is not None else 0.0
            if diam > EPS:
                if math.hypot(ex - sx, ey - sy) <= EPS:
                    emit_drill(("circle", sx, sy, diam, 0.0, 0.0, 0.0, 1))
                else:
                    emit_drill(("line", sx, sy, ex, ey, diam, 1))
            continue

        # Routed circle canned cycle: G32 (CW) / G33 (CCW) from previous start point around center (nx, ny)
        if u.startswith(("G32", "G33")):
            cw = u.startswith("G32")
            toks = dict(_COORD_TOKEN_RE.findall(u[3:]))
            sx, sy = cur_x, cur_y
            raw_nx, raw_ny = parse_raw_xy(toks.get("X"), toks.get("Y"), raw_cur_x, raw_cur_y)
            cx, cy = apply_axis_xform(raw_nx, raw_ny)
            r = math.hypot(cx - sx, cy - sy)
            diam = tools.get(cur_tool, 0.0) if cur_tool is not None else 0.0
            if diam > EPS and r > EPS:
                emit_drill(("arc", sx, sy, sx, sy, cx, cy, r, cw, True, diam, 1))
            raw_cur_x, raw_cur_y = raw_nx, raw_ny
            cur_x, cur_y = cx, cy
            has_cur_pos = True
            continue

        # Routing commands G00 / G01 / G02 / G03
        g_match = re.match(r"^G0?([01235])(.*)$", u)
        if g_match:
            gcode = int(g_match.group(1))
            rest = g_match.group(2)
            if gcode == 5:
                routing = False
                route_down = False
                u = rest
            elif gcode == 0:
                routing = True
                route_down = False
                toks = dict(_COORD_TOKEN_RE.findall(rest))
                if toks:
                    raw_cur_x, raw_cur_y = parse_raw_xy(toks.get("X"), toks.get("Y"), raw_cur_x, raw_cur_y)
                    cur_x, cur_y = apply_axis_xform(raw_cur_x, raw_cur_y)
                    has_cur_pos = True
                continue
            elif gcode in (1, 2, 3):
                routing = True
                route_mode = gcode
                if not uses_m15_m16:
                    route_down = True
                u = rest
                if not u:
                    continue

        # Coordinate line (drill hit or routed move)
        toks = dict(_COORD_TOKEN_RE.findall(u))
        if not toks or ("X" not in toks and "Y" not in toks and "I" not in toks and "J" not in toks):
            continue

        raw_nx, raw_ny = parse_raw_xy(toks.get("X"), toks.get("Y"), raw_cur_x, raw_cur_y)
        nx, ny = apply_axis_xform(raw_nx, raw_ny)
        diam = tools.get(cur_tool, 0.0) if cur_tool is not None else 0.0

        # Check if next line is a two-line canned cycle (G32, G33, or leading G87)
        next_u = clean_lines[idx + 1] if idx + 1 < n_lines else ""
        is_canned_start = next_u.startswith(("G32", "G33", "G87"))

        if routing:
            if route_down and diam > EPS and has_cur_pos:
                if route_mode == 1:
                    if math.hypot(nx - cur_x, ny - cur_y) <= EPS:
                        emit_drill(("circle", nx, ny, diam, 0.0, 0.0, 0.0, 1))
                    else:
                        emit_drill(("line", cur_x, cur_y, nx, ny, diam, 1))
                else:
                    cw = (route_mode == 2)
                    if "A" in toks:
                        rad = _parse_excellon_coord(toks["A"], int_digits, dec_digits, zero_mode, unit_scale)
                        cx, cy, r, full = _solve_arc_from_radius(cur_x, cur_y, nx, ny, rad, cw)
                    else:
                        iv = _parse_excellon_coord(toks["I"], int_digits, dec_digits, zero_mode, unit_scale) if "I" in toks else 0.0
                        jv = _parse_excellon_coord(toks["J"], int_digits, dec_digits, zero_mode, unit_scale) if "J" in toks else 0.0
                        cx, cy, r, full = solve_g75_arc(cur_x, cur_y, nx, ny, iv, jv, cw)
                    if r > EPS:
                        emit_drill(("arc", cur_x, cur_y, nx, ny, cx, cy, r, cw, full, diam, 1))
            raw_cur_x, raw_cur_y = raw_nx, raw_ny
            cur_x, cur_y = nx, ny
            has_cur_pos = True
        else:
            raw_cur_x, raw_cur_y = raw_nx, raw_ny
            cur_x, cur_y = nx, ny
            has_cur_pos = True
            if diam > EPS and not is_canned_start:
                emit_drill(("circle", cur_x, cur_y, diam, 0.0, 0.0, 0.0, 1))

    # Optional disambiguation if decimal format wasn't explicit and reference_bbox exists
    bb = layer.compute_bbox()
    if bb is not None and reference_bbox is not None and not format_explicit and layer.ops:
        ref_w = max(1e-6, reference_bbox[2] - reference_bbox[0])
        ref_h = max(1e-6, reference_bbox[3] - reference_bbox[1])
        cur_w = max(1e-6, bb[2] - bb[0])
        cur_h = max(1e-6, bb[3] - bb[1])
        outside = (
            bb[2] < reference_bbox[0] - ref_w
            or bb[0] > reference_bbox[2] + ref_w
            or bb[3] < reference_bbox[1] - ref_h
            or bb[1] > reference_bbox[3] + ref_h
            or cur_w > 5.0 * ref_w
            or cur_h > 5.0 * ref_h
        )
        if outside:
            from .geometry import Affine2D, transform_op

            for factor in (0.1, 10.0, 0.01, 100.0):
                sb = (bb[0] * factor, bb[1] * factor, bb[2] * factor, bb[3] * factor)
                if (
                    sb[0] >= reference_bbox[0] - 0.5 * ref_w
                    and sb[2] <= reference_bbox[2] + 0.5 * ref_w
                    and sb[1] >= reference_bbox[1] - 0.5 * ref_h
                    and sb[3] <= reference_bbox[3] + 0.5 * ref_h
                ):
                    mat = Affine2D.scale(factor, factor)
                    new_ops = []
                    for op in layer.ops:
                        if op[0] == "circle":
                            new_ops.append(("circle", op[1] * factor, op[2] * factor, op[3], op[4], op[5], op[6], op[7]))
                        elif op[0] == "line":
                            new_ops.append(("line", op[1] * factor, op[2] * factor, op[3] * factor, op[4] * factor, op[5], op[6]))
                        elif op[0] == "arc":
                            new_ops.append(("arc", op[1] * factor, op[2] * factor, op[3] * factor, op[4] * factor, op[5] * factor, op[6] * factor, op[7] * factor, op[8], op[9], op[10], op[11]))
                        else:
                            new_ops.append(transform_op(op, mat))
                    layer.ops = new_ops
                    layer.compute_bbox()
                    break

    return layer


def parse_excellon(
    source: Union[str, bytes],
    reference_bbox: Optional[Tuple[float, float, float, float]] = None,
    *,
    use_fast: bool = True,
) -> Any:
    """Parse an Excellon NC Drill string or bytes into a layer in millimeters.

    Uses the native C11 `_fast` accelerator automatically when available (GIL-released),
    falling back seamlessly to `parse_excellon_py` otherwise.
    """
    if use_fast and _native is not None:
        return _native.parse_excellon(source, reference_bbox)
    return parse_excellon_py(source, reference_bbox=reference_bbox)
