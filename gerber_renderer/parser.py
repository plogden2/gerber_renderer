"""Complete RS-274X / Gerber X2 / Gerber X3 parser into physical millimeter geometry IR."""

from __future__ import annotations

import math
import os
import re
from typing import Any, Dict, List, Optional, Tuple, Union

try:
    from . import _fast as _native
except ImportError:
    _native = None

from .geometry import (
    EPS,
    IDENTITY,
    Affine2D,
    RenderLayer,
    merge_bbox,
    obround_stroke_contour,
    op_bbox,
    rect_stroke_polygon,
    solve_g74_arc,
    solve_g75_arc,
    transform_op,
)
from .macro import ApertureMacroDef

_BLOCK_TOKEN_RE = re.compile(r"([GDXYIJMN])([+-]?[\d.]+)")
_FS_RE = re.compile(r"FS([LT])?([AI])?(?:N\d+)?(?:G\d+)?X(\d)(\d)Y(\d)(\d)")
_ADD_RE = re.compile(r"ADD0*(\d+)([^,\s]+)(?:,(.*))?")
_SR_RE = re.compile(r"SR(?:X(\d+))?(?:Y(\d+))?(?:I([+-]?[\d.]+))?(?:J([+-]?[\d.]+))?")
_OF_IO_RE = re.compile(r"(?:OF|IO)(?:A([+-]?[\d.]+))?(?:B([+-]?[\d.]+))?")
_SF_RE = re.compile(r"SF(?:A([+-]?[\d.]+))?(?:B([+-]?[\d.]+))?")
_MI_RE = re.compile(r"MI(?:A([01]))?(?:B([01]))?")
_KO_BOX_RE = re.compile(r"KO([CD])(?:X([+-]?[\d.]+))?(?:Y([+-]?[\d.]+))?(?:I([+-]?[\d.]+))?(?:J([+-]?[\d.]+))?")
_KO_AUTO_RE = re.compile(r"KO([CD])K([+-]?[\d.]+)")
_IJ_RE = re.compile(r"IJ(?:A([LC])?([+-]?[\d.]+)?)?(?:B([LC])?([+-]?[\d.]+)?)?")
_G04_X2_RE = re.compile(r"G04\s*#@!\s*TF\.([^,]+),(.*)", re.IGNORECASE)


class StandardAperture:
    """Standard Gerber aperture: C (circle), R (rect), O (obround), P (polygon)."""

    __slots__ = ("kind", "p1", "p2", "p3", "hole_w", "hole_h")

    def __init__(
        self,
        kind: str,
        p1: float,
        p2: float = 0.0,
        p3: float = 0.0,
        hole_w: float = 0.0,
        hole_h: float = 0.0,
    ) -> None:
        self.kind = kind
        self.p1 = p1  # C: diam, R/O: width, P: outer_diam
        self.p2 = p2  # R/O: height, P: num_vertices
        self.p3 = p3  # P: rotation_deg
        self.hole_w = hole_w  # >0: circular hole diam (if hole_h==0) OR rect hole width
        self.hole_h = hole_h  # >0: rect hole height


class MacroAperture:
    """Instantiated aperture macro (all primitives already evaluated in mm)."""

    __slots__ = ("name", "items", "bbox", "has_clear", "macro_id")

    def __init__(
        self,
        name: str,
        items: List[Tuple[int, Tuple[Any, ...]]],
        bbox: Optional[Tuple[float, float, float, float]],
        has_clear: bool,
        macro_id: int = -1,
    ) -> None:
        self.name = name
        self.items = items
        self.bbox = bbox
        self.has_clear = has_clear
        self.macro_id = macro_id


class BlockAperture:
    """Aperture Block (%ABD<id>*% ... %AB*%) storing recorded IR ops."""

    __slots__ = ("ap_id", "ops")

    def __init__(self, ap_id: int, ops: List[Tuple[Any, ...]]) -> None:
        self.ap_id = ap_id
        self.ops = ops


def _parse_coord(raw: str, int_digits: int, dec_digits: int, trailing_omit: bool, scale: float) -> float:
    """Parse a Gerber coordinate string into millimeters."""
    if "." in raw:
        return float(raw) * scale
    if not trailing_omit:
        return (int(raw) / (10 ** dec_digits)) * scale
    # Trailing zero omission (%FST...)
    sign = 1.0
    digits = raw
    if digits[0] == "-":
        sign = -1.0
        digits = digits[1:]
    elif digits[0] == "+":
        digits = digits[1:]
    total = int_digits + dec_digits
    if len(digits) < total:
        digits = digits + "0" * (total - len(digits))
    return sign * (int(digits) / (10 ** dec_digits)) * scale


def _tokenize_gerber(text: str) -> List[Tuple[str, str]]:
    """Single-pass tokenizer returning list of ('EXT', body) or ('CMD', body)."""
    tokens: List[Tuple[str, str]] = []
    n = len(text)
    pos = 0
    find = text.find
    while pos < n:
        ch = text[pos]
        if ch in " \t\r\n":
            pos += 1
            continue
        if ch == "%":
            end = find("%", pos + 1)
            if end == -1:
                body = text[pos + 1 :].strip()
                if body:
                    tokens.append(("EXT", body))
                break
            body = text[pos + 1 : end].strip()
            if body:
                tokens.append(("EXT", body))
            pos = end + 1
            continue
        end = find("*", pos)
        if end == -1:
            cmd = text[pos:].strip()
            if cmd:
                tokens.append(("CMD", cmd))
            break
        cmd = text[pos:end].strip()
        if cmd:
            tokens.append(("CMD", cmd))
        pos = end + 1
    return tokens


def parse_gerber_py(
    source: Union[str, bytes],
    base_dir: Optional[str] = None,
    _include_depth: int = 0,
) -> RenderLayer:
    """Pure-Python RS-274X / Gerber X2 / X3 parser into a RenderLayer in millimeters."""
    if isinstance(source, (bytes, bytearray, memoryview)):
        source = bytes(source).decode("latin1")
    layer = RenderLayer()

    # Format state
    trailing_omit = False
    incremental = False
    x_int, x_dec = 2, 4
    y_int, y_dec = 2, 4
    unit_scale = 1.0  # 1.0 = mm, 25.4 = inch
    unit_set = False

    # Graphics state
    cur_x = 0.0
    cur_y = 0.0
    interp = 1  # 1=G01, 2=G02, 3=G03
    quad_mode = 75  # 74=single-quad, 75=multi-quad
    modal_d = 2  # modal D01/D02/D03
    polarity = 1  # 1=dark (LPD), 0=clear (LPC)
    mirror = "N"  # N, X, Y, XY
    rot_deg = 0.0  # %LR
    ap_scale = 1.0  # %LS
    layer_rot_deg = 0.0  # deprecated %RO
    layer_offset_x = 0.0  # deprecated %OF (accumulated per layer)
    layer_offset_y = 0.0

    # Image-level legacy transforms (applied at end of file)
    axis_swap = False  # %ASAYBX
    scale_x = 1.0  # %SF
    scale_y = 1.0
    mirror_img_x = False  # %MI
    mirror_img_y = False
    img_rot_deg = 0.0  # %IR
    img_offset_x = 0.0  # %IO
    img_offset_y = 0.0
    ij_spec: Optional[Tuple[Optional[str], float, Optional[str], float]] = None

    # Definitions
    macros: Dict[str, ApertureMacroDef] = {}
    apertures: Dict[int, Any] = {}
    cur_ap_id: Optional[int] = None
    next_macro_id = 1

    # Region state
    in_region = False
    region_contours: List[List[Tuple[Any, ...]]] = []
    cur_contour: List[Tuple[Any, ...]] = []
    contour_start: Optional[Tuple[float, float]] = None

    # Output target stack (top-level ops, %AB block stack, %SR buffer)
    top_ops: List[Tuple[Any, ...]] = layer.ops
    block_stack: List[Tuple[int, List[Tuple[Any, ...]]]] = []
    sr_active: Optional[Tuple[int, int, float, float, List[Tuple[Any, ...]]]] = None
    # Auto knockout stack: (pol, border_mm, start_idx_in_target)
    ko_auto: Optional[Tuple[int, float, int]] = None

    def get_target_ops() -> List[Tuple[Any, ...]]:
        if block_stack:
            return block_stack[-1][1]
        if sr_active is not None:
            return sr_active[4]
        return top_ops

    def emit(op: Tuple[Any, ...]) -> None:
        if layer_rot_deg != 0.0 and not block_stack:
            op = transform_op(op, Affine2D.rotation(layer_rot_deg))
        if (layer_offset_x != 0.0 or layer_offset_y != 0.0) and not block_stack:
            op = transform_op(op, Affine2D.translation(layer_offset_x, layer_offset_y))
        if op[-1] == 0:
            layer.has_clear = True
        get_target_ops().append(op)

    def flush_ko_auto() -> None:
        nonlocal ko_auto
        if ko_auto is None:
            return
        kpol, kborder, start_idx = ko_auto
        ko_auto = None
        target = get_target_ops()
        if start_idx >= len(target):
            return
        bb = None
        for op in target[start_idx:]:
            bb = merge_bbox(bb, op_bbox(op, layer.masked_macros))
        if bb is None:
            return
        x0 = bb[0] - kborder
        y0 = bb[1] - kborder
        x1 = bb[2] + kborder
        y1 = bb[3] + kborder
        rect_op = ("rect", 0.5 * (x0 + x1), 0.5 * (y0 + y1), x1 - x0, y1 - y0, 0.0, 0.0, 0.0, kpol)
        if kpol == 0:
            layer.has_clear = True
        target.insert(start_idx, rect_op)

    def flush_sr() -> None:
        nonlocal sr_active
        if sr_active is None:
            return
        flush_ko_auto()
        nx, ny, dx, dy, sr_ops = sr_active
        sr_active = None
        if not sr_ops:
            return
        target = get_target_ops()
        if nx <= 1 and ny <= 1:
            target.extend(sr_ops)
            return
        # Per Ucamco spec 4.10: repeat first along Y, then along X
        for ix in range(nx):
            tx = ix * dx
            for iy in range(ny):
                ty = iy * dy
                if tx == 0.0 and ty == 0.0:
                    target.extend(sr_ops)
                else:
                    mat = Affine2D.translation(tx, ty)
                    for op in sr_ops:
                        target.append(transform_op(op, mat))

    def close_contour() -> None:
        nonlocal cur_contour, contour_start
        if cur_contour:
            # Implicit closing segment back to contour_start if needed
            if contour_start is not None:
                last = cur_contour[-1]
                lx, ly = last[3], last[4]
                if math.hypot(lx - contour_start[0], ly - contour_start[1]) > 1e-7:
                    cur_contour.append(("L", lx, ly, contour_start[0], contour_start[1]))
            region_contours.append(cur_contour)
        cur_contour = []
        contour_start = None

    def flush_region() -> None:
        nonlocal in_region, region_contours
        if not in_region:
            return
        close_contour()
        if region_contours:
            emit(("region", region_contours, polarity))
        region_contours = []
        in_region = False

    def flash_aperture(ap: Any, fx: float, fy: float) -> None:
        nonlocal next_macro_id
        if isinstance(ap, StandardAperture):
            k = ap.kind
            sc = ap_scale
            # Check mirror + rotation effect on standard apertures
            flips = mirror in ("X", "Y")
            if k == "C":
                if ap.hole_h > 0.0:
                    # Circle with rectangular hole: rotation matters!
                    emit(("circle", fx, fy, ap.p1 * sc, ap.hole_w * sc, ap.hole_h * sc, rot_deg, polarity))
                else:
                    emit(("circle", fx, fy, ap.p1 * sc, ap.hole_w * sc, 0.0, 0.0, polarity))
            elif k == "R":
                emit(("rect", fx, fy, ap.p1 * sc, ap.p2 * sc, ap.hole_w * sc, ap.hole_h * sc, rot_deg, polarity))
            elif k == "O":
                emit(("obround", fx, fy, ap.p1 * sc, ap.p2 * sc, ap.hole_w * sc, ap.hole_h * sc, rot_deg, polarity))
            elif k == "P":
                if flips or rot_deg != 0.0:
                    mat = Affine2D.from_flash(fx, fy, mirror, rot_deg, sc)
                    base_op = ("poly", 0.0, 0.0, ap.p1, int(ap.p2), ap.p3, ap.hole_w, ap.hole_h, polarity)
                    emit(transform_op(base_op, mat))
                else:
                    emit(("poly", fx, fy, ap.p1 * sc, int(ap.p2), ap.p3, ap.hole_w * sc, ap.hole_h * sc, polarity))

        elif isinstance(ap, MacroAperture):
            if not ap.items:
                return
            mat = Affine2D.from_flash(fx, fy, mirror, rot_deg, ap_scale)
            if not ap.has_clear:
                for _, item_op in ap.items:
                    # Override item polarity with active flash polarity
                    top = transform_op(item_op, mat)
                    emit(top[:-1] + (polarity,))
            else:
                if ap.macro_id == -1:
                    ap.macro_id = next_macro_id
                    next_macro_id += 1
                    layer.masked_macros[ap.macro_id] = (ap.bbox, ap.items)
                emit(("macro_masked", mat.e, mat.f, mat.a, mat.b, mat.c, mat.d, ap.macro_id, polarity))

        elif isinstance(ap, BlockAperture):
            if not ap.ops:
                return
            mat = Affine2D.from_flash(fx, fy, mirror, rot_deg, ap_scale)
            inv_pol = (polarity == 0)
            for bop in ap.ops:
                emit(transform_op(bop, mat, invert_polarity=inv_pol))

    def process_tokens(tokens: List[Tuple[str, str]]) -> None:
        nonlocal trailing_omit, incremental, x_int, x_dec, y_int, y_dec, unit_scale, unit_set
        nonlocal cur_x, cur_y, interp, quad_mode, modal_d, polarity, mirror, rot_deg, ap_scale
        nonlocal layer_rot_deg, layer_offset_x, layer_offset_y
        nonlocal axis_swap, scale_x, scale_y, mirror_img_x, mirror_img_y, img_rot_deg
        nonlocal img_offset_x, img_offset_y, ij_spec
        nonlocal cur_ap_id, in_region, region_contours, cur_contour, contour_start, sr_active, ko_auto

        for tkind, tbody in tokens:
            if tkind == "EXT":
                # Aperture Macro (%AM...%) can contain multiple internal '*' statements!
                if tbody.startswith("AM"):
                    star = tbody.find("*")
                    if star != -1:
                        mname = tbody[2:star].strip()
                        mbody = tbody[star + 1 :]
                        macros[mname] = ApertureMacroDef(mname, mbody)
                    continue

                # Split multiple '*' statements inside one %...% block
                for stmt in tbody.split("*"):
                    s = stmt.strip()
                    if not s:
                        continue
                    code2 = s[:2]

                    if code2 == "FS":
                        m = _FS_RE.match(s)
                        if m:
                            if m.group(1) == "T":
                                trailing_omit = True
                            elif m.group(1) == "L":
                                trailing_omit = False
                            if m.group(2) == "I":
                                incremental = True
                            elif m.group(2) == "A":
                                incremental = False
                            x_int, x_dec = int(m.group(3)), int(m.group(4))
                            y_int, y_dec = int(m.group(5)), int(m.group(6))

                    elif code2 == "MO":
                        if s.startswith("MOIN"):
                            unit_scale = 25.4
                            if not unit_set:
                                layer.unit = "in"
                                unit_set = True
                        elif s.startswith("MOMM"):
                            unit_scale = 1.0
                            if not unit_set:
                                layer.unit = "mm"
                                unit_set = True

                    elif s.startswith("ADD"):
                        m = _ADD_RE.match(s)
                        if m:
                            ap_id = int(m.group(1))
                            tmpl = m.group(2)
                            raw_params = m.group(3)
                            params: List[float] = []
                            if raw_params:
                                for part in raw_params.split("X"):
                                    p = part.strip()
                                    if p:
                                        try:
                                            params.append(float(p))
                                        except ValueError:
                                            params.append(0.0)
                            if tmpl == "C" and params:
                                d = params[0] * unit_scale
                                hw = params[1] * unit_scale if len(params) >= 2 else 0.0
                                hh = params[2] * unit_scale if len(params) >= 3 else 0.0
                                apertures[ap_id] = StandardAperture("C", d, 0.0, 0.0, hw, hh)
                            elif tmpl == "R" and len(params) >= 2:
                                w = params[0] * unit_scale
                                h = params[1] * unit_scale
                                hw = params[2] * unit_scale if len(params) >= 3 else 0.0
                                hh = params[3] * unit_scale if len(params) >= 4 else 0.0
                                apertures[ap_id] = StandardAperture("R", w, h, 0.0, hw, hh)
                            elif tmpl == "O" and len(params) >= 2:
                                w = params[0] * unit_scale
                                h = params[1] * unit_scale
                                hw = params[2] * unit_scale if len(params) >= 3 else 0.0
                                hh = params[3] * unit_scale if len(params) >= 4 else 0.0
                                apertures[ap_id] = StandardAperture("O", w, h, 0.0, hw, hh)
                            elif tmpl == "P" and len(params) >= 2:
                                d = params[0] * unit_scale
                                nv = max(3, int(round(params[1])))
                                rot = params[2] if len(params) >= 3 else 0.0
                                hw = params[3] * unit_scale if len(params) >= 4 else 0.0
                                hh = params[4] * unit_scale if len(params) >= 5 else 0.0
                                apertures[ap_id] = StandardAperture("P", d, float(nv), rot, hw, hh)
                            elif tmpl in macros:
                                items, mbb, hclear = macros[tmpl].instantiate(params, unit_scale)
                                apertures[ap_id] = MacroAperture(tmpl, items, mbb, hclear)

                    elif code2 == "AB":
                        if len(s) == 2:
                            # Close block aperture
                            if block_stack:
                                bid, bops = block_stack.pop()
                                apertures[bid] = BlockAperture(bid, bops)
                        elif s.startswith("ABD"):
                            bid_str = s[3:].strip()
                            if bid_str.isdigit():
                                block_stack.append((int(bid_str), []))

                    elif code2 == "SR":
                        flush_sr()
                        if len(s) > 2:
                            m = _SR_RE.match(s)
                            if m:
                                nx = int(m.group(1)) if m.group(1) else 1
                                ny = int(m.group(2)) if m.group(2) else 1
                                dx = (float(m.group(3)) * unit_scale) if m.group(3) else 0.0
                                dy = (float(m.group(4)) * unit_scale) if m.group(4) else 0.0
                                if nx > 1 or ny > 1:
                                    sr_active = (nx, ny, dx, dy, [])

                    elif code2 == "LP":
                        if s.startswith("LPC"):
                            polarity = 0
                        elif s.startswith("LPD"):
                            polarity = 1

                    elif code2 == "LM":
                        mval = s[2:].strip().upper()
                        if mval in ("N", "X", "Y", "XY"):
                            mirror = mval

                    elif code2 == "LR":
                        try:
                            rot_deg = float(s[2:].strip())
                        except ValueError:
                            pass

                    elif code2 == "LS":
                        try:
                            ap_scale = float(s[2:].strip())
                        except ValueError:
                            pass

                    elif code2 == "RO":
                        try:
                            layer_rot_deg = float(s[2:].strip())
                        except ValueError:
                            pass

                    elif code2 == "IP":
                        if s.startswith("IPNEG"):
                            layer.image_polarity = 0
                            layer.has_clear = True
                        elif s.startswith("IPPOS"):
                            layer.image_polarity = 1

                    elif code2 == "IR":
                        try:
                            img_rot_deg = float(s[2:].strip())
                        except ValueError:
                            pass

                    elif code2 == "MI":
                        m = _MI_RE.match(s)
                        if m:
                            if m.group(1) is not None:
                                mirror_img_x = (m.group(1) == "1")
                            if m.group(2) is not None:
                                mirror_img_y = (m.group(2) == "1")

                    elif code2 == "OF":
                        m = _OF_IO_RE.match(s)
                        if m:
                            if m.group(1) is not None:
                                layer_offset_x = float(m.group(1)) * unit_scale
                            if m.group(2) is not None:
                                layer_offset_y = float(m.group(2)) * unit_scale

                    elif code2 == "IO":
                        m = _OF_IO_RE.match(s)
                        if m:
                            if m.group(1) is not None:
                                img_offset_x = float(m.group(1)) * unit_scale
                            if m.group(2) is not None:
                                img_offset_y = float(m.group(2)) * unit_scale

                    elif code2 == "SF":
                        m = _SF_RE.match(s)
                        if m:
                            if m.group(1) is not None:
                                scale_x = float(m.group(1))
                            if m.group(2) is not None:
                                scale_y = float(m.group(2))

                    elif code2 == "AS":
                        if "AYBX" in s:
                            axis_swap = True
                        elif "AXBY" in s:
                            axis_swap = False

                    elif code2 == "IJ":
                        m = _IJ_RE.match(s)
                        if m:
                            amode = m.group(1)
                            aoff = float(m.group(2)) * unit_scale if m.group(2) else 0.0
                            bmode = m.group(3)
                            boff = float(m.group(4)) * unit_scale if m.group(4) else 0.0
                            ij_spec = (amode, aoff, bmode, boff)

                    elif code2 == "KO":
                        flush_ko_auto()
                        if len(s) > 2:
                            m_auto = _KO_AUTO_RE.match(s)
                            if m_auto:
                                kpol = 0 if m_auto.group(1) == "C" else 1
                                kborder = float(m_auto.group(2)) * unit_scale
                                ko_auto = (kpol, kborder, len(get_target_ops()))
                            else:
                                m_box = _KO_BOX_RE.match(s)
                                if m_box:
                                    kpol = 0 if m_box.group(1) == "C" else 1
                                    kx = float(m_box.group(2)) * unit_scale if m_box.group(2) else 0.0
                                    ky = float(m_box.group(3)) * unit_scale if m_box.group(3) else 0.0
                                    kw = float(m_box.group(4)) * unit_scale if m_box.group(4) else 0.0
                                    kh = float(m_box.group(5)) * unit_scale if m_box.group(5) else 0.0
                                    if kw > 0.0 and kh > 0.0:
                                        emit(("rect", kx + 0.5 * kw, ky + 0.5 * kh, kw, kh, 0.0, 0.0, 0.0, kpol))

                    elif code2 == "IF":
                        # Include external file (deprecated RS-274X)
                        if base_dir and _include_depth < 8:
                            inc_name = s[2:].strip()
                            inc_path = os.path.join(base_dir, inc_name)
                            if os.path.isfile(inc_path):
                                with open(inc_path, "r", encoding="latin1") as inc_f:
                                    inc_tokens = _tokenize_gerber(inc_f.read())
                                process_tokens(inc_tokens)

                    elif code2 == "TF":
                        if s.startswith("TF."):
                            comma = s.find(",")
                            if comma != -1:
                                layer.attributes[s[3:comma].strip()] = s[comma + 1 :].strip()
                            else:
                                layer.attributes[s[3:].strip()] = ""
                    # TA, TO, TD, LN, IN, IC, etc. safely ignored

            else:
                # Regular '*' command
                if tbody.startswith("G04") or tbody.startswith("G4"):
                    if len(tbody) >= 3 and (tbody[:3] == "G04" or (tbody[:2] == "G4" and (len(tbody) == 2 or not tbody[2].isdigit()))):
                        m_x2 = _G04_X2_RE.match(tbody)
                        if m_x2:
                            layer.attributes[m_x2.group(1).strip()] = m_x2.group(2).strip()
                        continue

                # Remove internal whitespace/newlines in regular commands
                cmd = tbody.replace(" ", "").replace("\t", "").replace("\r", "").replace("\n", "")
                if not cmd:
                    continue

                # Fast parse tokens inside command
                g_codes: List[int] = []
                d_code: Optional[int] = None
                m_code: Optional[int] = None
                raw_x: Optional[str] = None
                raw_y: Optional[str] = None
                raw_i: Optional[str] = None
                raw_j: Optional[str] = None

                for m in _BLOCK_TOKEN_RE.finditer(cmd):
                    ltr = m.group(1)
                    val = m.group(2)
                    if ltr == "G":
                        try:
                            g_codes.append(int(val))
                        except ValueError:
                            pass
                    elif ltr == "D":
                        try:
                            d_code = int(val)
                        except ValueError:
                            pass
                    elif ltr == "X":
                        raw_x = val
                    elif ltr == "Y":
                        raw_y = val
                    elif ltr == "I":
                        raw_i = val
                    elif ltr == "J":
                        raw_j = val
                    elif ltr == "M":
                        try:
                            m_code = int(val)
                        except ValueError:
                            pass

                # 1. Process G-codes
                for g in g_codes:
                    if g == 1:
                        interp = 1
                    elif g == 2:
                        interp = 2
                    elif g == 3:
                        interp = 3
                    elif g == 36:
                        in_region = True
                        region_contours = []
                        cur_contour = []
                        contour_start = None
                    elif g == 37:
                        flush_region()
                    elif g == 70:
                        unit_scale = 25.4
                        if not unit_set:
                            layer.unit = "in"
                            unit_set = True
                    elif g == 71:
                        unit_scale = 1.0
                        if not unit_set:
                            layer.unit = "mm"
                            unit_set = True
                    elif g == 74:
                        quad_mode = 74
                    elif g == 75:
                        quad_mode = 75
                    elif g == 90:
                        incremental = False
                    elif g == 91:
                        incremental = True
                    # G54, G55, G04 ignored

                # 2. Aperture selection (D >= 10)
                op_d: Optional[int] = None
                if d_code is not None:
                    if d_code >= 10:
                        cur_ap_id = d_code
                    elif d_code in (1, 2, 3):
                        op_d = d_code
                        modal_d = d_code

                # 3. Coordinate update & operation execution
                has_coords = (
                    raw_x is not None
                    or raw_y is not None
                    or raw_i is not None
                    or raw_j is not None
                )
                if op_d is None and has_coords:
                    op_d = modal_d

                if op_d is not None:
                    if raw_x is not None:
                        px = _parse_coord(raw_x, x_int, x_dec, trailing_omit, unit_scale)
                        new_x = (cur_x + px) if incremental else px
                    else:
                        new_x = cur_x

                    if raw_y is not None:
                        py = _parse_coord(raw_y, y_int, y_dec, trailing_omit, unit_scale)
                        new_y = (cur_y + py) if incremental else py
                    else:
                        new_y = cur_y

                    i_val = _parse_coord(raw_i, x_int, x_dec, trailing_omit, unit_scale) if raw_i is not None else 0.0
                    j_val = _parse_coord(raw_j, y_int, y_dec, trailing_omit, unit_scale) if raw_j is not None else 0.0

                    if in_region:
                        if op_d == 2:
                            close_contour()
                            cur_x, cur_y = new_x, new_y
                            contour_start = (cur_x, cur_y)
                        elif op_d == 1:
                            if contour_start is None:
                                contour_start = (cur_x, cur_y)
                            if interp == 1:
                                if math.hypot(new_x - cur_x, new_y - cur_y) > 1e-12:
                                    cur_contour.append(("L", cur_x, cur_y, new_x, new_y))
                            else:
                                cw = (interp == 2)
                                if quad_mode == 74:
                                    cx, cy, r, full = solve_g74_arc(cur_x, cur_y, new_x, new_y, i_val, j_val, cw)
                                else:
                                    cx, cy, r, full = solve_g75_arc(cur_x, cur_y, new_x, new_y, i_val, j_val, cw)
                                if r > 1e-12 and (full or math.hypot(new_x - cur_x, new_y - cur_y) > 1e-12):
                                    cur_contour.append(("A", cur_x, cur_y, new_x, new_y, cx, cy, r, cw, full))
                            cur_x, cur_y = new_x, new_y
                        elif op_d == 3:
                            cur_x, cur_y = new_x, new_y
                    else:
                        if op_d == 2:
                            cur_x, cur_y = new_x, new_y
                        elif op_d == 1:
                            ap = apertures.get(cur_ap_id) if cur_ap_id is not None else None
                            if interp == 1:
                                if isinstance(ap, StandardAperture):
                                    if ap.kind == "C":
                                        diam = ap.p1
                                        if diam > 0.0:
                                            if layer.min_trace_width_mm is None or diam < layer.min_trace_width_mm:
                                                layer.min_trace_width_mm = diam
                                        if math.hypot(new_x - cur_x, new_y - cur_y) <= 1e-12:
                                            emit(("circle", new_x, new_y, diam, 0.0, 0.0, 0.0, polarity))
                                        else:
                                            emit(("line", cur_x, cur_y, new_x, new_y, diam, polarity))
                                    elif ap.kind == "R":
                                        pts = rect_stroke_polygon(cur_x, cur_y, new_x, new_y, ap.p1, ap.p2)
                                        emit(("polygon", pts, 0.0, 0.0, 0.0, 0.0, 0.0, polarity))
                                    elif ap.kind == "O":
                                        if abs(ap.p1 - ap.p2) <= EPS:
                                            emit(("line", cur_x, cur_y, new_x, new_y, ap.p1, polarity))
                                        elif math.hypot(new_x - cur_x, new_y - cur_y) <= 1e-12:
                                            emit(("obround", new_x, new_y, ap.p1, ap.p2, 0.0, 0.0, 0.0, polarity))
                                        else:
                                            contour = obround_stroke_contour(cur_x, cur_y, new_x, new_y, ap.p1, ap.p2)
                                            if contour:
                                                emit(("region", [contour], polarity))
                                            else:
                                                emit(("line", cur_x, cur_y, new_x, new_y, min(ap.p1, ap.p2), polarity))
                                    elif ap.kind == "P":
                                        emit(("line", cur_x, cur_y, new_x, new_y, ap.p1, polarity))
                                elif ap is not None:
                                    # Fallback stroke with macro bbox diameter
                                    emit(("line", cur_x, cur_y, new_x, new_y, 0.1, polarity))
                            else:
                                cw = (interp == 2)
                                diam = ap.p1 if isinstance(ap, StandardAperture) else 0.1
                                if diam > 0.0:
                                    if layer.min_trace_width_mm is None or diam < layer.min_trace_width_mm:
                                        layer.min_trace_width_mm = diam
                                if quad_mode == 74:
                                    cx, cy, r, full = solve_g74_arc(cur_x, cur_y, new_x, new_y, i_val, j_val, cw)
                                else:
                                    cx, cy, r, full = solve_g75_arc(cur_x, cur_y, new_x, new_y, i_val, j_val, cw)
                                if r <= 1e-12 or (not full and math.hypot(new_x - cur_x, new_y - cur_y) <= 1e-12):
                                    # Zero-length arc draws a circular dot
                                    emit(("circle", new_x, new_y, diam, 0.0, 0.0, 0.0, polarity))
                                else:
                                    emit(("arc", cur_x, cur_y, new_x, new_y, cx, cy, r, cw, full, diam, polarity))
                            cur_x, cur_y = new_x, new_y
                        elif op_d == 3:
                            cur_x, cur_y = new_x, new_y
                            ap = apertures.get(cur_ap_id) if cur_ap_id is not None else None
                            if ap is not None:
                                flash_aperture(ap, cur_x, cur_y)

                # 4. End of file (M00 / M01 / M02)
                if m_code in (0, 1, 2):
                    flush_region()
                    flush_ko_auto()
                    flush_sr()
                    return

    tokens = _tokenize_gerber(source)
    process_tokens(tokens)
    flush_region()
    flush_ko_auto()
    flush_sr()

    # Apply image-level legacy RS-274X transforms: AS -> SF -> MI -> IR -> IO
    img_mat = IDENTITY
    if axis_swap:
        img_mat = Affine2D(0.0, 1.0, 1.0, 0.0, 0.0, 0.0).compose(img_mat)
    if scale_x != 1.0 or scale_y != 1.0:
        img_mat = Affine2D.scale(scale_x, scale_y).compose(img_mat)
    if mirror_img_x or mirror_img_y:
        mx = -1.0 if mirror_img_x else 1.0
        my = -1.0 if mirror_img_y else 1.0
        img_mat = Affine2D.scale(mx, my).compose(img_mat)
    if img_rot_deg != 0.0:
        img_mat = Affine2D.rotation(img_rot_deg).compose(img_mat)
    if img_offset_x != 0.0 or img_offset_y != 0.0:
        img_mat = Affine2D.translation(img_offset_x, img_offset_y).compose(img_mat)

    if not img_mat.is_identity:
        layer.ops = [transform_op(op, img_mat) for op in layer.ops]

    bb = layer.compute_bbox()

    # Apply %IJ image justify if present
    if ij_spec is not None and bb is not None:
        amode, aoff, bmode, boff = ij_spec
        tx = 0.0
        ty = 0.0
        if amode == "L":
            tx = -bb[0] + aoff
        elif amode == "C":
            tx = -0.5 * (bb[0] + bb[2]) + aoff
        elif aoff != 0.0:
            tx = -bb[0] + aoff
        if bmode == "L":
            ty = -bb[1] + boff
        elif bmode == "C":
            ty = -0.5 * (bb[1] + bb[3]) + boff
        elif boff != 0.0:
            ty = -bb[1] + boff
        if abs(tx) > EPS or abs(ty) > EPS:
            jmat = Affine2D.translation(tx, ty)
            layer.ops = [transform_op(op, jmat) for op in layer.ops]
            layer.compute_bbox()

    return layer


def parse_gerber(
    source: Union[str, bytes],
    base_dir: Optional[str] = None,
    *,
    use_fast: bool = True,
) -> Any:
    """Parse a Gerber RS-274X / X2 / X3 string or bytes into a layer in millimeters.

    Uses the native C11 `_fast` accelerator automatically when available (100x+ faster,
    GIL-released), falling back seamlessly to `parse_gerber_py` otherwise.
    """
    if use_fast and _native is not None:
        return _native.parse_gerber(source, base_dir)
    return parse_gerber_py(source, base_dir=base_dir)
