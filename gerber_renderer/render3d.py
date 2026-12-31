"""Physically-based 3D PCB + component renderer (PNG/JPEG) and glTF 2.0 (.glb) / OBJ exporter."""

from __future__ import annotations

import array
import json
import math
import os
import struct
import zlib
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from .components import Component3D, classify_component, deduplicate_components
from .meshes3d import (
    MAT_FR4_EDGE,
    MAT_NPTH_WALL,
    MAT_PLATED_BARREL,
    MaterialPBR,
    MeshBatch,
    add_component_mesh,
)

try:
    from . import _fast as _native
except ImportError:
    _native = None


# Curated physically-based PCB solder mask themes (linear-ish RGB 0..1):
# (mask_base_rgb, copper_under_mask_rgb, default_silk_rgb, fr4_exposed_rgb)
PCB_THEMES: Dict[str, Tuple[Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float], Tuple[float, float, float]]] = {
    "green": (
        (0.014, 0.145, 0.052),
        (0.052, 0.340, 0.125),
        (0.95, 0.95, 0.92),
        (0.46, 0.44, 0.24),
    ),
    "darkgreen": (
        (0.008, 0.098, 0.036),
        (0.036, 0.250, 0.092),
        (0.95, 0.95, 0.92),
        (0.46, 0.44, 0.24),
    ),
    "blue": (
        (0.014, 0.072, 0.250),
        (0.048, 0.210, 0.510),
        (0.95, 0.95, 0.94),
        (0.46, 0.44, 0.24),
    ),
    "red": (
        (0.285, 0.020, 0.026),
        (0.550, 0.078, 0.078),
        (0.96, 0.95, 0.93),
        (0.46, 0.44, 0.24),
    ),
    "black": (
        (0.014, 0.016, 0.020),
        (0.058, 0.064, 0.074),
        (0.94, 0.94, 0.92),
        (0.40, 0.38, 0.22),
    ),
    "matte_black": (
        (0.010, 0.012, 0.015),
        (0.046, 0.050, 0.058),
        (0.94, 0.94, 0.92),
        (0.40, 0.38, 0.22),
    ),
    "purple": (
        (0.088, 0.022, 0.210),
        (0.225, 0.088, 0.445),
        (0.96, 0.95, 0.94),
        (0.46, 0.44, 0.24),
    ),
    "white": (
        (0.840, 0.845, 0.825),
        (0.720, 0.735, 0.715),
        (0.08, 0.09, 0.10),
        (0.46, 0.44, 0.24),
    ),
    "yellow": (
        (0.480, 0.340, 0.025),
        (0.720, 0.540, 0.085),
        (0.08, 0.08, 0.08),
        (0.46, 0.44, 0.24),
    ),
}

# Surface pad finishes: (r, g, b, metallic, roughness)
SURFACE_FINISHES: Dict[str, Tuple[float, float, float, float, float]] = {
    "enig": (0.87, 0.70, 0.28, 0.94, 0.19),
    "gold": (0.87, 0.70, 0.28, 0.94, 0.19),
    "hasl": (0.80, 0.82, 0.85, 0.90, 0.24),
    "silver": (0.84, 0.86, 0.88, 0.92, 0.20),
    "copper": (0.84, 0.49, 0.31, 0.93, 0.22),
}

# Named camera views: (azimuth_deg, elevation_deg, fov_deg)
CAMERA_PRESETS: Dict[str, Tuple[float, float, float]] = {
    "hero": (-32.0, 38.0, 30.0),
    "isometric": (-35.0, 35.0, 28.0),
    "low_angle": (-38.0, 22.0, 32.0),
    "top": (0.0, 89.5, 24.0),
    "bottom": (0.0, -89.5, 24.0),
    "bottom_hero": (148.0, -38.0, 30.0),
    "front": (0.0, 28.0, 30.0),
    "side": (-72.0, 22.0, 30.0),
}


def _parse_hex_rgb(hex_str: str) -> Optional[Tuple[float, float, float]]:
    s = hex_str.strip().lstrip("#")
    if len(s) == 3:
        s = "".join(c * 2 for c in s)
    if len(s) == 6:
        try:
            return (int(s[0:2], 16) / 255.0, int(s[2:4], 16) / 255.0, int(s[4:6], 16) / 255.0)
        except ValueError:
            return None
    return None


def _resolve_background(background: Optional[str]) -> Tuple[float, float, float, float, float, float, int]:
    if background is None or background.lower() == "transparent":
        return (0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1)
    low = background.lower()
    if low == "studio":
        return (0.955, 0.965, 0.980, 0.855, 0.875, 0.905, 0)
    if low == "dark":
        return (0.145, 0.165, 0.205, 0.068, 0.078, 0.102, 0)
    if low == "white":
        return (1.0, 1.0, 1.0, 0.965, 0.970, 0.978, 0)
    rgb = _parse_hex_rgb(background)
    if rgb is not None:
        return (rgb[0], rgb[1], rgb[2], rgb[0] * 0.92, rgb[1] * 0.92, rgb[2] * 0.92, 0)
    return (0.955, 0.965, 0.980, 0.855, 0.875, 0.905, 0)


def encode_png_rgba(width: int, height: int, rgba: bytes) -> bytes:
    """Zero-dependency PNG encoder for 8-bit RGBA image buffers."""
    raw = bytearray()
    stride = width * 4
    for y in range(height):
        raw.append(0)  # Filter type 0 (None)
        off = y * stride
        raw.extend(rgba[off : off + stride])

    def _chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag)
        crc = zlib.crc32(data, crc) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    idat = zlib.compress(bytes(raw), level=6)
    return b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", ihdr) + _chunk(b"IDAT", idat) + _chunk(b"IEND", b"")


def _build_board_slab_and_barrels(
    batch: MeshBatch,
    bbox: Tuple[float, float, float, float],
    thickness: float,
    parsed_drills: Sequence[Any],
    finish: str = "enig",
) -> None:
    """Build 3D FR-4 board perimeter walls (with micro-bevels) and 3D plated drill hole barrels."""
    x0, y0, x1, y1 = bbox
    z0, z1 = 0.0, thickness
    bev = min(0.08, thickness * 0.08)

    # Outer 4 FR-4 board edge walls (vertical faces)
    batch.add_quad((x0, y0, z0 + bev), (x1, y0, z0 + bev), (x1, y0, z1 - bev), (x0, y0, z1 - bev), MAT_FR4_EDGE)
    batch.add_quad((x1, y0, z0 + bev), (x1, y1, z0 + bev), (x1, y1, z1 - bev), (x1, y0, z1 - bev), MAT_FR4_EDGE)
    batch.add_quad((x1, y1, z0 + bev), (x0, y1, z0 + bev), (x0, y1, z1 - bev), (x1, y1, z1 - bev), MAT_FR4_EDGE)
    batch.add_quad((x0, y1, z0 + bev), (x0, y0, z0 + bev), (x0, y0, z1 - bev), (x0, y1, z1 - bev), MAT_FR4_EDGE)

    # Top and bottom micro-bevel chamfers catching studio rim light cleanly
    batch.add_quad((x0, y0, z1 - bev), (x1, y0, z1 - bev), (x1 - bev, y0 + bev, z1), (x0 + bev, y0 + bev, z1), MAT_FR4_EDGE)
    batch.add_quad((x1, y0, z1 - bev), (x1, y1, z1 - bev), (x1 - bev, y1 - bev, z1), (x1 - bev, y0 + bev, z1), MAT_FR4_EDGE)
    batch.add_quad((x1, y1, z1 - bev), (x0, y1, z1 - bev), (x0 + bev, y1 - bev, z1), (x1 - bev, y1 - bev, z1), MAT_FR4_EDGE)
    batch.add_quad((x0, y1, z1 - bev), (x0, y0, z1 - bev), (x0 + bev, y0 + bev, z1), (x0 + bev, y1 - bev, z1), MAT_FR4_EDGE)

    batch.add_quad((x0 + bev, y0 + bev, z0), (x1 - bev, y0 + bev, z0), (x1, y0, z0 + bev), (x0, y0, z0 + bev), MAT_FR4_EDGE)
    batch.add_quad((x1 - bev, y0 + bev, z0), (x1 - bev, y1 - bev, z0), (x1, y1, z0 + bev), (x1, y0, z0 + bev), MAT_FR4_EDGE)
    batch.add_quad((x1 - bev, y1 - bev, z0), (x0 + bev, y1 - bev, z0), (x0, y1, z0 + bev), (x1, y1, z0 + bev), MAT_FR4_EDGE)
    batch.add_quad((x0 + bev, y1 - bev, z0), (x0 + bev, y0 + bev, z0), (x0, y0, z0 + bev), (x0, y1, z0 + bev), MAT_FR4_EDGE)

    # 3D cylindrical inner walls for drilled holes (PTH plated metallic barrels, NPTH dark FR4)
    barrel_mat = MAT_PLATED_BARREL
    if finish in ("hasl", "silver"):
        barrel_mat = MaterialPBR("hasl_barrel", 0.78, 0.80, 0.83, 1.0, 0.90, 0.25)
    elif finish == "copper":
        barrel_mat = MaterialPBR("cu_barrel", 0.84, 0.49, 0.31, 1.0, 0.92, 0.24)

    hole_count = 0
    for dlyr in parsed_drills:
        if dlyr.op_count == 0:
            continue
        for op in dlyr.ops:
            if op[0] == "circle" and op[3] > 0.15:
                hx, hy, diam = op[1], op[2], op[3]
                if x0 <= hx <= x1 and y0 <= hy <= y1:
                    mat = MAT_NPTH_WALL if diam >= 2.6 else barrel_mat
                    segs = 14 if diam >= 1.2 else 10
                    batch.add_cylinder_z(hx, hy, z0, z1, 0.5 * diam, mat, segs=segs, cap_top=False, cap_bot=False, inward=True)
                    hole_count += 1
                    if hole_count >= 1200:
                        return


def _compute_camera(
    bbox: Tuple[float, float, float, float],
    thickness: float,
    z_min: float,
    z_max: float,
    width: int,
    height: int,
    azimuth: float,
    elevation: float,
    fov: float,
    zoom: float,
    roll: float = 0.0,
) -> Tuple[float, ...]:
    """Compute auto-framed 3D camera vectors in super-sampled (2*W, 2*H) pixel space."""
    x0, y0, x1, y1 = bbox
    cx = 0.5 * (x0 + x1)
    cy = 0.5 * (y0 + y1)
    cz = 0.5 * (z_min + z_max)

    az = math.radians(azimuth)
    el = math.radians(max(-89.8, min(89.8, elevation)))

    # Camera looks from eye toward target (cx, cy, cz); at az=0, eye is along -Y looking +Y
    dir_x = math.sin(az) * math.cos(el)
    dir_y = -math.cos(az) * math.cos(el)
    dir_z = math.sin(el)

    fwd = (-dir_x, -dir_y, -dir_z)
    # World up (+Z), or +Y when looking straight down/up
    if abs(el) > math.radians(88.5):
        world_up = (0.0, 1.0 if el > 0 else -1.0, 0.0)
    else:
        world_up = (0.0, 0.0, 1.0)

    def _cross(a, b):
        return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])

    def _norm(v):
        l = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
        return (v[0] / l, v[1] / l, v[2] / l) if l > 1e-12 else (0.0, 0.0, 1.0)

    right = _norm(_cross(fwd, world_up))
    up = _norm(_cross(right, fwd))

    if abs(roll) > 1e-6:
        rr = math.radians(roll)
        cr, sr = math.cos(rr), math.sin(rr)
        r2 = (right[0] * cr + up[0] * sr, right[1] * cr + up[1] * sr, right[2] * cr + up[2] * sr)
        u2 = (-right[0] * sr + up[0] * cr, -right[1] * sr + up[1] * cr, -right[2] * sr + up[2] * cr)
        right, up = r2, u2

    # Project all 8 corners of the 3D assembly bounding box to auto-frame tightly
    corners = [
        (px - cx, py - cy, pz - cz)
        for px in (x0, x1)
        for py in (y0, y1)
        for pz in (z_min, z_max)
    ]
    sw, sh = float(width * 2), float(height * 2)
    fov_rad = math.radians(max(10.0, min(85.0, fov)))
    focal = (0.5 * sh) / math.tan(0.5 * fov_rad)

    # Solve minimum camera distance so all 8 corners fit inside 88% of frame
    margin_frac = 0.88
    dist = 10.0
    for dx, dy, dz in corners:
        rx = dx * right[0] + dy * right[1] + dz * right[2]
        ry = dx * up[0] + dy * up[1] + dz * up[2]
        rz = dx * fwd[0] + dy * fwd[1] + dz * fwd[2]  # depth along fwd from target
        req_x = (abs(rx) * focal) / (0.5 * sw * margin_frac) - rz
        req_y = (abs(ry) * focal) / (0.5 * sh * margin_frac) - rz
        dist = max(dist, req_x, req_y)

    dist /= max(0.15, float(zoom))
    eye = (cx + dir_x * dist, cy + dir_y * dist, cz + dir_z * dist)
    return (
        float(eye[0]), float(eye[1]), float(eye[2]),
        float(right[0]), float(right[1]), float(right[2]),
        float(up[0]), float(up[1]), float(up[2]),
        float(fwd[0]), float(fwd[1]), float(fwd[2]),
        float(focal), float(0.5 * sw), float(0.5 * sh),
    )


def _pack_shadows(comps: Sequence[Component3D], side: str) -> bytes:
    """Pack ShadowBox structs for C11 contact AO shadow baking."""
    buf = bytearray()
    for c in comps:
        if c.side != side or c.category in ("skip", "sma_edge"):
            continue
        rad = math.radians(c.rotation)
        co, si = math.cos(rad), math.sin(rad)
        if c.category == "dual_socket":
            # Cast separate shadows under each rail instead of the open center gap
            for sgn in (-0.5, 0.5):
                oy = sgn * c.width
                sx = c.x - oy * si
                sy = c.y + oy * co
                buf.extend(struct.pack("fffffff", float(sx), float(sy), float(0.5 * c.length), float(0.5 * (c.pitch or 2.54)), float(co), float(si), float(c.height)))
            continue
        buf.extend(
            struct.pack(
                "fffffff",
                float(c.x),
                float(c.y),
                float(0.5 * max(0.4, c.length)),
                float(0.5 * max(0.3, c.width)),
                float(co),
                float(si),
                float(max(0.3, c.height)),
            )
        )
    return bytes(buf)


def _prepare_board_textures(
    board: Any,
    bbox: Tuple[float, float, float, float],
    comps: Sequence[Component3D],
    mask_color: str = "green",
    finish: str = "enig",
    silk_color: Optional[str] = None,
    texture_res: int = 1600,
) -> Tuple[int, int, bytes, bytes, bytes, bytes]:
    """Rasterize Gerber layers and bake physically-based top & bottom PCB textures."""
    if _native is None:
        raise RuntimeError(
            "3D rendering requires the compiled C11 extension `gerber_renderer._fast`. "
            "Rebuild with a C compiler (e.g., `pip install .`)."
        )
    x0, y0, x1, y1 = bbox
    w_mm = max(1e-3, x1 - x0)
    h_mm = max(1e-3, y1 - y0)
    if w_mm >= h_mm:
        tw = max(256, min(2560, int(texture_res)))
        th = max(128, int(round(tw * h_mm / w_mm)))
    else:
        th = max(256, min(2560, int(texture_res)))
        tw = max(128, int(round(th * w_mm / h_mm)))

    theme = PCB_THEMES.get(mask_color.lower(), PCB_THEMES["green"])
    m_rgb, cm_rgb, s_rgb, fr4_rgb = theme
    if silk_color is not None:
        parsed_s = _parse_hex_rgb(silk_color)
        if parsed_s is not None:
            s_rgb = parsed_s
        elif silk_color.lower() == "white":
            s_rgb = (0.95, 0.95, 0.92)
        elif silk_color.lower() == "black":
            s_rgb = (0.08, 0.08, 0.09)
        elif silk_color.lower() == "yellow":
            s_rgb = (0.95, 0.85, 0.25)

    p_r, p_g, p_b, p_met, p_rgh = SURFACE_FINISHES.get(finish.lower(), SURFACE_FINISHES["enig"])
    theme_tuple = (
        m_rgb[0], m_rgb[1], m_rgb[2],
        cm_rgb[0], cm_rgb[1], cm_rgb[2],
        p_r, p_g, p_b, p_met, p_rgh,
        s_rgb[0], s_rgb[1], s_rgb[2],
        fr4_rgb[0], fr4_rgb[1], fr4_rgb[2],
        float(x0), float(y0), float(w_mm), float(h_mm),
    )

    def _rast(lyr: Any) -> Optional[bytes]:
        if lyr is None:
            return None
        return _native.rasterize_layer_mask(lyr, x0, y0, x1, y1, tw, th)

    # Merge all drill layers into a single drill hole mask
    m_drill: Optional[bytes] = None
    if board.parsed_drills:
        acc = None
        for dlyr in board.parsed_drills:
            if dlyr.op_count == 0:
                continue
            dm = _rast(dlyr)
            if dm is None:
                continue
            if acc is None:
                acc = bytearray(dm)
            else:
                for i in range(len(acc)):
                    if dm[i] > acc[i]:
                        acc[i] = dm[i]
        if acc is not None:
            m_drill = bytes(acc)

    pl = board.parsed_layers
    workers = min(6, max(2, os.cpu_count() or 4))
    with ThreadPoolExecutor(max_workers=workers) as ex:
        f_tc = ex.submit(_rast, pl.get("top_copper"))
        f_tm = ex.submit(_rast, pl.get("top_mask"))
        f_ts = ex.submit(_rast, pl.get("top_silk"))
        f_bc = ex.submit(_rast, pl.get("bottom_copper"))
        f_bm = ex.submit(_rast, pl.get("bottom_mask"))
        f_bs = ex.submit(_rast, pl.get("bottom_silk"))
        m_tc, m_tm, m_ts = f_tc.result(), f_tm.result(), f_ts.result()
        m_bc, m_bm, m_bs = f_bc.result(), f_bm.result(), f_bs.result()

        top_shd = _pack_shadows(comps, "top")
        bot_shd = _pack_shadows(comps, "bottom")
        f_top = ex.submit(_native.bake_pcb_surface, tw, th, m_tc, m_tm, m_ts, m_drill, None, theme_tuple, top_shd)
        f_bot = ex.submit(_native.bake_pcb_surface, tw, th, m_bc, m_bm, m_bs, m_drill, None, theme_tuple, bot_shd)
        top_alb, top_mrh = f_top.result()
        bot_alb, bot_mrh = f_bot.result()

    return tw, th, top_alb, top_mrh, bot_alb, bot_mrh


def _assemble_3d_scene(
    board: Any,
    components: Optional[Sequence[Union[Component3D, Dict[str, Any]]]] = None,
    include_components: bool = True,
    auto_populate: Union[bool, str] = "auto",
    board_thickness: float = 1.6,
    finish: str = "enig",
) -> Tuple[Tuple[float, float, float, float], List[Component3D], MeshBatch, float, float]:
    """Assemble board slab, drill barrels, and all 3D components into a MeshBatch."""
    bbox = board.board_bbox
    if bbox is None:
        bbox = (0.0, 0.0, 50.0, 50.0)

    resolved_comps: List[Component3D] = []
    if include_components:
        if components is not None:
            for item in components:
                if isinstance(item, Component3D):
                    resolved_comps.append(classify_component(item))
                elif isinstance(item, dict):
                    resolved_comps.append(classify_component(Component3D(**item)))
        else:
            resolved_comps = list(board.get_components(auto_populate=auto_populate))
        resolved_comps = deduplicate_components(resolved_comps)

    batch = MeshBatch()
    _build_board_slab_and_barrels(batch, bbox, board_thickness, board.parsed_drills, finish=finish)

    z_min = 0.0
    z_max = board_thickness
    x0, y0, x1, y1 = bbox
    ax0, ay0, ax1, ay1 = x0, y0, x1, y1

    for comp in resolved_comps:
        add_component_mesh(batch, comp, board_thickness=board_thickness)
        if comp.side == "bottom":
            z_min = min(z_min, -comp.height)
        else:
            z_max = max(z_max, board_thickness + comp.height)
        # Account for edge-overhanging connectors (like SMA barrels) in camera framing
        if comp.category == "sma_edge":
            rad = math.radians(comp.rotation)
            ox = comp.x - math.sin(rad) * 9.5
            oy = comp.y + math.cos(rad) * 9.5
            ax0 = min(ax0, ox - 3.5)
            ax1 = max(ax1, ox + 3.5)
            ay0 = min(ay0, oy - 3.5)
            ay1 = max(ay1, oy + 3.5)
            z_min = min(z_min, 0.5 * board_thickness - 4.0)
            z_max = max(z_max, 0.5 * board_thickness + 4.0)

    return (ax0, ay0, ax1, ay1), resolved_comps, batch, z_min, z_max


def render_board_3d(
    board: Any,
    output_path: Optional[Union[str, os.PathLike]] = None,
    *,
    width: int = 1400,
    height: int = 960,
    view: str = "hero",
    azimuth: Optional[float] = None,
    elevation: Optional[float] = None,
    fov: Optional[float] = None,
    roll: float = 0.0,
    zoom: float = 1.0,
    mask_color: str = "green",
    finish: str = "enig",
    silk_color: Optional[str] = None,
    background: Optional[str] = "studio",
    board_thickness: float = 1.6,
    include_components: bool = True,
    components: Optional[Sequence[Union[Component3D, Dict[str, Any]]]] = None,
    auto_populate: Union[bool, str] = "auto",
    texture_res: int = 1600,
    floor_shadow: bool = True,
) -> bytes:
    """Render a PCB board and its 3D components to a photorealistic PNG (or GLB/OBJ by extension).

    Returns PNG bytes (or GLB/OBJ bytes when saving to `.glb` / `.obj`).
    """
    if output_path is not None:
        ext = os.path.splitext(os.fspath(output_path))[1].lower()
        if ext == ".glb":
            return export_board_glb(
                board,
                output_path,
                mask_color=mask_color,
                finish=finish,
                silk_color=silk_color,
                board_thickness=board_thickness,
                include_components=include_components,
                components=components,
                auto_populate=auto_populate,
                texture_res=texture_res,
            )
        if ext == ".obj":
            return export_board_obj(
                board,
                output_path,
                board_thickness=board_thickness,
                include_components=include_components,
                components=components,
                auto_populate=auto_populate,
                finish=finish,
            )

    if _native is None:
        raise RuntimeError("Native C11 `_fast` module is required for 3D software rendering.")

    p_az, p_el, p_fov = CAMERA_PRESETS.get(view.lower(), CAMERA_PRESETS["hero"])
    eff_az = p_az if azimuth is None else float(azimuth)
    eff_el = p_el if elevation is None else float(elevation)
    eff_fov = p_fov if fov is None else float(fov)

    board_bbox = board.board_bbox or (0.0, 0.0, 50.0, 50.0)
    frame_bbox, resolved_comps, batch, z_min, z_max = _assemble_3d_scene(
        board,
        components=components,
        include_components=include_components,
        auto_populate=auto_populate,
        board_thickness=board_thickness,
        finish=finish,
    )

    tw, th, top_alb, top_mrh, bot_alb, bot_mrh = _prepare_board_textures(
        board,
        board_bbox,
        resolved_comps,
        mask_color=mask_color,
        finish=finish,
        silk_color=silk_color,
        texture_res=texture_res,
    )

    cam_tuple = _compute_camera(
        frame_bbox, board_thickness, z_min, z_max, width, height, eff_az, eff_el, eff_fov, zoom, roll=roll
    )
    floor_z = z_min - max(1.8, 0.03 * max(board_bbox[2] - board_bbox[0], board_bbox[3] - board_bbox[1]))
    draw_shadow = 1 if (floor_shadow and eff_el > 5.0 and background is not None and background.lower() != "transparent") else 0
    brd_tuple = (
        float(board_bbox[0]), float(board_bbox[1]), float(board_bbox[2]), float(board_bbox[3]),
        float(board_thickness), int(tw), int(th), float(floor_z), int(draw_shadow),
    )
    bg_tuple = _resolve_background(background)

    verts_b = array.array("f", batch.verts).tobytes()
    norms_b = array.array("f", batch.norms).tobytes()
    tris_b = array.array("i", batch.tris).tobytes()
    tmats_b = array.array("i", batch.tri_mats).tobytes()
    mats_flat: List[float] = []
    for m in batch.materials:
        mats_flat.extend((m.r, m.g, m.b, m.a, m.metallic, m.roughness))
    mats_b = array.array("f", mats_flat).tobytes()

    # Render horizontal bands concurrently across all CPU cores (GIL released in C11!)
    n_workers = min(8, max(2, os.cpu_count() or 4))
    band_h = max(16, (height + n_workers - 1) // n_workers)
    bands = [(y0, min(height, y0 + band_h)) for y0 in range(0, height, band_h)]

    with ThreadPoolExecutor(max_workers=len(bands)) as ex:
        futs = [
            ex.submit(
                _native.render_scene_3d_band,
                width, height, y0, y1,
                cam_tuple, brd_tuple,
                top_alb, top_mrh, bot_alb, bot_mrh,
                verts_b, norms_b, tris_b, tmats_b, mats_b, bg_tuple,
            )
            for y0, y1 in bands
        ]
        rgba = b"".join(f.result() for f in futs)

    if output_path is not None:
        out_str = os.fspath(output_path)
        out_dir = os.path.dirname(out_str)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        ext = os.path.splitext(out_str)[1].lower()
        if ext in (".jpg", ".jpeg", ".webp"):
            from PIL import Image

            img = Image.frombytes("RGBA", (width, height), rgba)
            if ext in (".jpg", ".jpeg"):
                img = img.convert("RGB")
            img.save(out_str, quality=94)
            return open(out_str, "rb").read()
        png_bytes = encode_png_rgba(width, height, rgba)
        with open(out_str, "wb") as f:
            f.write(png_bytes)
        return png_bytes

    return encode_png_rgba(width, height, rgba)


def _albedo_with_hole_alpha_png(tw: int, th: int, alb: bytes, mrh: bytes, flip_y: bool = True) -> bytes:
    """Convert baked linear-ish albedo + alpha cutout into an sRGB RGBA PNG for glTF 2.0 embedding."""
    out = bytearray(tw * th * 4)
    # Build gamma LUT once
    lut = bytes(min(255, int(round(((i / 255.0) ** (1.0 / 2.2)) * 255.0))) for i in range(256))
    for y in range(th):
        sy = (th - 1 - y) if flip_y else y
        src_row = sy * tw * 4
        dst_row = y * tw * 4
        for x in range(tw):
            sp = src_row + x * 4
            dp = dst_row + x * 4
            out[dp + 0] = lut[alb[sp + 0]]
            out[dp + 1] = lut[alb[sp + 1]]
            out[dp + 2] = lut[alb[sp + 2]]
            out[dp + 3] = mrh[sp + 3]
    return encode_png_rgba(tw, th, bytes(out))


def export_board_glb(
    board: Any,
    output_path: Optional[Union[str, os.PathLike]] = None,
    *,
    mask_color: str = "green",
    finish: str = "enig",
    silk_color: Optional[str] = None,
    board_thickness: float = 1.6,
    include_components: bool = True,
    components: Optional[Sequence[Union[Component3D, Dict[str, Any]]]] = None,
    auto_populate: Union[bool, str] = "auto",
    texture_res: int = 1200,
) -> bytes:
    """Export the 3D PCB + components + PBR textures as a self-contained Binary glTF 2.0 (.glb)."""
    board_bbox = board.board_bbox or (0.0, 0.0, 50.0, 50.0)
    _, resolved_comps, batch, _, _ = _assemble_3d_scene(
        board,
        components=components,
        include_components=include_components,
        auto_populate=auto_populate,
        board_thickness=board_thickness,
        finish=finish,
    )

    bin_buf = bytearray()
    buffer_views: List[Dict[str, Any]] = []
    accessors: List[Dict[str, Any]] = []
    gltf_mats: List[Dict[str, Any]] = []
    primitives: List[Dict[str, Any]] = []
    images: List[Dict[str, Any]] = []
    textures: List[Dict[str, Any]] = []

    def _pad4() -> None:
        while len(bin_buf) & 3:
            bin_buf.append(0)

    def _add_bv(data: bytes, target: Optional[int] = None) -> int:
        _pad4()
        off = len(bin_buf)
        bin_buf.extend(data)
        bv: Dict[str, Any] = {"buffer": 0, "byteOffset": off, "byteLength": len(data)}
        if target is not None:
            bv["target"] = target
        idx = len(buffer_views)
        buffer_views.append(bv)
        return idx

    # Center coordinates in glTF space (meters, Y-up: glTF_X = mm_X, glTF_Y = mm_Z, glTF_Z = -mm_Y)
    x0, y0, x1, y1 = board_bbox
    cx, cy = 0.5 * (x0 + x1), 0.5 * (y0 + y1)
    s = 0.001  # mm -> meters

    def _to_gltf(px: float, py: float, pz: float) -> Tuple[float, float, float]:
        return ((px - cx) * s, pz * s, -(py - cy) * s)

    def _norm_to_gltf(nx: float, ny: float, nz: float) -> Tuple[float, float, float]:
        return (nx, nz, -ny)

    # 1. Embed top & bottom textured PCB surfaces if native baker available
    if _native is not None:
        tw, th, top_alb, top_mrh, bot_alb, bot_mrh = _prepare_board_textures(
            board, board_bbox, resolved_comps, mask_color=mask_color, finish=finish, silk_color=silk_color, texture_res=texture_res
        )
        for face_name, alb, mrh, z_val, nz_val, flip in (
            ("pcb_top", top_alb, top_mrh, board_thickness, 1.0, True),
            ("pcb_bottom", bot_alb, bot_mrh, 0.0, -1.0, True),
        ):
            png = _albedo_with_hole_alpha_png(tw, th, alb, mrh, flip_y=flip)
            bv_img = _add_bv(png)
            img_idx = len(images)
            images.append({"bufferView": bv_img, "mimeType": "image/png"})
            tex_idx = len(textures)
            textures.append({"source": img_idx})
            mat_idx = len(gltf_mats)
            gltf_mats.append(
                {
                    "name": face_name,
                    "pbrMetallicRoughness": {
                        "baseColorTexture": {"index": tex_idx},
                        "metallicFactor": 0.15,
                        "roughnessFactor": 0.38,
                    },
                    "alphaMode": "MASK",
                    "alphaCutoff": 0.45,
                }
            )
            if nz_val > 0:
                pts = [_to_gltf(x0, y0, z_val), _to_gltf(x1, y0, z_val), _to_gltf(x1, y1, z_val), _to_gltf(x0, y1, z_val)]
                uvs = [0.0, 1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0]
                idxs = [0, 1, 2, 0, 2, 3]
            else:
                pts = [_to_gltf(x0, y0, z_val), _to_gltf(x1, y0, z_val), _to_gltf(x1, y1, z_val), _to_gltf(x0, y1, z_val)]
                uvs = [0.0, 1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0]
                idxs = [0, 2, 1, 0, 3, 2]
            gn = _norm_to_gltf(0.0, 0.0, nz_val)
            pos_flat = [c for p in pts for c in p]
            nrm_flat = list(gn) * 4
            bv_p = _add_bv(array.array("f", pos_flat).tobytes(), 34962)
            bv_n = _add_bv(array.array("f", nrm_flat).tobytes(), 34962)
            bv_u = _add_bv(array.array("f", uvs).tobytes(), 34962)
            bv_i = _add_bv(array.array("H", idxs).tobytes(), 34963)
            p_min = [min(p[k] for p in pts) for k in range(3)]
            p_max = [max(p[k] for p in pts) for k in range(3)]
            acc_p = len(accessors)
            accessors.append({"bufferView": bv_p, "componentType": 5126, "count": 4, "type": "VEC3", "min": p_min, "max": p_max})
            acc_n = len(accessors)
            accessors.append({"bufferView": bv_n, "componentType": 5126, "count": 4, "type": "VEC3"})
            acc_u = len(accessors)
            accessors.append({"bufferView": bv_u, "componentType": 5126, "count": 4, "type": "VEC2"})
            acc_i = len(accessors)
            accessors.append({"bufferView": bv_i, "componentType": 5123, "count": 6, "type": "SCALAR"})
            primitives.append({"attributes": {"POSITION": acc_p, "NORMAL": acc_n, "TEXCOORD_0": acc_u}, "indices": acc_i, "material": mat_idx})

    # 2. Group MeshBatch triangles by material into glTF primitives
    mat_tris: Dict[int, List[int]] = {}
    for ti, mid in enumerate(batch.tri_mats):
        mat_tris.setdefault(mid, []).extend((batch.tris[ti * 3], batch.tris[ti * 3 + 1], batch.tris[ti * 3 + 2]))

    for mid, t_indices in mat_tris.items():
        m = batch.materials[mid]
        g_mid = len(gltf_mats)
        gltf_mats.append(
            {
                "name": m.name,
                "pbrMetallicRoughness": {
                    "baseColorFactor": [m.r, m.g, m.b, m.a],
                    "metallicFactor": m.metallic,
                    "roughnessFactor": m.roughness,
                },
                "doubleSided": True,
            }
        )
        # Compact vertex subset for this material
        remap: Dict[int, int] = {}
        pos_l: List[float] = []
        nrm_l: List[float] = []
        idx_l: List[int] = []
        mn = [1e30, 1e30, 1e30]
        mx = [-1e30, -1e30, -1e30]
        for vi in t_indices:
            ni = remap.get(vi)
            if ni is None:
                ni = len(remap)
                remap[vi] = ni
                gp = _to_gltf(batch.verts[vi * 3], batch.verts[vi * 3 + 1], batch.verts[vi * 3 + 2])
                gn = _norm_to_gltf(batch.norms[vi * 3], batch.norms[vi * 3 + 1], batch.norms[vi * 3 + 2])
                pos_l.extend(gp)
                nrm_l.extend(gn)
                for k in range(3):
                    if gp[k] < mn[k]:
                        mn[k] = gp[k]
                    if gp[k] > mx[k]:
                        mx[k] = gp[k]
            idx_l.append(ni)

        vcount = len(remap)
        bv_p = _add_bv(array.array("f", pos_l).tobytes(), 34962)
        bv_n = _add_bv(array.array("f", nrm_l).tobytes(), 34962)
        bv_i = _add_bv(array.array("I", idx_l).tobytes(), 34963)
        acc_p = len(accessors)
        accessors.append({"bufferView": bv_p, "componentType": 5126, "count": vcount, "type": "VEC3", "min": mn, "max": mx})
        acc_n = len(accessors)
        accessors.append({"bufferView": bv_n, "componentType": 5126, "count": vcount, "type": "VEC3"})
        acc_i = len(accessors)
        accessors.append({"bufferView": bv_i, "componentType": 5125, "count": len(idx_l), "type": "SCALAR"})
        primitives.append({"attributes": {"POSITION": acc_p, "NORMAL": acc_n}, "indices": acc_i, "material": g_mid})

    _pad4()
    doc: Dict[str, Any] = {
        "asset": {"version": "2.0", "generator": "gerber_renderer 2.1"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"name": "PCB_Assembly", "mesh": 0}],
        "meshes": [{"name": "PCB_Mesh", "primitives": primitives}],
        "materials": gltf_mats,
        "accessors": accessors,
        "bufferViews": buffer_views,
        "buffers": [{"byteLength": len(bin_buf)}],
    }
    if images:
        doc["images"] = images
        doc["textures"] = textures

    json_bytes = json.dumps(doc, separators=(",", ":")).encode("utf-8")
    while len(json_bytes) & 3:
        json_bytes += b" "

    total_len = 12 + 8 + len(json_bytes) + 8 + len(bin_buf)
    glb = (
        struct.pack("<III", 0x46546C67, 2, total_len)
        + struct.pack("<II", len(json_bytes), 0x4E4F534A)
        + json_bytes
        + struct.pack("<II", len(bin_buf), 0x004E4942)
        + bytes(bin_buf)
    )

    if output_path is not None:
        out_str = os.fspath(output_path)
        out_dir = os.path.dirname(out_str)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(out_str, "wb") as f:
            f.write(glb)
    return glb


def export_board_obj(
    board: Any,
    output_path: Optional[Union[str, os.PathLike]] = None,
    *,
    board_thickness: float = 1.6,
    include_components: bool = True,
    components: Optional[Sequence[Union[Component3D, Dict[str, Any]]]] = None,
    auto_populate: Union[bool, str] = "auto",
    finish: str = "enig",
) -> bytes:
    """Export the 3D PCB slab, drill barrels, and 3D components as Wavefront OBJ (+ MTL)."""
    board_bbox = board.board_bbox or (0.0, 0.0, 50.0, 50.0)
    _, _, batch, _, _ = _assemble_3d_scene(
        board,
        components=components,
        include_components=include_components,
        auto_populate=auto_populate,
        board_thickness=board_thickness,
        finish=finish,
    )
    # Include top & bottom slab quads in OBJ
    x0, y0, x1, y1 = board_bbox
    pcb_top_mat = MaterialPBR("pcb_top", 0.06, 0.30, 0.14, 1.0, 0.0, 0.32)
    batch.add_quad((x0, y0, board_thickness), (x1, y0, board_thickness), (x1, y1, board_thickness), (x0, y1, board_thickness), pcb_top_mat)
    batch.add_quad((x0, y1, 0.0), (x1, y1, 0.0), (x1, y0, 0.0), (x0, y0, 0.0), pcb_top_mat)

    mtl_name = "pcb.mtl"
    if output_path is not None:
        mtl_name = os.path.splitext(os.path.basename(os.fspath(output_path)))[0] + ".mtl"

    lines = [f"# Generated by gerber_renderer", f"mtllib {mtl_name}"]
    nv = len(batch.verts) // 3
    for i in range(nv):
        lines.append(f"v {batch.verts[i*3]:.4f} {batch.verts[i*3+1]:.4f} {batch.verts[i*3+2]:.4f}")
    for i in range(nv):
        lines.append(f"vn {batch.norms[i*3]:.4f} {batch.norms[i*3+1]:.4f} {batch.norms[i*3+2]:.4f}")

    cur_m = -1
    for ti, mid in enumerate(batch.tri_mats):
        if mid != cur_m:
            cur_m = mid
            lines.append(f"usemtl {batch.materials[mid].name}")
        a, b, c = batch.tris[ti * 3] + 1, batch.tris[ti * 3 + 1] + 1, batch.tris[ti * 3 + 2] + 1
        lines.append(f"f {a}//{a} {b}//{b} {c}//{c}")

    obj_bytes = ("\n".join(lines) + "\n").encode("utf-8")

    if output_path is not None:
        out_str = os.fspath(output_path)
        out_dir = os.path.dirname(out_str)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(out_str, "wb") as f:
            f.write(obj_bytes)
        mtl_lines = ["# Materials for gerber_renderer"]
        for m in batch.materials:
            mtl_lines.extend(
                [
                    f"newmtl {m.name}",
                    f"Kd {m.r:.4f} {m.g:.4f} {m.b:.4f}",
                    f"Ks {0.2 + 0.7 * m.metallic:.4f} {0.2 + 0.7 * m.metallic:.4f} {0.2 + 0.7 * m.metallic:.4f}",
                    f"Ns {max(4.0, (1.0 - m.roughness) * 200.0):.1f}",
                ]
            )
        mtl_path = os.path.join(out_dir, mtl_name) if out_dir else mtl_name
        with open(mtl_path, "w", encoding="utf-8") as f:
            f.write("\n".join(mtl_lines) + "\n")
    return obj_bytes
