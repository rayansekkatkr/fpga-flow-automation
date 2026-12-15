"""Run external EDA tools (Icarus Verilog, Yosys, Vivado) and report clearly when they are missing."""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .config import Project


class ToolError(Exception):
    """A required tool is not installed, or it ran and failed."""


INSTALL_HINTS = {
    "yosys": "install it with 'sudo apt install yosys' (macOS: 'brew install yosys')",
    "iverilog": "install it with 'sudo apt install iverilog' (macOS: 'brew install icarus-verilog')",
    "vvp": "it ships with Icarus Verilog: 'sudo apt install iverilog' (macOS: 'brew install icarus-verilog')",
    "vivado": "install AMD Vivado, then 'source <install dir>/settings64.sh' to put it on PATH, or use --tool yosys",
}


def require(tool: str) -> str:
    path = shutil.which(tool)
    if not path:
        raise ToolError(f"'{tool}' not found on PATH: {INSTALL_HINTS.get(tool, 'install it first')}.")
    return path


def _run(cmd: list[str], cwd: Path, log: Path) -> subprocess.CompletedProcess:
    log.parent.mkdir(parents=True, exist_ok=True)
    proc = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, check=False)
    log.write_text(proc.stdout + proc.stderr)
    return proc


def simulate(p: Project, build_dir: Path) -> Path:
    """Compile and run the self-checking testbench. Returns the log path."""
    if not p.tb_sources:
        raise ToolError("no testbench defined in project.yaml")
    require("iverilog")
    require("vvp")
    sim_dir = build_dir / "sim"
    sim_dir.mkdir(parents=True, exist_ok=True)
    binary = sim_dir / f"{p.tb_top}.vvp"
    files = [str(s) for s in p.sources + p.tb_sources]

    period = f"-P{p.tb_top}.CLOCK_PERIOD_NS={p.clock_period_ns:.3f}"
    cmd = ["iverilog", "-g2012", "-s", p.tb_top, period, "-o", str(binary), *files]
    comp = _run(cmd, p.root, sim_dir / "compile.log")
    if comp.returncode != 0:
        raise ToolError(f"iverilog compilation failed, see {sim_dir / 'compile.log'}")

    log = build_dir / "reports" / "sim.log"
    run = _run(["vvp", "-n", str(binary)], p.root, log)
    if run.returncode != 0:
        raise ToolError(f"simulation crashed, see {log}")
    return log


def sim_passed(log: Path) -> bool:
    text = log.read_text()
    return "TEST PASSED" in text and "TEST FAILED" not in text


def build(p: Project, build_dir: Path, tool: str, generated: dict[str, Path]) -> Path:
    """Run synthesis with the chosen tool. Returns the directory holding its reports."""
    if tool == "yosys":
        require("yosys")
        reports = build_dir / "reports"
        reports.mkdir(parents=True, exist_ok=True)
        proc = _run(["yosys", "-q", "-s", str(generated["yosys_script"])], p.root, reports / "yosys.log")
        if proc.returncode != 0:
            raise ToolError(f"Yosys failed (exit {proc.returncode}), see {reports / 'yosys.log'}")
        return reports

    if tool == "vivado":
        require("vivado")
        reports = build_dir / "vivado" / "reports"
        proc = _run(
            ["vivado", "-mode", "batch", "-nojournal", "-nolog", "-source", str(generated["vivado_tcl"])],
            p.root,
            reports / "vivado.log",
        )
        if proc.returncode != 0:
            raise ToolError(f"Vivado failed (exit {proc.returncode}), see {reports / 'vivado.log'}")
        return reports

    raise ToolError(f"unknown tool: {tool}")
