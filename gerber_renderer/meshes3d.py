"""Parametric multi-material PBR 3D mesh generators for electronic PCB components."""

from __future__ import annotations

import math
import os
import struct
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from .components import Component3D


@dataclass(frozen=True)
class MaterialPBR:
    """Physically-based metallic-roughness material (linear sRGB color 0..1)."""

    name: str
    r: float
    g: float
    b: float
    a: float = 1.0
    metallic: float = 0.0
    roughness: float = 0.5


# Curated photorealistic electronic component materials
MAT_EPOXY_DARK = MaterialPBR("epoxy_dark", 0.052, 0.055, 0.062, 1.0, 0.0, 0.44)
MAT_EPOXY_JET = MaterialPBR("epoxy_jet", 0.030, 0.032, 0.036, 1.0, 0.0, 0.38)
MAT_CERAMIC_WHITE = MaterialPBR("ceramic_white", 0.90, 0.89, 0.86, 1.0, 0.0, 0.55)
MAT_MLCC_TAN = MaterialPBR("mlcc_tan", 0.62, 0.42, 0.22, 1.0, 0.0, 0.34)
MAT_FERRITE = MaterialPBR("ferrite", 0.16, 0.17, 0.19, 1.0, 0.08, 0.52)
MAT_TIN_SILVER = MaterialPBR("tin_silver", 0.84, 0.86, 0.89, 1.0, 0.93, 0.20)
MAT_BRUSHED_STEEL = MaterialPBR("brushed_steel", 0.76, 0.78, 0.81, 1.0, 0.90, 0.26)
MAT_ALUMINUM = MaterialPBR("aluminum", 0.86, 0.88, 0.90, 1.0, 0.94, 0.18)
MAT_GOLD = MaterialPBR("gold", 0.92, 0.72, 0.24, 1.0, 0.96, 0.17)
MAT_COPPER = MaterialPBR("copper", 0.84, 0.49, 0.32, 1.0, 0.93, 0.22)
MAT_NYLON_BLACK = MaterialPBR("nylon_black", 0.058, 0.062, 0.070, 1.0, 0.0, 0.54)
MAT_PTFE_WHITE = MaterialPBR("ptfe_white", 0.94, 0.94, 0.92, 1.0, 0.0, 0.40)
MAT_PIN1_MARK = MaterialPBR("pin1_mark", 0.78, 0.78, 0.75, 1.0, 0.0, 0.72)
MAT_ELEC_BLUE = MaterialPBR("elec_blue", 0.09, 0.18, 0.36, 1.0, 0.05, 0.35)
MAT_LED_GREEN = MaterialPBR("led_green", 0.20, 0.82, 0.32, 1.0, 0.0, 0.18)
MAT_LED_RED = MaterialPBR("led_red", 0.88, 0.18, 0.14, 1.0, 0.0, 0.18)
MAT_LED_BLUE = MaterialPBR("led_blue", 0.18, 0.46, 0.92, 1.0, 0.0, 0.18)
MAT_LED_AMBER = MaterialPBR("led_amber", 0.95, 0.68, 0.12, 1.0, 0.0, 0.18)
MAT_FR4_EDGE = MaterialPBR("fr4_edge", 0.56, 0.53, 0.33, 1.0, 0.0, 0.58)
MAT_PLATED_BARREL = MaterialPBR("plated_barrel", 0.84, 0.67, 0.28, 1.0, 0.92, 0.24)
MAT_NPTH_WALL = MaterialPBR("npth_wall", 0.22, 0.21, 0.14, 1.0, 0.0, 0.78)


class MeshBatch:
    """Flat triangle buffer for fast C11 rendering and glTF/OBJ export.

    Each triangle stores 3 vertices with position + normal and a material index.
    """

    __slots__ = ("materials", "_mat_map", "verts", "norms", "tris", "tri_mats")

    def __init__(self) -> None:
        self.materials: List[MaterialPBR] = []
        self._mat_map: Dict[MaterialPBR, int] = {}
        self.verts: List[float] = []     # flat [x0,y0,z0, x1,y1,z1, ...]
        self.norms: List[float] = []     # flat [nx0,ny0,nz0, ...]
        self.tris: List[int] = []        # flat [i0,i1,i2, ...]
        self.tri_mats: List[int] = []    # one material index per triangle

    def mat_id(self, mat: MaterialPBR) -> int:
        mid = self._mat_map.get(mat)
        if mid is None:
            mid = len(self.materials)
            self.materials.append(mat)
            self._mat_map[mat] = mid
        return mid

    def add_quad(
        self,
        p0: Tuple[float, float, float],
        p1: Tuple[float, float, float],
        p2: Tuple[float, float, float],
        p3: Tuple[float, float, float],
        mat: MaterialPBR,
        xf: Optional[_LocalXF] = None,
    ) -> None:
        if xf is not None:
            p0 = xf.pt(*p0)
            p1 = xf.pt(*p1)
            p2 = xf.pt(*p2)
            p3 = xf.pt(*p3)
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        nl = math.sqrt(nx * nx + ny * ny + nz * nz)
        if nl <= 1e-12:
            return
        inv = 1.0 / nl
        nx *= inv
        ny *= inv
        nz *= inv
        base = len(self.verts) // 3
        self.verts.extend((*p0, *p1, *p2, *p3))
        self.norms.extend((nx, ny, nz) * 4)
        mid = self.mat_id(mat)
        self.tris.extend((base, base + 1, base + 2, base, base + 2, base + 3))
        self.tri_mats.extend((mid, mid))

    def add_tri(
        self,
        p0: Tuple[float, float, float],
        p1: Tuple[float, float, float],
        p2: Tuple[float, float, float],
        mat: MaterialPBR,
        xf: Optional[_LocalXF] = None,
    ) -> None:
        if xf is not None:
            p0 = xf.pt(*p0)
            p1 = xf.pt(*p1)
            p2 = xf.pt(*p2)
        ux, uy, uz = p1[0] - p0[0], p1[1] - p0[1], p1[2] - p0[2]
        vx, vy, vz = p2[0] - p0[0], p2[1] - p0[1], p2[2] - p0[2]
        nx = uy * vz - uz * vy
        ny = uz * vx - ux * vz
        nz = ux * vy - uy * vx
        nl = math.sqrt(nx * nx + ny * ny + nz * nz)
        if nl <= 1e-12:
            return
        inv = 1.0 / nl
        nx *= inv
        ny *= inv
        nz *= inv
        base = len(self.verts) // 3
        self.verts.extend((*p0, *p1, *p2))
        self.norms.extend((nx, ny, nz) * 3)
        mid = self.mat_id(mat)
        self.tris.extend((base, base + 1, base + 2))
        self.tri_mats.append(mid)

    def add_box(
        self,
        cx: float,
        cy: float,
        z0: float,
        lx: float,
        wy: float,
        hz: float,
        mat: MaterialPBR,
        xf: Optional[_LocalXF] = None,
        bevel: float = 0.0,
    ) -> None:
        """Axis-aligned box centered at (cx, cy), spanning [z0, z0 + hz], with optional top bevel."""
        hx, hy = 0.5 * lx, 0.5 * wy
        x0, x1 = cx - hx, cx + hx
        y0, y1 = cy - hy, cy + hy
        z1 = z0 + hz
        if bevel > 1e-4 and bevel < min(hx, hy, hz * 0.45):
            zb = z1 - bevel
            bx0, bx1 = x0 + bevel, x1 - bevel
            by0, by1 = y0 + bevel, y1 - bevel
            # Bottom
            self.add_quad((x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0), mat, xf)
            # Lower vertical sides
            self.add_quad((x0, y0, z0), (x1, y0, z0), (x1, y0, zb), (x0, y0, zb), mat, xf)
            self.add_quad((x1, y0, z0), (x1, y1, z0), (x1, y1, zb), (x1, y0, zb), mat, xf)
            self.add_quad((x1, y1, z0), (x0, y1, z0), (x0, y1, zb), (x1, y1, zb), mat, xf)
            self.add_quad((x0, y1, z0), (x0, y0, z0), (x0, y0, zb), (x0, y1, zb), mat, xf)
            # Bevel slopes
            self.add_quad((x0, y0, zb), (x1, y0, zb), (bx1, by0, z1), (bx0, by0, z1), mat, xf)
            self.add_quad((x1, y0, zb), (x1, y1, zb), (bx1, by1, z1), (bx1, by0, z1), mat, xf)
            self.add_quad((x1, y1, zb), (x0, y1, zb), (bx0, by1, z1), (bx1, by1, z1), mat, xf)
            self.add_quad((x0, y1, zb), (x0, y0, zb), (bx0, by0, z1), (bx0, by1, z1), mat, xf)
            # Top
            self.add_quad((bx0, by0, z1), (bx1, by0, z1), (bx1, by1, z1), (bx0, by1, z1), mat, xf)
        else:
            # Bottom (-Z)
            self.add_quad((x0, y1, z0), (x1, y1, z0), (x1, y0, z0), (x0, y0, z0), mat, xf)
            # Top (+Z)
            self.add_quad((x0, y0, z1), (x1, y0, z1), (x1, y1, z1), (x0, y1, z1), mat, xf)
            # Front (-Y)
            self.add_quad((x0, y0, z0), (x1, y0, z0), (x1, y0, z1), (x0, y0, z1), mat, xf)
            # Right (+X)
            self.add_quad((x1, y0, z0), (x1, y1, z0), (x1, y1, z1), (x1, y0, z1), mat, xf)
            # Back (+Y)
            self.add_quad((x1, y1, z0), (x0, y1, z0), (x0, y1, z1), (x1, y1, z1), mat, xf)
            # Left (-X)
            self.add_quad((x0, y1, z0), (x0, y0, z0), (x0, y0, z1), (x0, y1, z1), mat, xf)

    def add_cylinder_z(
        self,
        cx: float,
        cy: float,
        z0: float,
        z1: float,
        radius: float,
        mat: MaterialPBR,
        xf: Optional[_LocalXF] = None,
        segs: int = 20,
        cap_top: bool = True,
        cap_bot: bool = True,
        inward: bool = False,
    ) -> None:
        """Smooth-shaded cylinder along local Z axis."""
        mid = self.mat_id(mat)
        two_pi = 2.0 * math.pi
        ring_b = []
        ring_t = []
        for k in range(segs):
            ang = two_pi * k / segs
            co, si = math.cos(ang), math.sin(ang)
            px, py = cx + radius * co, cy + radius * si
            p0 = xf.pt(px, py, z0) if xf else (px, py, z0)
            p1 = xf.pt(px, py, z1) if xf else (px, py, z1)
            n = xf.dir(-co if inward else co, -si if inward else si, 0.0) if xf else (-co if inward else co, -si if inward else si, 0.0)
            idx0 = len(self.verts) // 3
            self.verts.extend((*p0, *p1))
            self.norms.extend((*n, *n))
            ring_b.append(idx0)
            ring_t.append(idx0 + 1)

        for k in range(segs):
            kn = (k + 1) % segs
            b0, b1 = ring_b[k], ring_b[kn]
            t0, t1 = ring_t[k], ring_t[kn]
            if inward:
                self.tris.extend((b0, t1, b1, b0, t0, t1))
            else:
                self.tris.extend((b0, b1, t1, b0, t1, t0))
            self.tri_mats.extend((mid, mid))

        if cap_top:
            tc = xf.pt(cx, cy, z1) if xf else (cx, cy, z1)
            tn = xf.dir(0.0, 0.0, 1.0) if xf else (0.0, 0.0, 1.0)
            cidx = len(self.verts) // 3
            self.verts.extend(tc)
            self.norms.extend(tn)
            pts_idx = []
            for k in range(segs):
                ang = two_pi * k / segs
                p = xf.pt(cx + radius * math.cos(ang), cy + radius * math.sin(ang), z1) if xf else (cx + radius * math.cos(ang), cy + radius * math.sin(ang), z1)
                pts_idx.append(len(self.verts) // 3)
                self.verts.extend(p)
                self.norms.extend(tn)
            for k in range(segs):
                kn = (k + 1) % segs
                self.tris.extend((cidx, pts_idx[k], pts_idx[kn]))
                self.tri_mats.append(mid)

        if cap_bot:
            bc = xf.pt(cx, cy, z0) if xf else (cx, cy, z0)
            bn = xf.dir(0.0, 0.0, -1.0) if xf else (0.0, 0.0, -1.0)
            cidx = len(self.verts) // 3
            self.verts.extend(bc)
            self.norms.extend(bn)
            pts_idx = []
            for k in range(segs):
                ang = two_pi * k / segs
                p = xf.pt(cx + radius * math.cos(ang), cy + radius * math.sin(ang), z0) if xf else (cx + radius * math.cos(ang), cy + radius * math.sin(ang), z0)
                pts_idx.append(len(self.verts) // 3)
                self.verts.extend(p)
                self.norms.extend(bn)
            for k in range(segs):
                kn = (k + 1) % segs
                self.tris.extend((cidx, pts_idx[kn], pts_idx[k]))
                self.tri_mats.append(mid)

    def add_cylinder_y(
        self,
        cx: float,
        y0: float,
        y1: float,
        cz: float,
        radius: float,
        mat: MaterialPBR,
        xf: Optional[_LocalXF] = None,
        segs: int = 20,
        cap_pos: bool = True,
        cap_neg: bool = True,
    ) -> None:
        """Smooth-shaded cylinder along local Y axis (e.g. horizontal SMA RF barrel)."""
        mid = self.mat_id(mat)
        two_pi = 2.0 * math.pi
        ring0, ring1 = [], []
        for k in range(segs):
            ang = two_pi * k / segs
            co, si = math.cos(ang), math.sin(ang)
            px, pz = cx + radius * co, cz + radius * si
            p0 = xf.pt(px, y0, pz) if xf else (px, y0, pz)
            p1 = xf.pt(px, y1, pz) if xf else (px, y1, pz)
            n = xf.dir(co, 0.0, si) if xf else (co, 0.0, si)
            idx0 = len(self.verts) // 3
            self.verts.extend((*p0, *p1))
            self.norms.extend((*n, *n))
            ring0.append(idx0)
            ring1.append(idx0 + 1)

        for k in range(segs):
            kn = (k + 1) % segs
            a0, a1 = ring0[k], ring0[kn]
            b0, b1 = ring1[k], ring1[kn]
            self.tris.extend((a0, b1, a1, a0, b0, b1))
            self.tri_mats.extend((mid, mid))

        if cap_pos:
            c = xf.pt(cx, y1, cz) if xf else (cx, y1, cz)
            cn = xf.dir(0.0, 1.0, 0.0) if xf else (0.0, 1.0, 0.0)
            cidx = len(self.verts) // 3
            self.verts.extend(c)
            self.norms.extend(cn)
            pts_idx = []
            for k in range(segs):
                ang = two_pi * k / segs
                p = xf.pt(cx + radius * math.cos(ang), y1, cz + radius * math.sin(ang)) if xf else (cx + radius * math.cos(ang), y1, cz + radius * math.sin(ang))
                pts_idx.append(len(self.verts) // 3)
                self.verts.extend(p)
                self.norms.extend(cn)
            for k in range(segs):
                kn = (k + 1) % segs
                self.tris.extend((cidx, pts_idx[kn], pts_idx[k]))
                self.tri_mats.append(mid)

        if cap_neg:
            c = xf.pt(cx, y0, cz) if xf else (cx, y0, cz)
            cn = xf.dir(0.0, -1.0, 0.0) if xf else (0.0, -1.0, 0.0)
            cidx = len(self.verts) // 3
            self.verts.extend(c)
            self.norms.extend(cn)
            pts_idx = []
            for k in range(segs):
                ang = two_pi * k / segs
                p = xf.pt(cx + radius * math.cos(ang), y0, cz + radius * math.sin(ang)) if xf else (cx + radius * math.cos(ang), y0, cz + radius * math.sin(ang))
                pts_idx.append(len(self.verts) // 3)
                self.verts.extend(p)
                self.norms.extend(cn)
            for k in range(segs):
                kn = (k + 1) % segs
                self.tris.extend((cidx, pts_idx[k], pts_idx[kn]))
                self.tri_mats.append(mid)


class _LocalXF:
    """Rigid placement transform from component-local space (z>=0) onto top or bottom of PCB."""

    __slots__ = ("tx", "ty", "tz", "co", "si", "flip")

    def __init__(self, x: float, y: float, z: float, rot_deg: float, bottom: bool) -> None:
        self.tx = x
        self.ty = y
        self.tz = z
        rad = math.radians(rot_deg)
        self.co = math.cos(rad)
        self.si = math.sin(rad)
        self.flip = bottom

    def pt(self, lx: float, ly: float, lz: float) -> Tuple[float, float, float]:
        if self.flip:
            # Flip around X axis onto underside (preserves right-handedness!)
            ly = -ly
            lz = -lz
        wx = self.tx + lx * self.co - ly * self.si
        wy = self.ty + lx * self.si + ly * self.co
        wz = self.tz + lz
        return (wx, wy, wz)

    def dir(self, dx: float, dy: float, dz: float) -> Tuple[float, float, float]:
        if self.flip:
            dy = -dy
            dz = -dz
        return (dx * self.co - dy * self.si, dx * self.si + dy * self.co, dz)


def add_component_mesh(
    batch: MeshBatch,
    comp: Component3D,
    board_thickness: float = 1.6,
) -> Optional[Tuple[float, float, float, float]]:
    """Build 3D geometry for `comp` into `batch`. Returns (cx, cy, radius_x, radius_y) shadow footprint."""
    if comp.category == "skip":
        return None
    is_bot = comp.side == "bottom"
    z_base = 0.0 if is_bot else board_thickness
    xf = _LocalXF(comp.x, comp.y, z_base, comp.rotation, is_bot)

    # Optional user-provided custom STL/OBJ file
    if comp.custom_mesh and os.path.isfile(comp.custom_mesh):
        _load_custom_mesh(batch, comp.custom_mesh, xf)
        return (comp.x, comp.y, max(1.0, comp.length), max(1.0, comp.width))

    cat = comp.category
    L, W, H = max(0.4, comp.length), max(0.3, comp.width), max(0.25, comp.height)

    if cat == "resistor":
        _build_chip_resistor(batch, L, W, H, xf)
    elif cat == "capacitor":
        _build_chip_capacitor(batch, L, W, H, xf)
    elif cat == "inductor":
        _build_inductor(batch, L, W, H, xf)
    elif cat == "led":
        _build_led(batch, L, W, H, comp.color_hint, xf)
    elif cat == "diode":
        _build_diode(batch, L, W, H, xf)
    elif cat == "electrolytic":
        _build_electrolytic(batch, L, H, xf)
    elif cat == "ic_qfn":
        _build_qfn(batch, L, W, H, comp.pins or 16, xf)
    elif cat == "ic_soic":
        _build_soic(batch, L, W, H, comp.pins or 8, xf)
    elif cat == "ic_qfp":
        _build_qfp(batch, L, W, H, comp.pins or 32, xf)
    elif cat == "ic_sot23":
        _build_sot23(batch, L, W, H, comp.pins or 3, xf)
    elif cat == "ic_sot223":
        _build_sot223(batch, L, W, H, xf)
    elif cat == "ic_dip":
        _build_dip(batch, L, W, H, comp.pins or 8, xf)
    elif cat == "ic_bga":
        _build_bga(batch, L, W, H, xf)
    elif cat == "sma_edge":
        _build_sma_edge(batch, board_thickness, xf)
    elif cat == "usb_c":
        _build_usb_c(batch, L, W, H, xf)
    elif cat == "header":
        _build_pin_header(batch, comp.rows or 1, comp.cols or max(2, comp.pins), comp.pitch or 2.54, H, xf)
    elif cat == "socket":
        _build_female_socket(batch, comp.rows or 2, comp.cols or max(2, comp.pins // 2), comp.pitch or 2.54, H, xf)
    elif cat == "dual_socket":
        _build_dual_rail_socket(batch, comp.cols or max(2, comp.pins // 2), comp.pitch or 2.54, W, H, xf)
    elif cat == "crystal":
        _build_crystal(batch, L, W, H, xf)
    elif cat == "button":
        _build_tactile_button(batch, L, W, H, xf)
    else:
        batch.add_box(0, 0, 0.02, L, W, H, MAT_EPOXY_DARK, xf, bevel=min(L, W, H) * 0.1)

    return (comp.x, comp.y, L, W)


def _build_chip_resistor(b: MeshBatch, L: float, W: float, H: float, xf: _LocalXF) -> None:
    cap = L * 0.22
    mid_l = L - 2.0 * cap
    # White ceramic substrate core
    b.add_box(0.0, 0.0, 0.04, mid_l + 0.04, W * 0.96, H * 0.78, MAT_CERAMIC_WHITE, xf)
    # Dark matte resistive overcoat on top
    b.add_box(0.0, 0.0, 0.04 + H * 0.78, mid_l * 0.96, W * 0.92, H * 0.22, MAT_EPOXY_JET, xf, bevel=min(W, H) * 0.08)
    # Bright tin end-cap terminations + slight solder fillet base
    for sgn in (-1.0, 1.0):
        ex = sgn * (0.5 * L - 0.5 * cap)
        b.add_box(ex, 0.0, 0.02, cap, W, H * 1.03, MAT_TIN_SILVER, xf, bevel=min(cap, H) * 0.15)
        b.add_box(sgn * (0.5 * L + 0.05), 0.0, 0.0, cap * 0.45, W * 0.94, H * 0.35, MAT_TIN_SILVER, xf)


def _build_chip_capacitor(b: MeshBatch, L: float, W: float, H: float, xf: _LocalXF) -> None:
    cap = L * 0.22
    mid_l = L - 2.0 * cap
    b.add_box(0.0, 0.0, 0.03, mid_l + 0.04, W * 0.96, H * 0.96, MAT_MLCC_TAN, xf, bevel=min(W, H) * 0.10)
    for sgn in (-1.0, 1.0):
        ex = sgn * (0.5 * L - 0.5 * cap)
        b.add_box(ex, 0.0, 0.01, cap, W, H * 1.02, MAT_TIN_SILVER, xf, bevel=min(cap, H) * 0.16)
        b.add_box(sgn * (0.5 * L + 0.05), 0.0, 0.0, cap * 0.4, W * 0.94, H * 0.35, MAT_TIN_SILVER, xf)


def _build_inductor(b: MeshBatch, L: float, W: float, H: float, xf: _LocalXF) -> None:
    if L >= 2.8 and W >= 2.4:
        # Shielded power inductor
        b.add_box(0.0, 0.0, 0.06, L * 0.94, W * 0.94, H - 0.06, MAT_FERRITE, xf, bevel=min(L, W) * 0.09)
        for sgn in (-1.0, 1.0):
            b.add_box(sgn * (L * 0.45), 0.0, 0.0, L * 0.16, W * 0.60, H * 0.35, MAT_TIN_SILVER, xf)
    else:
        cap = L * 0.22
        b.add_box(0.0, 0.0, 0.03, L - 2.0 * cap + 0.04, W * 0.96, H * 0.96, MAT_FERRITE, xf, bevel=min(W, H) * 0.08)
        for sgn in (-1.0, 1.0):
            b.add_box(sgn * (0.5 * L - 0.5 * cap), 0.0, 0.01, cap, W, H, MAT_TIN_SILVER, xf, bevel=cap * 0.12)


def _build_led(b: MeshBatch, L: float, W: float, H: float, color_hint: str, xf: _LocalXF) -> None:
    lens_mat = {
        "red": MAT_LED_RED,
        "blue": MAT_LED_BLUE,
        "amber": MAT_LED_AMBER,
    }.get(color_hint, MAT_LED_GREEN)
    b.add_box(0.0, 0.0, 0.03, L * 0.90, W * 0.96, H * 0.42, MAT_CERAMIC_WHITE, xf)
    b.add_box(0.0, 0.0, 0.03 + H * 0.42, L * 0.58, W * 0.80, H * 0.55, lens_mat, xf, bevel=min(L, W) * 0.14)
    for sgn in (-1.0, 1.0):
        b.add_box(sgn * (L * 0.44), 0.0, 0.0, L * 0.18, W * 0.92, H * 0.44, MAT_TIN_SILVER, xf)


def _build_diode(b: MeshBatch, L: float, W: float, H: float, xf: _LocalXF) -> None:
    b.add_box(0.0, 0.0, 0.08, L * 0.78, W, H - 0.08, MAT_EPOXY_DARK, xf, bevel=min(W, H) * 0.12)
    # Cathode silver band
    b.add_box(-L * 0.24, 0.0, 0.08 + (H - 0.08) * 0.92, L * 0.11, W * 0.94, 0.06, MAT_PIN1_MARK, xf)
    for sgn in (-1.0, 1.0):
        b.add_box(sgn * (L * 0.45), 0.0, 0.0, L * 0.20, W * 0.48, H * 0.35, MAT_TIN_SILVER, xf)


def _build_electrolytic(b: MeshBatch, D: float, H: float, xf: _LocalXF) -> None:
    r = 0.5 * D
    # Black insulating base plate
    b.add_box(0.0, 0.0, 0.0, D * 1.04, D * 1.04, 0.38, MAT_NYLON_BLACK, xf, bevel=0.08)
    # Aluminum can
    b.add_cylinder_z(0.0, 0.0, 0.36, H * 0.92, r * 0.96, MAT_ALUMINUM, xf, segs=24)
    # Slight top rim bevel
    b.add_cylinder_z(0.0, 0.0, H * 0.92, H, r * 0.88, MAT_ALUMINUM, xf, segs=24)
    # Polarity marking band on top (-X side)
    b.add_box(-r * 0.42, 0.0, H - 0.02, r * 0.55, D * 0.55, 0.05, MAT_ELEC_BLUE, xf)
    # SMD metallic leads
    for sgn in (-1.0, 1.0):
        b.add_box(sgn * (r * 0.95), 0.0, 0.0, D * 0.25, D * 0.22, 0.18, MAT_TIN_SILVER, xf)


def _build_qfn(b: MeshBatch, L: float, W: float, H: float, pins: int, xf: _LocalXF) -> None:
    # Chamfered dark charcoal epoxy body
    b.add_box(0.0, 0.0, 0.05, L, W, H - 0.05, MAT_EPOXY_DARK, xf, bevel=min(L, W, H) * 0.12)
    # Pin-1 dot in bottom-left corner
    dot_r = max(0.18, min(L, W) * 0.075)
    b.add_cylinder_z(-0.5 * L + dot_r * 2.4, -0.5 * W + dot_r * 2.4, H - 0.02, H + 0.03, dot_r, MAT_PIN1_MARK, xf, segs=12, cap_bot=False)
    # Perimeter metallic lead pads
    if pins <= 10:
        # 2-sided DFN/WSON
        n_s = max(2, pins // 2)
        pitch = (L * 0.72) / max(1, n_s - 1)
        pw = min(0.32, pitch * 0.52)
        for i in range(n_s):
            px = -0.5 * (n_s - 1) * pitch + i * pitch
            for sy in (-1.0, 1.0):
                b.add_box(px, sy * (0.5 * W + 0.03), 0.0, pw, 0.22, H * 0.32, MAT_TIN_SILVER, xf)
    else:
        # 4-sided QFN
        n_s = max(3, pins // 4)
        pitch_x = (L * 0.76) / max(1, n_s - 1)
        pitch_y = (W * 0.76) / max(1, n_s - 1)
        pw = min(0.28, min(pitch_x, pitch_y) * 0.52)
        for i in range(n_s):
            px = -0.5 * (n_s - 1) * pitch_x + i * pitch_x
            py = -0.5 * (n_s - 1) * pitch_y + i * pitch_y
            for sgn in (-1.0, 1.0):
                b.add_box(px, sgn * (0.5 * W + 0.02), 0.0, pw, 0.18, H * 0.30, MAT_TIN_SILVER, xf)
                b.add_box(sgn * (0.5 * L + 0.02), py, 0.0, 0.18, pw, H * 0.30, MAT_TIN_SILVER, xf)


def _add_gull_wing_lead(
    b: MeshBatch,
    x: float,
    y_body: float,
    dir_y: float,
    lead_w: float,
    lead_reach: float,
    z_mid: float,
    xf: _LocalXF,
) -> None:
    """3-segment metallic gull-wing IC pin (shoulder -> drop -> solder foot)."""
    t = min(0.18, lead_w * 0.55)
    # Horizontal shoulder out from body
    s1 = lead_reach * 0.32
    b.add_box(x, y_body + dir_y * (0.5 * s1), z_mid - 0.5 * t, lead_w, s1 + 0.05, t, MAT_TIN_SILVER, xf)
    # Vertical/sloped drop
    y_knee = y_body + dir_y * s1
    b.add_box(x, y_knee + dir_y * (0.5 * t), 0.0, lead_w, t * 1.15, z_mid + 0.5 * t, MAT_TIN_SILVER, xf)
    # Flat solder foot on PCB pad
    s2 = lead_reach * 0.68
    b.add_box(x, y_knee + dir_y * (0.5 * s2), 0.0, lead_w, s2, t, MAT_TIN_SILVER, xf)


def _build_soic(b: MeshBatch, L: float, W: float, H: float, pins: int, xf: _LocalXF) -> None:
    n_side = max(2, pins // 2)
    b.add_box(0.0, 0.0, 0.14, L, W, H - 0.14, MAT_EPOXY_DARK, xf, bevel=min(W, H) * 0.14)
    # Pin-1 dot
    dot_r = max(0.22, min(L, W) * 0.085)
    b.add_cylinder_z(-0.5 * L + dot_r * 2.5, -0.5 * W + dot_r * 2.5, H - 0.02, H + 0.03, dot_r, MAT_PIN1_MARK, xf, segs=12, cap_bot=False)
    pitch = (L * 0.78) / max(1, n_side - 1)
    lw = min(0.42, pitch * 0.44)
    reach = max(0.85, W * 0.28)
    z_mid = 0.14 + (H - 0.14) * 0.42
    for i in range(n_side):
        px = -0.5 * (n_side - 1) * pitch + i * pitch
        _add_gull_wing_lead(b, px, 0.5 * W, 1.0, lw, reach, z_mid, xf)
        _add_gull_wing_lead(b, px, -0.5 * W, -1.0, lw, reach, z_mid, xf)


def _build_qfp(b: MeshBatch, L: float, W: float, H: float, pins: int, xf: _LocalXF) -> None:
    n_side = max(4, pins // 4)
    b.add_box(0.0, 0.0, 0.12, L, W, H - 0.12, MAT_EPOXY_DARK, xf, bevel=min(L, W, H) * 0.14)
    dot_r = max(0.28, min(L, W) * 0.06)
    b.add_cylinder_z(-0.5 * L + dot_r * 2.6, -0.5 * W + dot_r * 2.6, H - 0.02, H + 0.03, dot_r, MAT_PIN1_MARK, xf, segs=12, cap_bot=False)
    pitch = (L * 0.78) / max(1, n_side - 1)
    lw = min(0.32, pitch * 0.44)
    reach = 1.05
    z_mid = 0.12 + (H - 0.12) * 0.45
    t = min(0.15, lw * 0.6)
    for i in range(n_side):
        off = -0.5 * (n_side - 1) * pitch + i * pitch
        _add_gull_wing_lead(b, off, 0.5 * W, 1.0, lw, reach, z_mid, xf)
        _add_gull_wing_lead(b, off, -0.5 * W, -1.0, lw, reach, z_mid, xf)
        # X sides
        for sgn in (-1.0, 1.0):
            s1, s2 = reach * 0.32, reach * 0.68
            xb = sgn * 0.5 * L
            b.add_box(xb + sgn * 0.5 * s1, off, z_mid - 0.5 * t, s1 + 0.05, lw, t, MAT_TIN_SILVER, xf)
            xk = xb + sgn * s1
            b.add_box(xk + sgn * 0.5 * t, off, 0.0, t * 1.15, lw, z_mid + 0.5 * t, MAT_TIN_SILVER, xf)
            b.add_box(xk + sgn * 0.5 * s2, off, 0.0, s2, lw, t, MAT_TIN_SILVER, xf)


def _build_sot23(b: MeshBatch, L: float, W: float, H: float, pins: int, xf: _LocalXF) -> None:
    b.add_box(0.0, 0.0, 0.10, L, W, H - 0.10, MAT_EPOXY_DARK, xf, bevel=0.12)
    z_mid = 0.10 + (H - 0.10) * 0.40
    reach = 0.55
    if pins <= 3:
        _add_gull_wing_lead(b, -L * 0.33, -0.5 * W, -1.0, 0.40, reach, z_mid, xf)
        _add_gull_wing_lead(b, L * 0.33, -0.5 * W, -1.0, 0.40, reach, z_mid, xf)
        _add_gull_wing_lead(b, 0.0, 0.5 * W, 1.0, 0.40, reach, z_mid, xf)
    else:
        for px in (-L * 0.33, 0.0, L * 0.33):
            _add_gull_wing_lead(b, px, -0.5 * W, -1.0, 0.36, reach, z_mid, xf)
        top_xs = (-L * 0.33, L * 0.33) if pins == 5 else (-L * 0.33, 0.0, L * 0.33)
        for px in top_xs:
            _add_gull_wing_lead(b, px, 0.5 * W, 1.0, 0.36, reach, z_mid, xf)


def _build_sot223(b: MeshBatch, L: float, W: float, H: float, xf: _LocalXF) -> None:
    b.add_box(0.0, 0.0, 0.08, L, W, H - 0.08, MAT_EPOXY_DARK, xf, bevel=0.18)
    # Large metallic heatsink tab (+Y side)
    b.add_box(0.0, 0.5 * W + 0.75, 0.0, L * 0.48, 1.55, 0.32, MAT_TIN_SILVER, xf)
    # 3 gull-wing leads (-Y side)
    z_mid = 0.55
    for px in (-L * 0.35, 0.0, L * 0.35):
        _add_gull_wing_lead(b, px, -0.5 * W, -1.0, 0.72, 1.45, z_mid, xf)


def _build_dip(b: MeshBatch, L: float, W: float, H: float, pins: int, xf: _LocalXF) -> None:
    n_side = max(2, pins // 2)
    b.add_box(0.0, 0.0, 0.55, L, W * 0.84, H - 0.55, MAT_EPOXY_DARK, xf, bevel=0.25)
    # Pin-1 notch indicator
    b.add_cylinder_z(-0.5 * L + 0.35, 0.0, H - 0.05, H + 0.04, 0.65, MAT_PIN1_MARK, xf, segs=12, cap_bot=False)
    for i in range(n_side):
        px = -0.5 * (n_side - 1) * 2.54 + i * 2.54
        for sgn in (-1.0, 1.0):
            b.add_box(px, sgn * 0.5 * W, 0.0, 0.55, 0.28, 1.85, MAT_TIN_SILVER, xf)
            b.add_box(px, sgn * (0.5 * W - 0.35), 1.65, 0.95, 0.70, 0.30, MAT_TIN_SILVER, xf)


def _build_bga(b: MeshBatch, L: float, W: float, H: float, xf: _LocalXF) -> None:
    # Green organic substrate
    b.add_box(0.0, 0.0, 0.28, L, W, 0.28, MaterialPBR("bga_sub", 0.12, 0.38, 0.20, 1.0, 0.0, 0.45), xf)
    # Molded dark epoxy cap
    b.add_box(0.0, 0.0, 0.56, L * 0.95, W * 0.95, H - 0.56, MAT_EPOXY_JET, xf, bevel=0.14)
    # Visible perimeter solder balls
    n = max(4, min(10, int(round(L / 0.9))))
    step_x = (L * 0.82) / max(1, n - 1)
    step_y = (W * 0.82) / max(1, n - 1)
    for i in range(n):
        px = -0.5 * (n - 1) * step_x + i * step_x
        py = -0.5 * (n - 1) * step_y + i * step_y
        b.add_cylinder_z(px, -0.41 * W, 0.0, 0.30, 0.18, MAT_TIN_SILVER, xf, segs=8, cap_top=False, cap_bot=False)
        b.add_cylinder_z(px, 0.41 * W, 0.0, 0.30, 0.18, MAT_TIN_SILVER, xf, segs=8, cap_top=False, cap_bot=False)
        if 0 < i < n - 1:
            b.add_cylinder_z(-0.41 * L, py, 0.0, 0.30, 0.18, MAT_TIN_SILVER, xf, segs=8, cap_top=False, cap_bot=False)
            b.add_cylinder_z(0.41 * L, py, 0.0, 0.30, 0.18, MAT_TIN_SILVER, xf, segs=8, cap_top=False, cap_bot=False)


def _build_sma_edge(b: MeshBatch, board_thickness: float, xf: _LocalXF) -> None:
    """Machined gold edge-launch SMA RF connector (e.g. Cinch 142-0711-821) straddling the PCB edge.

    Local +Y points outward off the PCB edge; local -Y straddles the board edge.
    """
    cz = -0.5 * board_thickness  # Centered vertically on PCB thickness!
    # Straddle mounting legs gripping top & bottom of PCB (-Y side)
    for sx in (-3.3, 3.3):
        b.add_box(sx, -2.1, 0.0, 1.35, 4.2, 1.15, MAT_GOLD, xf, bevel=0.10)
        b.add_box(sx, -2.1, -board_thickness - 1.15, 1.35, 4.2, 1.15, MAT_GOLD, xf, bevel=0.10)
    # Center signal pin resting on top microstrip pad
    b.add_box(0.0, -1.7, 0.0, 0.58, 3.4, 0.45, MAT_GOLD, xf)
    # Main square machined gold flange block sitting right against board edge
    b.add_box(0.0, 1.1, cz - 3.9, 9.5, 2.2, 7.8, MAT_GOLD, xf, bevel=0.25)
    # Outer threaded cylindrical RF barrel extending outward (+Y)
    b.add_cylinder_y(0.0, 2.2, 9.2, cz, 3.10, MAT_GOLD, xf, segs=24)
    # Subtle simulated thread rings along barrel
    for ty in (3.2, 4.2, 5.2, 6.2, 7.2, 8.2):
        b.add_cylinder_y(0.0, ty, ty + 0.45, cz, 3.24, MAT_GOLD, xf, segs=24, cap_pos=False, cap_neg=False)
    # White PTFE dielectric insulator visible inside front face
    b.add_cylinder_y(0.0, 9.15, 9.25, cz, 2.05, MAT_PTFE_WHITE, xf, segs=18, cap_neg=False)
    # Gold coaxial center contact pin
    b.add_cylinder_y(0.0, 9.20, 9.45, cz, 0.62, MAT_GOLD, xf, segs=12, cap_neg=False)


def _build_usb_c(b: MeshBatch, L: float, W: float, H: float, xf: _LocalXF) -> None:
    """Brushed stainless-steel USB-C receptacle (local +Y = mating opening)."""
    # Main rounded-edge metal housing
    b.add_box(0.0, 0.0, 0.06, L, W, H - 0.06, MAT_BRUSHED_STEEL, xf, bevel=min(0.55, H * 0.25))
    # Dark interior cavity recess on +Y face
    b.add_box(0.0, 0.5 * W - 0.02, 0.42, L * 0.86, 0.24, H - 0.82, MAT_EPOXY_JET, xf)
    # Central contact tongue inside opening
    b.add_box(0.0, 0.5 * W - 0.08, 0.5 * H - 0.28, L * 0.72, 0.35, 0.56, MAT_NYLON_BLACK, xf)
    # Gold contact fingers on tongue
    b.add_box(0.0, 0.5 * W + 0.05, 0.5 * H + 0.20, L * 0.62, 0.12, 0.10, MAT_GOLD, xf)
    # Side shield solder legs
    for sx in (-0.5 * L - 0.18, 0.5 * L + 0.18):
        for sy in (-0.28 * W, 0.28 * W):
            b.add_box(sx, sy, 0.0, 0.40, 1.15, 0.65, MAT_TIN_SILVER, xf)
    # Rear SMD pins (-Y side)
    for i in range(12):
        px = -0.38 * L + i * (0.76 * L / 11.0)
        b.add_box(px, -0.5 * W - 0.28, 0.0, 0.24, 0.58, 0.22, MAT_TIN_SILVER, xf)


def _build_pin_header(b: MeshBatch, rows: int, cols: int, pitch: float, H: float, xf: _LocalXF) -> None:
    """Male 2.54mm/1.27mm pin header with chamfered black nylon base & gold square pins."""
    shroud_h = min(2.54, H * 0.32)
    pin_w = pitch * 0.25
    for r in range(rows):
        py = -0.5 * (rows - 1) * pitch + r * pitch
        for c in range(cols):
            px = -0.5 * (cols - 1) * pitch + c * pitch
            # Individual segmented plastic block with chamfered top
            b.add_box(px, py, 0.0, pitch * 0.96, pitch * 0.96, shroud_h, MAT_NYLON_BLACK, xf, bevel=pitch * 0.08)
            # Shiny gold square brass pin rising above shroud
            b.add_box(px, py, 0.0, pin_w, pin_w, H, MAT_GOLD, xf, bevel=pin_w * 0.18)


def _build_female_socket(b: MeshBatch, rows: int, cols: int, pitch: float, H: float, xf: _LocalXF) -> None:
    """Female SMD/THT header socket (e.g. Samtec 2x6 socket) with recessed pin slots & SMD leads."""
    L = cols * pitch + 0.5
    W = rows * pitch + 0.6
    b.add_box(0.0, 0.0, 0.12, L, W, H - 0.12, MAT_NYLON_BLACK, xf, bevel=0.18)
    slot_w = pitch * 0.42
    for r in range(rows):
        py = -0.5 * (rows - 1) * pitch + r * pitch
        sgn = -1.0 if (rows == 2 and r == 0) else (1.0 if rows == 2 else 1.0)
        for c in range(cols):
            px = -0.5 * (cols - 1) * pitch + c * pitch
            # Recessed dark socket aperture with gold contact inside
            b.add_box(px, py, H - 0.04, slot_w, slot_w, 0.06, MAT_EPOXY_JET, xf)
            b.add_box(px, py, H - 0.02, slot_w * 0.45, slot_w * 0.45, 0.05, MAT_GOLD, xf)
            # SMD metallic foot extending out side of socket
            b.add_box(px, sgn * (0.5 * W + 0.45), 0.0, pitch * 0.24, 1.0, 0.22, MAT_TIN_SILVER, xf)


def _build_dual_rail_socket(b: MeshBatch, cols: int, pitch: float, row_sep: float, H: float, xf: _LocalXF) -> None:
    """Two parallel 1xN female pin-header socket rails (e.g. Arduino Nano / module carrier)."""
    rail_l = cols * pitch + 0.4
    rail_w = pitch * 0.96
    slot_w = pitch * 0.42
    for sy in (-0.5 * row_sep, 0.5 * row_sep):
        b.add_box(0.0, sy, 0.02, rail_l, rail_w, H - 0.02, MAT_NYLON_BLACK, xf, bevel=0.14)
        for c in range(cols):
            px = -0.5 * (cols - 1) * pitch + c * pitch
            b.add_box(px, sy, H - 0.03, slot_w, slot_w, 0.05, MAT_EPOXY_JET, xf)
            b.add_box(px, sy, H - 0.01, slot_w * 0.45, slot_w * 0.45, 0.04, MAT_GOLD, xf)


def _build_crystal(b: MeshBatch, L: float, W: float, H: float, xf: _LocalXF) -> None:
    b.add_box(0.0, 0.0, 0.04, L, W, H * 0.45, MAT_CERAMIC_WHITE, xf)
    b.add_box(0.0, 0.0, 0.04 + H * 0.45, L * 0.90, W * 0.88, H * 0.52, MAT_BRUSHED_STEEL, xf, bevel=min(L, W) * 0.09)
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            b.add_box(sx * L * 0.42, sy * W * 0.42, 0.0, L * 0.20, W * 0.20, H * 0.35, MAT_GOLD, xf)


def _build_tactile_button(b: MeshBatch, L: float, W: float, H: float, xf: _LocalXF) -> None:
    body_h = H * 0.58
    b.add_box(0.0, 0.0, 0.08, L, W, body_h - 0.08, MAT_NYLON_BLACK, xf, bevel=0.18)
    # Brushed steel top cover plate
    b.add_box(0.0, 0.0, body_h, L * 0.96, W * 0.96, 0.22, MAT_BRUSHED_STEEL, xf, bevel=0.06)
    # Cylindrical plunger button in center
    b.add_cylinder_z(0.0, 0.0, body_h + 0.20, H, min(L, W) * 0.28, MAT_EPOXY_JET, xf, segs=18)
    # 4 corner metal legs
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            b.add_box(sx * (0.5 * L + 0.45), sy * (0.35 * W), 0.0, 0.95, 0.65, 0.22, MAT_TIN_SILVER, xf)


def _load_custom_mesh(batch: MeshBatch, path: str, xf: _LocalXF) -> None:
    """Load an external binary/ASCII .stl or Wavefront .obj mesh onto the component placement."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".obj":
        vs: List[Tuple[float, float, float]] = []
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            for ln in f:
                s = ln.strip()
                if s.startswith("v "):
                    p = s.split()
                    if len(p) >= 4:
                        vs.append((float(p[1]), float(p[2]), float(p[3])))
                elif s.startswith("f "):
                    idxs = [int(tok.split("/")[0]) - 1 for tok in s.split()[1:]]
                    for k in range(1, len(idxs) - 1):
                        if 0 <= idxs[0] < len(vs) and 0 <= idxs[k] < len(vs) and 0 <= idxs[k + 1] < len(vs):
                            batch.add_tri(vs[idxs[0]], vs[idxs[k]], vs[idxs[k + 1]], MAT_EPOXY_DARK, xf)
    elif ext == ".stl":
        raw = open(path, "rb").read()
        if len(raw) >= 84:
            ntri = struct.unpack_from("<I", raw, 80)[0]
            if 84 + ntri * 50 == len(raw):
                off = 84
                for _ in range(ntri):
                    vals = struct.unpack_from("<12f", raw, off)
                    off += 50
                    batch.add_tri((vals[3], vals[4], vals[5]), (vals[6], vals[7], vals[8]), (vals[9], vals[10], vals[11]), MAT_EPOXY_DARK, xf)
