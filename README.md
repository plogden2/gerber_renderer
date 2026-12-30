# Gerber Renderer

Ultra-fast, Ucamco-spec-accurate Python + native C11 library for rendering **RS-274X / Gerber X2 / Gerber X3** and **Excellon NC Drill** PCB files to **SVG** and 1:1 physical-scale **PDF**.

## Highlights

- **Full Ucamco Gerber & Excellon Specification Coverage**:
  - Standard apertures (`C`, `R`, `O`, `P`) with circular and rectangular transparent holes (`fill-rule="evenodd"`).
  - Full `%AM` aperture macro expression engine (`+`, `-`, `x`/`X`, `/`, unary ops, parentheses, `$n=expr`) and all primitives (`0`, `1`, `2`, `4`, `5`, `6` Moiré, `7` analytic 4-sector Thermal, `20`, `21`, `22`), including isolated `exposure=0` masking.
  - Exact `G74` single-quadrant and `G75` multi-quadrant circular arcs (including full 360° circles), `G36`/`G37` regions (cut-in holes and multi-contour unions), rectangular & obround stroke Minkowski hulls.
  - Polarity & object transforms (`%LPD`/`%LPC`, `%LM`, `%LR`, `%LS`), nested `%AB` block apertures with polarity inversion, `%SR` step-and-repeat, and legacy transforms (`%IPNEG`, `%IR`, `%MI`, `%OF`, `%IO`, `%SF`, `%AS`, `%IJ`, `%RO`, `%KO`, `%IF`).
  - Complete Excellon drill parser (`METRIC`/`INCH`/`M71`/`M72`, `LZ`/`TZ` + automatic leading-zero detection, `G85`/`G87` slots, `G32`/`G33` circles, `G00`/`G01`/`G02`/`G03`/`G05`/`M15`/`M16`/`M17` routing, `R` and `M25`/`M01`/`M02`/`M08` repeats, `M70`/`M80`/`M90` transforms, and `reference_bbox` format disambiguation).
- **Multi-EDA Layer Identification**: Automatically recognizes Gerber X2 `%TF.FileFunction` attributes and naming conventions from KiCad, Altium Designer, Eagle, Fusion 360, EasyEDA, Cadence Allegro/OrCAD, Siemens/Xpedition, PADS, P-CAD, DipTrace, Target3001, FAB-3000, Fritzing, gEDA/pcb-rnd, Upverter, and Zuken — while cleanly ignoring `.DS_Store`, `Thumbs.db`, `__MACOSX/`, and non-CAM files.
- **Native C11 Speed with Zero-Friction Pure-Python Fallback**:
  - Includes an optional zero-dependency C11 extension (`gerber_renderer._fast`) using SWAR 8-digit integer parsing, compact 16-byte linear polygon storage, inline bounding-box tracking, LUT fixed-point SVG formatting, direct-to-file emission, and GIL-released multi-core parallelism across ZIP inflation, layer parsing, and dual-side rendering.
  - Falls back automatically to a 100% pixel-identical pure-Python backend if built without a C compiler.

## Performance Benchmarks

Measured on Windows x86-64 (Python 3.13) comparing parse + SVG generation:

### Single-File Parse + SVG (End-to-End)

| File | Size | `pygerber` 2.4.3 (parse only) | `gerbonara` 1.6.3 | `gerber_renderer` v2.0 (Pure Python) | `gerber_renderer` v2.0 (Native C11) | Throughput (C11) |
|---|---:|---:|---:|---:|---:|---:|
| `pp_F_Cu` (KiCad copper) | 0.30 MB | 3,893.0 ms | 238.0 ms | 75.1 ms | **0.72 ms** | **412 MB/s** |
| `A64_In4_Cu` (6-layer Olimex) | 1.19 MB | — | 942.6 ms | 301.1 ms | **3.59 ms** | **331 MB/s** |
| `panel_gtl` (production panel copper) | 1.87 MB | — | 1,010.9 ms | 429.1 ms | **5.00 ms** | **375 MB/s** |
| `panel_gto` (25,379 regions / 558k verts) | 15.46 MB | — | *error* | 2,298.4 ms | **20.51 ms** | **754 MB/s** |

### Full Multi-Layer PCB Board (`.zip` → `top.svg` + `bottom.svg` on disk)

| Board | Original `gerber_renderer` v0.1.4 | `gerber_renderer` v2.0 (Native C11) | Speedup |
|---|---:|---:|---:|
| `gerber.zip` | 29.8 ms | **1.59 ms** | **19×** |
| `kicad_grbl.zip` | 87.0 ms | **1.78 ms** | **49×** |
| `pp.zip` | 448.5 ms | **4.85 ms** | **92×** |
| `panel.zip` (23.2 MB uncompressed) | > 25,000 ms (timeout) | **58.3 ms** (37.1 ms unzipped) | **> 430×** |

## Installation

Requires Python 3.8+. A C compiler is optional (automatically compiles the `_fast` C11 accelerator when present; falls back to pure Python otherwise).

```bash
pip install gerber-renderer
```

Or install from source:

```bash
pip install .
```

To force pure-Python installation without compiling the C extension:

```bash
GERBER_RENDERER_PURE_PYTHON=1 pip install .
```

## Usage

### Render a Full PCB Board (ZIP, Directory, File List, or Single File)

```python
from gerber_renderer import Gerber

# Accepts a .zip archive, a folder of Gerbers, a list of paths, or a single Gerber/Excellon file
board = Gerber.Board("./tests/fixtures/boards/gerber.zip", max_height=500, verbose=True)

# Render top.svg and bottom.svg
board.render("./output")

# Render copper-only top.svg and bottom.svg
board.render_copper("./output_copper")

# Render a 1:1 physical-scale vector PDF (e.g. for toner transfer / UV exposure)
board.render_pdf(
    "./output_pdf",
    layer="top_copper",
    color="white",
    scale_compensation=0.0,  # float or (x_comp, y_comp) tuple
    full_page=True,
    mirrored=True,
    offset=(0, 0),
)

print("Board size (mm):", board.get_dimensions())
```

### Render a Single Gerber or Excellon File Directly

```python
from gerber_renderer import render_file

svg_string = render_file(
    "./tests/fixtures/boards/issue4_easyeda/Gerber_TopSilkscreenLayer.GTO",
    output_path="./output/silk.svg",
    color="black",
    background="white",
    max_height=600,
)
```

### Low-Level Parsing & Compositing API

```python
from gerber_renderer import (
    HAS_NATIVE_ACCEL,
    parse_excellon,
    parse_gerber,
    render_layers_svg,
    render_layers_svg_bytes,
    render_layers_svg_file,
)

copper = parse_gerber(open("board-F_Cu.gbr", "rb").read())
drill = parse_excellon(open("board.drl", "rb").read(), reference_bbox=copper.bbox)

# Return SVG as str, UTF-8 bytes, or write directly to disk (GIL-released)
svg = render_layers_svg([(copper, "#2e7d32", 1.0), (drill, "#000000", 1.0)], background="#ffffff")
render_layers_svg_file([(copper, "#2e7d32", 1.0), (drill, "#000000", 1.0)], "out.svg")
```

## Testing

The repository includes 210 automated tests covering GitHub issue regressions (`#1`, `#3`, `#4`, `#5`, `#6`), a curated 229-file difficult Gerber & Excellon test corpus (`tests/fixtures/`), pixel-level specification assertions, and C11-vs-Python parity verification:

```bash
pip install -e ".[dev]"
pytest
```
