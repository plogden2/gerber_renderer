"""High-level Board and single-file Gerber/Excellon rendering API.

Preserves full backwards compatibility with `from gerber_renderer import Gerber; Gerber.Board(...)`
while adding single-file support, robust multi-EDA layer identification, zero-temp-folder in-memory
ZIP loading, accurate multi-layer alignment, GIL-released native C11 acceleration, multi-core
parallel layer parsing & rendering, and clean direct SVG/PDF output.
"""

from __future__ import annotations

import atexit
import io
import os
import zipfile
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from .components import (
    Component3D,
    deduplicate_components,
    extract_x2_components,
    infer_components_from_layers,
    is_bom_filename,
    is_pnp_filename,
    parse_bom_csv,
    parse_pnp,
)
from .excellon import parse_excellon
from .geometry import RenderLayer, merge_bbox
from .identify import identify_layer, is_excellon_content, is_gerber_content, should_ignore_path
from .parser import parse_gerber
from .pdf import render_layer_pdf
from .render3d import export_board_glb, export_board_obj, render_board_3d
from .svg import (
    render_layer_svg,
    render_layers_svg,
    render_layers_svg_bytes,
    render_layers_svg_file,
)

try:
    from . import _fast as _native
except ImportError:
    _native = None

_EXECUTOR: Optional[ThreadPoolExecutor] = None
_CANONICAL_KEYS = (
    "drill",
    "outline",
    "top_copper",
    "top_mask",
    "top_silk",
    "bottom_copper",
    "bottom_mask",
    "bottom_silk",
)


def _get_executor() -> ThreadPoolExecutor:
    global _EXECUTOR
    if _EXECUTOR is None:
        workers = min(8, max(2, os.cpu_count() or 4))
        _EXECUTOR = ThreadPoolExecutor(max_workers=workers)
        atexit.register(_EXECUTOR.shutdown, wait=False)
    return _EXECUTOR


def _is_binary_bytes(raw: bytes) -> bool:
    """Detect binary non-Gerber files (e.g. .DS_Store, PNGs) in O(1)."""
    return b"\x00" in raw[:2048]


def _sniff_head(raw: bytes) -> str:
    """Decode only the first 8 KB for header/format sniffing (zero full-file decode)."""
    return raw[:8192].decode("latin1", errors="replace")


def _decode_text_bytes(raw: bytes) -> str:
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("latin1", errors="replace")


def render_file(
    input_path: Union[str, os.PathLike],
    output_path: Optional[Union[str, os.PathLike]] = None,
    color: str = "black",
    background: Optional[str] = "white",
    max_height: float = 500.0,
    margin_mm: float = 0.0,
    mirrored: bool = False,
) -> str:
    """Parse and render a single Gerber or Excellon file directly to SVG.

    Returns the SVG string, and writes it to `output_path` if provided.
    """
    path_str = os.fspath(input_path)
    with open(path_str, "rb") as f:
        raw = f.read()
    if _is_binary_bytes(raw):
        raise ValueError(f"Binary or unreadable Gerber/Excellon file: {path_str}")

    head = _sniff_head(raw)
    if is_excellon_content(head):
        layer = parse_excellon(raw)
    else:
        layer = parse_gerber(raw, base_dir=os.path.dirname(os.path.abspath(path_str)))

    svg = render_layer_svg(
        layer,
        color=color,
        background=background,
        max_height=max_height,
        margin_mm=margin_mm,
        mirrored=mirrored,
    )
    if output_path is not None:
        out_str = os.fspath(output_path)
        out_dir = os.path.dirname(out_str)
        if out_dir:
            os.makedirs(out_dir, exist_ok=True)
        with open(out_str, "wb") as f:
            f.write(svg.encode("utf-8"))
    return svg


class Board:
    """PCB Gerber/Excellon board loader and SVG/PDF renderer.

    Accepts:
      - A `.zip` archive of Gerber/Excellon files (read in-memory, no temp folder clutter).
      - A directory path containing Gerber/Excellon files (skips .DS_Store, __MACOSX, etc.).
      - A single Gerber or Excellon file path (Issue #3).
      - A list/tuple of file paths.
    """

    def __init__(
        self,
        file: Union[str, os.PathLike, Sequence[Union[str, os.PathLike]]],
        max_height: float = 500,
        verbose: bool = False,
        pnp: Optional[Union[str, os.PathLike, Sequence[Union[str, os.PathLike]]]] = None,
        bom: Optional[Union[str, os.PathLike]] = None,
    ) -> None:
        self.width: float = 0.0
        self.height: float = 0.0
        self.min_x: float = 0.0
        self.min_y: float = 0.0
        self.max_x: float = 0.0
        self.max_y: float = 0.0
        self.unit: str = "mm"
        self.max_height: float = float(max_height)
        self.verbose: bool = verbose
        self.scale: float = 1.0
        self.drc: bool = False

        self._raw_files: Dict[str, bytes] = {k: b"" for k in _CANONICAL_KEYS}
        self._files_cache: Optional[Dict[str, str]] = None
        self._drill_sources: List[Tuple[str, bytes]] = []  # supports multiple PTH + NPTH drill files
        self._pnp_sources: List[Tuple[str, bytes]] = []    # Pick-and-Place / CPL / POS files
        self._bom_sources: List[Tuple[str, bytes]] = []    # BOM CSV/TSV files
        self._components_cache: Optional[List[Component3D]] = None
        self._single_source: Optional[Tuple[str, bytes, Optional[str]]] = None
        self._source_dirs: Dict[str, Optional[str]] = {}
        self.parsed_layers: Dict[str, Any] = {}
        self.parsed_drills: List[Any] = []
        self.board_bbox: Optional[Tuple[float, float, float, float]] = None

        self._load_sources(file)
        if pnp is not None:
            pnp_paths = [pnp] if isinstance(pnp, (str, os.PathLike)) else list(pnp)
            for pp in pnp_paths:
                pstr = os.fspath(pp)
                with open(pstr, "rb") as f:
                    self._pnp_sources.append((os.path.basename(pstr), f.read()))
        if bom is not None:
            bstr = os.fspath(bom)
            with open(bstr, "rb") as f:
                self._bom_sources.append((os.path.basename(bstr), f.read()))
        self._parse_all_layers()

    @property
    def files(self) -> Dict[str, str]:
        """Lazily decoded dict of identified layer contents (backwards compatible)."""
        if self._files_cache is None:
            self._files_cache = {
                k: (_decode_text_bytes(v) if v else "") for k, v in self._raw_files.items()
            }
        return self._files_cache

    def _load_sources(
        self, source: Union[str, os.PathLike, Sequence[Union[str, os.PathLike]]]
    ) -> None:
        entries: List[Tuple[str, bytes, Optional[str]]] = []  # (name, raw_bytes, base_dir)

        if isinstance(source, (list, tuple)):
            for item in source:
                p = os.fspath(item)
                if not os.path.isfile(p):
                    continue
                if is_pnp_filename(p) or is_bom_filename(p):
                    with open(p, "rb") as f:
                        raw = f.read()
                    if not _is_binary_bytes(raw):
                        if is_bom_filename(p):
                            self._bom_sources.append((os.path.basename(p), raw))
                        else:
                            self._pnp_sources.append((os.path.basename(p), raw))
                    continue
                if not should_ignore_path(p):
                    with open(p, "rb") as f:
                        raw = f.read()
                    if not _is_binary_bytes(raw):
                        entries.append((os.path.basename(p), raw, os.path.dirname(os.path.abspath(p))))
        else:
            path_str = os.fspath(source)
            if not os.path.exists(path_str):
                raise FileNotFoundError(f"Gerber source not found: {path_str}")

            if os.path.isfile(path_str):
                if zipfile.is_zipfile(path_str) or path_str.lower().endswith(".zip"):
                    if self.verbose:
                        print("Extracting Files")
                    with open(path_str, "rb") as f:
                        zip_bytes = f.read()
                    with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as zf:
                        infos = [
                            info
                            for info in zf.infolist()
                            if not info.is_dir()
                            and (
                                not should_ignore_path(info.filename)
                                or is_pnp_filename(info.filename)
                                or is_bom_filename(info.filename)
                            )
                        ]
                        total_uncomp = sum(info.file_size for info in infos)
                        if _native is not None and len(infos) >= 2 and total_uncomp >= 262144:
                            def _read_zip_entry(fname: str) -> Tuple[str, bytes]:
                                with zipfile.ZipFile(io.BytesIO(zip_bytes), "r") as lzf:
                                    return fname, lzf.read(fname)

                            raw_pairs = list(
                                _get_executor().map(_read_zip_entry, [i.filename for i in infos])
                            )
                        else:
                            raw_pairs = [(info.filename, zf.read(info)) for info in infos]
                    for fname, raw in raw_pairs:
                        if _is_binary_bytes(raw):
                            continue
                        if is_bom_filename(fname):
                            self._bom_sources.append((fname, raw))
                        elif is_pnp_filename(fname):
                            head = _sniff_head(raw)
                            if not is_gerber_content(head) and not is_excellon_content(head):
                                self._pnp_sources.append((fname, raw))
                            else:
                                entries.append((fname, raw, None))
                        else:
                            entries.append((fname, raw, None))
                else:
                    # Single Gerber or Excellon file (Issue #3)
                    with open(path_str, "rb") as f:
                        raw = f.read()
                    if not _is_binary_bytes(raw):
                        bdir = os.path.dirname(os.path.abspath(path_str))
                        bname = os.path.basename(path_str)
                        entries.append((bname, raw, bdir))
                        self._single_source = (bname, raw, bdir)
            elif os.path.isdir(path_str):
                for root, dirs, filenames in os.walk(path_str):
                    # Prune hidden/system directories like __MACOSX, .git
                    dirs[:] = [
                        d
                        for d in sorted(dirs)
                        if not d.startswith(".") and d.lower() != "__macosx"
                    ]
                    for fn in sorted(filenames):
                        full = os.path.join(root, fn)
                        rel = os.path.relpath(full, path_str)
                        want_pnp = is_pnp_filename(rel)
                        want_bom = is_bom_filename(rel)
                        if should_ignore_path(rel) and not (want_pnp or want_bom):
                            continue
                        try:
                            with open(full, "rb") as f:
                                raw = f.read()
                        except OSError:
                            continue
                        if _is_binary_bytes(raw):
                            continue
                        if want_bom:
                            self._bom_sources.append((rel, raw))
                        elif want_pnp:
                            head = _sniff_head(raw)
                            if not is_gerber_content(head) and not is_excellon_content(head):
                                self._pnp_sources.append((rel, raw))
                            else:
                                entries.append((rel, raw, root))
                        else:
                            entries.append((rel, raw, root))

        self._identify_entries(entries)

    def _identify_entries(self, entries: List[Tuple[str, bytes, Optional[str]]]) -> None:
        unidentified: List[str] = []
        for name, raw, base_dir in entries:
            head = _sniff_head(raw)
            role = identify_layer(name, head)
            if role == "drill":
                self._drill_sources.append((name, raw))
                if not self._raw_files["drill"]:
                    self._raw_files["drill"] = raw
                    self._source_dirs["drill"] = base_dir
            elif role in self._raw_files:
                if not self._raw_files[role]:
                    self._raw_files[role] = raw
                    self._source_dirs[role] = base_dir
            elif role in ("top_paste", "bottom_paste", "inner_copper"):
                self._raw_files[role] = raw
                self._source_dirs[role] = base_dir
            else:
                if len(entries) == 1 and (is_gerber_content(head) or is_excellon_content(head)):
                    if is_excellon_content(head):
                        self._drill_sources.append((name, raw))
                        self._raw_files["drill"] = raw
                    else:
                        self._raw_files["top_copper"] = raw
                        self._source_dirs["top_copper"] = base_dir
                else:
                    unidentified.append(name)

        identified_count = sum(1 for v in self._raw_files.values() if v)
        if identified_count > 0:
            if self.verbose:
                loaded = [k for k, v in self._raw_files.items() if v]
                print(
                    f"Files Loaded: {', '.join(loaded)}\n"
                    f"Unidentified Files: {len(unidentified)}"
                )
        else:
            if self.verbose:
                print(
                    f"Error identifying files: no recognized Gerber/Excellon layers found "
                    f"(unidentified: {unidentified})"
                )

    def _parse_all_layers(self) -> None:
        gerber_keys = (
            "outline",
            "top_copper",
            "top_mask",
            "top_silk",
            "bottom_copper",
            "bottom_mask",
            "bottom_silk",
            "top_paste",
            "bottom_paste",
        )
        jobs: List[Tuple[str, bytes, Optional[str]]] = []
        total_bytes = 0
        for key in gerber_keys:
            raw = self._raw_files.get(key)
            if raw:
                jobs.append((key, raw, self._source_dirs.get(key)))
                total_bytes += len(raw)

        # Parse all Gerber layers concurrently across CPU cores when native GIL-free parser is active
        if _native is not None and len(jobs) >= 2 and total_bytes >= 65536:
            ex = _get_executor()
            futs = [
                (key, ex.submit(parse_gerber, raw, bdir))
                for key, raw, bdir in jobs
            ]
            for key, fut in futs:
                self.parsed_layers[key] = fut.result()
        else:
            for key, raw, bdir in jobs:
                self.parsed_layers[key] = parse_gerber(raw, base_dir=bdir)

        # Compute reference board bbox from outline first, else union of all Gerber layers
        ref_bbox: Optional[Tuple[float, float, float, float]] = None
        if "outline" in self.parsed_layers and self.parsed_layers["outline"].bbox is not None:
            ref_bbox = self.parsed_layers["outline"].bbox
            self.unit = self.parsed_layers["outline"].unit
        else:
            for lyr in self.parsed_layers.values():
                ref_bbox = merge_bbox(ref_bbox, lyr.bbox)
                if lyr.bbox is not None:
                    self.unit = lyr.unit

        # Parse all drill files (PTH + NPTH + slots)
        self.parsed_drills = []
        for _, draw in self._drill_sources:
            dlyr = parse_excellon(draw, reference_bbox=ref_bbox)
            self.parsed_drills.append(dlyr)
            if ref_bbox is None:
                ref_bbox = merge_bbox(ref_bbox, dlyr.bbox)

        self.board_bbox = ref_bbox
        if ref_bbox is not None:
            self.min_x, self.min_y, self.max_x, self.max_y = ref_bbox
            self.width = self.max_x - self.min_x
            self.height = self.max_y - self.min_y
            if self.height > 0.0:
                self.scale = self.max_height / self.height

    def get_dimensions(self) -> Union[List[float], str]:
        """Return board dimensions [width_mm, height_mm] in millimeters."""
        if self.board_bbox is not None and (self.width > 0.0 or self.height > 0.0):
            return [self.width, self.height]
        return "Board Not Rendered"

    def get_files(self) -> Dict[str, str]:
        return self.files

    def _prepare_output_dir(self, output: Union[str, os.PathLike]) -> str:
        out = os.fspath(output).rstrip("/\\")
        if out:
            os.makedirs(out, exist_ok=True)
        return out

    def _run_drc(self) -> None:
        self.drill_diameter_not_tenth_mm = False
        self.drill_diameter_too_small = False
        self.annular_ring_error = False
        self.pad_to_pad_clearance_error = False
        self.trace_clearance_error = False
        self.trace_width_error = False
        self.min_trace_width = 0.127
        self.min_trace_clearance = 0.127
        self.min_annular_ring = 0.13
        self.min_pad_to_pad = 0.2
        self.min_drill_diameter = 0.3

        for dlyr in self.parsed_drills:
            for diam in dlyr.drill_diameters_mm:
                if abs(diam * 10.0 - round(diam * 10.0)) > 1e-4:
                    self.drill_diameter_not_tenth_mm = True
                if diam < self.min_drill_diameter - 1e-6:
                    self.drill_diameter_too_small = True

        for key in ("top_copper", "bottom_copper"):
            lyr = self.parsed_layers.get(key)
            if lyr and lyr.min_trace_width_mm is not None:
                if lyr.min_trace_width_mm < self.min_trace_width - 1e-6:
                    self.trace_width_error = True

    def _build_side_stack(
        self,
        side: str,
        silk: bool,
        copper_color: str,
        mask_color: str = "#969696",
        silk_color: str = "white",
        drill_color: str = "black",
    ) -> Tuple[List[Tuple[Any, str, float]], Optional[Tuple[float, float, float, float]]]:
        stack: List[Tuple[Any, str, float]] = []

        copper = self.parsed_layers.get(f"{side}_copper")
        if copper is not None:
            if self.verbose:
                print("Etching Copper")
            stack.append((copper, copper_color, 1.0))

        silk_lyr = self.parsed_layers.get(f"{side}_silk")
        if silk and silk_lyr is not None:
            if self.verbose:
                print("Curing Silk Screen")
            stack.append((silk_lyr, silk_color, 1.0))

        mask = self.parsed_layers.get(f"{side}_mask")
        if mask is not None:
            if self.verbose:
                print("Applying Solder Mask")
            stack.append((mask, mask_color, 1.0))

        outline = self.parsed_layers.get("outline")
        if outline is not None and copper is None and mask is None:
            stack.insert(0, (outline, copper_color, 1.0))

        if self.parsed_drills:
            if self.verbose:
                print("Drilling Holes")
            for dlyr in self.parsed_drills:
                if dlyr.op_count > 0:
                    stack.append((dlyr, drill_color, 1.0))

        bbox = self.board_bbox
        if bbox is None:
            for lyr, _, _ in stack:
                bbox = merge_bbox(bbox, lyr.bbox)
        return stack, bbox

    def _render_side(
        self,
        side: str,
        output_path: str,
        silk: bool,
        board_color: str,
        copper_color: str,
        mask_color: str = "#969696",
        silk_color: str = "white",
        drill_color: str = "black",
        mirrored: bool = False,
    ) -> int:
        stack, bbox = self._build_side_stack(
            side,
            silk=silk,
            copper_color=copper_color,
            mask_color=mask_color,
            silk_color=silk_color,
            drill_color=drill_color,
        )
        return render_layers_svg_file(
            stack,
            output_path,
            bbox=bbox,
            max_height=self.max_height,
            background=board_color,
            mirrored=mirrored,
        )

    def render(
        self,
        output: Union[str, os.PathLike],
        silk: bool = True,
        drc: bool = False,
        board_color: str = "darkgreen",
        copper_color: str = "green",
    ) -> None:
        """Render top.svg and/or bottom.svg into `output` directory."""
        self.silk_bool = silk
        self.drc = drc
        self.board_color = board_color
        self.copper_color = copper_color

        if drc:
            self._run_drc()

        out_dir = self._prepare_output_dir(output)

        has_top = any(
            k in self.parsed_layers for k in ("top_copper", "top_mask", "top_silk")
        )
        has_bottom = any(
            k in self.parsed_layers for k in ("bottom_copper", "bottom_mask", "bottom_silk")
        )
        do_top = has_top or (not has_bottom and ("outline" in self.parsed_layers or bool(self.parsed_drills)))

        if do_top and has_bottom and _native is not None and not self.verbose:
            ex = _get_executor()
            ft = ex.submit(
                self._render_side,
                "top",
                os.path.join(out_dir, "top.svg"),
                silk,
                board_color,
                copper_color,
            )
            fb = ex.submit(
                self._render_side,
                "bottom",
                os.path.join(out_dir, "bottom.svg"),
                silk,
                board_color,
                copper_color,
            )
            ft.result()
            fb.result()
        else:
            if do_top:
                if self.verbose:
                    print("Rendering Top")
                self._render_side(
                    "top",
                    os.path.join(out_dir, "top.svg"),
                    silk=silk,
                    board_color=board_color,
                    copper_color=copper_color,
                )
            elif self.verbose:
                print("No Top Files")

            if has_bottom:
                if self.verbose:
                    print("Rendering Bottom")
                self._render_side(
                    "bottom",
                    os.path.join(out_dir, "bottom.svg"),
                    silk=silk,
                    board_color=board_color,
                    copper_color=copper_color,
                )
            elif self.verbose:
                print("No Bottom Files")

        if self.drc:
            print("\nDesign Rules Check Results:")
            print("Drill diameter not tenth of mm:" + str(self.drill_diameter_not_tenth_mm))
            print("Drill diameter below minimum:" + str(self.drill_diameter_too_small))
            print("Trace width too small:" + str(self.trace_width_error))

    def render_copper(
        self,
        output: Union[str, os.PathLike],
        board_color: str = "black",
        copper_color: str = "white",
    ) -> None:
        """Render copper-only top.svg and/or bottom.svg."""
        self.board_color = board_color
        self.copper_color = copper_color
        self.drc = False
        out_dir = self._prepare_output_dir(output)

        top_lyr = self.parsed_layers.get("top_copper")
        bot_lyr = self.parsed_layers.get("bottom_copper")
        if top_lyr is not None and bot_lyr is not None and _native is not None and not self.verbose:
            ex = _get_executor()
            ft = ex.submit(
                render_layers_svg_file,
                [(top_lyr, copper_color, 1.0)],
                os.path.join(out_dir, "top.svg"),
                self.board_bbox or top_lyr.bbox,
                self.max_height,
                board_color,
            )
            fb = ex.submit(
                render_layers_svg_file,
                [(bot_lyr, copper_color, 1.0)],
                os.path.join(out_dir, "bottom.svg"),
                self.board_bbox or bot_lyr.bbox,
                self.max_height,
                board_color,
            )
            ft.result()
            fb.result()
            return

        for side, lyr in (("top", top_lyr), ("bottom", bot_lyr)):
            if lyr is not None:
                if self.verbose:
                    print(f"Rendering {side.title()}")
                render_layers_svg_file(
                    [(lyr, copper_color, 1.0)],
                    os.path.join(out_dir, f"{side}.svg"),
                    bbox=self.board_bbox or lyr.bbox,
                    max_height=self.max_height,
                    background=board_color,
                )
            elif self.verbose:
                print(f"No {side.title()} Files")

    def render_pdf(
        self,
        output: Union[str, os.PathLike],
        layer: str = "top_copper",
        color: str = "white",
        scale_compensation: Union[float, Tuple[float, float]] = 0.0,
        full_page: bool = False,
        mirrored: bool = False,
        offset: Tuple[float, float] = (0, 0),
    ) -> str:
        """Render a single board layer to a 1:1 physical-scale vector PDF."""
        self.drc = False
        out_dir = self._prepare_output_dir(output)
        lyr = self.parsed_layers.get(layer)
        if lyr is None:
            raise ValueError(
                f"Layer '{layer}' is not present in loaded board. "
                f"Available layers: {sorted(self.parsed_layers.keys())}"
            )
        pdf_path = os.path.join(out_dir, f"{layer}.pdf")
        return render_layer_pdf(
            lyr,
            pdf_path,
            bbox=self.board_bbox or lyr.bbox,
            color=color,
            scale_compensation=scale_compensation,
            full_page=full_page,
            mirrored=mirrored,
            offset=offset,
        )

    def get_components(self, auto_populate: Union[bool, str] = "auto") -> List[Component3D]:
        """Return 3D component placements from PnP/CPL/POS files, Gerber X2 %TO.P, or pad inference.

        Priority:
          1. Explicit/auto-discovered Pick-and-Place / CPL / POS files (merged with BOM if present).
          2. Gerber X2 `%TO.P` / `%TO.C` component pad attributes embedded in copper/paste layers.
          3. Optional SMD paste-pad + 2.54mm drill-header auto-inference (when `auto_populate` is True or `"auto"`).
        """
        if self._components_cache is not None and auto_populate == "auto":
            return list(self._components_cache)

        bom_map: Dict[str, Tuple[str, str]] = {}
        for _, braw in self._bom_sources:
            bom_map.update(parse_bom_csv(_decode_text_bytes(braw)))

        comps: List[Component3D] = []
        # 1. PnP / CPL / POS files
        if self._pnp_sources:
            for fname, praw in self._pnp_sources:
                comps.extend(parse_pnp(_decode_text_bytes(praw), filename=fname, bom=bom_map))

        # 2. Gerber X2 %TO.P component attributes
        if not comps:
            for role, side in (("top_copper", "top"), ("bottom_copper", "bottom")):
                raw = self._raw_files.get(role)
                if raw and (b"%TO.P," in raw or b"%TO.C," in raw):
                    comps.extend(extract_x2_components(raw, side=side, board_bbox=self.board_bbox))

        # 3. Optional heuristic auto-inference from solder paste + PTH drill arrays (only when auto_populate=True)
        if not comps and auto_populate is True:
            comps.extend(infer_components_from_layers(self.parsed_layers, self.parsed_drills, side="top"))
            comps.extend(infer_components_from_layers(self.parsed_layers, self.parsed_drills, side="bottom"))

        comps = deduplicate_components(comps)
        if auto_populate == "auto":
            self._components_cache = comps
        return list(comps)

    def render_3d(
        self,
        output: Optional[Union[str, os.PathLike]] = None,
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
        """Render a photorealistic 3D image of the PCB + components (PNG/JPEG, or GLB/OBJ by ext)."""
        return render_board_3d(
            self,
            output_path=output,
            width=width,
            height=height,
            view=view,
            azimuth=azimuth,
            elevation=elevation,
            fov=fov,
            roll=roll,
            zoom=zoom,
            mask_color=mask_color,
            finish=finish,
            silk_color=silk_color,
            background=background,
            board_thickness=board_thickness,
            include_components=include_components,
            components=components,
            auto_populate=auto_populate,
            texture_res=texture_res,
            floor_shadow=floor_shadow,
        )

    def export_3d(
        self,
        output_path: Union[str, os.PathLike],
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
        """Export the 3D PCB + components as Binary glTF 2.0 (`.glb`) or Wavefront `.obj` + `.mtl`."""
        ext = os.path.splitext(os.fspath(output_path))[1].lower()
        if ext == ".obj":
            return export_board_obj(
                self,
                output_path,
                board_thickness=board_thickness,
                include_components=include_components,
                components=components,
                auto_populate=auto_populate,
                finish=finish,
            )
        return export_board_glb(
            self,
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
