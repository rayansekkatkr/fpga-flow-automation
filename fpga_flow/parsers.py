"""Parse EDA tool outputs into one common metrics dictionary.

- Yosys: read its JSON statistics (use the machine-readable format when a tool offers one).
- Vivado: parse the text reports (report_utilization, report_timing_summary),
  which is what you usually get from an existing flow.
- Logs: count ERROR / CRITICAL WARNING / WARNING lines.

Every parser raises ReportError on a missing or malformed file instead of
returning partial data: a quality gate must never pass because a number is missing.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

FIXTURE_MARKER = "FIXTURE"


class ReportError(Exception):
    """A required report is missing or cannot be parsed."""


def _read(path: Path) -> str:
    path = Path(path)
    if not path.is_file():
        raise ReportError(f"report not found: {path}")
    return path.read_text(errors="replace")


# --- Yosys ----------------------------------------------------------------

def parse_yosys_stat(path: Path, device: dict | None = None) -> dict:
    try:
        data = json.loads(_read(path))
        cells = data["design"]["num_cells_by_type"]
    except (json.JSONDecodeError, KeyError, TypeError) as exc:
        raise ReportError(f"malformed Yosys stat JSON {path}: {exc}") from exc

    # Yosys keeps inverters as INV cells; Vivado maps each one to a LUT1.
    luts = sum(n for cell, n in cells.items() if re.fullmatch(r"LUT[1-6]|INV", cell))
    ffs = sum(n for cell, n in cells.items() if re.fullmatch(r"FD[RSCP]E(_1)?", cell))

    metrics = {
        "tool": "yosys",
        "source": str(path),
        "is_fixture": FIXTURE_MARKER in str(data.get("creator", "")),
        "luts": luts,
        "ffs": ffs,
        "carry4": cells.get("CARRY4", 0),
        "cells_by_type": dict(cells),
        "lut_percent": None,
        "ff_percent": None,
        "wns_ns": None,  # Yosys does no timing analysis
        "tns_ns": None,
    }
    if device:
        metrics["lut_percent"] = 100.0 * luts / device["luts"]
        metrics["ff_percent"] = 100.0 * ffs / device["ffs"]
    return metrics


# --- Vivado ---------------------------------------------------------------

def _table_rows(text: str) -> dict[str, tuple[int, int]]:
    """Read '| Site Type | Used | ... | Available | Util% |' rows.

    Columns are taken by position from both ends (name, used ... available, util%)
    because Vivado versions add or drop middle columns such as 'Prohibited'.
    Post-synthesis reports mark estimated rows with a footnote star ('Slice LUTs*').
    """
    rows: dict[str, tuple[int, int]] = {}
    for line in text.splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) < 4:
            continue
        name, used, avail = cells[0].rstrip("*").strip(), cells[1], cells[-2]
        if used.isdigit() and avail.isdigit():
            rows.setdefault(name, (int(used), int(avail)))
    return rows


def parse_vivado_utilization(path: Path) -> dict:
    text = _read(path)
    rows = _table_rows(text)

    lut = rows.get("Slice LUTs") or rows.get("CLB LUTs")  # 7-series vs UltraScale naming
    ff = rows.get("Slice Registers") or rows.get("CLB Registers")
    if not lut or not ff:
        raise ReportError(f"no LUT/register rows found in utilization report {path}")
    if lut[1] == 0 or ff[1] == 0:
        raise ReportError(f"zero 'Available' resources in utilization report {path}")

    return {
        "luts": lut[0],
        "ffs": ff[0],
        "lut_percent": 100.0 * lut[0] / lut[1],
        "ff_percent": 100.0 * ff[0] / ff[1],
        "is_fixture": FIXTURE_MARKER in text,
    }


def parse_vivado_timing_summary(path: Path) -> dict:
    text = _read(path)
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if "WNS(ns)" in line and "TNS(ns)" in line:
            # header, then a dashes line, then the values
            for value_line in lines[i + 1 : i + 4]:
                fields = value_line.split()
                if fields and not set(value_line.strip()) <= {"-", " "}:
                    if fields[0].upper() == "NA":
                        raise ReportError(
                            f"timing was not analyzed in {path} (WNS is NA): is the clock constrained?"
                        )
                    try:
                        return {
                            "wns_ns": float(fields[0]),
                            "tns_ns": float(fields[1]),
                            "failing_endpoints": int(fields[2]),
                            "is_fixture": FIXTURE_MARKER in text,
                        }
                    except (ValueError, IndexError) as exc:
                        raise ReportError(f"malformed timing summary values in {path}: {value_line!r}") from exc
    raise ReportError(f"no 'Design Timing Summary' table found in {path}")


def parse_vivado_reports(utilization: Path, timing: Path) -> dict:
    util = parse_vivado_utilization(utilization)
    tim = parse_vivado_timing_summary(timing)
    util_fixture = util.pop("is_fixture")
    timing_fixture = tim.pop("is_fixture")
    return {
        "tool": "vivado",
        "source": f"{utilization}, {timing}",
        "is_fixture": util_fixture or timing_fixture,
        **util,
        **tim,
    }


# --- Logs -----------------------------------------------------------------

def count_log_messages(path: Path) -> dict:
    counts = {"errors": 0, "critical_warnings": 0, "warnings": 0}
    for line in _read(path).splitlines():
        s = line.lstrip()
        if s.startswith("ERROR"):
            counts["errors"] += 1
        elif s.startswith("CRITICAL WARNING"):
            counts["critical_warnings"] += 1
        elif s.startswith("WARNING"):
            counts["warnings"] += 1
    return counts
