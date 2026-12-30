"""gerber_renderer - Ultra-fast, spec-accurate RS-274X / Gerber X2/X3 & Excellon SVG/PDF renderer."""

from . import Gerber
from .excellon import parse_excellon, parse_excellon_py
from .geometry import RenderLayer
from .Gerber import Board, render_file
from .identify import identify_layer
from .parser import parse_gerber, parse_gerber_py
from .pdf import render_layer_pdf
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
    "Gerber",
    "HAS_NATIVE_ACCEL",
    "RenderLayer",
    "identify_layer",
    "parse_excellon",
    "parse_excellon_py",
    "parse_gerber",
    "parse_gerber_py",
    "render_file",
    "render_layer_pdf",
    "render_layer_svg",
    "render_layers_svg",
    "render_layers_svg_bytes",
    "render_layers_svg_file",
    "render_layers_svg_py",
]
