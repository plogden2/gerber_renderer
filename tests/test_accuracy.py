"""Comprehensive Gerber RS-274X / X2 / X3 and Excellon accuracy verification suite."""

from __future__ import annotations

import io
import os
from pathlib import Path

import numpy as np
import pytest
import resvg_py
from PIL import Image

from gerber_renderer import parse_excellon, parse_gerber, render_layer_svg
from gerber_renderer.identify import is_excellon_content

DIFFICULT_DIR = Path(__file__).parent / "fixtures" / "difficult"


def _raster_alpha(svg: str) -> np.ndarray:
    png = resvg_py.svg_to_bytes(svg_string=svg, dpi=96.0)
    im = np.array(Image.open(io.BytesIO(png)).convert("RGBA"))
    return im[:, :, 3] > 32


def _collect_difficult_files() -> list[tuple[str, Path]]:
    items = []
    for p in sorted(DIFFICULT_DIR.rglob("*")):
        if p.is_file() and p.name != "include-file-1.gbx":
            items.append((str(p.relative_to(DIFFICULT_DIR)), p))
    return items


@pytest.mark.parametrize("rel,path", _collect_difficult_files())
def test_all_curated_difficult_files_render_cleanly(rel: str, path: Path) -> None:
    """Every single curated difficult Gerber/Excellon file parses & renders valid SVG."""
    src = path.read_text(encoding="latin1")
    is_exc = path.suffix.lower() in (".drl", ".exc", ".xln") or is_excellon_content(src)
    layer = parse_excellon(src) if is_exc else parse_gerber(src, base_dir=str(path.parent))
    svg = render_layer_svg(layer, color="black", background="white", max_height=256, margin_mm=0.05)
    assert svg.startswith("<?xml") and "</svg>" in svg
    png = resvg_py.svg_to_bytes(svg_string=svg, dpi=96.0)
    assert len(png) > 80


def test_transparent_aperture_hole_preserves_underlying_copper() -> None:
    """Ucamco spec: aperture holes are transparent and MUST NOT clear underlying copper."""
    gbr = """
    %FSLAX24Y24*%
    %MOMM*%
    %ADD10R,10X10*%
    %ADD11C,6X4*%
    %LPD*%
    D10*
    X0Y0D03*
    D11*
    X0Y0D03*
    M02*
    """
    layer = parse_gerber(gbr)
    svg = render_layer_svg(layer, color="black", background=None, max_height=200)
    mask = _raster_alpha(svg)
    cy, cx = mask.shape[0] // 2, mask.shape[1] // 2
    # Center pixel inside the hole of D11 MUST still be solid because D10 is underneath!
    assert mask[cy, cx]


def test_lpc_flashing_holed_macro_leaves_island() -> None:
    """Ucamco spec / gerbv issue 491: LPC flash of macro with exposure=0 hole leaves inner island."""
    gbr = """
    %FSLAX26Y26*%
    %MOIN*%
    %AMHOLED*
    21,1,0.6,0.6,0,0,0*
    21,0,0.2,0.2,0,0,0*
    %
    %ADD10R,2X2*%
    %ADD11HOLED*%
    %LPD*%
    D10*
    X0Y0D03*
    %LPC*%
    D11*
    X0Y0D03*
    M02*
    """
    layer = parse_gerber(gbr)
    svg = render_layer_svg(layer, color="black", background=None, max_height=200)
    mask = _raster_alpha(svg)
    h, w = mask.shape
    # Outer plate corner solid
    assert mask[10, 10]
    # Ring notch at radius ~0.2in (offset 20px from center on 200px = 2.0in canvas) MUST be clear!
    assert not mask[h // 2, w // 2 + 20]
    # Center island (radius < 0.1in) MUST remain solid!
    assert mask[h // 2, w // 2]


def test_region_cutin_hole_vs_overlapping_contour_union() -> None:
    """Single contour cut-in creates a hole; separate contours in G36/G37 take their union."""
    # 1. Single contour with cut-in hole (opposite winding)
    cutin = """
    %FSLAX24Y24*%
    %MOMM*%
    %LPD*%
    G36*
    X0Y0D02*
    X100000Y0D01*
    X100000Y100000D01*
    X0Y100000D01*
    X0Y0D01*
    X30000Y30000D01*
    X30000Y70000D01*
    X70000Y70000D01*
    X70000Y30000D01*
    X30000Y30000D01*
    X0Y0D01*
    G37*
    M02*
    """
    m_cut = _raster_alpha(render_layer_svg(parse_gerber(cutin), color="black", background=None, max_height=200))
    assert m_cut[20, 20]  # outer frame filled
    assert not m_cut[100, 100]  # inner cut-in hole empty!

    # 2. Two separate overlapping contours with opposite windings -> UNION (center stays filled!)
    overlap = """
    %FSLAX24Y24*%
    %MOMM*%
    %LPD*%
    G36*
    X0Y0D02*
    X100000Y0D01*
    X100000Y100000D01*
    X0Y100000D01*
    X0Y0D01*
    X30000Y30000D02*
    X30000Y70000D01*
    X70000Y70000D01*
    X70000Y30000D01*
    X30000Y30000D01*
    G37*
    M02*
    """
    m_ov = _raster_alpha(render_layer_svg(parse_gerber(overlap), color="black", background=None, max_height=200))
    assert m_ov[20, 20]
    assert m_ov[100, 100]  # separate contour MUST union, NOT cut hole!


def test_trailing_zero_omission_and_incremental_and_modal_d() -> None:
    """Legacy %FST trailing zero omission, %FSI / G91 incremental, and modal D01/D03."""
    # %FSTAX24Y24*%: "1" -> "100000" -> 10.0 mm; "-1" -> -10.0 mm
    gbr_tz = """
    %FSTAX24Y24*%
    %MOMM*%
    %ADD10C,1.0*%
    D10*
    X-1Y-1D02*
    X1Y-1D01*
    X1Y1*
    X-1Y1*
    X-1Y-1*
    M02*
    """
    lyr = parse_gerber(gbr_tz)
    assert lyr.bbox is not None
    assert abs(lyr.bbox[0] - (-10.5)) < 1e-4
    assert abs(lyr.bbox[2] - 10.5) < 1e-4
    assert abs(lyr.bbox[1] - (-10.5)) < 1e-4
    assert abs(lyr.bbox[3] - 10.5) < 1e-4

    # Incremental G91
    gbr_inc = """
    %FSLAX24Y24*%
    %MOMM*%
    G91*
    %ADD10C,1.0*%
    D10*
    X0Y0D02*
    X50000Y0D01*
    X0Y50000D01*
    M02*
    """
    lyr_inc = parse_gerber(gbr_inc)
    assert lyr_inc.bbox is not None
    assert abs(lyr_inc.bbox[0] - (-0.5)) < 1e-4
    assert abs(lyr_inc.bbox[2] - 5.5) < 1e-4
    assert abs(lyr_inc.bbox[3] - 5.5) < 1e-4


def test_block_aperture_lpc_polarity_inversion() -> None:
    """Ucamco 4.11.2: Flashing an %AB block under %LPC inverts internal dark/clear polarities."""
    gbr = """
    %FSLAX24Y24*%
    %MOMM*%
    %ADD10R,10X10*%
    %ADD11R,6X6*%
    %ADD12R,2X2*%
    %ABD20*%
      %LPD*%
      D11*
      X0Y0D03*
      %LPC*%
      D12*
      X0Y0D03*
    %AB*%
    %LPD*%
    D10*
    X0Y0D03*
    %LPC*%
    D20*
    X0Y0D03*
    M02*
    """
    lyr = parse_gerber(gbr)
    mask = _raster_alpha(render_layer_svg(lyr, color="black", background=None, max_height=200))
    h, w = mask.shape
    assert mask[10, 10]  # outer 10x10 solid
    assert not mask[h // 2, w // 2 + 40]  # 6x6 dark inside block became CLEAR
    assert mask[h // 2, w // 2]  # 2x2 clear inside block became DARK


def test_negative_coordinates_not_folded() -> None:
    """Negative Gerber coordinates must never be abs()-folded onto positive coordinates."""
    gbr = """
    %FSLAX24Y24*%
    %MOMM*%
    %ADD10C,2.0*%
    D10*
    X-100000Y-100000D03*
    X100000Y100000D03*
    M02*
    """
    lyr = parse_gerber(gbr)
    assert lyr.bbox is not None
    assert abs(lyr.bbox[0] - (-11.0)) < 1e-4
    assert abs(lyr.bbox[1] - (-11.0)) < 1e-4
    assert abs(lyr.bbox[2] - 11.0) < 1e-4
    assert abs(lyr.bbox[3] - 11.0) < 1e-4


def test_full_circle_g75_arc_and_bbox() -> None:
    """Multi-quadrant G75 full 360-degree circle renders complete circle with exact bbox."""
    gbr = """
    %FSLAX24Y24*%
    %MOMM*%
    %ADD10C,1.0*%
    D10*
    G75*
    X100000Y0D02*
    G03*
    X100000Y0I-100000J0D01*
    M02*
    """
    lyr = parse_gerber(gbr)
    assert lyr.bbox is not None
    # Circle centered at (0,0) with R=10mm, stroke 1mm -> [-10.5, 10.5]
    assert abs(lyr.bbox[0] - (-10.5)) < 1e-4
    assert abs(lyr.bbox[1] - (-10.5)) < 1e-4
    assert abs(lyr.bbox[2] - 10.5) < 1e-4
    assert abs(lyr.bbox[3] - 10.5) < 1e-4
    mask = _raster_alpha(render_layer_svg(lyr, color="black", background=None, max_height=200))
    h, w = mask.shape
    # All 4 cardinal points on circle solid, center hollow!
    assert mask[h // 2, 5]
    assert mask[h // 2, w - 6]
    assert mask[5, w // 2]
    assert mask[h - 6, w // 2]
    assert not mask[h // 2, w // 2]
