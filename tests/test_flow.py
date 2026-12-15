import json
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
    assert m["lut_percent"] == pytest.approx(100 * 18240 / 20800)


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


@pytest.mark.parametrize("clock", ["null", ".nan", ".inf", "false", "0", "-1"])
def test_invalid_clock_is_a_config_error(tmp_path, clock, capsys):
    spec = tmp_path / "project.yaml"
    (tmp_path / "top.v").touch()
    spec.write_text(f"project: {{name: demo, top: top, part: xc7a35t, clock_mhz: {clock}}}\nsources: [top.v]\n")
    assert main(["validate", str(spec)]) == 2
    assert "project.clock_mhz" in capsys.readouterr().err


def test_yosys_precision_and_fixture_flag(project, tmp_path):
    path = tmp_path / "stat.json"
    for count, expected in [(16640, gates.PASS), (16641, gates.FAIL)]:
        cells = {"LUT6": count}
        path.write_text(json.dumps({"design": {"num_cells_by_type": cells}}))
        metrics = parsers.parse_yosys_stat(path, project.device)
        assert metrics["is_fixture"] is False
        assert gates.evaluate(metrics, project.gates)[1]["status"] == expected
    assert parsers.parse_yosys_stat(FIX / "yosys_stat.json")["is_fixture"] is True


def test_vivado_precision(project, tmp_path):
    report = tmp_path / "utilization.rpt"
    report.write_text("| Slice LUTs | 16641 | 20800 | 80.00 |\n| Slice Registers | 33281 | 41600 | 80.00 |\n")
    metrics = parsers.parse_vivado_utilization(report)
    assert [r["status"] for r in gates.evaluate(metrics, project.gates)[1:3]] == [gates.FAIL, gates.FAIL]


def test_strict_analysis_requires_capacity_but_not_yosys_timing(tmp_path):
    (tmp_path / "top.v").touch()
    reports = tmp_path / "build/reports"
    reports.mkdir(parents=True)
    (reports / "yosys.log").touch()
    shutil.copy(FIX / "yosys_stat.json", reports)
    config = tmp_path / "project.yaml"
    output = tmp_path / "build/report_yosys.json"
    args = ["analyze", str(config)]
    config.write_text("project: {name: demo, top: top, part: xc7a50t, clock_mhz: 100}\nsources: [top.v]\n")
    assert main(args) == 0
    assert main(args + ["-s"]) == 1
    result = json.loads(output.read_text())
    assert result["status"] == "failed"
    assert [r["status"] for r in result["gates"]] == ["SKIP", "FAIL", "FAIL", "PASS"]
    config.write_text(config.read_text().replace("xc7a50t", "xc7a35t"))
    assert main(args + ["-s"]) == 0


def test_unsupported_family_does_not_generate_an_xc7_script(project, tmp_path):
    project.part = "unsupported"
    with pytest.raises(ConfigError, match="unsupported"):
        generate.write_all(project, tmp_path)
    assert not (tmp_path / "yosys/synth.ys").exists()
    assert "vivado_tcl" in generate.write_all(project, tmp_path, tool="vivado")


@pytest.mark.skipif(not shutil.which("iverilog"), reason="iverilog not installed")
def test_simulation_uses_configured_clock(project, tmp_path):
    project.clock_mhz = 200
    assert "create_clock -period 5.000" in generate.timing_xdc(project)
    log = runner.simulate(project, tmp_path)
    assert runner.sim_passed(log)
    assert "Clock period: 5.000 ns" in log.read_text()


def test_mixed_vivado_reports_keep_fixture_marker(tmp_path):
    timing = tmp_path / "timing.rpt"
    timing.write_text((FIX / "vivado_pass/timing_summary.rpt").read_text().replace("FIXTURE", ""))
    metrics = parsers.parse_vivado_reports(FIX / "vivado_pass/utilization.rpt", timing)
    assert metrics["is_fixture"] is True
