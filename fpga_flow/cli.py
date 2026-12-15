"""fpga-flow command line.

Exit codes (so CI can tell failures apart):
  0  success
  1  quality gate or simulation failed
  2  bad configuration, or a report is missing / malformed
  3  a tool is missing or crashed
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

from . import gates, generate, parsers, runner
from .config import ConfigError, Project, load_project

EXIT_OK, EXIT_GATE, EXIT_INPUT, EXIT_TOOL = 0, 1, 2, 3


# --- helpers ----------------------------------------------------------------

def _build_dir(p: Project, arg: str | None) -> Path:
    return Path(arg).resolve() if arg else p.root / "build"


def _print_report(p: Project, metrics: dict, results: list[dict]) -> None:
    ok = gates.passed(results)
    print()
    print(f"  FPGA build report: {p.name}  ({metrics['tool']}, {p.part}, {p.clock_mhz:g} MHz)")
    if metrics["is_fixture"]:
        print("  !! SAMPLE DATA: these reports are test fixtures, not a real build !!")
    print("  " + "-" * 62)
    for r in results:
        value = r["value"]
        if value is None:
            value = "n/a"
        elif isinstance(value, float):
            value = f"{value:.8g}"
        print(f"  {r['gate']:<18} {value!s:>10}   limit {r['limit']:<12} {r['status']}")
    print("  " + "-" * 62)
    print(f"  RESULT: {'PASSED' if ok else 'FAILED'}")
    print()


def _analyze(p: Project, tool: str, reports: Path, json_out: Path, *, strict: bool = False) -> int:
    if tool == "yosys":
        metrics = parsers.parse_yosys_stat(reports / "yosys_stat.json", p.device)
        log = reports / "yosys.log"
    else:
        metrics = parsers.parse_vivado_reports(reports / "utilization.rpt", reports / "timing_summary.rpt")
        log = reports / "vivado.log"

    # A missing log is fine for fixtures, but a real build always produces one.
    if log.is_file():
        metrics.update(parsers.count_log_messages(log))
    elif not metrics["is_fixture"]:
        raise parsers.ReportError(f"build log not found: {log}")

    results = gates.evaluate(metrics, p.gates, strict=strict)
    _print_report(p, metrics, results)

    json_out.parent.mkdir(parents=True, exist_ok=True)
    json_out.write_text(json.dumps({
        "project": p.name,
        "part": p.part,
        "clock_mhz": p.clock_mhz,
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "status": "passed" if gates.passed(results) else "failed",
        "strict": strict,
        "metrics": metrics,
        "gates": results,
    }, indent=2))
    print(f"  JSON report: {json_out}")
    return EXIT_OK if gates.passed(results) else EXIT_GATE


# --- commands ---------------------------------------------------------------

def cmd_validate(p: Project, args) -> int:
    print(f"OK  {p.name}: top={p.top} part={p.part} clock={p.clock_mhz:g} MHz, {len(p.sources)} RTL file(s)")
    if p.device is None:
        print(f"note: no resource table for part {p.part}; utilization % will be unavailable")
    return EXIT_OK


def cmd_generate(p: Project, args) -> int:
    for kind, path in generate.write_all(p, _build_dir(p, args.build_dir)).items():
        print(f"generated {kind:<13} {path}")
    return EXIT_OK


def cmd_sim(p: Project, args) -> int:
    log = runner.simulate(p, _build_dir(p, args.build_dir))
    ok = runner.sim_passed(log)
    print(f"simulation {'PASSED' if ok else 'FAILED'}  (log: {log})")
    return EXIT_OK if ok else EXIT_GATE


def cmd_build(p: Project, args) -> int:
    build_dir = _build_dir(p, args.build_dir)
    generated = generate.write_all(p, build_dir, tool=args.tool)
    reports = runner.build(p, build_dir, args.tool, generated)
    print(f"{args.tool} synthesis done, reports in {reports}")
    return _analyze(p, args.tool, reports, build_dir / f"report_{args.tool}.json", strict=args.strict)


def cmd_analyze(p: Project, args) -> int:
    build_dir = _build_dir(p, args.build_dir)
    default = build_dir / ("reports" if args.tool == "yosys" else "vivado/reports")
    reports = Path(args.reports).resolve() if args.reports else default
    json_out = Path(args.json).resolve() if args.json else build_dir / f"report_{args.tool}.json"
    return _analyze(p, args.tool, reports, json_out, strict=args.strict)


def cmd_demo(p: Project, args) -> int:
    build_dir = _build_dir(p, args.build_dir)
    print("== 1. validate the spec")
    cmd_validate(p, args)
    print("\n== 2. generate Vivado Tcl, XDC and Yosys script from the spec")
    cmd_generate(p, args)
    print("\n== 3. simulate (Icarus Verilog, self-checking testbench)")
    if cmd_sim(p, args) != EXIT_OK:
        return EXIT_GATE
    print("\n== 4. synthesize for real with Yosys and apply the quality gates")
    args.tool = "yosys"
    code = cmd_build(p, args)
    fixtures = p.root / "tests" / "fixtures" / "vivado_pass"
    if fixtures.is_dir():
        print("\n== 5. parse Vivado-format reports (SAMPLE FIXTURES, Vivado not run)")
        _analyze(p, "vivado", fixtures, build_dir / "report_vivado_fixture.json")
    return code


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fpga-flow", description="Metadata-driven FPGA build automation.")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name, func, help_text):
        sp = sub.add_parser(name, help=help_text)
        sp.add_argument("config", help="path to project.yaml")
        sp.add_argument("--build-dir", help="output directory (default: <project>/build)")
        if name in ("build", "analyze", "demo"):
            sp.add_argument("-s", dest="strict", action="store_true",
                            help="fail missing metrics except Yosys timing (demo: real build only)")
        sp.set_defaults(func=func)
        return sp

    add("validate", cmd_validate, "check project.yaml")
    add("generate", cmd_generate, "generate Vivado Tcl, XDC and Yosys script")
    add("sim", cmd_sim, "run the testbench with Icarus Verilog")
    add("build", cmd_build, "synthesize, then analyze reports").add_argument(
        "--tool", choices=["yosys", "vivado"], default="yosys")
    an = add("analyze", cmd_analyze, "parse reports and apply quality gates")
    an.add_argument("--tool", choices=["yosys", "vivado"], default="yosys")
    an.add_argument("--reports", help="directory holding the reports")
    an.add_argument("--json", help="where to write the JSON report")
    add("demo", cmd_demo, "run the whole flow end to end")

    args = parser.parse_args(argv)
    try:
        project = load_project(args.config)
        return args.func(project, args)
    except ConfigError as exc:
        print("configuration error:", file=sys.stderr)
        for problem in exc.problems:
            print(f"  - {problem}", file=sys.stderr)
        return EXIT_INPUT
    except parsers.ReportError as exc:
        print(f"report error: {exc}", file=sys.stderr)
        return EXIT_INPUT
    except runner.ToolError as exc:
        print(f"tool error: {exc}", file=sys.stderr)
        return EXIT_TOOL
