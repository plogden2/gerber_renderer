"""Geometry primitives, affine transforms, and arc mathematics in millimeters."""

from __future__ import annotations

import math
from typing import Any, List, Optional, Sequence, Tuple

TWO_PI = 2.0 * math.pi
HALF_PI = 0.5 * math.pi
EPS = 1e-9


class Affine2D:
    """2D affine transformation matrix: x' = a*x + b*y + e, y' = c*x + d*y + f."""

    __slots__ = ("a", "b", "c", "d", "e", "f")

    def __init__(
        self,
        a: float = 1.0,
        b: float = 0.0,
        c: float = 0.0,
        d: float = 1.0,
        e: float = 0.0,
        f: float = 0.0,
    ) -> None:
        self.a = a
        self.b = b
        self.c = c
        self.d = d
        self.e = e
        self.f = f

    @property
    def is_identity(self) -> bool:
        return (
            abs(self.a - 1.0) < EPS
            and abs(self.b) < EPS
            and abs(self.c) < EPS
            and abs(self.d - 1.0) < EPS
            and abs(self.e) < EPS
            and abs(self.f) < EPS
        )

    @property
    def det(self) -> float:
        return self.a * self.d - self.b * self.c

    @property
    def flips_orientation(self) -> bool:
        return self.det < 0.0

    @property
    def uniform_scale(self) -> Optional[float]:
        sx = math.hypot(self.a, self.c)
        sy = math.hypot(self.b, self.d)
        dot = self.a * self.b + self.c * self.d
        if abs(sx - sy) <= 1e-7 * max(1.0, sx, sy) and abs(dot) <= 1e-7 * max(1.0, sx * sy):
            return sx
        return None

    @property
    def rotation_deg(self) -> float:
        """Rotation angle in degrees (CCW) for a rigid/similarity transform."""
        return math.degrees(math.atan2(self.c, self.a))

    def apply(self, x: float, y: float) -> Tuple[float, float]:
        return (
            self.a * x + self.b * y + self.e,
            self.c * x + self.d * y + self.f,
        )

    def apply_vec(self, vx: float, vy: float) -> Tuple[float, float]:
        return (
            self.a * vx + self.b * vy,
            self.c * vx + self.d * vy,
        )

    def compose(self, other: "Affine2D") -> "Affine2D":
        """Return self * other (apply other first, then self)."""
        return Affine2D(
            self.a * other.a + self.b * other.c,
            self.a * other.b + self.b * other.d,
            self.c * other.a + self.d * other.c,
            self.c * other.b + self.d * other.d,
            self.a * other.e + self.b * other.f + self.e,
            self.c * other.e + self.d * other.f + self.f,
        )

    @classmethod
    def translation(cls, tx: float, ty: float) -> "Affine2D":
        return cls(1.0, 0.0, 0.0, 1.0, tx, ty)

    @classmethod
    def rotation(cls, deg: float) -> "Affine2D":
        if deg == 0.0:
            return cls()
        rad = math.radians(deg)
        co = math.cos(rad)
        si = math.sin(rad)
        return cls(co, -si, si, co, 0.0, 0.0)

    @classmethod
    def scale(cls, sx: float, sy: Optional[float] = None) -> "Affine2D":
        if sy is None:
            sy = sx
        return cls(sx, 0.0, 0.0, sy, 0.0, 0.0)

    @classmethod
    def from_flash(
        cls,
        fx: float,
        fy: float,
        mirror: str = "N",
        rot_deg: float = 0.0,
        scale: float = 1.0,
    ) -> "Affine2D":
        """Ucamco spec 4.9.5 flash transform: Mirror -> Rotate -> Scale -> Translate."""
        mx = -1.0 if (mirror == "X" or mirror == "XY") else 1.0
        my = -1.0 if (mirror == "Y" or mirror == "XY") else 1.0
        if rot_deg == 0.0:
            co, si = 1.0, 0.0
        else:
            rad = math.radians(rot_deg)
            co = math.cos(rad)
            si = math.sin(rad)
        return cls(
            scale * co * mx,
            -scale * si * my,
            scale * si * mx,
            scale * co * my,
            fx,
            fy,
        )


IDENTITY = Affine2D()


def rotate_point(x: float, y: float, deg: float) -> Tuple[float, float]:
    """Rotate (x, y) CCW by deg degrees around the origin (0, 0)."""
    if deg == 0.0:
        return x, y
    rad = math.radians(deg)
    co = math.cos(rad)
    si = math.sin(rad)
    return (x * co - y * si, x * si + y * co)


def solve_g75_arc(
    x1: float, y1: float, x2: float, y2: float, i: float, j: float, cw: bool
) -> Tuple[float, float, float, bool]:
    """Compute (cx, cy, r, full_circle) for a multi-quadrant (G75) Gerber arc."""
    cx = x1 + i
    cy = y1 + j
    r1 = math.hypot(i, j)
    r2 = math.hypot(x2 - cx, y2 - cy)
    dist = math.hypot(x2 - x1, y2 - y1)
    r = 0.5 * (r1 + r2) if r1 > 0.0 and r2 > 0.0 else max(r1, r2)
    # Per Ucamco spec 4.7.2: if start == end in multi-quadrant mode, it is a full 360-deg circle.
    full = r > 1e-12 and dist <= 1e-6 * max(1.0, r)
    if not full and r < 0.5 * dist:
        r = 0.5 * dist
    return cx, cy, r, full


def solve_g74_arc(
    x1: float, y1: float, x2: float, y2: float, i: float, j: float, cw: bool
) -> Tuple[float, float, float, bool]:
    """Compute (cx, cy, r, full_circle) for a single-quadrant (G74) Gerber arc.

    In G74 mode, I and J are unsigned magnitudes (<= 90 deg sweep), and start == end is 0 deg.
    """
    dist = math.hypot(x2 - x1, y2 - y1)
    if dist <= 1e-12:
        return x1, y1, 0.0, False

    ai = abs(i)
    aj = abs(j)
    best_cand = None
    best_score = float("inf")
    fallback_cand = None
    fallback_score = float("inf")

    for sx in (1.0, -1.0):
        for sy in (1.0, -1.0):
            cx = x1 + sx * ai
            cy = y1 + sy * aj
            r1 = math.hypot(x1 - cx, y1 - cy)
            r2 = math.hypot(x2 - cx, y2 - cy)
            if r1 <= 1e-12 and r2 <= 1e-12:
                continue
            a1 = math.atan2(y1 - cy, x1 - cx)
            a2 = math.atan2(y2 - cy, x2 - cx)
            if cw:
                sweep = (a1 - a2) % TWO_PI
            else:
                sweep = (a2 - a1) % TWO_PI
            err = abs(r1 - r2)
            r = 0.5 * (r1 + r2)
            if 1e-9 < sweep <= HALF_PI + 1e-3:
                if err < best_score:
                    best_score = err
                    best_cand = (cx, cy, r, False)
            # Keep fallback with smallest radius error + small sweep penalty
            fscore = err + 0.01 * sweep
            if fscore < fallback_score:
                fallback_score = fscore
                fallback_cand = (cx, cy, r, False)

    if best_cand is not None:
        return best_cand
    if fallback_cand is not None:
        return fallback_cand
    return x1 + i, y1 + j, math.hypot(i, j), False


def arc_sweep_angle(
    x1: float, y1: float, x2: float, y2: float, cx: float, cy: float, cw: bool, full: bool
) -> float:
    """Return positive sweep angle in radians in [0, 2*pi]."""
    if full:
        return TWO_PI
    a1 = math.atan2(y1 - cy, x1 - cx)
    a2 = math.atan2(y2 - cy, x2 - cx)
    if cw:
        sweep = (a1 - a2) % TWO_PI
    else:
        sweep = (a2 - a1) % TWO_PI
    return sweep


def arc_contains_angle(a1: float, sweep: float, cw: bool, target: float) -> bool:
    """Check if target angle (radians) lies on arc starting at a1 with sweep in direction cw."""
    if sweep >= TWO_PI - 1e-9:
        return True
    if cw:
        delta = (a1 - target) % TWO_PI
    else:
        delta = (target - a1) % TWO_PI
    return delta <= sweep + 1e-9


def arc_bbox(
    x1: float,
    y1: float,
    x2: float,
    y2: float,
    cx: float,
    cy: float,
    r: float,
    cw: bool,
    full: bool,
    pad: float = 0.0,
) -> Tuple[float, float, float, float]:
    """Exact bounding box (min_x, min_y, max_x, max_y) of a circular arc expanded by pad."""
    if full:
        return (cx - r - pad, cy - r - pad, cx + r + pad, cy + r + pad)
    min_x = min(x1, x2)
    max_x = max(x1, x2)
    min_y = min(y1, y2)
    max_y = max(y1, y2)
    if r > 1e-12:
        a1 = math.atan2(y1 - cy, x1 - cx)
        sweep = arc_sweep_angle(x1, y1, x2, y2, cx, cy, cw, False)
        if arc_contains_angle(a1, sweep, cw, 0.0):
            max_x = max(max_x, cx + r)
        if arc_contains_angle(a1, sweep, cw, HALF_PI):
            max_y = max(max_y, cy + r)
        if arc_contains_angle(a1, sweep, cw, math.pi):
            min_x = min(min_x, cx - r)
        if arc_contains_angle(a1, sweep, cw, 1.5 * math.pi):
            min_y = min(min_y, cy - r)
    return (min_x - pad, min_y - pad, max_x + pad, max_y + pad)


def rect_stroke_polygon(
    x1: float, y1: float, x2: float, y2: float, w: float, h: float
) -> List[Tuple[float, float]]:
    """Exact Minkowski sum polygon of rectangle (w x h) swept linearly from (x1,y1) to (x2,y2)."""
    hw = 0.5 * w
    hh = 0.5 * h
    dx = x2 - x1
    dy = y2 - y1
    if abs(dx) < EPS and abs(dy) < EPS:
        return [
            (x1 - hw, y1 - hh),
            (x1 + hw, y1 - hh),
            (x1 + hw, y1 + hh),
            (x1 - hw, y1 + hh),
        ]
    if abs(dx) < EPS:
        ylo = min(y1, y2) - hh
        yhi = max(y1, y2) + hh
        return [(x1 - hw, ylo), (x1 + hw, ylo), (x1 + hw, yhi), (x1 - hw, yhi)]
    if abs(dy) < EPS:
        xlo = min(x1, x2) - hw
        xhi = max(x1, x2) + hw
        return [(xlo, y1 - hh), (xhi, y1 - hh), (xhi, y1 + hh), (xlo, y1 + hh)]
    if dx < 0.0:
        x1, y1, x2, y2 = x2, y2, x1, y1
        dy = -dy
    if dy > 0.0:
        return [
            (x1 - hw, y1 - hh),
            (x1 + hw, y1 - hh),
            (x2 + hw, y2 - hh),
            (x2 + hw, y2 + hh),
            (x2 - hw, y2 + hh),
            (x1 - hw, y1 + hh),
        ]
    return [
        (x1 - hw, y1 - hh),
        (x2 - hw, y2 - hh),
        (x2 + hw, y2 - hh),
        (x2 + hw, y2 + hh),
        (x1 + hw, y1 + hh),
        (x1 - hw, y1 + hh),
    ]


def obround_stroke_contour(
    x1: float, y1: float, x2: float, y2: float, w: float, h: float
) -> List[Tuple[Any, ...]]:
    """Exact Minkowski sum contour of obround (w x h) swept linearly from (x1,y1) to (x2,y2)."""
    r = 0.5 * min(w, h)
    s = 0.5 * abs(w - h)
    if w >= h:
        # Horizontal spine endpoints at start and end
        pts = [(x1 - s, y1), (x1 + s, y1), (x2 - s, y2), (x2 + s, y2)]
    else:
        pts = [(x1, y1 - s), (x1, y1 + s), (x2, y2 - s), (x2, y2 + s)]

    # 2D monotone-chain convex hull of the 4 spine endpoints (CCW)
    pts_sorted = sorted(set(pts))

    def cross(o: Tuple[float, float], a: Tuple[float, float], b: Tuple[float, float]) -> float:
        return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])

    lower: List[Tuple[float, float]] = []
    for p in pts_sorted:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= EPS:
            lower.pop()
        lower.append(p)
    upper: List[Tuple[float, float]] = []
    for p in reversed(pts_sorted):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= EPS:
            upper.pop()
        upper.append(p)
    hull = lower[:-1] + upper[:-1]
    nh = len(hull)
    if nh < 2:
        return []

    # Offset each hull edge outward by r and connect consecutive offset edges with CCW arcs of radius r
    edges = []
    for idx in range(nh):
        a = hull[idx]
        b = hull[(idx + 1) % nh]
        ex, ey = b[0] - a[0], b[1] - a[1]
        elen = math.hypot(ex, ey)
        if elen <= EPS:
            continue
        # Outward normal for CCW hull is (ey/elen, -ex/elen)
        nx = (ey / elen) * r
        ny = (-ex / elen) * r
        edges.append((a[0] + nx, a[1] + ny, b[0] + nx, b[1] + ny, b[0], b[1]))

    contour: List[Tuple[Any, ...]] = []
    ne = len(edges)
    for idx in range(ne):
        sx, sy, ex, ey, cx, cy = edges[idx]
        nxt = edges[(idx + 1) % ne]
        contour.append(("L", sx, sy, ex, ey))
        contour.append(("A", ex, ey, nxt[0], nxt[1], cx, cy, r, False, False))
    return contour


def regular_polygon_points(
    cx: float, cy: float, diameter: float, num_vertices: int, rot_deg: float = 0.0
) -> List[Tuple[float, float]]:
    """Vertices of a regular polygon inscribed in circle of given diameter."""
    r = 0.5 * diameter
    base = math.radians(rot_deg)
    step = TWO_PI / num_vertices
    return [
        (cx + r * math.cos(base + k * step), cy + r * math.sin(base + k * step))
        for k in range(num_vertices)
    ]


def merge_bbox(
    b1: Optional[Tuple[float, float, float, float]],
    b2: Optional[Tuple[float, float, float, float]],
) -> Optional[Tuple[float, float, float, float]]:
    if b1 is None:
        return b2
    if b2 is None:
        return b1
    return (
        min(b1[0], b2[0]),
        min(b1[1], b2[1]),
        max(b1[2], b2[2]),
        max(b1[3], b2[3]),
    )


def op_bbox(
    op: Tuple[Any, ...], masked_macros: Optional[dict] = None
) -> Optional[Tuple[float, float, float, float]]:
    """Compute exact bounding box (min_x, min_y, max_x, max_y) of a single IR operation."""
    kind = op[0]
    if kind == "line":
        _, x1, y1, x2, y2, d, _ = op
        r = 0.5 * d
        return (min(x1, x2) - r, min(y1, y2) - r, max(x1, x2) + r, max(y1, y2) + r)
    if kind == "arc":
        _, x1, y1, x2, y2, cx, cy, r, cw, full, d, _ = op
        return arc_bbox(x1, y1, x2, y2, cx, cy, r, cw, full, 0.5 * d)
    if kind == "circle":
        _, x, y, d, _, _, _, _ = op
        r = 0.5 * d
        return (x - r, y - r, x + r, y + r)
    if kind == "rect" or kind == "obround":
        _, x, y, w, h, _, _, rot, _ = op
        hw = 0.5 * w
        hh = 0.5 * h
        if rot == 0.0:
            return (x - hw, y - hh, x + hw, y + hh)
        if kind == "obround":
            # Exact rotated stadium bbox: two semicircle centers along major axis
            rad = math.radians(rot)
            co, si = math.cos(rad), math.sin(rad)
            if w >= h:
                r = hh
                half_span = hw - r
                dx, dy = abs(half_span * co), abs(half_span * si)
            else:
                r = hw
                half_span = hh - r
                dx, dy = abs(half_span * si), abs(half_span * co)
            return (x - dx - r, y - dy - r, x + dx + r, y + dy + r)
        rad = math.radians(rot)
        co, si = abs(math.cos(rad)), abs(math.sin(rad))
        ex = hw * co + hh * si
        ey = hw * si + hh * co
        return (x - ex, y - ey, x + ex, y + ey)
    if kind == "poly":
        _, x, y, d, n, rot, _, _, _ = op
        pts = regular_polygon_points(x, y, d, n, rot)
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return (min(xs), min(ys), max(xs), max(ys))
    if kind == "polygon":
        _, pts, _, _, _, _, _, _ = op
        if not pts:
            return None
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return (min(xs), min(ys), max(xs), max(ys))
    if kind == "region":
        _, contours, _ = op
        bb = None
        for contour in contours:
            for seg in contour:
                if seg[0] == "L":
                    _, x1, y1, x2, y2 = seg
                    sbb = (min(x1, x2), min(y1, y2), max(x1, x2), max(y1, y2))
                else:
                    _, x1, y1, x2, y2, cx, cy, r, cw, full = seg
                    sbb = arc_bbox(x1, y1, x2, y2, cx, cy, r, cw, full, 0.0)
                bb = merge_bbox(bb, sbb)
        return bb
    if kind == "macro_masked":
        _, fx, fy, a, b, c, d, macro_id, _ = op
        if masked_macros and macro_id in masked_macros:
            mbb = masked_macros[macro_id][0]
            if mbb is not None:
                corners = (
                    (mbb[0], mbb[1]),
                    (mbb[2], mbb[1]),
                    (mbb[2], mbb[3]),
                    (mbb[0], mbb[3]),
                )
                tx = [a * px + b * py + fx for px, py in corners]
                ty = [c * px + d * py + fy for px, py in corners]
                return (min(tx), min(ty), max(tx), max(ty))
        return None
    if kind == "knockout_auto":
        return None
    return None


def transform_contour(
    contour: Sequence[Tuple[Any, ...]], mat: Affine2D
) -> List[Tuple[Any, ...]]:
    """Transform a region contour by an Affine2D matrix."""
    if mat.is_identity:
        return list(contour)
    flips = mat.flips_orientation
    uscale = mat.uniform_scale
    out: List[Tuple[Any, ...]] = []
    for seg in contour:
        if seg[0] == "L":
            _, x1, y1, x2, y2 = seg
            nx1, ny1 = mat.apply(x1, y1)
            nx2, ny2 = mat.apply(x2, y2)
            out.append(("L", nx1, ny1, nx2, ny2))
        else:
            _, x1, y1, x2, y2, cx, cy, r, cw, full = seg
            if uscale is not None:
                nx1, ny1 = mat.apply(x1, y1)
                nx2, ny2 = mat.apply(x2, y2)
                ncx, ncy = mat.apply(cx, cy)
                nr = r * uscale
                ncw = (not cw) if flips else cw
                out.append(("A", nx1, ny1, nx2, ny2, ncx, ncy, nr, ncw, full))
            else:
                # Non-uniform scale: approximate arc as smooth polyline segments
                a1 = math.atan2(y1 - cy, x1 - cx)
                sweep = arc_sweep_angle(x1, y1, x2, y2, cx, cy, cw, full)
                steps = max(8, int(math.ceil(sweep / (math.pi / 36.0))))
                px, py = mat.apply(x1, y1)
                for k in range(1, steps + 1):
                    ang = a1 - sweep * (k / steps) if cw else a1 + sweep * (k / steps)
                    qx, qy = mat.apply(cx + r * math.cos(ang), cy + r * math.sin(ang))
                    out.append(("L", px, py, qx, qy))
                    px, py = qx, qy
    return out


def transform_op(
    op: Tuple[Any, ...], mat: Affine2D, invert_polarity: bool = False
) -> Tuple[Any, ...]:
    """Transform a single geometry IR operation by an Affine2D matrix."""
    kind = op[0]
    pol = (1 - op[-1]) if invert_polarity else op[-1]
    if mat.is_identity:
        if not invert_polarity:
            return op
        return op[:-1] + (pol,)

    uscale = mat.uniform_scale
    flips = mat.flips_orientation
    rot_add = mat.rotation_deg

    if kind == "line":
        _, x1, y1, x2, y2, diam, _ = op
        nx1, ny1 = mat.apply(x1, y1)
        nx2, ny2 = mat.apply(x2, y2)
        if uscale is not None:
            return ("line", nx1, ny1, nx2, ny2, diam * uscale, pol)
        # Non-uniform scale: preserve average stroke width (or scale stroke)
        sx = math.hypot(mat.a, mat.c)
        sy = math.hypot(mat.b, mat.d)
        return ("line", nx1, ny1, nx2, ny2, diam * 0.5 * (sx + sy), pol)

    if kind == "arc":
        _, x1, y1, x2, y2, cx, cy, r, cw, full, diam, _ = op
        nx1, ny1 = mat.apply(x1, y1)
        nx2, ny2 = mat.apply(x2, y2)
        ncx, ncy = mat.apply(cx, cy)
        if uscale is not None:
            ncw = (not cw) if flips else cw
            return ("arc", nx1, ny1, nx2, ny2, ncx, ncy, r * uscale, ncw, full, diam * uscale, pol)
        # Non-uniform scale fallback: keep center/radii scaled via contour or polyline
        return ("arc", nx1, ny1, nx2, ny2, ncx, ncy, r * math.hypot(mat.a, mat.c), (not cw) if flips else cw, full, diam, pol)

    if kind == "circle":
        _, x, y, diam, hw, hh, rot, _ = op
        nx, ny = mat.apply(x, y)
        if uscale is not None:
            nrot = ((-rot if flips else rot) + rot_add) % 360.0 if hh > 0.0 else 0.0
            return ("circle", nx, ny, diam * uscale, hw * uscale, hh * uscale, nrot, pol)
        # Non-uniform scale turns a circle into an ellipse polygon
        r = 0.5 * diam
        pts = [mat.apply(x + r * math.cos(TWO_PI * k / 48), y + r * math.sin(TWO_PI * k / 48)) for k in range(48)]
        return ("polygon", pts, nx, ny, hw, hh, 0.0, pol)

    if kind == "rect":
        _, x, y, w, h, hw, hh, rot, _ = op
        nx, ny = mat.apply(x, y)
        if uscale is not None:
            nrot = ((-rot if flips else rot) + rot_add) % 360.0
            return ("rect", nx, ny, w * uscale, h * uscale, hw * uscale, hh * uscale, nrot, pol)
        rad = math.radians(rot)
        co, si = math.cos(rad), math.sin(rad)
        hw0, hh0 = 0.5 * w, 0.5 * h
        corners = [(-hw0, -hh0), (hw0, -hh0), (hw0, hh0), (-hw0, hh0)]
        pts = [mat.apply(x + u * co - v * si, y + u * si + v * co) for u, v in corners]
        return ("polygon", pts, nx, ny, hw, hh, 0.0, pol)

    if kind == "obround":
        _, x, y, w, h, hw, hh, rot, _ = op
        nx, ny = mat.apply(x, y)
        if uscale is not None:
            nrot = ((-rot if flips else rot) + rot_add) % 360.0
            return ("obround", nx, ny, w * uscale, h * uscale, hw * uscale, hh * uscale, nrot, pol)
        # Non-uniform scale: approximate obround contour
        rad = math.radians(rot)
        co, si = math.cos(rad), math.sin(rad)
        pts = []
        if w >= h:
            r = 0.5 * h
            span = 0.5 * (w - h)
            for k in range(17):
                ang = -HALF_PI + math.pi * k / 16
                u, v = span + r * math.cos(ang), r * math.sin(ang)
                pts.append(mat.apply(x + u * co - v * si, y + u * si + v * co))
            for k in range(17):
                ang = HALF_PI + math.pi * k / 16
                u, v = -span + r * math.cos(ang), r * math.sin(ang)
                pts.append(mat.apply(x + u * co - v * si, y + u * si + v * co))
        else:
            r = 0.5 * w
            span = 0.5 * (h - w)
            for k in range(17):
                ang = math.pi * k / 16
                u, v = r * math.cos(ang), span + r * math.sin(ang)
                pts.append(mat.apply(x + u * co - v * si, y + u * si + v * co))
            for k in range(17):
                ang = math.pi + math.pi * k / 16
                u, v = r * math.cos(ang), -span + r * math.sin(ang)
                pts.append(mat.apply(x + u * co - v * si, y + u * si + v * co))
        return ("polygon", pts, nx, ny, hw, hh, 0.0, pol)

    if kind == "poly":
        _, x, y, diam, n, rot, hw, hh, _ = op
        nx, ny = mat.apply(x, y)
        if uscale is not None:
            # Mirroring flips polygon vertices cleanly if we transform vertices or mirror rot
            nrot = ((-rot if flips else rot) + rot_add) % 360.0
            if flips:
                # Mirroring across Y axis flips vertex angles: theta -> pi - theta or -theta depending on mirror axis.
                # To be 100% exact under arbitrary mirror+rotate, convert to transformed polygon!
                pts = [mat.apply(px, py) for px, py in regular_polygon_points(x, y, diam, n, rot)]
                return ("polygon", pts, nx, ny, hw * uscale, hh * uscale, nrot, pol)
            return ("poly", nx, ny, diam * uscale, n, nrot, hw * uscale, hh * uscale, pol)
        pts = [mat.apply(px, py) for px, py in regular_polygon_points(x, y, diam, n, rot)]
        return ("polygon", pts, nx, ny, hw, hh, 0.0, pol)

    if kind == "polygon":
        _, pts, hcx, hcy, hw, hh, rot, _ = op
        npts = [mat.apply(px, py) for px, py in pts]
        nhcx, nhcy = mat.apply(hcx, hcy) if hw > 0.0 else (0.0, 0.0)
        sc = uscale if uscale is not None else 1.0
        nrot = ((-rot if flips else rot) + rot_add) % 360.0
        return ("polygon", npts, nhcx, nhcy, hw * sc, hh * sc, nrot, pol)

    if kind == "region":
        _, contours, _ = op
        ncontours = [transform_contour(c, mat) for c in contours]
        return ("region", ncontours, pol)

    if kind == "macro_masked":
        _, fx, fy, a, b, c, d, macro_id, _ = op
        inner = Affine2D(a, b, c, d, fx, fy)
        comp = mat.compose(inner)
        return ("macro_masked", comp.e, comp.f, comp.a, comp.b, comp.c, comp.d, macro_id, pol)

    return op[:-1] + (pol,)


class RenderLayer:
    """Parsed Gerber or Excellon layer in physical millimeter coordinates (+Y up)."""

    __slots__ = (
        "ops",
        "masked_macros",
        "bbox",
        "image_polarity",
        "has_clear",
        "attributes",
        "unit",
        "min_trace_width_mm",
        "drill_diameters_mm",
        "warnings",
    )

    def __init__(self) -> None:
        self.ops: List[Tuple[Any, ...]] = []
        self.masked_macros: dict = {}
        self.bbox: Optional[Tuple[float, float, float, float]] = None
        self.image_polarity: int = 1  # 1 = IPPOS, 0 = IPNEG
        self.has_clear: bool = False
        self.attributes: dict = {}
        self.unit: str = "mm"
        self.min_trace_width_mm: Optional[float] = None
        self.drill_diameters_mm: List[float] = []
        self.warnings: List[str] = []

    @property
    def op_count(self) -> int:
        return len(self.ops)

    def compute_bbox(self) -> Optional[Tuple[float, float, float, float]]:
        bb = None
        mm = self.masked_macros
        for op in self.ops:
            obb = op_bbox(op, mm)
            if obb is not None:
                if bb is None:
                    bb = obb
                else:
                    bb = (
                        obb[0] if obb[0] < bb[0] else bb[0],
                        obb[1] if obb[1] < bb[1] else bb[1],
                        obb[2] if obb[2] > bb[2] else bb[2],
                        obb[3] if obb[3] > bb[3] else bb[3],
                    )
        self.bbox = bb
        return bb
