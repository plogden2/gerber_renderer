"""Regression tests for all GitHub issues (#1, #3, #4, #5, #6)."""

from __future__ import annotations

import io
import os
import shutil
import zipfile
from pathlib import Path

import numpy as np
import pytest
import resvg_py
from PIL import Image

from gerber_renderer import Gerber, render_file

FIXTURES = Path(__file__).parent / "fixtures"
BOARDS = FIXTURES / "boards"
DIFFICULT = FIXTURES / "difficult"


def _rasterize(svg_path: Path) -> np.ndarray:
    png = resvg_py.svg_to_bytes(svg_path=str(svg_path), dpi=96.0)
    return np.array(Image.open(io.BytesIO(png)).convert("RGBA"))


def test_issue1_empty_drill_file(tmp_path: Path) -> None:
    """Issue #1: Crash when drill file has no holes (e.g. KiCad NPTH.drl)."""
    drl = DIFFICULT / "07_drills" / "issue1_empty_npth.drl"
    assert drl.exists()
    # Combine a board with the empty drill file
    work = tmp_path / "board_empty_drl"
    work.mkdir()
    with zipfile.ZipFile(BOARDS / "gerber.zip") as zf:
        zf.extractall(work)
    shutil.copy2(drl, work / "B7S-M1-NPTH.drl")

    board = Gerber.Board(work)
    out = tmp_path / "out"
    board.render(out)
    assert (out / "top.svg").exists()
    assert (out / "bottom.svg").exists()
    # Also standalone empty drill file must not crash
    svg = render_file(drl)
    assert "<svg" in svg


def test_issue3_altium_and_kicad_identification_and_single_file(tmp_path: Path) -> None:
    """Issue #3: Identify Altium & KiCad boards cleanly AND allow single Gerber file without zipping."""
    # 1. Altium X2 board
    b_alt = Gerber.Board(BOARDS / "altium_x2", verbose=True)
    assert "top_copper" in b_alt.parsed_layers
    assert "outline" in b_alt.parsed_layers
    out_alt = tmp_path / "alt"
    b_alt.render(out_alt)
    assert (out_alt / "top.svg").exists()
    assert _rasterize(out_alt / "top.svg").shape[0] > 100

    # 2. KiCad X2 board (directory AND zipped)
    b_ki = Gerber.Board(BOARDS / "kicad_x2", verbose=True)
    assert "top_copper" in b_ki.parsed_layers
    assert "bottom_copper" in b_ki.parsed_layers
    assert "outline" in b_ki.parsed_layers
    out_ki = tmp_path / "ki"
    b_ki.render(out_ki)
    assert (out_ki / "top.svg").exists()
    assert (out_ki / "bottom.svg").exists()

    # Also test KiCad 5 zip
    b_grbl = Gerber.Board(BOARDS / "kicad_grbl.zip")
    out_grbl = tmp_path / "grbl"
    b_grbl.render(out_grbl)
    assert (out_grbl / "top.svg").exists()
    assert (out_grbl / "bottom.svg").exists()

    # 3. Single Gerber file without zipping
    single_file = BOARDS / "issue4_easyeda" / "Gerber_TopSilkscreenLayer.GTO"
    b_single = Gerber.Board(single_file)
    out_single = tmp_path / "single"
    b_single.render(out_single)
    assert (out_single / "top.svg").exists()
    im = _rasterize(out_single / "top.svg")
    assert im.shape[0] > 100

    # And direct single-file helper
    svg_out = tmp_path / "direct.svg"
    svg_str = render_file(single_file, svg_out)
    assert svg_out.exists()
    assert "<svg" in svg_str


def test_issue4_easyeda_layer_alignment(tmp_path: Path) -> None:
    """Issue #4: EasyEDA GKO + GTO must align with zero offset."""
    board = Gerber.Board(BOARDS / "issue4_easyeda", max_height=500)
    assert "outline" in board.parsed_layers
    assert "top_silk" in board.parsed_layers

    outline_bb = board.parsed_layers["outline"].bbox
    silk_bb = board.parsed_layers["top_silk"].bbox
    assert outline_bb is not None and silk_bb is not None
    # Silkscreen must lie inside (or tightly aligned within 2mm of) the board outline!
    assert silk_bb[0] >= outline_bb[0] - 2.0
    assert silk_bb[1] >= outline_bb[1] - 2.0
    assert silk_bb[2] <= outline_bb[2] + 2.0
    assert silk_bb[3] <= outline_bb[3] + 2.0

    # Verify board dimensions (~75.5mm x 54.8mm)
    dims = board.get_dimensions()
    assert isinstance(dims, list)
    assert 74.0 < dims[0] < 77.0
    assert 53.0 < dims[1] < 56.0

    out = tmp_path / "easyeda_out"
    board.render(out)
    im = _rasterize(out / "top.svg")
    # Verify both outline (green) and silkscreen (white) pixels are present inside the board canvas
    white_px = ((im[:, :, 0] > 200) & (im[:, :, 1] > 200) & (im[:, :, 2] > 200)).sum()
    assert white_px > 5000


def test_issue5_ds_store_and_macosx_junk_skipped(tmp_path: Path) -> None:
    """Issue #5: Binary .DS_Store, Thumbs.db, and __MACOSX/ must not crash Board loading."""
    work = tmp_path / "gerber_folder"
    shutil.copytree(BOARDS / "issue4_easyeda", work)
    # Plant macOS and Windows metadata junk
    (work / ".DS_Store").write_bytes(b"\x00\x00\x00\x01Bud1\x00\x00\x10\x00binaryjunk")
    (work / "Thumbs.db").write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1binary")
    macosx = work / "__MACOSX"
    macosx.mkdir()
    (macosx / "._Gerber_BoardOutlineLayer.GKO").write_bytes(b"\x00\x05\x16\x07macresource")

    # Test directory mode
    board = Gerber.Board(work)
    out = tmp_path / "out_dir"
    board.render(out)
    assert (out / "top.svg").exists()

    # Test zip archive containing .DS_Store & __MACOSX
    zpath = tmp_path / "with_junk.zip"
    with zipfile.ZipFile(zpath, "w") as zf:
        for p in work.rglob("*"):
            if p.is_file():
                zf.write(p, p.relative_to(work))

    board_zip = Gerber.Board(zpath)
    out_zip = tmp_path / "out_zip"
    board_zip.render(out_zip)
    assert (out_zip / "top.svg").exists()


def test_issue6_fixtures_present_and_renderable(tmp_path: Path) -> None:
    """Issue #6: Repository includes documented test files and example boards."""
    manifest = FIXTURES / "MANIFEST.md"
    assert manifest.exists()
    for board_zip in ["gerber.zip", "kicad_grbl.zip", "eagle_delay.zip", "nested_h.zip"]:
        bp = BOARDS / board_zip
        assert bp.exists()
        b = Gerber.Board(bp)
        out = tmp_path / bp.stem
        b.render(out)
        assert (out / "top.svg").exists()


def test_backwards_compatible_api_and_pdf(tmp_path: Path) -> None:
    """Verify render_copper, render_pdf (float & tuple scale_compensation), drc, get_dimensions."""
    b = Gerber.Board(BOARDS / "gerber.zip", max_height=400, verbose=False)
    dims = b.get_dimensions()
    assert isinstance(dims, list) and len(dims) == 2
    assert dims[0] > 10.0 and dims[1] > 10.0

    # render with DRC
    out_drc = tmp_path / "drc"
    b.render(out_drc, drc=True, silk=True, board_color="darkgreen", copper_color="green")
    assert hasattr(b, "trace_width_error")
    assert hasattr(b, "drill_diameter_too_small")

    # render_copper
    out_cu = tmp_path / "cu"
    b.render_copper(out_cu)
    assert (out_cu / "top.svg").exists()
    assert (out_cu / "bottom.svg").exists()

    # render_pdf with float scale_compensation (previously crashed with TypeError!)
    out_pdf = tmp_path / "pdf"
    p1 = b.render_pdf(out_pdf, layer="top_copper", color="white", scale_compensation=0.0, full_page=True)
    p2 = b.render_pdf(out_pdf, layer="bottom_copper", color="black", scale_compensation=(0.05, -0.02), mirrored=True, offset=(10, 5))
    assert os.path.getsize(p1) > 500
    assert os.path.getsize(p2) > 500
