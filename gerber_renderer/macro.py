"""Ucamco Gerber Aperture Macro (%AM) expression evaluator and primitive builder."""

from __future__ import annotations

import math
import re
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .geometry import (
    EPS,
    HALF_PI,
    TWO_PI,
    merge_bbox,
    op_bbox,
    regular_polygon_points,
    rotate_point,
)

# Tokenizer for Gerber macro arithmetic expressions.
# IMPORTANT: 'x' or 'X' is multiplication, NEVER a hex literal prefix (e.g. 0X25.4+90 == 0 * 25.4 + 90).
_EXPR_TOKEN_RE = re.compile(
    r"\s*(?:"
    r"(\$\d+)"  # variable $1, $2, ...
    r"|(\d+(?:\.\d*)?|\.\d+)"  # unsigned decimal number (no hex, no exponent)
    r"|([xX/*+\-()])"  # operator or parenthesis
    r")"
)


def eval_macro_expr(expr: str, env: Dict[int, float]) -> float:
    """Evaluate a Gerber aperture macro arithmetic expression per Ucamco spec 4.5.4.3."""
    expr = expr.strip()
    if not expr:
        return 0.0
    # Fast path for plain numeric literals (90%+ of macro params)
    first = expr[0]
    if first in "0123456789.-+":
        # Check if pure number (no operators inside)
        try:
            if "x" not in expr and "X" not in expr and "/" not in expr and "(" not in expr and "$" not in expr:
                if "+" not in expr[1:] and "-" not in expr[1:]:
                    return float(expr)
        except ValueError:
            pass
    elif first == "$" and expr[1:].isdigit():
        return env.get(int(expr[1:]), 0.0)

    tokens: List[Tuple[str, Any]] = []
    pos = 0
    n = len(expr)
    while pos < n:
        m = _EXPR_TOKEN_RE.match(expr, pos)
        if not m:
            pos += 1
            continue
        pos = m.end()
        if m.group(1) is not None:
            tokens.append(("VAR", int(m.group(1)[1:])))
        elif m.group(2) is not None:
            tokens.append(("NUM", float(m.group(2))))
        else:
            op = m.group(3)
            if op == "X":
                op = "x"
            tokens.append(("OP", op))

    idx = 0
    ntok = len(tokens)

    def parse_add() -> float:
        nonlocal idx
        val = parse_mul()
        while idx < ntok and tokens[idx][0] == "OP" and tokens[idx][1] in ("+", "-"):
            op = tokens[idx][1]
            idx += 1
            rhs = parse_mul()
            val = val + rhs if op == "+" else val - rhs
        return val

    def parse_mul() -> float:
        nonlocal idx
        val = parse_unary()
        while idx < ntok and tokens[idx][0] == "OP" and tokens[idx][1] in ("x", "*", "/"):
            op = tokens[idx][1]
            idx += 1
            rhs = parse_unary()
            if op == "/":
                val = val / rhs if rhs != 0.0 else 0.0
            else:
                val = val * rhs
        return val

    def parse_unary() -> float:
        nonlocal idx
        if idx < ntok and tokens[idx][0] == "OP" and tokens[idx][1] in ("+", "-"):
            op = tokens[idx][1]
            idx += 1
            val = parse_unary()
            return -val if op == "-" else val
        return parse_primary()

    def parse_primary() -> float:
        nonlocal idx
        if idx >= ntok:
            return 0.0
        kind, val = tokens[idx]
        if kind == "NUM":
            idx += 1
            return val
        if kind == "VAR":
            idx += 1
            return env.get(val, 0.0)
        if kind == "OP" and val == "(":
            idx += 1
            res = parse_add()
            if idx < ntok and tokens[idx] == ("OP", ")"):
                idx += 1
            return res
        idx += 1
        return 0.0

    return parse_add()


def _thermal_contours(
    cx: float,
    cy: float,
    od: float,
    id_: float,
    gap: float,
    rot_deg: float,
) -> List[List[Tuple[Any, ...]]]:
    """Exact analytic 4-sector contours for Aperture Macro Primitive 7 (Thermal).

    Rotation is CCW around macro origin (0, 0) per Ucamco spec 4.5.1.8.
    """
    ro = 0.5 * od
    ri = max(0.0, 0.5 * id_)
    g = 0.5 * gap
    if ro <= EPS or ro <= ri:
        return []
    # Full annular ring if gap <= 0
    if g <= EPS:
        return []
    # Check if gap completely obliterates the outer circle
    if g >= ro * math.sqrt(0.5) - EPS:
        return []

    u_out = math.sqrt(max(0.0, ro * ro - g * g))
    # Quadrant 1 local points relative to (cx, cy)
    has_inner_arc = ri > EPS and g < ri * math.sqrt(0.5) - EPS
    u_in = math.sqrt(max(0.0, ri * ri - g * g)) if has_inner_arc else g

    contours: List[List[Tuple[Any, ...]]] = []
    for k in range(4):
        qdeg = k * 90.0
        qrad = math.radians(qdeg)
        qco = math.cos(qrad)
        qsi = math.sin(qrad)

        def to_world(u: float, v: float) -> Tuple[float, float]:
            # Rotate by quadrant k*90 around center (cx, cy), then rotate by rot_deg around (0, 0)
            wx = cx + (u * qco - v * qsi)
            wy = cy + (u * qsi + v * qco)
            return rotate_point(wx, wy, rot_deg)

        wcx, wcy = rotate_point(cx, cy, rot_deg)
        p0 = to_world(u_out, g)
        p1 = to_world(g, u_out)

        if has_inner_arc:
            p2 = to_world(g, u_in)
            p3 = to_world(u_in, g)
            contour = [
                ("A", p0[0], p0[1], p1[0], p1[1], wcx, wcy, ro, False, False),
                ("L", p1[0], p1[1], p2[0], p2[1]),
                ("A", p2[0], p2[1], p3[0], p3[1], wcx, wcy, ri, True, False),
                ("L", p3[0], p3[1], p0[0], p0[1]),
            ]
        else:
            p2 = to_world(g, g)
            contour = [
                ("A", p0[0], p0[1], p1[0], p1[1], wcx, wcy, ro, False, False),
                ("L", p1[0], p1[1], p2[0], p2[1]),
                ("L", p2[0], p2[1], p0[0], p0[1]),
            ]
        contours.append(contour)
    return contours


class ApertureMacroDef:
    """Parsed definition of a %AM<name>*...*% aperture macro."""

    __slots__ = ("name", "statements")

    def __init__(self, name: str, body: str) -> None:
        self.name = name
        self.statements: List[str] = []
        for raw in body.split("*"):
            s = raw.strip()
            if s:
                self.statements.append(s)

    def instantiate(
        self, params: Sequence[float], unit_scale: float
    ) -> Tuple[List[Tuple[int, Tuple[Any, ...]]], Optional[Tuple[float, float, float, float]], bool]:
        """Evaluate macro with parameter values in current units, returning mm primitives.

        Returns:
            (items, bbox, has_clear)
            where items is a list of (exposure: 0|1, ir_op_in_mm).
            Note: ir_op_in_mm has polarity set to exposure (1 or 0).
        """
        env: Dict[int, float] = {i + 1: v for i, v in enumerate(params)}
        items: List[Tuple[int, Tuple[Any, ...]]] = []
        has_clear = False
        s = unit_scale  # converts macro units -> mm

        for stmt in self.statements:
            # Comment primitive 0
            if stmt.startswith("0 ") or stmt == "0":
                continue
            # Variable definition: $n=expr
            if stmt.startswith("$"):
                eq = stmt.find("=")
                if eq != -1:
                    lhs = stmt[1:eq].strip()
                    if lhs.isdigit():
                        env[int(lhs)] = eval_macro_expr(stmt[eq + 1 :], env)
                continue

            parts = [p.strip() for p in stmt.split(",") if p.strip() != ""]
            if not parts:
                continue
            try:
                code = int(round(eval_macro_expr(parts[0], env)))
            except (ValueError, IndexError):
                continue
            if code == 0:
                continue

            vals = [eval_macro_expr(p, env) for p in parts[1:]]

            if code == 1:
                # Circle: 1, exposure, diameter, cx, cy [, rotation]
                if len(vals) < 4:
                    continue
                exp = 1 if int(round(vals[0])) != 0 else 0
                diam = vals[1] * s
                cx = vals[2] * s
                cy = vals[3] * s
                rot = vals[4] if len(vals) >= 5 else 0.0
                if diam < 0.0:
                    continue
                rcx, rcy = rotate_point(cx, cy, rot)
                if exp == 0:
                    has_clear = True
                items.append((exp, ("circle", rcx, rcy, diam, 0.0, 0.0, 0.0, exp)))

            elif code == 2 or code == 20:
                # Vector Line: 20, exposure, width, sx, sy, ex, ey, rotation
                if len(vals) < 6:
                    continue
                exp = 1 if int(round(vals[0])) != 0 else 0
                w = vals[1] * s
                x1, y1 = vals[2] * s, vals[3] * s
                x2, y2 = vals[4] * s, vals[5] * s
                rot = vals[6] if len(vals) >= 7 else 0.0
                if w <= EPS:
                    continue
                dx, dy = x2 - x1, y2 - y1
                length = math.hypot(dx, dy)
                if length <= EPS:
                    continue
                # Unit normal scaled by w/2
                nx = (-dy / length) * (0.5 * w)
                ny = (dx / length) * (0.5 * w)
                corners = [
                    rotate_point(x1 - nx, y1 - ny, rot),
                    rotate_point(x2 - nx, y2 - ny, rot),
                    rotate_point(x2 + nx, y2 + ny, rot),
                    rotate_point(x1 + nx, y1 + ny, rot),
                ]
                if exp == 0:
                    has_clear = True
                items.append((exp, ("polygon", corners, 0.0, 0.0, 0.0, 0.0, 0.0, exp)))

            elif code == 21:
                # Center Line: 21, exposure, width, height, cx, cy, rotation
                # Rotated around MACRO ORIGIN (0, 0), NOT around (cx, cy)!
                if len(vals) < 5:
                    continue
                exp = 1 if int(round(vals[0])) != 0 else 0
                w = vals[1] * s
                h = vals[2] * s
                cx, cy = vals[3] * s, vals[4] * s
                rot = vals[5] if len(vals) >= 6 else 0.0
                if w <= EPS or h <= EPS:
                    continue
                hw, hh = 0.5 * w, 0.5 * h
                corners = [
                    rotate_point(cx - hw, cy - hh, rot),
                    rotate_point(cx + hw, cy - hh, rot),
                    rotate_point(cx + hw, cy + hh, rot),
                    rotate_point(cx - hw, cy + hh, rot),
                ]
                if exp == 0:
                    has_clear = True
                items.append((exp, ("polygon", corners, 0.0, 0.0, 0.0, 0.0, 0.0, exp)))

            elif code == 22:
                # Lower Left Line: 22, exposure, width, height, llx, lly, rotation
                if len(vals) < 5:
                    continue
                exp = 1 if int(round(vals[0])) != 0 else 0
                w = vals[1] * s
                h = vals[2] * s
                llx, lly = vals[3] * s, vals[4] * s
                rot = vals[5] if len(vals) >= 6 else 0.0
                if w <= EPS or h <= EPS:
                    continue
                corners = [
                    rotate_point(llx, lly, rot),
                    rotate_point(llx + w, lly, rot),
                    rotate_point(llx + w, lly + h, rot),
                    rotate_point(llx, lly + h, rot),
                ]
                if exp == 0:
                    has_clear = True
                items.append((exp, ("polygon", corners, 0.0, 0.0, 0.0, 0.0, 0.0, exp)))

            elif code == 4:
                # Outline: 4, exposure, n_verts, x0, y0, ..., xN, yN, rotation
                if len(vals) < 8:
                    continue
                exp = 1 if int(round(vals[0])) != 0 else 0
                n_verts = int(round(vals[1]))
                coord_count = (n_verts + 1) * 2
                if len(vals) < 2 + coord_count:
                    continue
                rot = vals[2 + coord_count] if len(vals) > 2 + coord_count else 0.0
                pts: List[Tuple[float, float]] = []
                for k in range(n_verts + 1):
                    px = vals[2 + 2 * k] * s
                    py = vals[2 + 2 * k + 1] * s
                    pts.append(rotate_point(px, py, rot))
                if exp == 0:
                    has_clear = True
                items.append((exp, ("polygon", pts, 0.0, 0.0, 0.0, 0.0, 0.0, exp)))

            elif code == 5:
                # Polygon: 5, exposure, n_verts, cx, cy, diameter, rotation
                # Rotated around macro origin (0, 0)!
                if len(vals) < 5:
                    continue
                exp = 1 if int(round(vals[0])) != 0 else 0
                n_verts = int(round(vals[1]))
                cx, cy = vals[2] * s, vals[3] * s
                diam = vals[4] * s
                rot = vals[5] if len(vals) >= 6 else 0.0
                if n_verts < 3 or diam <= EPS:
                    continue
                raw_pts = regular_polygon_points(cx, cy, diam, n_verts, 0.0)
                pts = [rotate_point(px, py, rot) for px, py in raw_pts]
                if exp == 0:
                    has_clear = True
                items.append((exp, ("polygon", pts, 0.0, 0.0, 0.0, 0.0, 0.0, exp)))

            elif code == 6:
                # Moire: 6, cx, cy, od, ring_thick, gap, max_rings, ch_thick, ch_len, rot
                # Always exposure = 1
                if len(vals) < 8:
                    continue
                cx, cy = vals[0] * s, vals[1] * s
                od = vals[2] * s
                rt = vals[3] * s
                gap = vals[4] * s
                max_rings = int(round(vals[5]))
                cht = vals[6] * s
                chl = vals[7] * s
                rot = vals[8] if len(vals) >= 9 else 0.0
                rcx, rcy = rotate_point(cx, cy, rot)
                cur_od = od
                for _ in range(max_rings):
                    if cur_od <= EPS:
                        break
                    cur_id = cur_od - 2.0 * rt
                    if cur_id > EPS:
                        items.append((1, ("circle", rcx, rcy, cur_od, cur_id, 0.0, 0.0, 1)))
                    else:
                        items.append((1, ("circle", rcx, rcy, cur_od, 0.0, 0.0, 0.0, 1)))
                        break
                    cur_od -= 2.0 * (rt + gap)
                if cht > EPS and chl > EPS:
                    hl, ht = 0.5 * chl, 0.5 * cht
                    h_corners = [
                        rotate_point(cx - hl, cy - ht, rot),
                        rotate_point(cx + hl, cy - ht, rot),
                        rotate_point(cx + hl, cy + ht, rot),
                        rotate_point(cx - hl, cy + ht, rot),
                    ]
                    v_corners = [
                        rotate_point(cx - ht, cy - hl, rot),
                        rotate_point(cx + ht, cy - hl, rot),
                        rotate_point(cx + ht, cy + hl, rot),
                        rotate_point(cx - ht, cy + hl, rot),
                    ]
                    items.append((1, ("polygon", h_corners, 0.0, 0.0, 0.0, 0.0, 0.0, 1)))
                    items.append((1, ("polygon", v_corners, 0.0, 0.0, 0.0, 0.0, 0.0, 1)))

            elif code == 7:
                # Thermal: 7, cx, cy, od, id, gap, rot (always exposure = 1)
                if len(vals) < 5:
                    continue
                cx, cy = vals[0] * s, vals[1] * s
                od = vals[2] * s
                id_ = vals[3] * s
                gap = vals[4] * s
                rot = vals[5] if len(vals) >= 6 else 0.0
                if gap <= EPS and od > EPS:
                    rcx, rcy = rotate_point(cx, cy, rot)
                    items.append((1, ("circle", rcx, rcy, od, max(0.0, id_), 0.0, 0.0, 1)))
                else:
                    contours = _thermal_contours(cx, cy, od, id_, gap, rot)
                    if contours:
                        items.append((1, ("region", contours, 1)))

        # Compute bounding box over exposed primitives (or all primitives)
        bb = None
        for exp, op in items:
            if exp == 1 or bb is None:
                bb = merge_bbox(bb, op_bbox(op))
        return items, bb, has_clear
