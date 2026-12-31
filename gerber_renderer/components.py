"""Component placement (PnP/CPL/POS/BOM), Gerber X2 %TO.P extraction, and SMD/THT auto-inference."""

from __future__ import annotations

import csv
import io
import math
import os
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

# Metric & Imperial SMD chip lookup: (length_mm, width_mm, height_mm)
_CHIP_SIZES: Dict[str, Tuple[float, float, float]] = {
    "0201": (0.60, 0.30, 0.25),
    "0402": (1.00, 0.50, 0.38),
    "0603": (1.60, 0.82, 0.50),
    "0805": (2.00, 1.25, 0.62),
    "1206": (3.20, 1.60, 0.68),
    "1210": (3.20, 2.50, 0.80),
    "1812": (4.50, 3.20, 1.10),
    "2010": (5.00, 2.50, 0.70),
    "2512": (6.35, 3.20, 0.75),
}
# Metric IPC names (e.g. RESC1608 -> 0603, CAPC2012 -> 0805)
_METRIC_TO_IMPERIAL = {
    "0603": "0201",
    "1005": "0402",
    "1608": "0603",
    "2012": "0805",
    "3216": "1206",
    "3225": "1210",
    "4532": "1812",
    "5025": "2010",
    "6332": "2512",
}


@dataclass
class Component3D:
    """Physical 3D PCB component placement in Gerber board millimeter coordinates."""

    ref: str
    x: float
    y: float
    rotation: float = 0.0  # CCW degrees in Gerber +Y-up space
    side: str = "top"  # "top" or "bottom"
    package: str = ""
    value: str = ""
    category: str = ""  # resistor, capacitor, inductor, led, diode, electrolytic, ic_qfn, ic_soic, ic_qfp, ic_sot23, ic_sot223, ic_dip, ic_bga, sma_edge, usb_c, header, socket, crystal, button, standoff
    length: float = 0.0  # mm along local X
    width: float = 0.0   # mm along local Y
    height: float = 0.0  # mm along local +Z
    pins: int = 0
    rows: int = 1
    cols: int = 1
    pitch: float = 0.0
    color_hint: str = ""
    custom_mesh: Optional[str] = None
    extra: Dict[str, Any] = field(default_factory=dict)


def is_pnp_filename(filename: str) -> bool:
    """Return True if filename looks like a Pick-and-Place / CPL / POS / centroid file."""
    base = os.path.basename(filename).lower()
    stem, ext = os.path.splitext(base)
    if ext in (".pos", ".mnt", ".mnb", ".cpl", ".xy", ".xyrs"):
        return True
    if ext in (".csv", ".txt", ".tsv"):
        if any(k in stem for k in ("pnp", "cpl", "pos", "centroid", "pick", "place", "mount", "smd")):
            if not any(k in stem for k in ("how-to-order", "readme", "status", "license")):
                return True
    return False


def is_bom_filename(filename: str) -> bool:
    """Return True if filename looks like a BOM CSV/TSV file."""
    base = os.path.basename(filename).lower()
    stem, ext = os.path.splitext(base)
    return ext in (".csv", ".tsv", ".txt") and ("bom" in stem or "bill_of_materials" in stem)


def _parse_num_with_unit(raw: str, default_scale: float = 1.0) -> Optional[float]:
    s = raw.strip().strip('"').strip("'").replace(",", ".")
    if not s:
        return None
    low = s.lower()
    scale = default_scale
    if low.endswith("mm"):
        s = s[:-2].strip()
        scale = 1.0
    elif low.endswith("mil"):
        s = s[:-3].strip()
        scale = 0.0254
    elif low.endswith("in") or low.endswith('"'):
        s = s.rstrip('inIN" ').strip()
        scale = 25.4
    try:
        return float(s) * scale
    except ValueError:
        return None


def _normalize_side(raw: str, default_side: str = "top") -> str:
    s = raw.strip().lower()
    if s in ("b", "bot", "bottom", "back", "b.cu", "bottomlayer", "bottom layer"):
        return "bottom"
    if s in ("t", "top", "front", "f.cu", "toplayer", "top layer"):
        return "top"
    return default_side


def classify_component(comp: Component3D) -> Component3D:
    """Populate `category`, physical `(length, width, height)`, `pins`, `rows/cols` from ref/package/value."""
    ref_u = comp.ref.strip().upper()
    pkg_u = comp.package.strip().upper()
    val_u = comp.value.strip().upper()
    comb = f"{pkg_u} {val_u}"

    # Ref prefix (letters before digits)
    m_pre = re.match(r"^([A-Z]+)", ref_u)
    pre = m_pre.group(1) if m_pre else ""

    # Skip fiducials, test points, logos, mounting holes unless explicitly requested
    if pre in ("FID", "TP", "LOGO", "G", "REF") or any(k in comb for k in ("FIDUCIAL", "TESTPOINT", "TEST_POINT")):
        if not comp.category:
            comp.category = "skip"
            return comp
    if (pre in ("H", "MH") or "MOUNTINGHOLE" in comb or "MOUNTING_HOLE" in comb) and not comp.category:
        comp.category = "skip"
        return comp

    if comp.category:
        # Ensure defaults if category was preset
        if comp.length <= 0.0 or comp.width <= 0.0 or comp.height <= 0.0:
            _fill_default_dims(comp)
        return comp

    # 1. Edge-launch SMA RF connector
    if "SMA" in comb and (pre in ("J", "P", "CON", "CONN", "CN", "X") or "CONN" in comb or "142-" in comb or "RF" in comb):
        comp.category = "sma_edge"
        comp.length = comp.length or 9.5
        comp.width = comp.width or 9.5
        comp.height = comp.height or 7.6
        return comp

    # 2. USB-C / Micro-USB / USB connector
    if "USB_C" in comb or "USB-C" in comb or "USBC" in comb or "TYPE-C" in comb or "TYPEC" in comb:
        comp.category = "usb_c"
        comp.length = comp.length or 9.0
        comp.width = comp.width or 7.5
        comp.height = comp.height or 3.2
        return comp
    if "USB" in comb and pre in ("J", "P", "CN", "CON", "USB"):
        comp.category = "usb_c"
        comp.length = comp.length or 8.2
        comp.width = comp.width or 6.0
        comp.height = comp.height or 3.0
        return comp

    # 3. Socket / Pin Header (e.g. 2X6_SOCKET, SAMTEC-SMH-106-02, PinHeader_2x05_P2.54mm)
    m_hdr = re.search(r"(\d+)\s*[X×]\s*(\d+)", comb)
    if (
        "HEADER" in comb
        or "SOCKET" in comb
        or "SAMTEC" in comb
        or "PINHEADER" in comb
        or "PINSOCKET" in comb
        or (pre in ("J", "P", "CON", "CN", "DATAIN", "HDR") and (m_hdr or comp.pins >= 2))
    ):
        is_socket = "SOCKET" in comb or "SMH-" in comb or "FEMALE" in comb
        comp.category = "socket" if is_socket else "header"
        pitch = 2.54
        if "1.27" in comb or "P1.27" in comb or "050" in comb:
            pitch = 1.27
        elif "2.00" in comb or "P2.0" in comb:
            pitch = 2.0
        comp.pitch = comp.pitch or pitch
        if m_hdr:
            a, b = int(m_hdr.group(1)), int(m_hdr.group(2))
            if a <= 4 and b >= a:
                comp.rows, comp.cols = a, b
            elif b <= 4 and a >= b:
                comp.rows, comp.cols = b, a
            else:
                comp.rows, comp.cols = min(a, b), max(a, b)
        elif comp.pins >= 2:
            if comp.rows <= 1 and comp.cols <= 1:
                if comp.pins >= 6 and comp.pins % 2 == 0 and (comp.width > 3.5 and comp.length > 3.5):
                    comp.rows, comp.cols = 2, comp.pins // 2
                else:
                    comp.rows, comp.cols = 1, comp.pins
        comp.pins = comp.rows * comp.cols
        comp.length = comp.length or (comp.cols * comp.pitch + 0.4)
        comp.width = comp.width or (comp.rows * comp.pitch + 0.4)
        comp.height = comp.height or (5.2 if is_socket else 8.5)
        return comp

    # 4. Tactile pushbutton / switch
    if pre in ("SW", "BTN") or "SW_PUSH" in comb or "TACT" in comb or "BUTTON" in comb:
        comp.category = "button"
        comp.length = comp.length or 6.0
        comp.width = comp.width or 6.0
        comp.height = comp.height or 4.3
        return comp

    # 5. Crystal / Oscillator
    if pre in ("Y", "XTAL") or "CRYSTAL" in comb or "OSC" in comb or "HC49" in comb:
        comp.category = "crystal"
        comp.length = comp.length or 3.2
        comp.width = comp.width or 2.5
        comp.height = comp.height or 0.9
        return comp

    # 6. Electrolytic capacitor (SMD can or radial THT)
    if (pre in ("C", "CP", "EC") and any(k in comb for k in ("ELEC", "CP_", "RADIAL", "ALUM", "PANASONIC", "SMD_CAN"))):
        comp.category = "electrolytic"
        m_el = re.search(r"D?(\d+(?:\.\d+)?)\s*[X×]\s*[LH]?(\d+(?:\.\d+)?)", comb)
        if m_el:
            d = float(m_el.group(1))
            h = float(m_el.group(2))
            comp.length = comp.width = d
            comp.height = h
        else:
            comp.length = comp.width = comp.length or 6.3
            comp.height = comp.height or 5.8
        return comp

    # 7. QFN / DFN / WSON / LGA (e.g. QFN32_5X5_ONS, SDA08A_TEX)
    if any(k in comb for k in ("QFN", "DFN", "WSON", "SON", "MLF", "VSON", "SDA08", "HVQFN", "WQFN")):
        comp.category = "ic_qfn"
        m_sz = re.search(r"(\d+(?:\.\d+)?)\s*[X×]\s*(\d+(?:\.\d+)?)", comb)
        m_p = re.search(r"(?:QFN|DFN|WSON|SON|MLF|SDA)[-_]?0*(\d+)", comb)
        if m_p:
            comp.pins = comp.pins or int(m_p.group(1))
        if m_sz:
            a, b = float(m_sz.group(1)), float(m_sz.group(2))
            if a <= 30.0 and b <= 30.0:
                comp.length = comp.length or a
                comp.width = comp.width or b
        if "SDA08" in comb:
            comp.length = comp.length or 3.0
            comp.width = comp.width or 3.0
            comp.pins = comp.pins or 8
        comp.pins = comp.pins or 16
        comp.length = comp.length or (5.0 if comp.pins >= 24 else 3.0)
        comp.width = comp.width or comp.length
        comp.height = comp.height or 0.90
        return comp

    # 8. QFP / LQFP / TQFP
    if any(k in comb for k in ("QFP", "LQFP", "TQFP", "PQFP", "MQFP")):
        comp.category = "ic_qfp"
        m_p = re.search(r"QFP[-_]?(\d+)", comb)
        if m_p:
            comp.pins = comp.pins or int(m_p.group(1))
        comp.pins = comp.pins or 32
        side_mm = 7.0 if comp.pins <= 32 else (10.0 if comp.pins <= 48 else (12.0 if comp.pins <= 64 else 14.0))
        comp.length = comp.length or side_mm
        comp.width = comp.width or side_mm
        comp.height = comp.height or 1.45
        return comp

    # 9. BGA / FBGA / WLCSP
    if "BGA" in comb or "WLCSP" in comb:
        comp.category = "ic_bga"
        comp.length = comp.length or 8.0
        comp.width = comp.width or 8.0
        comp.height = comp.height or 1.2
        return comp

    # 10. SOT-223 / DPAK / TO-252 / TO-263
    if any(k in comb for k in ("SOT-223", "SOT223", "TO-252", "TO252", "DPAK", "TO-263", "D2PAK")):
        comp.category = "ic_sot223"
        comp.length = comp.length or 6.5
        comp.width = comp.width or 3.5
        comp.height = comp.height or 1.65
        return comp

    # 11. SOT-23 / SC-70 / SOT-323 / SOT-363
    if any(k in comb for k in ("SOT-23", "SOT23", "SOT-323", "SC-70", "SC70", "SOT-363", "SOT-563")):
        comp.category = "ic_sot23"
        m_p = re.search(r"SOT-?23[-_](\d+)", comb)
        comp.pins = comp.pins or (int(m_p.group(1)) if m_p else 3)
        comp.length = comp.length or 2.9
        comp.width = comp.width or 1.4
        comp.height = comp.height or 1.05
        return comp

    # 12. SOIC / SOP / TSSOP / SSOP / MSOP
    if any(k in comb for k in ("SOIC", "TSSOP", "SSOP", "MSOP", "VSOP", "QSOP", "SOP-", "SOP8", "SOP16")):
        comp.category = "ic_soic"
        m_p = re.search(r"(?:SOIC|TSSOP|SSOP|MSOP|SOP)[-_]?(\d+)", comb)
        if m_p:
            comp.pins = comp.pins or int(m_p.group(1))
        comp.pins = comp.pins or 8
        is_narrow = "TSSOP" in comb or "MSOP" in comb or "SSOP" in comb
        pitch = 0.65 if is_narrow else 1.27
        comp.pitch = comp.pitch or pitch
        n_side = max(2, comp.pins // 2)
        comp.length = comp.length or max(3.0, n_side * pitch + 0.6)
        comp.width = comp.width or (4.4 if is_narrow else 4.0)
        comp.height = comp.height or (1.1 if is_narrow else 1.55)
        return comp

    # 13. DIP / PDIP
    if re.search(r"\bP?DIP[-_]?\d*", comb):
        comp.category = "ic_dip"
        m_p = re.search(r"DIP[-_]?(\d+)", comb)
        comp.pins = comp.pins or (int(m_p.group(1)) if m_p else 8)
        n_side = max(2, comp.pins // 2)
        comp.length = comp.length or (n_side * 2.54)
        comp.width = comp.width or (15.24 if comp.pins >= 24 else 7.62)
        comp.height = comp.height or 3.6
        return comp

    # 14. LED
    if pre in ("LED", "LD") or "LED" in comb:
        comp.category = "led"
        sz = _detect_chip_size(comb)
        if sz:
            comp.length = comp.length or sz[0]
            comp.width = comp.width or sz[1]
            comp.height = comp.height or max(0.75, sz[2] * 1.4)
        else:
            comp.length = comp.length or 2.0
            comp.width = comp.width or 1.25
            comp.height = comp.height or 0.9
        if "RED" in comb:
            comp.color_hint = "red"
        elif "BLUE" in comb:
            comp.color_hint = "blue"
        elif "GREEN" in comb or "GRN" in comb:
            comp.color_hint = "green"
        elif "AMBER" in comb or "YELLOW" in comb:
            comp.color_hint = "amber"
        else:
            comp.color_hint = "green"
        return comp

    # 15. Diode (SOD-123, SOD-323, SMA/SMB/SMC diode)
    if pre in ("D", "CR", "TVS", "ESD") or any(k in comb for k in ("SOD-", "SOD123", "SOD323", "DO-214", "SMB", "SMC")):
        comp.category = "diode"
        comp.length = comp.length or 2.7
        comp.width = comp.width or 1.6
        comp.height = comp.height or 1.1
        return comp

    # 16. Filter / Choke / Inductor
    if pre in ("L", "FB", "FL", "CH") or "INDUCTOR" in comb or "CHOKE" in comb or "FERRITE" in comb:
        comp.category = "inductor"
        sz = _detect_chip_size(comb)
        if sz and comp.pins <= 2:
            comp.length = comp.length or sz[0]
            comp.width = comp.width or sz[1]
            comp.height = comp.height or max(0.85, sz[2] * 1.5)
        else:
            comp.length = comp.length or 3.2
            comp.width = comp.width or 2.5
            comp.height = comp.height or 1.6
        return comp

    # 17. SMD Resistor / Capacitor (including IPC metric names like RESC1608X60, WCAP-CSST_0603_R)
    sz = _detect_chip_size(comb)
    if pre in ("R", "RN", "RBIAS", "RT") or "RESC" in comb or "RES" in pkg_u:
        comp.category = "resistor"
        if sz:
            comp.length = comp.length or sz[0]
            comp.width = comp.width or sz[1]
            comp.height = comp.height or sz[2]
        else:
            comp.length = comp.length or 1.6
            comp.width = comp.width or 0.82
            comp.height = comp.height or 0.50
        return comp

    if pre in ("C", "CB", "CBIAS", "CIN", "COUT") or "CAPC" in comb or "WCAP" in comb or "CAP" in pkg_u:
        comp.category = "capacitor"
        if sz:
            comp.length = comp.length or sz[0]
            comp.width = comp.width or sz[1]
            comp.height = comp.height or max(sz[2], sz[1] * 0.82)
        else:
            comp.length = comp.length or 1.6
            comp.width = comp.width or 0.82
            comp.height = comp.height or 0.78
        return comp

    if pre in ("Q", "T", "M"):
        comp.category = "ic_sot23"
        comp.pins = comp.pins or 3
        comp.length = comp.length or 2.9
        comp.width = comp.width or 1.4
        comp.height = comp.height or 1.05
        return comp

    if pre in ("U", "IC", "DEL", "MCU", "CPU", "FPGA", "REG", "VR"):
        if comp.pins >= 24:
            comp.category = "ic_qfn"
            comp.length = comp.length or 5.0
            comp.width = comp.width or 5.0
            comp.height = comp.height or 0.9
        else:
            comp.category = "ic_soic"
            comp.pins = comp.pins or 8
            comp.length = comp.length or 4.9
            comp.width = comp.width or 3.9
            comp.height = comp.height or 1.5
        return comp

    # Generic fallback based on dimensions / chip size
    if sz:
        comp.category = "capacitor" if "UF" in val_u or "NF" in val_u or "PF" in val_u else "resistor"
        comp.length, comp.width, comp.height = sz
    else:
        comp.category = "ic_qfn" if (comp.length >= 2.5 and comp.width >= 2.5) else "resistor"
        _fill_default_dims(comp)
    return comp


def _detect_chip_size(text: str) -> Optional[Tuple[float, float, float]]:
    # Check IPC metric pattern first (RESC1608X60, CAPC2012, IND3216)
    m_ipc = re.search(r"(?:RESC|CAPC|RESM|CAPM|INDM|INDC)(\d{4})", text)
    if m_ipc:
        imp = _METRIC_TO_IMPERIAL.get(m_ipc.group(1))
        if imp and imp in _CHIP_SIZES:
            return _CHIP_SIZES[imp]
    # Check explicit imperial chip codes (0402, 0603, 0805, 1206, 1210, 2010, 2512)
    for code in ("0201", "0402", "0603", "0805", "1206", "1210", "1812", "2010", "2512"):
        if re.search(rf"(?:^|[^0-9]){code}(?:[^0-9]|$)", text):
            return _CHIP_SIZES[code]
    return None


def _fill_default_dims(comp: Component3D) -> None:
    defaults = {
        "resistor": (1.6, 0.82, 0.50),
        "capacitor": (1.6, 0.82, 0.78),
        "inductor": (3.2, 2.5, 1.6),
        "led": (2.0, 1.25, 0.9),
        "diode": (2.7, 1.6, 1.1),
        "electrolytic": (6.3, 6.3, 5.8),
        "ic_qfn": (5.0, 5.0, 0.9),
        "ic_soic": (4.9, 3.9, 1.55),
        "ic_qfp": (7.0, 7.0, 1.45),
        "ic_sot23": (2.9, 1.4, 1.05),
        "ic_sot223": (6.5, 3.5, 1.65),
        "ic_dip": (9.5, 7.62, 3.6),
        "ic_bga": (8.0, 8.0, 1.2),
        "sma_edge": (9.5, 9.5, 7.6),
        "usb_c": (9.0, 7.5, 3.2),
        "header": (10.5, 2.54, 8.5),
        "socket": (15.5, 5.2, 5.2),
        "crystal": (3.2, 2.5, 0.9),
        "button": (6.0, 6.0, 4.3),
    }
    l, w, h = defaults.get(comp.category, (2.0, 1.25, 0.8))
    if comp.length <= 0.0:
        comp.length = l
    if comp.width <= 0.0:
        comp.width = w
    if comp.height <= 0.0:
        comp.height = h


def parse_bom_csv(content: str) -> Dict[str, Tuple[str, str]]:
    """Parse a BOM CSV returning {REF: (value, footprint)} for merging with CPL files."""
    out: Dict[str, Tuple[str, str]] = {}
    lines = [ln for ln in content.splitlines() if ln.strip() and not ln.strip().startswith("#")]
    if not lines:
        return out
    delim = "\t" if "\t" in lines[0] else (";" if lines[0].count(";") > lines[0].count(",") else ",")
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delim)
    rows = list(reader)
    if len(rows) < 2:
        return out
    hdr = [c.strip().lower() for c in rows[0]]

    def _find_col(names: Sequence[str]) -> int:
        for i, h in enumerate(hdr):
            for n in names:
                if h == n or n in h:
                    return i
        return -1

    i_ref = _find_col(("designator", "reference", "refdes", "ref", "parts", "part"))
    i_val = _find_col(("comment", "value", "val"))
    i_pkg = _find_col(("footprint", "package", "pkg"))
    if i_ref < 0:
        return out
    for row in rows[1:]:
        if i_ref >= len(row):
            continue
        val = row[i_val].strip() if 0 <= i_val < len(row) else ""
        pkg = row[i_pkg].strip() if 0 <= i_pkg < len(row) else ""
        for ref in re.split(r"[\s,;]+", row[i_ref].strip()):
            if ref:
                out[ref.upper()] = (val, pkg)
    return out


def parse_pnp(
    content: str,
    filename: str = "",
    default_side: Optional[str] = None,
    bom: Optional[Dict[str, Tuple[str, str]]] = None,
) -> List[Component3D]:
    """Parse KiCad .pos, JLCPCB/EasyEDA CPL CSV, Altium PnP, or Eagle .mnt/.mnb/PnP_*.txt."""
    low_fn = os.path.basename(filename).lower()
    if default_side is None:
        if any(k in low_fn for k in ("back", "bot", "bottom", ".mnb")):
            default_side = "bottom"
        else:
            default_side = "top"

    unit_scale = 1.0
    raw_lines = content.splitlines()
    for ln in raw_lines[:20]:
        ll = ln.lower()
        if "unit" in ll and ("inch" in ll or "in." in ll):
            unit_scale = 25.4
        elif "unit" in ll and "mil" in ll:
            unit_scale = 0.0254

    # Filter comments/blank lines
    data_lines = [ln for ln in raw_lines if ln.strip() and not ln.strip().startswith(("#", "##", "//"))]
    if not data_lines:
        return []

    comps: List[Component3D] = []

    # Case 1: CSV / TSV with explicit header row
    first = data_lines[0]
    first_low = first.lower()
    has_header = any(k in first_low for k in ("designator", "ref", "mid x", "posx", "pos x", "center-x", "footprint"))

    if has_header and ("," in first or "\t" in first or ";" in first):
        delim = "\t" if "\t" in first else (";" if first.count(";") > first.count(",") else ",")
        reader = csv.reader(io.StringIO("\n".join(data_lines)), delimiter=delim)
        rows = list(reader)
        hdr = [c.strip().lower().replace("_", " ").replace("-", " ") for c in rows[0]]

        def _col(candidates: Sequence[str]) -> int:
            for cand in candidates:
                for i, h in enumerate(hdr):
                    if h == cand:
                        return i
            for cand in candidates:
                for i, h in enumerate(hdr):
                    if cand in h:
                        return i
            return -1

        i_ref = _col(("designator", "ref", "reference", "refdes", "part"))
        i_x = _col(("mid x", "pos x", "posx", "center x", "x"))
        i_y = _col(("mid y", "pos y", "posy", "center y", "y"))
        i_rot = _col(("rotation", "rot", "angle"))
        i_side = _col(("layer", "side", "tb"))
        i_val = _col(("val", "value", "comment"))
        i_pkg = _col(("package", "footprint", "pkg", "device"))

        if i_ref >= 0 and i_x >= 0 and i_y >= 0:
            for row in rows[1:]:
                if max(i_ref, i_x, i_y) >= len(row):
                    continue
                ref = row[i_ref].strip()
                if not ref or ref.startswith("#"):
                    continue
                xv = _parse_num_with_unit(row[i_x], unit_scale)
                yv = _parse_num_with_unit(row[i_y], unit_scale)
                if xv is None or yv is None:
                    continue
                rv = _parse_num_with_unit(row[i_rot], 1.0) if 0 <= i_rot < len(row) else 0.0
                side = _normalize_side(row[i_side], default_side) if 0 <= i_side < len(row) else default_side
                val = row[i_val].strip() if 0 <= i_val < len(row) else ""
                pkg = row[i_pkg].strip() if 0 <= i_pkg < len(row) else ""
                if bom and ref.upper() in bom:
                    bval, bpkg = bom[ref.upper()]
                    val = val or bval
                    pkg = pkg or bpkg
                comps.append(classify_component(Component3D(ref=ref, x=xv, y=yv, rotation=rv or 0.0, side=side, package=pkg, value=val)))
            return comps

    # Case 2: KiCad fixed-width ASCII .pos (Ref Val Package PosX PosY Rot Side)
    # OR Eagle/Fusion360 tab/space PnP (Ref X Y Rot [Value] [Package])
    for ln in data_lines:
        if "\t" in ln:
            parts = [p.strip() for p in ln.split("\t")]
        else:
            parts = ln.split()
        if len(parts) < 4:
            continue
        if parts[0].lower() in ("ref", "designator", "part", "name"):
            continue
        # Check if parts[1], parts[2] are numbers (Eagle format: Ref X Y Rot [Val] [Pkg])
        x_eagle = _parse_num_with_unit(parts[1], unit_scale)
        y_eagle = _parse_num_with_unit(parts[2], unit_scale)
        if x_eagle is not None and y_eagle is not None:
            rot = _parse_num_with_unit(parts[3], 1.0) or 0.0
            val = parts[4] if len(parts) >= 5 else ""
            pkg = parts[5] if len(parts) >= 6 else ""
            side = default_side
            if len(parts) >= 7:
                side = _normalize_side(parts[6], default_side)
            if bom and parts[0].upper() in bom:
                bval, bpkg = bom[parts[0].upper()]
                val = val or bval
                pkg = pkg or bpkg
            comps.append(classify_component(Component3D(ref=parts[0], x=x_eagle, y=y_eagle, rotation=rot, side=side, package=pkg, value=val)))
            continue

        # Check KiCad ASCII .pos format: Ref Val Package PosX PosY Rot Side (7+ cols)
        if len(parts) >= 6:
            xk = _parse_num_with_unit(parts[3], unit_scale)
            yk = _parse_num_with_unit(parts[4], unit_scale)
            if xk is not None and yk is not None:
                rot = _parse_num_with_unit(parts[5], 1.0) or 0.0
                side = _normalize_side(parts[6], default_side) if len(parts) >= 7 else default_side
                val = parts[1]
                pkg = parts[2]
                comps.append(classify_component(Component3D(ref=parts[0], x=xk, y=yk, rotation=rot, side=side, package=pkg, value=val)))

    return comps


def extract_x2_components(
    raw_source: bytes | str,
    side: str = "top",
    board_bbox: Optional[Tuple[float, float, float, float]] = None,
) -> List[Component3D]:
    """Extract 3D component placements directly from Gerber X2 %TO.P / %TO.C pad object attributes."""
    text = raw_source.decode("latin1", errors="replace") if isinstance(raw_source, (bytes, bytearray)) else raw_source
    if "%TO.P," not in text and "%TO.C," not in text:
        return []

    unit_scale = 1.0
    x_int, x_dec, y_int, y_dec = 2, 4, 2, 4
    trailing_omit = False
    ap_dims: Dict[int, Tuple[float, float]] = {}  # id -> (w_mm, h_mm)
    cur_ap = 0
    cur_x = 0.0
    cur_y = 0.0
    cur_ref = ""
    cur_pin = ""
    cur_sig = ""

    # ref -> list of (x, y, pw, ph, pin, sig)
    groups: Dict[str, List[Tuple[float, float, float, float, str, str]]] = defaultdict(list)

    def _pcoord(raw: str, int_d: int, dec_d: int) -> float:
        if "." in raw:
            return float(raw) * unit_scale
        sign = -1.0 if raw.startswith("-") else 1.0
        digs = raw.lstrip("+-")
        if trailing_omit:
            tot = int_d + dec_d
            if len(digs) < tot:
                digs = digs.ljust(tot, "0")
        return sign * (int(digs) / (10 ** dec_d)) * unit_scale

    n = len(text)
    pos = 0
    while pos < n:
        ch = text[pos]
        if ch in " \t\r\n":
            pos += 1
            continue
        if ch == "%":
            end = text.find("%", pos + 1)
            if end < 0:
                break
            body = text[pos + 1 : end].strip()
            pos = end + 1
            for stmt in body.split("*"):
                s = stmt.strip()
                if not s:
                    continue
                if s.startswith("MOIN"):
                    unit_scale = 25.4
                elif s.startswith("MOMM"):
                    unit_scale = 1.0
                elif s.startswith("FS"):
                    m = re.match(r"FS([LT])?([AI])?.*X(\d)(\d)Y(\d)(\d)", s)
                    if m:
                        trailing_omit = m.group(1) == "T"
                        x_int, x_dec = int(m.group(3)), int(m.group(4))
                        y_int, y_dec = int(m.group(5)), int(m.group(6))
                elif s.startswith("ADD"):
                    m = re.match(r"ADD0*(\d+)([A-Za-z0-9_.-]+)(?:,(.*))?", s)
                    if m:
                        aid = int(m.group(1))
                        kind = m.group(2)
                        ps = [float(p) for p in m.group(3).split("X") if p] if m.group(3) else []
                        if kind == "C" and ps:
                            ap_dims[aid] = (ps[0] * unit_scale, ps[0] * unit_scale)
                        elif kind in ("R", "O") and len(ps) >= 2:
                            ap_dims[aid] = (ps[0] * unit_scale, ps[1] * unit_scale)
                        elif ps:
                            ap_dims[aid] = (ps[0] * unit_scale, ps[0] * unit_scale)
                elif s.startswith("TO.P,"):
                    flds = s[5:].split(",")
                    cur_ref = flds[0].strip() if flds else ""
                    cur_pin = flds[1].strip() if len(flds) >= 2 else ""
                    cur_sig = flds[2].strip() if len(flds) >= 3 else ""
                elif s.startswith("TO.C,"):
                    cur_ref = s[5:].split(",")[0].strip()
                elif s == "TD" or s.startswith("TD.P") or s.startswith("TD.C"):
                    cur_ref = ""
                    cur_pin = ""
                    cur_sig = ""
            continue
        end = text.find("*", pos)
        if end < 0:
            break
        cmd = text[pos:end].strip()
        pos = end + 1
        if not cmd or cmd.startswith("G04") or cmd.startswith("G4 "):
            continue
        d_code = -1
        for m in re.finditer(r"([XYD])([+-]?[\d.]+)", cmd):
            ltr, val = m.group(1), m.group(2)
            if ltr == "X":
                cur_x = _pcoord(val, x_int, x_dec)
            elif ltr == "Y":
                cur_y = _pcoord(val, y_int, y_dec)
            elif ltr == "D":
                d_code = int(val)
        if d_code >= 10:
            cur_ap = d_code
        elif d_code == 3 and cur_ref:
            pw, ph = ap_dims.get(cur_ap, (0.6, 0.6))
            groups[cur_ref].append((cur_x, cur_y, pw, ph, cur_pin, cur_sig))

    comps: List[Component3D] = []
    for ref, pads in sorted(groups.items()):
        if not pads:
            continue
        xs = [p[0] for p in pads]
        ys = [p[1] for p in pads]
        min_x = min(p[0] - 0.5 * p[2] for p in pads)
        max_x = max(p[0] + 0.5 * p[2] for p in pads)
        min_y = min(p[1] - 0.5 * p[3] for p in pads)
        max_y = max(p[1] + 0.5 * p[3] for p in pads)
        cx = 0.5 * (min_x + max_x)
        cy = 0.5 * (min_y + max_y)
        sx = max_x - min_x
        sy = max_y - min_y
        uniq_pins = {p[4] for p in pads if p[4]}
        sigs = " ".join(p[5].upper() for p in pads if p[5])
        npins = max(len(uniq_pins), len(pads))

        pkg_hint = ""
        rot = 0.0
        length, width, height = max(sx, sy), min(sx, sy), 0.0
        rows, cols, pitch = 1, 1, 2.54

        if any(k in sigs for k in ("VBUS", "CC1", "CC2", "TX1", "SBU1", "SHIELD")) and npins >= 12:
            pkg_hint = "USB_C"
            length = max(sx, sy, 8.9)
            width = max(min(sx, sy), 7.3)
            height = 3.2
            # Orient USB-C opening toward nearest board edge
            if board_bbox is not None:
                bx0, by0, bx1, by1 = board_bbox
                dists = [
                    (abs(cy - by1), 0.0),    # top edge -> +Y opening
                    (abs(cx - bx0), 90.0),   # left edge -> -X opening
                    (abs(cy - by0), 180.0),  # bottom edge -> -Y opening
                    (abs(cx - bx1), 270.0),  # right edge -> +X opening
                ]
                rot = min(dists, key=lambda t: t[0])[1]
            else:
                rot = 0.0 if sx >= sy else 90.0
        elif "PIN_" in sigs or (ref.upper().startswith(("J", "P", "CN")) and npins >= 2):
            pkg_hint = "PinHeader"
            # Detect 1xN vs 2xN grid from distinct X/Y pad clusters
            ux = _cluster_1d(xs, 0.4)
            uy = _cluster_1d(ys, 0.4)
            if len(ux) >= len(uy):
                cols, rows = len(ux), len(uy)
                rot = 0.0
                if cols > 1:
                    pitch = (ux[-1] - ux[0]) / (cols - 1)
            else:
                cols, rows = len(uy), len(ux)
                rot = 90.0
                if cols > 1:
                    pitch = (uy[-1] - uy[0]) / (cols - 1)
            length = cols * pitch + 0.3
            width = rows * pitch + 0.3
            height = 8.5
        elif npins == 2:
            dx = pads[1][0] - pads[0][0]
            dy = pads[1][1] - pads[0][1]
            rot = math.degrees(math.atan2(dy, dx)) % 180.0
            if abs(rot) < 5.0 or abs(rot - 180.0) < 5.0:
                rot = 0.0
            elif abs(rot - 90.0) < 5.0:
                rot = 90.0
            dist = math.hypot(dx, dy)
            pw_avg = 0.5 * (pads[0][2] + pads[1][2])
            ph_avg = 0.5 * (pads[0][3] + pads[1][3])
            pad_span_w = min(pw_avg, ph_avg) if rot in (0.0, 90.0) else 0.5 * (pw_avg + ph_avg)
            length = max(1.0, min(6.5, dist + 0.5 * pad_span_w))
            width = max(0.5, min(3.5, max(min(sx, sy) * 0.85, length * 0.5)))
        elif npins >= 4:
            rot = 0.0 if sx >= sy else 90.0
            ux = _cluster_1d(xs, 0.35)
            uy = _cluster_1d(ys, 0.35)
            # Detect 2.54mm through-hole dual-row socket/header modules (e.g. Arduino Nano carrier or DB25 header)
            is_two_rows = (len(ux) == 2 and len(uy) >= 4) or (len(uy) == 2 and len(ux) >= 4)
            handled_tht = False
            if is_two_rows:
                long_c = uy if len(uy) >= len(ux) else ux
                short_c = ux if len(uy) >= len(ux) else uy
                p_est = (long_c[-1] - long_c[0]) / max(1, len(long_c) - 1)
                row_sep = abs(short_c[-1] - short_c[0])
                if 2.1 <= p_est <= 3.0:
                    cols = len(long_c)
                    pitch = p_est
                    rot = 90.0 if len(uy) >= len(ux) else 0.0
                    if row_sep > 6.5:
                        # Wide dual-rail female socket (e.g. Arduino Nano 15.24mm carrier)
                        comp = Component3D(
                            ref=ref, x=cx, y=cy, rotation=rot, side=side,
                            category="dual_socket", length=cols * pitch + 0.4,
                            width=row_sep, height=7.2, pins=npins, rows=2, cols=cols, pitch=pitch,
                        )
                    else:
                        # Compact 2-row male pin header
                        comp = Component3D(
                            ref=ref, x=cx, y=cy, rotation=rot, side=side,
                            category="header", length=cols * pitch + 0.4,
                            width=max(row_sep + 2.0, 5.0), height=8.2, pins=npins, rows=2, cols=cols, pitch=pitch,
                        )
                    comps.append(comp)
                    handled_tht = True
                elif 1.15 <= p_est <= 1.65 and row_sep >= 2.0 and npins >= 9 and max(sx, sy) >= 15.0:
                    # Staggered 2-row through-hole connector (e.g. DB9 / DB15 / DB25)
                    cols = max(4, (npins + 1) // 2)
                    pitch = (long_c[-1] - long_c[0]) / max(1, cols - 1)
                    rot = 90.0 if len(uy) >= len(ux) else 0.0
                    comp = Component3D(
                        ref=ref, x=cx, y=cy, rotation=rot, side=side,
                        category="socket", length=cols * pitch + 1.2,
                        width=max(row_sep + 2.4, 5.4), height=6.5, pins=npins, rows=2, cols=cols, pitch=pitch,
                    )
                    comps.append(comp)
                    handled_tht = True
            if handled_tht:
                continue
            if npins >= 20 and len(ux) >= 4 and len(uy) >= 4:
                pkg_hint = f"QFN-{npins}"
            elif ref.upper().startswith("FL"):
                pkg_hint = "CHOKE"
                length, width, height = max(sx * 0.9, 2.0), max(sy * 0.9, 1.6), 1.4
            elif npins <= 24:
                pkg_hint = f"SOIC-{npins}"
                length = max(sx, sy) * 0.85
                width = min(sx, sy) * 0.65

        comp = Component3D(
            ref=ref,
            x=cx,
            y=cy,
            rotation=rot,
            side=side,
            package=pkg_hint,
            length=length,
            width=width,
            height=height,
            pins=npins,
            rows=rows,
            cols=cols,
            pitch=pitch,
        )
        comp = classify_component(comp)
        if comp.category != "skip":
            comps.append(comp)
    return comps


def _cluster_1d(vals: Sequence[float], tol: float = 0.35) -> List[float]:
    if not vals:
        return []
    sv = sorted(vals)
    clusters = [[sv[0]]]
    for v in sv[1:]:
        if v - clusters[-1][-1] <= tol:
            clusters[-1].append(v)
        else:
            clusters.append([v])
    return [sum(c) / len(c) for c in clusters]


def infer_components_from_layers(
    parsed_layers: Dict[str, Any],
    parsed_drills: Sequence[Any],
    side: str = "top",
) -> List[Component3D]:
    """Auto-infer SMD chips, ICs, and 2.54mm pin headers from paste pads and PTH drills."""
    comps: List[Component3D] = []
    paste = parsed_layers.get(f"{side}_paste")
    if paste is not None and paste.op_count > 0:
        pads: List[Tuple[float, float, float, float]] = []  # cx, cy, w, h
        for op in paste.ops:
            k = op[0]
            if k == "rect" or k == "obround":
                pads.append((op[1], op[2], op[3], op[4]))
            elif k == "circle":
                pads.append((op[1], op[2], op[3], op[3]))
            elif k == "polygon":
                pts = op[1]
                if pts:
                    xs = [p[0] for p in pts]
                    ys = [p[1] for p in pts]
                    pads.append((0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys)), max(xs) - min(xs), max(ys) - min(ys)))
            elif k == "region":
                xs, ys = [], []
                for c in op[1]:
                    for sg in c:
                        xs.extend((sg[1], sg[3]))
                        ys.extend((sg[2], sg[4]))
                if xs:
                    pads.append((0.5 * (min(xs) + max(xs)), 0.5 * (min(ys) + max(ys)), max(xs) - min(xs), max(ys) - min(ys)))

        # Connected-component clustering of nearby SMD paste pads
        n = len(pads)
        if 0 < n <= 2000:
            visited = [False] * n
            idx_r, idx_c, idx_u, idx_q = 1, 1, 1, 1
            for i in range(n):
                if visited[i]:
                    continue
                cluster = []
                stack = [i]
                visited[i] = True
                while stack:
                    cur = stack.pop()
                    cluster.append(pads[cur])
                    cx, cy, cw, ch = pads[cur]
                    for j in range(n):
                        if visited[j]:
                            continue
                        px, py, pw, ph = pads[j]
                        # Gap between pad boxes
                        gx = max(0.0, abs(cx - px) - 0.5 * (cw + pw))
                        gy = max(0.0, abs(cy - py) - 0.5 * (ch + ph))
                        gap = math.hypot(gx, gy)
                        # Tight SMD footprint gap threshold
                        max_gap = min(2.2, max(0.85, 1.35 * min(max(cw, ch), max(pw, ph))))
                        if gap <= max_gap and abs(cx - px) <= 6.5 and abs(cy - py) <= 6.5:
                            visited[j] = True
                            stack.append(j)

                m = len(cluster)
                if m < 2 or m > 128:
                    continue
                min_x = min(p[0] - 0.5 * p[2] for p in cluster)
                max_x = max(p[0] + 0.5 * p[2] for p in cluster)
                min_y = min(p[1] - 0.5 * p[3] for p in cluster)
                max_y = max(p[1] + 0.5 * p[3] for p in cluster)
                cx = 0.5 * (min_x + max_x)
                cy = 0.5 * (min_y + max_y)
                sx, sy = max_x - min_x, max_y - min_y

                if m == 2:
                    p0, p1 = cluster[0], cluster[1]
                    # Check similar pad sizes for a real 2-pin SMD passive
                    if max(p0[2], p1[2]) > 2.4 * max(0.1, min(p0[2], p1[2])):
                        continue
                    dx, dy = p1[0] - p0[0], p1[1] - p0[1]
                    dist = math.hypot(dx, dy)
                    if not (0.5 <= dist <= 6.2):
                        continue
                    rot = math.degrees(math.atan2(dy, dx)) % 180.0
                    is_cap = (idx_r % 3 == 0)
                    cat = "capacitor" if is_cap else "resistor"
                    ref = f"C{idx_c}" if is_cap else f"R{idx_r}"
                    if is_cap:
                        idx_c += 1
                    else:
                        idx_r += 1
                    l_mm = max(1.0, min(5.5, dist * 1.15))
                    w_mm = max(0.5, min(2.8, min(sx, sy) * 0.92))
                    h_mm = w_mm * 0.72 if is_cap else max(0.42, w_mm * 0.55)
                    comps.append(Component3D(ref=ref, x=cx, y=cy, rotation=rot, side=side, category=cat, length=l_mm, width=w_mm, height=h_mm, pins=2))
                elif m == 3 and max(sx, sy) <= 5.5:
                    rot = 0.0 if sx >= sy else 90.0
                    comps.append(Component3D(ref=f"Q{idx_q}", x=cx, y=cy, rotation=rot, side=side, category="ic_sot23", length=max(sx, sy) * 0.9, width=min(sx, sy) * 0.6, height=1.05, pins=3))
                    idx_q += 1
                elif m >= 6 and max(sx, sy) <= 24.0:
                    ux = _cluster_1d([p[0] for p in cluster], 0.35)
                    uy = _cluster_1d([p[1] for p in cluster], 0.35)
                    if len(ux) == 2 or len(uy) == 2:
                        rot = 0.0 if sx >= sy else 90.0
                        comps.append(Component3D(ref=f"U{idx_u}", x=cx, y=cy, rotation=rot, side=side, category="ic_soic", length=max(sx, sy) * 0.92, width=min(sx, sy) * 0.65, height=1.45, pins=m))
                        idx_u += 1
                    elif len(ux) >= 4 and len(uy) >= 4:
                        cat = "ic_qfp" if max(sx, sy) >= 7.5 else "ic_qfn"
                        comps.append(Component3D(ref=f"U{idx_u}", x=cx, y=cy, rotation=0.0, side=side, category=cat, length=sx * 0.85, width=sy * 0.85, height=1.2 if cat == "ic_qfp" else 0.9, pins=m))
                        idx_u += 1

    # Detect 2.54mm PTH pin header rows on top side
    if side == "top" and parsed_drills:
        holes: List[Tuple[float, float]] = []
        for dlyr in parsed_drills:
            for op in dlyr.ops:
                if op[0] == "circle" and 0.65 <= op[3] <= 1.35:
                    holes.append((op[1], op[2]))
        if 3 <= len(holes) <= 400:
            used = [False] * len(holes)
            hdr_idx = 1
            for axis in (0, 1):  # 0 = horizontal row (same Y), 1 = vertical column (same X)
                other = 1 - axis
                for i in range(len(holes)):
                    if used[i]:
                        continue
                    row_pts = [i]
                    base_o = holes[i][other]
                    for j in range(len(holes)):
                        if i != j and not used[j] and abs(holes[j][other] - base_o) <= 0.15:
                            row_pts.append(j)
                    row_pts.sort(key=lambda idx: holes[idx][axis])
                    # Find maximal runs spaced by ~2.54 mm
                    run = [row_pts[0]]
                    runs = []
                    for idx in row_pts[1:]:
                        if abs((holes[idx][axis] - holes[run[-1]][axis]) - 2.54) <= 0.15:
                            run.append(idx)
                        else:
                            if len(run) >= 3:
                                runs.append(run)
                            run = [idx]
                    if len(run) >= 3:
                        runs.append(run)
                    for r in runs:
                        for idx in r:
                            used[idx] = True
                        xs = [holes[idx][0] for idx in r]
                        ys = [holes[idx][1] for idx in r]
                        cx = 0.5 * (min(xs) + max(xs))
                        cy = 0.5 * (min(ys) + max(ys))
                        cols = len(r)
                        rot = 0.0 if axis == 0 else 90.0
                        comps.append(
                            Component3D(
                                ref=f"J{hdr_idx}",
                                x=cx,
                                y=cy,
                                rotation=rot,
                                side="top",
                                category="header",
                                length=cols * 2.54,
                                width=2.54,
                                height=8.5,
                                pins=cols,
                                rows=1,
                                cols=cols,
                                pitch=2.54,
                            )
                        )
                        hdr_idx += 1
    return comps


def deduplicate_components(comps: Sequence[Component3D]) -> List[Component3D]:
    """Deduplicate straddle/through-hole components appearing on both top and bottom layers."""
    seen: Dict[str, int] = {}
    out: List[Component3D] = []
    for c in comps:
        if c.category == "skip":
            continue
        key = c.ref.strip().upper()
        if key in seen:
            idx = seen[key]
            # Prefer top/front entry over duplicate bottom entry for straddle/THT components
            if out[idx].side == "bottom" and c.side == "top":
                out[idx] = c
            continue
        seen[key] = len(out)
        out.append(c)
    return out
