"""Comprehensive Gerber and Excellon PCB layer identification across all major EDA tools."""

from __future__ import annotations

import os
import re
from typing import Optional

# OS / archive metadata files and non-CAM files to ignore cleanly (fixes Issue #5)
IGNORED_FILENAMES = {
    ".ds_store",
    "thumbs.db",
    "desktop.ini",
    ".localized",
    "icon\r",
    "how-to-order-pcb.txt",
    "readme.txt",
    "readme.md",
    "status report.txt",
}

IGNORED_EXTENSIONS = {
    ".png",
    ".jpg",
    ".jpeg",
    ".gif",
    ".bmp",
    ".svg",
    ".pdf",
    ".zip",
    ".rar",
    ".7z",
    ".tar",
    ".gz",
    ".gbrjob",
    ".json",
    ".xml",
    ".html",
    ".htm",
    ".css",
    ".js",
    ".py",
    ".pyc",
    ".md",
    ".csv",
    ".pos",
    ".bom",
    ".cpl",
    ".drr",
    ".ldp",
    ".dri",
    ".gpi",
    ".rep",
    ".rpt",
    ".log",
    ".ipc",
    ".d356",
    ".net",
    ".sch",
    ".pcb",
    ".kicad_pcb",
    ".brd",
    ".gvp",
    ".prj",
    ".cam",
    ".extrep",
    ".apr",
    ".apr_lib",
    ".rul",
}

_X2_FUNC_RE = re.compile(r"(?:%TF|G04\s*#@!\s*TF)\.FileFunction,([^*\r\n]+)", re.IGNORECASE)
_IN_NAME_RE = re.compile(r"%IN([^*%\r\n]+)\*%", re.IGNORECASE)
_EASYEDA_LAYER_RE = re.compile(r"G04\s+Layer:\s*([^*\r\n]+)", re.IGNORECASE)


def should_ignore_path(path: str) -> bool:
    """Return True if path is OS metadata (e.g. .DS_Store, __MACOSX) or non-CAM junk."""
    norm = path.replace("\\", "/")
    parts = [p for p in norm.split("/") if p]
    if not parts:
        return True
    for part in parts[:-1]:
        low = part.lower()
        if low == "__macosx" or low.startswith("."):
            return True
    name = parts[-1]
    low_name = name.lower()
    if low_name in IGNORED_FILENAMES or low_name.startswith("._") or low_name.startswith("."):
        return True
    _, ext = os.path.splitext(low_name)
    if ext in IGNORED_EXTENSIONS:
        return True
    return False


def is_excellon_content(content: str) -> bool:
    """Sniff file contents to determine if a file is an Excellon NC drill file."""
    head = content[:4096]
    # Gerber markers strongly rule out Excellon
    if "%FS" in head or "%ADD" in head or "%MO" in head or "G36*" in head:
        return False
    lines = [ln.strip() for ln in head.splitlines()[:80] if ln.strip()]
    has_m48 = False
    has_tool_def = False
    has_units = False
    has_fmat = False
    has_xy = False
    for ln in lines:
        u = ln.upper()
        if u == "M48":
            has_m48 = True
        elif u.startswith("FMAT"):
            has_fmat = True
        elif u.startswith(("METRIC", "INCH", "M71", "M72")):
            has_units = True
        elif re.match(r"^T\d+(?:[FSHBZ][\d.+-]*)*C[\d.]+", u):
            has_tool_def = True
        elif re.match(r"^(?:G0[01235]|G85)?[XY][+-]?[\d.]+", u) and "*" not in u:
            has_xy = True
    if has_m48 or (has_tool_def and (has_units or has_fmat or has_xy)):
        return True
    if has_fmat and (has_units or has_xy):
        return True
    return False


def is_gerber_content(content: str) -> bool:
    """Sniff file contents to determine if a file is a Gerber RS-274X / X2 / X3 file."""
    head = content[:8192]
    if "%FS" in head or "%ADD" in head or "%MO" in head or "%AM" in head or "%LP" in head:
        return True
    if re.search(r"G0?[1234]\*|G36\*|G54D\d+\*|D0?[123]\*|M02\*", head):
        return True
    return False


def _identify_from_x2(content: str) -> Optional[str]:
    """Identify layer role from Gerber X2 %TF.FileFunction attribute."""
    m = _X2_FUNC_RE.search(content[:8192])
    if not m:
        return None
    fields = [f.strip().lower() for f in m.group(1).split(",")]
    if not fields:
        return None
    kind = fields[0]
    joined = ",".join(fields)

    if kind == "copper":
        if "top" in fields:
            return "top_copper"
        if "bot" in fields or "bottom" in fields:
            return "bottom_copper"
        return "inner_copper"
    if kind == "soldermask":
        if "top" in fields:
            return "top_mask"
        if "bot" in fields or "bottom" in fields:
            return "bottom_mask"
    if kind == "legend" or kind == "silkscreen":
        if "top" in fields:
            return "top_silk"
        if "bot" in fields or "bottom" in fields:
            return "bottom_silk"
    if kind == "paste":
        if "top" in fields:
            return "top_paste"
        if "bot" in fields or "bottom" in fields:
            return "bottom_paste"
    if kind == "profile":
        return "outline"
    if kind in ("plated", "nonplated", "mixedplating") or "pth" in joined or "npth" in joined:
        return "drill"
    return None


def _identify_from_name_hint(hint: str) -> Optional[str]:
    """Identify layer role from a filename stem or header layer name."""
    s = hint.lower()
    # Normalize separators to spaces for clean token checks
    tokens = set(re.split(r"[^a-z0-9]+", s))

    # Exact short stem names (e.g., FAB-3000, PADS, Allegro conventions)
    exact_map = {
        "tl": "top_copper",
        "bl": "bottom_copper",
        "ts": "top_mask",
        "bs": "bottom_mask",
        "to": "top_silk",
        "bo": "bottom_silk",
        "tp": "top_paste",
        "bp": "bottom_paste",
        "ko": "outline",
        "drl": "drill",
        "smt": "top_mask",
        "smb": "bottom_mask",
        "sst": "top_silk",
        "ssb": "bottom_silk",
        "tslk": "top_silk",
        "bslk": "bottom_silk",
        "smc": "top_mask",
        "sms": "bottom_mask",
        "spc": "top_paste",
        "sps": "bottom_paste",
    }
    if s in exact_map:
        return exact_map[s]

    # Ignore assembly / pick-and-place / BOM / centroid files
    if any(k in s for k in ("pnp", "pick", "place", "centroid", "bom", "assembly", "assy", "fab", "courtyard", "crtyd", "doc", "notes", "drilldrawing", "drill_drawing")):
        return None

    # Outline / Profile / Edge Cuts / Board Outline / Milling / Mechanical
    if any(
        k in s
        for k in (
            "edge_cuts",
            "edge.cuts",
            "edgecuts",
            "edge-cuts",
            "boardoutline",
            "boardoutlline",
            "board_outline",
            "board-outline",
            "outline",
            "outlline",
            "profile",
            "keepout",
            "keep_out",
            "dimension",
            "contour",
            "border",
        )
    ):
        return "outline"

    # Drill
    if any(
        k in s
        for k in (
            "drill",
            "roundholes",
            "slotholes",
            "round_holes",
            "slot_holes",
            "npth",
            "pth",
            "plated",
            "excellon",
            "ncdrill",
            "via_drill",
        )
    ) and not any(k in s for k in ("drawing", "map", "chart", "fab", "doc")):
        return "drill"

    is_top = (
        any(t in tokens for t in ("top", "f", "front", "cmp", "comp", "component", "primary", "prm", "l1", "lyr1", "gtl", "gts", "gto", "gtp", "smc", "spc", "tslk"))
        or s.endswith("top")
        or s.startswith("top")
        or "f_cu" in s
        or "f.cu" in s
        or "f_mask" in s
        or "f.mask" in s
        or "f_silk" in s
        or "f.silk" in s
        or "f_paste" in s
        or "f.paste" in s
        or "top_" in s
        or "_top" in s
        or "-top" in s
        or "toplayer" in s
        or "topcopper" in s
        or "topsilk" in s
        or "topmask" in s
        or "topsolder" in s
        or "toppaste" in s
        or "layertop" in s
        or "masktop" in s
        or "silktop" in s
        or "pastetop" in s
        or "stoptop" in s
        or "positop" in s
    )
    is_bot = (
        any(t in tokens for t in ("bot", "bottom", "b", "back", "sol", "solder", "secondary", "sec", "gbl", "gbs", "gbo", "gbp", "sms", "sps", "bslk"))
        or s.endswith(("bot", "bottom"))
        or s.startswith(("bot", "bottom"))
        or "b_cu" in s
        or "b.cu" in s
        or "b_mask" in s
        or "b.mask" in s
        or "b_silk" in s
        or "b.silk" in s
        or "b_paste" in s
        or "b.paste" in s
        or "bot_" in s
        or "_bot" in s
        or "-bot" in s
        or "bottomlayer" in s
        or "bottomcopper" in s
        or "bottomsilk" in s
        or "bottommask" in s
        or "bottomsolder" in s
        or "bottompaste" in s
        or "layerbot" in s
        or "layerbottom" in s
        or "maskbot" in s
        or "maskbottom" in s
        or "silkbot" in s
        or "silkbottom" in s
        or "pastebot" in s
        or "pastebottom" in s
        or "stopbot" in s
        or "posibot" in s
    )
    # Disambiguate "soldermask" / "solderpaste" triggering "solder" -> bottom!
    if is_top and is_bot:
        if "top" in s or "f_" in s or "f." in s or "front" in s or "prm" in tokens or "primary" in tokens:
            is_bot = False
        elif "bot" in s or "b_" in s or "b." in s or "back" in s or "sec" in tokens or "secondary" in tokens:
            is_top = False
    elif is_bot and ("soldermask" in s or "solder_mask" in s or "solderpaste" in s or "solder_paste" in s):
        if not any(k in s for k in ("bot", "b_", "b.", "back", "sec", "secondary")):
            is_bot = False

    is_mask = any(k in s for k in ("mask", "stop", "solder_mask", "soldermask", "smask", "sts", "stc", "gts", "gbs", "smc", "sms", "smt", "smb"))
    is_paste = any(k in s for k in ("paste", "cream", "stencil", "crm", "gtp", "gbp", "spc", "sps"))
    is_silk = any(k in s for k in ("silk", "legend", "overlay", "posi", "ss", "plc", "pls", "gto", "gbo", "tslk", "bslk", "sst", "ssb"))
    is_copper = any(k in s for k in ("copper", "cu", "etch", "signal", "toplayer", "bottomlayer", "primary", "secondary", "gtl", "gbl", "lyr1"))

    if is_paste:
        if is_top:
            return "top_paste"
        if is_bot:
            return "bottom_paste"
    if is_mask:
        if is_top:
            return "top_mask"
        if is_bot:
            return "bottom_mask"
    if is_silk:
        if is_top:
            return "top_silk"
        if is_bot:
            return "bottom_silk"
    if is_copper:
        if is_top:
            return "top_copper"
        if is_bot:
            return "bottom_copper"
        return "inner_copper"
    # Fallback: plain "top" / "bottom" files like "top.gbr" / "bottom.gbr"
    if is_top and not is_bot and not any(k in s for k in ("fab", "assy", "assembly", "courtyard", "crtyd", "keepout", "doc", "notes")):
        return "top_copper"
    if is_bot and not is_top and not any(k in s for k in ("fab", "assy", "assembly", "courtyard", "crtyd", "keepout", "doc", "notes")):
        return "bottom_copper"
    return None


def identify_layer(filename: str, content: str = "") -> Optional[str]:
    """Identify the PCB layer type for a Gerber or Excellon file.

    Returns one of:
        'drill', 'outline',
        'top_copper', 'top_mask', 'top_silk', 'top_paste',
        'bottom_copper', 'bottom_mask', 'bottom_silk', 'bottom_paste',
        'inner_copper', or None if unidentified.
    """
    if should_ignore_path(filename):
        return None

    base = os.path.basename(filename)
    stem, ext = os.path.splitext(base)
    ext_l = ext.lower()

    # 1. Excellon content sniffing (catches .txt, .drl, .xln, .exc, .drd, .ncd, etc.)
    if content and is_excellon_content(content):
        return "drill"

    # Reject non-Gerber / non-Excellon plain text files (e.g. PnP, BOM, readme .txt)
    if content and not is_gerber_content(content):
        return None

    # 2. Authoritative Gerber X2 %TF.FileFunction attribute
    if content:
        x2 = _identify_from_x2(content)
        if x2:
            return x2

    # 3. Standard Protel / Altium / KiCad / EasyEDA / Eagle / OrCAD extensions
    ext_map = {
        ".gtl": "top_copper",
        ".cmp": "top_copper",
        ".top": "top_copper",
        ".gbl": "bottom_copper",
        ".sol": "bottom_copper",
        ".bot": "bottom_copper",
        ".gts": "top_mask",
        ".stc": "top_mask",
        ".smt": "top_mask",
        ".gbs": "bottom_mask",
        ".sts": "bottom_mask",
        ".smb": "bottom_mask",
        ".gto": "top_silk",
        ".plc": "top_silk",
        ".sst": "top_silk",
        ".gbo": "bottom_silk",
        ".pls": "bottom_silk",
        ".ssb": "bottom_silk",
        ".gtp": "top_paste",
        ".crc": "top_paste",
        ".spt": "top_paste",
        ".gbp": "bottom_paste",
        ".crs": "bottom_paste",
        ".spb": "bottom_paste",
        ".gko": "outline",
        ".gm1": "outline",
        ".gml": "outline",
        ".oln": "outline",
        ".bor": "outline",
        ".dim": "outline",
        ".drl": "drill",
        ".xln": "drill",
        ".exc": "drill",
        ".drd": "drill",
        ".ncd": "drill",
        ".xnc": "drill",
    }
    if ext_l in ext_map:
        return ext_map[ext_l]
    # Inner copper extensions (.g1, .g2, ..., .gp1, .gl2)
    if re.match(r"^\.g[pl]?\d+$", ext_l):
        return "inner_copper"
    # Mechanical layers (.gm2..gm16) - only treat as outline if filename hints outline/profile/mech1
    if re.match(r"^\.gm\d+$", ext_l):
        hinted = _identify_from_name_hint(stem)
        if hinted == "outline":
            return "outline"

    # 4. Header comments (%IN...*%, EasyEDA G04 Layer:)
    if content:
        head = content[:4096]
        m_easy = _EASYEDA_LAYER_RE.search(head)
        if m_easy:
            res = _identify_from_name_hint(m_easy.group(1))
            if res:
                return res
        m_in = _IN_NAME_RE.search(head)
        if m_in:
            res = _identify_from_name_hint(m_in.group(1))
            if res:
                return res

    # 5. Filename stem / full basename pattern matching (KiCad .gbr, Eagle .gbr, Allegro .art, PADS .pho, Target3001 .StopTop, FAB-3000 tl/bl, etc.)
    hinted = _identify_from_name_hint(stem)
    if hinted:
        return hinted
    if ext_l:
        hinted_ext = _identify_from_name_hint(ext_l.lstrip("."))
        if hinted_ext:
            return hinted_ext

    # 6. If .txt wasn't Excellon, check if it's Gerber
    if ext_l == ".txt" and content and not is_gerber_content(content):
        return None

    return None
