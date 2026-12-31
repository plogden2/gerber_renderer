# Gerber Renderer

Ultra-fast, Ucamco-spec-accurate Python + native C11 library for rendering **RS-274X / Gerber X2 / Gerber X3** and **Excellon NC Drill** PCB files to **2D SVG**, **1:1 physical-scale PDF**, **photorealistic 3D PBR renders (with 3D components)**, and **glTF 2.0 (`.glb`) / OBJ** 3D models.

## Output Examples

### 3D Rendering with Components

<table>
  <tr>
    <td align="center">
      <img src="./docs/images/3d_eagle_delay_green.png" alt="3D RF Delay Line PCB - Emerald Green ENIG" width="440"/><br/>
      <sub><b>40-Component RF Delay Line (Emerald Green + ENIG Gold)</b><br/>Auto-loaded from PnP: 5× Gold SMA RF connectors, 4× QFN-32, 4× WSON-8, 2×6 Socket, 26× 0603 R/C</sub>
    </td>
    <td align="center">
      <img src="./docs/images/3d_eagle_delay_black.png" alt="3D RF Delay Line PCB - Matte Black Dark Studio" width="440"/><br/>
      <sub><b>Low-Angle Dark Studio (Matte Black + ENIG Gold)</b><br/>Cook-Torrance GGX PBR shading, 2×2 SSAA, raised copper trace bump relief</sub>
    </td>
  </tr>
  <tr>
    <td align="center">
      <img src="./docs/images/3d_kicad_x2_purple.png" alt="3D KiCad X2 PCB - OSH Park Purple" width="440"/><br/>
      <sub><b>KiCad Gerber X2 Auto-Populated (Purple + ENIG Gold)</b><br/>USB-C, SOIC-8, EMI choke, inductors, resistors &amp; 2×5 pin header extracted directly from <code>%TO.P</code></sub>
    </td>
    <td align="center">
      <img src="./docs/images/3d_kicad_grbl_blue.png" alt="3D KiCad GRBL Carrier - Cobalt Blue" width="440"/><br/>
      <sub><b>Arduino Carrier Board (Cobalt Blue + ENIG Gold)</b><br/>Dual-rail 1×15 female socket strips &amp; 25-pin connector</sub>
    </td>
  </tr>
</table>

### 3D Bare PCB & 2D Vector SVG Output

<table>
  <tr>
    <td align="center">
      <img src="./docs/images/3d_gerber_classic_green.png" alt="3D Bare PCB - HASL Silver Finish" width="320"/><br/>
      <sub><b>3D Bare PCB (Green + HASL Silver)</b><br/>3D plated drill barrels, bevelled FR-4 edges, copper relief</sub>
    </td>
    <td align="center">
      <img src="./docs/images/2d_eagle_delay_top.png" alt="2D SVG Top Render" width="280"/><br/>
      <sub><b>2D Vector SVG — Top Side</b></sub>
    </td>
    <td align="center">
      <img src="./docs/images/2d_eagle_delay_bottom.png" alt="2D SVG Bottom Render" width="280"/><br/>
      <sub><b>2D Vector SVG — Bottom Side</b></sub>
    </td>
  </tr>
</table>

## Highlights

- **Zero-Dependency Native C11 3D PBR Renderer & Exporter**:
  - Built-in Cook-Torrance GGX PBR software rasterizer with 2×2 SSAA, 3-point + softbox environment reflections, per-pixel copper-trace normal bump mapping, soft component contact AO shadows, beveled FR-4 board edges, and true 3D cut-out plated/non-plated drill barrels — **no Blender, OpenGL, or GPU required**.
  - **Automatic Component Placement**: Reads KiCad `.pos` (ASCII & CSV), JLCPCB/EasyEDA CPL + BOM CSVs, Altium PnP, Eagle `.mnt`/`.mnb`/`PnP_*.txt`, and Gerber X2 `%TO.P` / `%TO.C` attributes automatically — plus optional paste/drill auto-inference (`auto_populate=True`) and programmatic `Component3D` lists or custom `.stl`/`.obj` meshes.
  - **20+ Parametric 3D Component Packages**: SMD resistors & MLCC capacitors (`0201`–`2512`), shielded inductors, LEDs, diodes, aluminum electrolytic cans, QFN/DFN/WSON, SOIC/TSSOP/MSOP, QFP/LQFP/TQFP, SOT-23/SOT-223/DPAK, DIP, BGA, edge-launch gold SMA RF connectors, USB-C receptacles, male pin headers, female/dual-rail sockets, crystals, and tactile pushbuttons.
  - **3D Model Export**: Export self-contained Binary glTF 2.0 (`.glb` with embedded PBR textures) or Wavefront `.obj` + `.mtl`.
- **Full Ucamco Gerber & Excellon Specification Coverage**:
  - Standard apertures (`C`, `R`, `O`, `P`) with circular and rectangular transparent holes (`fill-rule="evenodd"`).
  - Full `%AM` aperture macro expression engine (`+`, `-`, `x`/`X`, `/`, unary ops, parentheses, `$n=expr`) and all primitives (`0`, `1`, `2`, `4`, `5`, `6` Moiré, `7` analytic 4-sector Thermal, `20`, `21`, `22`), including isolated `exposure=0` masking.
  - Exact `G74` single-quadrant and `G75` multi-quadrant circular arcs (including full 360° circles), `G36`/`G37` regions (cut-in holes and multi-contour unions), rectangular & obround stroke Minkowski hulls.
  - Polarity & object transforms (`%LPD`/`%LPC`, `%LM`, `%LR`, `%LS`), nested `%AB` block apertures with polarity inversion, `%SR` step-and-repeat, and legacy transforms (`%IPNEG`, `%IR`, `%MI`, `%OF`, `%IO`, `%SF`, `%AS`, `%IJ`, `%RO`, `%KO`, `%IF`).
  - Complete Excellon drill parser (`METRIC`/`INCH`/`M71`/`M72`, `LZ`/`TZ` + automatic leading-zero detection, `G85`/`G87` slots, `G32`/`G33` circles, `G00`–`G05`/`M15`–`M17` routing, `R` & `M25`/`M01`/`M02`/`M08` repeats, `M70`/`M80`/`M90`, and `reference_bbox` format disambiguation).
- **Multi-EDA Layer Identification**: Automatically recognizes Gerber X2 `%TF.FileFunction` attributes and naming conventions from KiCad, Altium Designer, Eagle, Fusion 360, EasyEDA, Cadence Allegro/OrCAD, Siemens/Xpedition, PADS, P-CAD, DipTrace, Target3001, FAB-3000, Fritzing, gEDA/pcb-rnd, Upverter, and Zuken — cleanly skipping `.DS_Store`, `Thumbs.db`, `__MACOSX/`, and non-CAM files.
- **Extreme Speed with Pure-Python Fallback**:
  - Native C11 extension (`gerber_renderer._fast`) with SWAR 8-digit integer parsing, compact 16-byte linear polygon arenas, inline bounding-box tracking, LUT fixed-point SVG formatting, direct-to-file emission, and GIL-released multi-core parallelism across ZIP inflation, layer parsing, 2D dual-side rendering, and 3D scanline bands.

## Performance Benchmarks

Measured on Windows x86-64 (Python 3.13):

### Single-File 2D Parse + SVG (End-to-End)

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

### 3D PBR Rendering with Components (1280×800, 2×2 SSAA)

| Board | Components | Total Time (load + rasterize + 3D PBR + PNG) |
|---|---:|---:|
| `eagle_delay.zip` (Emerald Green / Matte Black) | 40 (from PnP) | **~385 ms** |
| `kicad_x2/` (OSH Park Purple) | 8 (from Gerber X2 `%TO.P`) | **~312 ms** |
| `gerber.zip` (Bare PCB HASL) | 0 | **~294 ms** |

## Installation

Requires Python 3.8+. A C compiler is optional (automatically compiles the `_fast` C11 accelerator when present; falls back to pure Python for 2D SVG/PDF otherwise).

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

### Render 3D PCB with Components (PNG, glTF `.glb`, or `.obj`)

```python
from gerber_renderer import Gerber, Component3D

# Automatically loads PnP/CPL/POS/BOM files inside the zip/folder or Gerber X2 %TO.P attributes
board = Gerber.Board("./tests/fixtures/boards/eagle_delay.zip")

# Render a photorealistic 3D PNG (presets: "hero", "isometric", "low_angle", "top", "bottom", "bottom_hero", "front", "side")
board.render_3d(
    "./output/board_3d.png",
    width=1400,
    height=900,
    view="hero",
    mask_color="green",    # "green", "darkgreen", "blue", "red", "black", "purple", "white", "yellow"
    finish="enig",         # "enig" (gold), "hasl" (silver/tin), "copper"
    background="studio",   # "studio", "dark", "white", "transparent", or "#RRGGBB"
)

# Export interactive 3D models (Binary glTF 2.0 with embedded PBR textures, or Wavefront OBJ + MTL)
board.export_3d("./output/board.glb", mask_color="green", finish="enig")
board.export_3d("./output/board.obj")

# Or pass external Pick-and-Place / BOM files or explicit Component3D placements
board_with_pnp = Gerber.Board("./my_gerbers.zip", pnp="./cpl.csv", bom="./bom.csv")
board_custom = Gerber.Board("./tests/fixtures/boards/gerber.zip")
board_custom.render_3d(
    "./output/custom_3d.png",
    components=[
        Component3D(ref="U1", x=16.0, y=15.0, package="SOIC-16", side="top"),
        Component3D(ref="C4", x=10.0, y=6.0, package="CP_Elec_6.3x5.4", side="top"),
    ],
)
```

### Render 2D SVG & 1:1 Vector PDF (ZIP, Directory, File List, or Single File)

```python
from gerber_renderer import Gerber, render_file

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

# Render a single uncompressed Gerber or Excellon file directly
svg = render_file("./tests/fixtures/boards/issue4_easyeda/Gerber_TopSilkscreenLayer.GTO", "./output/silk.svg")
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

svg = render_layers_svg([(copper, "#2e7d32", 1.0), (drill, "#000000", 1.0)], background="#ffffff")
render_layers_svg_file([(copper, "#2e7d32", 1.0), (drill, "#000000", 1.0)], "out.svg")
```

## Testing

The repository includes 215 automated tests covering GitHub issue regressions (`#1`, `#3`, `#4`, `#5`, `#6`), a curated 229-file difficult Gerber & Excellon test corpus (`tests/fixtures/`), pixel-level specification assertions, C11-vs-Python parity verification, and 3D PBR rendering / glTF / OBJ export tests:

```bash
pip install -e ".[dev]"
pytest
```
