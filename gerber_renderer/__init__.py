"""gerber_renderer - Ultra-fast, spec-accurate RS-274X / Gerber X2/X3 & Excellon 2D SVG/PDF and 3D PBR renderer."""

from . import Gerber
from .components import (
    Component3D,
    extract_x2_components,
    infer_components_from_layers,
    parse_bom_csv,
    parse_pnp,
)
from .excellon import parse_excellon, parse_excellon_py
from .geometry import RenderLayer
from .Gerber import Board, render_file
from .identify import identify_layer
from .parser import parse_gerber, parse_gerber_py
from .pdf import render_layer_pdf
from .render3d import export_board_glb, export_board_obj, render_board_3d
from .svg import (
    render_layer_svg,
    render_layers_svg,
    render_layers_svg_bytes,
    render_layers_svg_file,
    render_layers_svg_py,
)

try:
    from . import _fast as _native

    HAS_NATIVE_ACCEL = True
except ImportError:
    _native = None
    HAS_NATIVE_ACCEL = False

__all__ = [
    "Board",
    "Component3D",
    "Gerber",
    "HAS_NATIVE_ACCEL",
    "RenderLayer",
    "export_board_glb",
    "export_board_obj",
    "extract_x2_components",
    "identify_layer",
    "infer_components_from_layers",
    "parse_bom_csv",
    "parse_excellon",
    "parse_excellon_py",
    "parse_gerber",
    "parse_gerber_py",
    "parse_pnp",
    "render_board_3d",
    "render_file",
    "render_layer_pdf",
    "render_layer_svg",
    "render_layers_svg",
    "render_layers_svg_bytes",
    "render_layers_svg_file",
    "render_layers_svg_py",
]
