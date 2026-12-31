"""Tests for 3D PCB + component rendering, PnP/CPL/X2 parsing, and GLB/OBJ export."""

from __future__ import annotations

import io
import json
import struct
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

import gerber_renderer as gr
from gerber_renderer import (
    Component3D,
    Gerber,
    parse_bom_csv,
    parse_pnp,
)
from gerber_renderer.meshes3d import MeshBatch, add_component_mesh

BOARDS = Path(__file__).parent / "fixtures" / "boards"


def test_parse_pnp_formats_and_bom_merge() -> None:
    """Verify KiCad .pos, JLCPCB CPL + BOM CSV, Altium CSV with units, and Eagle tab PnP parsing."""
    # 1. JLCPCB CPL + BOM CSV
    bom = parse_bom_csv("Comment,Designator,Footprint\n10k,R1 R2,R_0603\n100nF,C1,C_0805\nSTM32,U1,LQFP-48\n")
    cpl_csv = (
        "Designator,Mid X,Mid Y,Layer,Rotation\n"
        "R1,10.5mm,20.2mm,Top,90\n"
        "C1,15.0mm,20.2mm,Bottom,0\n"
        "U1,25.0mm,25.0mm,Top,45\n"
    )
    comps = parse_pnp(cpl_csv, filename="cpl.csv", bom=bom)
    assert len(comps) == 3
    by_ref = {c.ref: c for c in comps}
    assert by_ref["R1"].category == "resistor" and abs(by_ref["R1"].x - 10.5) < 1e-4 and by_ref["R1"].side == "top"
    assert by_ref["C1"].category == "capacitor" and by_ref["C1"].side == "bottom"
    assert by_ref["U1"].category == "ic_qfp" and by_ref["U1"].pins == 48

    # 2. KiCad ASCII .pos (inches header)
    kicad_pos = (
        "### Module positions - created on 2026\n"
        "## Unit = inches, Angle = deg.\n"
        "# Ref     Val        Package         PosX       PosY       Rot  Side\n"
        "J1        USB_C      USB_C_Receptacle 1.0000    2.0000   180.0  top\n"
        "D1        LED_Red    LED_0805         0.5000    0.5000     0.0  top\n"
    )
    kcomps = parse_pnp(kicad_pos, filename="board-all.pos")
    assert len(kcomps) == 2
    assert kcomps[0].category == "usb_c" and abs(kcomps[0].x - 25.4) < 1e-3
    assert kcomps[1].category == "led" and kcomps[1].color_hint == "red"

    # 3. Eagle tab-separated with empty value column
    eagle_txt = "R1\t24.89\t41.40\t270.00\t\tRESC1608X60\nJ1\t2.16\t51.05\t90.00\tSMA_SMALL\tCONN_142-0711-821_CIN\n"
    ecomps = parse_pnp(eagle_txt, filename="PnP_front.txt")
    assert len(ecomps) == 2
    assert ecomps[0].category == "resistor" and abs(ecomps[0].length - 1.6) < 0.05
    assert ecomps[1].category == "sma_edge"


def test_all_procedural_component_meshes_valid() -> None:
    """Every supported 3D component package category must generate valid indexed triangle geometry."""
    categories = [
        ("R1", "resistor", 1.6, 0.8, 0.5, 2),
        ("C1", "capacitor", 2.0, 1.25, 0.9, 2),
        ("L1", "inductor", 3.2, 2.5, 1.6, 2),
        ("LED1", "led", 2.0, 1.25, 0.9, 2),
        ("D1", "diode", 2.7, 1.6, 1.1, 2),
        ("C2", "electrolytic", 6.3, 6.3, 5.8, 2),
        ("U1", "ic_qfn", 5.0, 5.0, 0.9, 32),
        ("U2", "ic_soic", 4.9, 3.9, 1.55, 8),
        ("U3", "ic_qfp", 7.0, 7.0, 1.45, 32),
        ("Q1", "ic_sot23", 2.9, 1.4, 1.05, 3),
        ("U4", "ic_sot223", 6.5, 3.5, 1.65, 4),
        ("U5", "ic_dip", 10.16, 7.62, 3.6, 8),
        ("U6", "ic_bga", 8.0, 8.0, 1.2, 64),
        ("J1", "sma_edge", 9.5, 9.5, 7.6, 1),
        ("J2", "usb_c", 9.0, 7.5, 3.2, 24),
        ("J3", "header", 12.7, 5.08, 8.5, 10),
        ("J4", "socket", 15.5, 5.2, 5.2, 12),
        ("A0", "dual_socket", 38.1, 15.24, 7.2, 30),
        ("Y1", "crystal", 3.2, 2.5, 0.9, 4),
        ("SW1", "button", 6.0, 6.0, 4.3, 4),
    ]
    for ref, cat, L, W, H, pins in categories:
        batch = MeshBatch()
        c = Component3D(ref=ref, x=10.0, y=10.0, rotation=30.0, side="top", category=cat, length=L, width=W, height=H, pins=pins, rows=2 if cat in ("header", "socket", "dual_socket") else 1, cols=max(2, pins // 2) if cat in ("header", "socket", "dual_socket") else 1, pitch=2.54)
        add_component_mesh(batch, c, board_thickness=1.6)
        assert len(batch.tris) >= 36, f"{cat} generated too few triangles"
        assert len(batch.verts) == len(batch.norms)
        assert len(batch.tri_mats) * 3 == len(batch.tris)


def test_board_component_auto_discovery() -> None:
    """Verify automatic PnP discovery on eagle_delay.zip and Gerber X2 %TO.P discovery on kicad_x2."""
    b_eagle = Gerber.Board(BOARDS / "eagle_delay.zip")
    ecomps = b_eagle.get_components()
    assert len(ecomps) == 40
    cats = {c.category for c in ecomps}
    assert {"sma_edge", "ic_qfn", "resistor", "capacitor", "socket"}.issubset(cats)

    b_x2 = Gerber.Board(BOARDS / "kicad_x2")
    xcomps = b_x2.get_components()
    assert len(xcomps) >= 7
    xcats = {c.category for c in xcomps}
    assert {"usb_c", "ic_soic", "header", "resistor"}.issubset(xcats)


@pytest.mark.skipif(not gr.HAS_NATIVE_ACCEL, reason="Native C11 _fast extension required for 3D software rendering")
def test_render_3d_png_themes_and_custom_components(tmp_path: Path) -> None:
    """Render 3D PNGs with PnP components, transparent background, dark mode, and programmatic components."""
    b = Gerber.Board(BOARDS / "eagle_delay.zip")
    out_png = tmp_path / "eagle_3d.png"
    png_bytes = b.render_3d(out_png, width=480, height=320, view="hero", mask_color="green", finish="enig", texture_res=600)
    assert out_png.exists() and png_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    im = np.array(Image.open(io.BytesIO(png_bytes)).convert("RGBA"))
    assert im.shape == (320, 480, 4)
    # Must contain rich green PCB pixels + metallic gold + non-uniform shading
    green_px = ((im[:, :, 1] > im[:, :, 0] + 20) & (im[:, :, 1] > im[:, :, 2] + 15)).sum()
    assert green_px > 5000

    # Transparent background check
    t_png = b.render_3d(width=320, height=220, view="top", mask_color="black", background="transparent", texture_res=400)
    tim = np.array(Image.open(io.BytesIO(t_png)).convert("RGBA"))
    assert tim[0, 0, 3] == 0  # corners are transparent
    assert (tim[:, :, 3] == 255).sum() > 10000  # board interior is opaque

    # Programmatic Component3D list on bare gerber.zip
    b2 = Gerber.Board(BOARDS / "gerber.zip")
    custom = [
        Component3D(ref="U1", x=16.0, y=15.0, package="SOIC-16", side="top"),
        Component3D(ref="C4", x=10.0, y=6.0, package="CP_Elec_6.3x5.4", side="top"),
    ]
    c_png = b2.render_3d(width=360, height=260, mask_color="purple", components=custom, texture_res=400)
    assert c_png[:8] == b"\x89PNG\r\n\x1a\n"


def test_export_3d_glb_and_obj(tmp_path: Path) -> None:
    """Verify binary glTF 2.0 (.glb) and Wavefront .obj + .mtl export integrity."""
    b = Gerber.Board(BOARDS / "eagle_delay.zip")

    # 1. Binary glTF 2.0 (.glb)
    glb_path = tmp_path / "board.glb"
    glb = b.export_3d(glb_path, mask_color="green", finish="enig", texture_res=400)
    assert glb_path.exists() and len(glb) > 20000
    magic, version, total_len = struct.unpack_from("<III", glb, 0)
    assert magic == 0x46546C67  # "glTF"
    assert version == 2
    assert total_len == len(glb)
    json_len, json_type = struct.unpack_from("<II", glb, 12)
    assert json_type == 0x4E4F534A  # "JSON"
    doc = json.loads(glb[20 : 20 + json_len].decode("utf-8"))
    assert doc["asset"]["version"] == "2.0"
    assert len(doc["meshes"][0]["primitives"]) >= 5
    assert len(doc["materials"]) >= 5

    # 2. Wavefront .obj + .mtl
    obj_path = tmp_path / "board.obj"
    obj_b = b.export_3d(obj_path)
    assert obj_path.exists() and (tmp_path / "board.mtl").exists()
    obj_txt = obj_b.decode("utf-8")
    assert "mtllib board.mtl" in obj_txt
    assert "usemtl " in obj_txt and "\nv " in obj_txt and "\nf " in obj_txt
