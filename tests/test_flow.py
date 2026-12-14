import shutil
from pathlib import Path

import pytest

from fpga_flow import gates, generate, parsers, runner
from fpga_flow.cli import main
from fpga_flow.config import ConfigError, load_project

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "tests" / "fixtures"
CONFIG = ROOT / "project.yaml"


@pytest.fixture
def project():
    return load_project(CONFIG)


# --- configuration --------------------------------------------------------

def test_valid_config(project):
    assert project.top == "packet_counter"
    assert project.clock_period_ns == 10.0
    assert project.device == {"luts": 20800, "ffs": 41600}


def test_invalid_config_reports_every_problem(tmp_path):
    bad = tmp_path / "project.yaml"
    bad.write_text("project:\n  name: x\n  clock_mhz: -5\nsources: [missing.v]\nquality_gates: {max_foo: 1}\n")
    with pytest.raises(ConfigError) as exc:
        load_project(bad)
    text = " ".join(exc.value.problems)
    for expected in ("project.top", "project.part", "clock_mhz", "missing.v", "max_foo", "valid: min_wns_ns"):
        assert expected in text


def test_missing_config_exit_code(tmp_path):
    assert main(["validate", str(tmp_path / "nope.yaml")]) == 2


# --- generation -----------------------------------------------------------

def test_generated_scripts_follow_the_spec(project):
    xdc = generate.timing_xdc(project)
    tcl = generate.vivado_tcl(project, "build/constraints/timing.xdc", "build/vivado/reports")
    ys = generate.yosys_script(project, "s.json", "n.json")
    assert "create_clock -period 10.000" in xdc and "[get_ports clk]" in xdc
    assert "set part      xc7a35tcpg236-1" in tcl
    assert "read_verilog rtl/packet_counter.v" in tcl
    assert "report_timing_summary" in tcl and "route_design" in tcl
    assert "synth_xilinx -top packet_counter" in ys


# --- parsers --------------------------------------------------------------

def test_parse_vivado_pass_fixture():
    m = parsers.parse_vivado_reports(FIX / "vivado_pass/utilization.rpt", FIX / "vivado_pass/timing_summary.rpt")
    assert m["luts"] == 12 and m["ffs"] == 80
    assert m["wns_ns"] == 6.217 and m["tns_ns"] == 0.0
    assert m["is_fixture"] is True  # sample data is always flagged


def test_parse_vivado_fail_fixture():
    m = parsers.parse_vivado_reports(FIX / "vivado_fail/utilization.rpt", FIX / "vivado_fail/timing_summary.rpt")
    assert m["wns_ns"] == -0.412 and m["failing_endpoints"] == 12
    assert m["lut_percent"] == pytest.approx(87.69)


def test_parse_yosys_stat(project):
    m = parsers.parse_yosys_stat(FIX / "yosys_stat.json", project.device)
    assert m["luts"] == 6       # LUT2 + 2x LUT3 + 3x INV
    assert m["ffs"] == 80       # 32 + 32 + 16 counter bits
    assert m["wns_ns"] is None  # Yosys gives no timing


def test_log_counts():
    c = parsers.count_log_messages(FIX / "vivado_fail/vivado.log")
    assert c == {"errors": 1, "critical_warnings": 1, "warnings": 1}


@pytest.mark.parametrize("path", ["broken/utilization.rpt", "does_not_exist.rpt"])
def test_bad_reports_raise(path):
    with pytest.raises(parsers.ReportError):
        parsers.parse_vivado_utilization(FIX / path)


def test_post_synthesis_utilization_rows_with_footnote_star(tmp_path):
    # Post-synthesis reports mark estimated rows as 'Slice LUTs*'
    text = (FIX / "vivado_pass/utilization.rpt").read_text()
    text = text.replace("| Slice LUTs              |", "| Slice LUTs*             |")
    report = tmp_path / "post_synth_utilization.rpt"
    report.write_text(text)
    assert parsers.parse_vivado_utilization(report)["luts"] == 12


def test_unconstrained_design_timing_is_an_error(tmp_path):
    # Vivado prints NA in the summary when no clock is constrained
    lines = (FIX / "vivado_pass/timing_summary.rpt").read_text().splitlines()
    lines = [("        NA           NA                     NA" if line.strip().startswith("6.217") else line) for line in lines]
    report = tmp_path / "timing_summary.rpt"
    report.write_text("\n".join(lines))
    with pytest.raises(parsers.ReportError, match="not analyzed"):
        parsers.parse_vivado_timing_summary(report)


# --- quality gates and CLI exit codes --------------------------------------

def test_missing_metric_is_skipped_not_passed(project):
    results = gates.evaluate({"wns_ns": None, "lut_percent": 1, "ff_percent": 1, "errors": 0}, project.gates)
    assert results[0]["status"] == gates.SKIP
    assert gates.passed(results)


@pytest.mark.parametrize("fixture, code", [("vivado_pass", 0), ("vivado_fail", 1), ("broken", 2)])
def test_analyze_exit_codes(fixture, code, tmp_path):
    args = ["analyze", str(CONFIG), "--tool", "vivado", "--reports", str(FIX / fixture), "--json", str(tmp_path / "r.json")]
    assert main(args) == code


def test_missing_vivado_gives_a_real_install_hint(monkeypatch):
    monkeypatch.setattr(runner.shutil, "which", lambda tool: None)
    with pytest.raises(runner.ToolError, match="settings64.sh"):
        runner.require("vivado")


# --- real tools (skipped when not installed) -------------------------------

@pytest.mark.skipif(not (shutil.which("iverilog") and shutil.which("yosys")), reason="iverilog/yosys not installed")
def test_real_simulation_and_synthesis(tmp_path):
    build = str(tmp_path / "build")
    assert main(["sim", str(CONFIG), "--build-dir", build]) == 0
    assert main(["build", str(CONFIG), "--tool", "yosys", "--build-dir", build]) == 0
