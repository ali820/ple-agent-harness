"""Deliverable extraction and programmatic audit helpers (run inside task container via exec)."""

from __future__ import annotations

import json
import re
from typing import Any

# Case-sensitive extension matching (so `zipfile.ZipFile`, `openpyxl.Workbook`, `os.path` never match `.Zip`/`.Workbook`!)
_EXT_RE = re.compile(
    r"(?<![A-Za-z0-9_])(?:[A-Za-z0-9_-]+\.){1,2}(?:zip|ifc|ifc4|dxf|dwg|xlsx|xlsm|xls|csv|pdf|docx|doc|md|txt|py|json|jsonl|yaml|yml|png|jpg|jpeg|svg|html|xml|toml)(?![A-Za-z0-9_])"
)
# Backticked or quoted file tokens (highest confidence that a token is a filename/path, not prose)
_BACKTICK_FILE_RE = re.compile(
    r"`([^`\s]+\.(?:zip|ifc|ifc4|dxf|dwg|xlsx|xlsm|xls|csv|pdf|docx|doc|md|txt|py|json|jsonl|yaml|yml|png|jpg|jpeg|svg|html|xml|toml))`"
)
# Unquoted absolute paths: no spaces, no quotes or punctuation delimiters
_ABS_NOSPACE_RE = re.compile(r"/(?:app|filesystem|output|home|mnt|tmp)(?:/[A-Za-z0-9_.@+\-]+)+")
# Quoted absolute or relative paths (allows spaces inside quotes)
_QUOTED_RE = re.compile(r'["\']((?:/|\.\.?/|[A-Za-z0-9_.\-]+/)[A-Za-z0-9_.@+\-/ ()\u4e00-\u9fff]+\.[A-Za-z0-9]{2,6})["\']')

AUDIT_SCRIPT = r"""
import os, sys, json

paths = json.loads(sys.argv[1])
workdir = sys.argv[2]

results = {}
for p in paths:
    full = p if p.startswith("/") else os.path.join(workdir, p)
    info = {"path": p, "resolved": full, "exists": os.path.exists(full)}
    if os.path.exists(full):
        info["is_dir"] = os.path.isdir(full)
        try:
            st = os.stat(full)
            info["size"] = st.st_size
        except Exception as e:
            info["stat_err"] = str(e)
        ext = os.path.splitext(full)[1].lower()
        try:
            if info.get("is_dir"):
                listing = []
                for root, dirs, files in os.walk(full):
                    rel = os.path.relpath(root, full)
                    for fn in files:
                        if len(listing) < 80:
                            listing.append(os.path.join(rel, fn) if rel != "." else fn)
                info["dir_listing"] = listing
            elif ext == ".zip":
                import zipfile
                with zipfile.ZipFile(full) as zf:
                    bad = zf.testzip()
                    names = zf.namelist()
                    info["zip_ok"] = bad is None
                    info["zip_bad_member"] = bad
                    info["zip_members"] = names[:80]
                    info["zip_member_count"] = len(names)
            elif ext in (".xlsx", ".xlsm"):
                try:
                    import openpyxl
                    wb = openpyxl.load_workbook(full, read_only=True, data_only=False)
                    sheets = []
                    for s in wb.sheetnames[:15]:
                        ws = wb[s]
                        sheets.append(f"{s} ({ws.max_row}x{ws.max_column})")
                    info["xlsx_ok"] = True
                    info["xlsx_sheets"] = sheets
                    wb.close()
                    # CRITICAL: check cached formula values (data_only=True). openpyxl-written formulas have None cached values!
                    wb_f = openpyxl.load_workbook(full, read_only=True, data_only=False)
                    wb_v = openpyxl.load_workbook(full, read_only=True, data_only=True)
                    uncached = []
                    formula_count = 0
                    for sname in wb_f.sheetnames[:15]:
                        ws_f = wb_f[sname]
                        ws_v = wb_v[sname]
                        for row_f, row_v in zip(ws_f.iter_rows(values_only=True), ws_v.iter_rows(values_only=True)):
                            for vf, vv in zip(row_f, row_v):
                                if isinstance(vf, str) and vf.startswith("="):
                                    formula_count += 1
                                    if vv is None and len(uncached) < 12:
                                        uncached.append(f"{sname}:{vf[:40]}")
                    info["xlsx_formula_count"] = formula_count
                    info["xlsx_uncached_formula_samples"] = uncached
                    if uncached:
                        info["format_warning"] = (
                            f"CRITICAL: {formula_count} formulas found and at least {len(uncached)} have NO cached value (None under data_only=True). "
                            "openpyxl does NOT evaluate formulas! Either write computed numeric values directly into result cells (keep formulas in a separate 'Formulas' column or sheet), "
                            "OR recalculate and save with LibreOffice (soffice --headless --convert-to xlsx) before delivering."
                        )
                    wb_f.close()
                    wb_v.close()
                except Exception as e:
                    info["xlsx_ok"] = False
                    info["format_err"] = f"openpyxl: {e}"
            elif ext == ".docx":
                try:
                    import docx
                    d = docx.Document(full)
                    info["docx_ok"] = True
                    info["docx_paragraphs"] = len(d.paragraphs)
                    info["docx_tables"] = len(d.tables)
                    txt = "\n".join(par.text for par in d.paragraphs if par.text.strip())[:1200]
                    info["docx_head_preview"] = txt
                except Exception as e:
                    info["docx_ok"] = False
                    info["format_err"] = f"docx: {e}"
            elif ext == ".pdf":
                try:
                    import fitz
                    doc = fitz.open(full)
                    info["pdf_ok"] = True
                    info["pdf_pages"] = len(doc)
                    info["pdf_preview"] = doc[0].get_text()[:600] if len(doc) else ""
                    doc.close()
                except ImportError:
                    with open(full, "rb") as f:
                        head = f.read(8)
                    info["pdf_ok"] = head.startswith(b"%PDF")
                    if not head.startswith(b"%PDF"):
                        info["format_err"] = "Not a PDF header"
                except Exception as e:
                    info["pdf_ok"] = False
                    info["format_err"] = f"pdf: {e}"
            elif ext in (".ifc", ".ifc4"):
                with open(full, "rb") as f:
                    head = f.read(64)
                has_iso = b"ISO-10303-21" in head
                info["ifc_header_ok"] = has_iso
                if not has_iso:
                    info["format_err"] = f"IFC missing ISO-10303-21 header: {head[:30]!r}"
                try:
                    import ifcopenshell
                    f_obj = ifcopenshell.open(full)
                    prods = len(list(f_obj.by_type("IfcProduct")))
                    storeys = len(list(f_obj.by_type("IfcBuildingStorey")))
                    info["ifc_product_count"] = prods
                    info["ifc_storey_count"] = storeys
                except ImportError:
                    info["ifc_note"] = "ifcopenshell not installed in container"
                except Exception as e:
                    info["ifc_parse_error"] = str(e)[:200]
            elif ext == ".dxf":
                try:
                    import ezdxf
                    doc = ezdxf.readfile(full)
                    msp = doc.modelspace()
                    info["dxf_ok"] = True
                    info["dxf_entities"] = len(msp)
                except ImportError:
                    info["dxf_note"] = "ezdxf not installed in container"
                except Exception as e:
                    info["dxf_ok"] = False
                    info["format_err"] = f"dxf: {e}"
            elif ext in (".csv", ".txt", ".md", ".py", ".json"):
                with open(full, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                info["line_count"] = content.count("\n") + 1
                info["preview"] = content[:700]
                if ext == ".json":
                    try:
                        json.loads(content)
                        info["json_ok"] = True
                    except Exception as e:
                        info["json_ok"] = False
                        info["format_err"] = f"json: {e}"
        except Exception as e:
            info["inspect_err"] = f"{type(e).__name__}: {e}"
    else:
        alts = []
        rel = full.lstrip("/")
        for cand in ["/app/" + rel, "/" + rel, os.path.join(workdir, rel), full.replace("/filesystem/filesystem/", "/filesystem/")]:
            if cand != full and os.path.exists(cand):
                alts.append(cand)
        info["alternative_locations"] = alts
    results[p] = info

print("===AUDIT_JSON===" + json.dumps(results, ensure_ascii=False))
"""


_PYTHON_IDENT_PREFIXES = {
    "zipfile", "openpyxl", "os", "sys", "math", "json", "csv", "pathlib", "itertools", "numpy", "np",
    "docx", "fitz", "pymupdf", "ezdxf", "ifcopenshell", "shutil", "subprocess", "re", "io", "collections",
}


def extract_candidate_paths(instruction: str, workdir: str) -> list[str]:
    """Extract plausible deliverable file paths from task instruction text.

    Strict precision-first extraction (prevents false-MISSING hallucination pressure on the agent):
    - Priority 1: explicit absolute deliverable paths (`/filesystem/...`, `/app/...`, `/output/...` — excluding `/tmp/`).
    - Priority 2: backticked or quoted relative paths containing a `/` (e.g., `output/submission.zip`, `report/a.xlsx`).
    - Priority 3: bare filenames ONLY when backticked/quoted (never bare prose/code tokens like `zipfile.ZipFile`).
    - NEVER emit code identifiers (like `os.path`, `zipfile.Zip`) or input script names (`run.py`, `setup.py`).
    """
    candidates: list[str] = []
    seen: set[str] = set()

    def add(c: str) -> None:
        c = c.strip().strip("`'\"").rstrip(".,;:)")
        if len(c) < 3 or len(c) > 300:
            return
        if any(c.startswith(x) for x in ("/usr/", "/lib/", "/proc/", "/sys/", "/etc/", "/bin/", "/tmp/", "tmp/")):
            return
        # Reject Python module.attribute tokens (e.g. zipfile.ZipFile, os.path, ifcopenshell.file)
        if "/" not in c:
            # For bare filename like zipfile.ZipFile, stem before first dot is `zipfile`
            stem = c.rsplit(".", 1)[0].lower()
            head = c.split(".", 1)[0].lower()
            if head in _PYTHON_IDENT_PREFIXES or stem in _PYTHON_IDENT_PREFIXES:
                return
        low_c = c.lower()
        # Exclude obvious input/reference/template directories or task descriptor files (never deliverables)
        if any(seg in low_c for seg in ("/input/", "/inputs/", "/library/", "/templates/", "/project/", "/docs/")):
            if "/output/" not in low_c:
                return
        if low_c.endswith(("/task.md", "/task.toml", "/readme.md")) or low_c in ("task.md", "readme.md"):
            return
        # Skip pure directory paths (no file extension) unless they end with /output
        base_name = c.rstrip("/").rsplit("/", 1)[-1]
        if "." not in base_name and not low_c.rstrip("/").endswith("/output"):
            return
        if any(ch in c for ch in ("*", "{", "}", "<", ">", "|")):
            return
        if c in ("run.py", "setup.py", "test.py", "task.md"):
            return
        if c not in seen:
            seen.add(c)
            candidates.append(c)

    # Priority 1: explicit absolute paths
    for m in _ABS_NOSPACE_RE.finditer(instruction):
        add(m.group(0))

    # Priority 2 & 3: quoted/backticked paths with '/'
    for m in _QUOTED_RE.finditer(instruction):
        val = m.group(1)
        if "/" in val:
            add(val)
    for m in _BACKTICK_FILE_RE.finditer(instruction):
        add(m.group(1))

    # Bare filenames: backticked/quoted OR preceded by `named` (e.g., "named Bramwick_Commons_Screen_Memo.docx")
    for m in re.finditer(r"[`'\"]([^`'\s/]+\.(?:zip|ifc|ifc4|dxf|xlsx|csv|pdf|docx|md|py|json))[`'\"]", instruction):
        add(m.group(1))
    for m in re.finditer(r"\bnamed\s+([A-Za-z0-9_\-]+\.(?:zip|ifc|dxf|xlsx|csv|pdf|docx|md|py|json))\b", instruction):
        add(m.group(1))

    return candidates[:40]


def format_audit_summary(audit: dict[str, Any]) -> tuple[str, list[str]]:
    """Return human-readable summary and list of missing deliverables."""
    lines = []
    missing_critical = []
    for path, info in audit.items():
        if info.get("exists"):
            parts = [f"EXISTS {path} ({info.get('size', '?')} bytes)"]
            for k in (
                "zip_ok", "zip_member_count", "zip_members", "xlsx_ok", "xlsx_sheets",
                "xlsx_formula_count", "xlsx_uncached_formula_samples", "format_warning",
                "docx_ok", "docx_paragraphs", "docx_tables", "pdf_ok", "pdf_pages",
                "ifc_header_ok", "ifc_product_count", "ifc_storey_count", "dxf_ok",
                "dxf_entities", "line_count", "json_ok", "format_err", "ifc_parse_error",
                "dir_listing",
            ):
                if k in info:
                    v = info[k]
                    if isinstance(v, list) and len(v) > 15:
                        v = v[:15] + [f"... (+{len(v)-15} more)"]
                    if isinstance(v, str) and len(v) > 250:
                        v = v[:250] + "..."
                    parts.append(f"{k}={v}")
            line_s = "  - " + "; ".join(str(x) for x in parts)
            if len(line_s) > 1400:
                line_s = line_s[:1400] + " ..."
            lines.append(line_s)
        else:
            alts = info.get("alternative_locations") or []
            lines.append(f"  - MISSING {path}" + (f" (found at alternative: {alts})" if alts else ""))
            missing_critical.append(path)
    return "\n".join(lines) or "No candidate deliverable paths extracted from instruction.", missing_critical
