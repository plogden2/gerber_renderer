"""Parity and performance tests verifying the native C11 `_fast` engine matches pure Python."""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

import numpy as np
import pytest
import resvg_py
from PIL import Image

import gerber_renderer as gr
from gerber_renderer import (
    Gerber,
    parse_excellon,
    parse_excellon_py,
    parse_gerber,
    parse_gerber_py,
    render_layers_svg,
    render_layers_svg_bytes,
    render_layers_svg_file,
    render_layers_svg_py,
)
from gerber_renderer.identify import is_excellon_content

FIXTURES = Path(__file__).parent / "fixtures"
DIFFICULT = FIXTURES / "difficult"
BOARDS = FIXTURES / "boards"


def _raster_mask(svg: str, width: int = 256) -> np.ndarray:
    png = resvg_py.svg_to_bytes(svg, width=width, dpi=96.0)
    return np.array(Image.open(io.BytesIO(png)).convert("L")) < 200


@pytest.mark.skipif(not gr.HAS_NATIVE_ACCEL, reason="Native C11 _fast extension not built")
def test_native_and_python_full_corpus_parity() -> None:
    """Every curated difficult Gerber & Excellon fixture must be pixel-identical (IoU >= 0.999) in C11 vs Python."""
    files = sorted(
        p
        for p in DIFFICULT.rglob("*")
        if p.is_file() and p.suffix.lower() not in {".md", ".png", ".svg", ".json"}
    )
    assert len(files) >= 190

    for path in files:
        raw = path.read_bytes()
        head = raw[:8192].decode("latin1", errors="replace")
        is_drill = path.parent.name == "07_drills" or is_excellon_content(head)

        if is_drill:
            py_layer = parse_excellon_py(raw)
            c_layer = parse_excellon(raw, use_fast=True)
        else:
            py_layer = parse_gerber_py(raw, base_dir=str(path.parent))
            c_layer = parse_gerber(raw, base_dir=str(path.parent), use_fast=True)

        assert c_layer.op_count == py_layer.op_count, f"op_count mismatch on {path.name}"
        if py_layer.bbox is not None:
            assert c_layer.bbox is not None, f"missing bbox on {path.name}"
            for a, b in zip(c_layer.bbox, py_layer.bbox):
                assert abs(a - b) < 1e-4, f"bbox mismatch on {path.name}: {c_layer.bbox} vs {py_layer.bbox}"

        py_svg = render_layers_svg_py([(py_layer, "#000000", 1.0)], background="#ffffff", margin_mm=0.5)
        c_svg = render_layers_svg([(c_layer, "#000000", 1.0)], background="#ffffff", margin_mm=0.5)

        if py_svg != c_svg:
            pm = _raster_mask(py_svg)
            cm = _raster_mask(c_svg)
            assert pm.shape == cm.shape, f"shape mismatch on {path.name}"
            inter = int(np.logical_and(pm, cm).sum())
            union = int(np.logical_or(pm, cm).sum())
            iou = 1.0 if union == 0 else inter / union
            assert iou >= 0.999, f"pixel mismatch on {path.name}: IoU={iou:.5f}"


@pytest.mark.skipif(not gr.HAS_NATIVE_ACCEL, reason="Native C11 _fast extension not built")
def test_native_bytes_and_direct_file_apis(tmp_path: Path) -> None:
    """render_layers_svg, render_layers_svg_bytes, and render_layers_svg_file produce identical bytes."""
    sample = DIFFICULT / "03_regions" / "ucamco_2_11_2.grb"
    layer = parse_gerber(sample.read_bytes())

    svg_str = render_layers_svg([(layer, "#112233", 0.9)], background="#ffffff", margin_mm=1.0)
    svg_bytes = render_layers_svg_bytes([(layer, "#112233", 0.9)], background="#ffffff", margin_mm=1.0)
    out_file = tmp_path / "direct.svg"
    nbytes = render_layers_svg_file([(layer, "#112233", 0.9)], str(out_file), background="#ffffff", margin_mm=1.0)

    assert svg_bytes == svg_str.encode("utf-8")
    assert nbytes == len(svg_bytes)
    assert out_file.read_bytes() == svg_bytes

    # Lazy Python introspection properties must also match pure Python
    py_layer = parse_gerber_py(sample.read_bytes())
    assert len(layer.ops) == len(py_layer.ops)
    assert layer.attributes == py_layer.attributes
    assert layer.unit == py_layer.unit
    assert layer.has_clear == py_layer.has_clear


def test_pure_python_fallback_end_to_end(tmp_path: Path) -> None:
    """Pure-Python parser and renderer work cleanly even without native acceleration."""
    with zipfile.ZipFile(BOARDS / "gerber.zip") as zf:
        for name in zf.namelist():
            if name.lower().endswith(".gtl"):
                raw = zf.read(name)
                break
    layer = parse_gerber(raw, use_fast=False)
    assert isinstance(layer, gr.RenderLayer)
    assert layer.op_count > 0
    svg = render_layers_svg([(layer, "green", 1.0)], background="darkgreen")
    assert "<svg" in svg and "</svg>" in svg
    out = tmp_path / "fallback.svg"
    render_layers_svg_file([(layer, "green", 1.0)], str(out), background="darkgreen")
    assert out.read_text(encoding="utf-8") == svg


def test_board_lazy_files_property_backwards_compat() -> None:
    """Board.files and Board.get_files() lazily return decoded str dicts without breaking legacy callers."""
    b = Gerber.Board(BOARDS / "gerber.zip")
    files = b.get_files()
    assert isinstance(files, dict)
    assert isinstance(files["top_copper"], str) and len(files["top_copper"]) > 100
    assert isinstance(files["outline"], str) and len(files["outline"]) > 50
    assert files is b.files
