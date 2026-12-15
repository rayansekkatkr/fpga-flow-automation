"""Load and validate project.yaml, the Single Source of Truth.

Validation collects every problem instead of stopping at the first one,
so a hardware engineer can fix the file in one pass.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# Resource capacity of the devices we know about (from the Xilinx 7-series datasheet).
# Used to turn raw cell counts into utilization percentages.
DEVICES = {
    "xc7a35t": {"luts": 20800, "ffs": 41600},
    "xc7a100t": {"luts": 63400, "ffs": 126800},
    "xc7z020": {"luts": 53200, "ffs": 106400},
}

DEFAULT_GATES = {
    "min_wns_ns": 0.0,
    "max_lut_percent": 80.0,
    "max_ff_percent": 80.0,
    "max_errors": 0,
}


class ConfigError(Exception):
    """project.yaml is missing, malformed or inconsistent."""

    def __init__(self, problems: list[str]):
        self.problems = problems
        super().__init__("; ".join(problems))


@dataclass
class Project:
    name: str
    top: str
    part: str
    clock_mhz: float
    clock_port: str
    sources: list[Path]
    tb_top: str | None
    tb_sources: list[Path]
    gates: dict
    root: Path
    device: dict | None = field(default=None)

    @property
    def clock_period_ns(self) -> float:
        return round(1000.0 / self.clock_mhz, 3)

    @property
    def yosys_family(self) -> str:
        # Only generate scripts for the 7-series devices supported by this flow.
        match = re.match(r"(xc7)(?:[aksz]|v[hx]?)[0-9]", self.part.lower())
        if not match:
            raise ConfigError([f"unsupported Yosys target {self.part!r}: expected a Xilinx 7-series part"])
        return match.group(1)

    def rel(self, path: Path) -> str:
        """Path relative to the project root, as written in generated scripts."""
        return path.relative_to(self.root).as_posix()


def device_for_part(part: str) -> dict | None:
    for prefix, resources in DEVICES.items():
        if part.lower().startswith(prefix):
            return resources
    return None


def load_project(path: str | Path) -> Project:
    path = Path(path)
    if not path.is_file():
        raise ConfigError([f"config file not found: {path}"])
    try:
        data = yaml.safe_load(path.read_text())
    except yaml.YAMLError as exc:
        raise ConfigError([f"invalid YAML in {path}: {exc}"]) from exc
    if not isinstance(data, dict):
        raise ConfigError([f"{path} must contain a YAML mapping"])

    root = path.resolve().parent
    problems: list[str] = []

    proj = data.get("project")
    if not isinstance(proj, dict):
        problems.append("missing 'project' section")
        proj = {}
    for key in ("name", "top", "part", "clock_mhz"):
        if key not in proj:
            problems.append(f"project.{key} is required")

    clock = proj.get("clock_mhz")
    if "clock_mhz" in proj:
        if (isinstance(clock, bool) or not isinstance(clock, (int, float))
                or not 0 < clock <= 1_000_000 or not math.isfinite(1000.0 / clock)):
            problems.append(f"project.clock_mhz must give a finite period of at least 1 ps, got {clock!r}")

    sources = _file_list(data.get("sources"), "sources", root, problems, required=True)

    tb = data.get("testbench") or {}
    if not isinstance(tb, dict):
        problems.append("testbench must be a mapping")
        tb = {}
    tb_sources = _file_list(tb.get("sources"), "testbench.sources", root, problems, required=False)
    if tb_sources and not tb.get("top"):
        problems.append("testbench.top is required when testbench.sources is set")

    gates = dict(DEFAULT_GATES)
    user_gates = data.get("quality_gates") or {}
    if not isinstance(user_gates, dict):
        problems.append("quality_gates must be a mapping")
        user_gates = {}
    for key, value in user_gates.items():
        if key not in DEFAULT_GATES:
            problems.append(f"unknown quality gate: {key} (valid: {', '.join(DEFAULT_GATES)})")
        elif not isinstance(value, (int, float)) or isinstance(value, bool) or not math.isfinite(value):
            problems.append(f"quality_gates.{key} must be a finite number, got {value!r}")
        else:
            gates[key] = value

    if problems:
        raise ConfigError(problems)

    part = str(proj["part"])
    return Project(
        name=str(proj["name"]),
        top=str(proj["top"]),
        part=part,
        clock_mhz=float(clock),
        clock_port=str(proj.get("clock_port", "clk")),
        sources=sources,
        tb_top=tb.get("top"),
        tb_sources=tb_sources,
        gates=gates,
        root=root,
        device=device_for_part(part),
    )


def _file_list(value, label, root, problems, required):
    if value is None:
        if required:
            problems.append(f"'{label}' must list at least one file")
        return []
    if not isinstance(value, list) or not value:
        problems.append(f"'{label}' must be a non-empty list of files")
        return []
    files = []
    for item in value:
        p = (root / str(item)).resolve()
        if not p.is_file():
            problems.append(f"{label}: file not found: {item}")
        files.append(p)
    return files
