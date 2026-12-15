# fpga-flow-automation

[![CI](https://github.com/rayansekkatkr/fpga-flow-automation/actions/workflows/ci.yml/badge.svg)](https://github.com/rayansekkatkr/fpga-flow-automation/actions/workflows/ci.yml)

A small, working proof of concept of **metadata-driven FPGA build automation**:
one YAML specification drives script generation, simulation, synthesis, EDA report parsing
and CI quality gates.

```mermaid
flowchart LR
    Y[project.yaml<br/>single source of truth] --> V[validate]
    V --> G[generate]
    G --> T[Vivado Tcl + XDC<br/>non-project mode]
    G --> S[Yosys script]
    Y --> SIM[Icarus Verilog<br/>self-checking testbench]
    S --> B[Yosys synthesis<br/>xc7 family]
    T -. needs Vivado .-> VB[Vivado build]
    B --> P[report parsers]
    VB -.-> P
    P --> Q{quality gates}
    Q -->|pass| J[JSON report + exit 0]
    Q -->|fail| F[exit 1 = CI fails]
```

## Quick start

```bash
sudo apt install yosys iverilog        # macOS: brew install yosys icarus-verilog
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
make demo                               # whole flow end to end
make test                               # unit tests (or just: pytest)
```

Python 3.9+. Without Yosys and Icarus Verilog, everything except the real simulation/synthesis still runs (that test is skipped).

Commands (`python -m fpga_flow <command> project.yaml`, or `fpga-flow` after `pip install -e .`):

| Command | What it does |
|---|---|
| `validate` | Checks the spec and reports every problem at once |
| `generate` | Writes `build/vivado/build.tcl`, `build/constraints/timing.xdc`, `build/yosys/synth.ys` |
| `sim` | Compiles and runs the testbench, reads `TEST PASSED` / `TEST FAILED` |
| `build --tool yosys\|vivado` | Generates, synthesizes, then analyzes |
| `analyze --tool yosys\|vivado [--reports DIR]` | Parses reports, applies gates, writes `build/report_<tool>.json` |
| `demo` | validate → generate → sim → Yosys build → gates, then parses the Vivado sample fixtures |

Exit codes: `0` success, `1` gate or simulation failed, `2` bad config or missing/malformed report, `3` tool missing or crashed.

### Strict checks in CI

`make ci` enables strict checks with `-s`. The flag works with `build`, `analyze` and `demo`. To run the Yosys build locally, use
`python -m fpga_flow build project.yaml -s`.

- Missing resource percentages (for example, an unknown device capacity) fail strict checks. Without this flag, missing metrics show as `SKIP`.
- Yosys does not measure timing, so its WNS check always shows as `SKIP`. A missing real build log remains an input error. When analyzing a fixture without a log, strict mode fails the missing error count.
- `demo -s` applies strict checks to the actual build. The sample Vivado analysis is illustrative and runs separately.
- Gates use unrounded percentages. For example, 16,641 of 20,800 LUTs exceeds an 80% limit even though it rounds to 80.00%.

## Sample output (real Yosys run)

```
  FPGA build report: packet_counter  (yosys, xc7a35tcpg236-1, 100 MHz)
  --------------------------------------------------------------
  Timing (WNS)              n/a   limit >= 0ns       SKIP
  LUT utilization   0.028846154   limit <= 80%       PASS
  FF utilization     0.19230769   limit <= 80%       PASS
  Build errors                0   limit <= 0         PASS
  --------------------------------------------------------------
  RESULT: PASSED
```

`python -m fpga_flow analyze project.yaml --tool vivado --reports tests/fixtures/vivado_fail`
shows a failing build (negative WNS, LUTs over 80 %, one ERROR line) and exits with code 1.

## What is real and what is not

| Part | Status |
|---|---|
| Spec validation, Tcl/XDC/Yosys generation | Real, unit-tested |
| Simulation (Icarus Verilog) | Real run |
| Synthesis (Yosys `synth_xilinx`, 7-series) | Real run, real parsed statistics |
| Vivado Tcl script | Generated, **never executed** (no Vivado installed). With Vivado and Artix-7 support: `python -m fpga_flow build project.yaml --tool vivado` |
| Vivado reports | **Hand-written fixtures** in Vivado's text format, marked `FIXTURE`; the tool prints a SAMPLE DATA banner for them |
| GitHub Actions | Runs on every push: unit tests, simulation, Yosys synthesis and gates; `build/` uploaded as an artifact |

## Design choices

- **SSOT**: Icarus receives the same clock period as the XDC via the testbench parameter `CLOCK_PERIOD_NS`. The period is rounded to 1 ps. Vivado uses the exact part. Yosys derives the family from that part and performs synthesis without timing constraints.
- **Vivado non-project mode**: the flow is one plain Tcl script, easy to diff, review and run in CI.
- **Machine-readable first**: Yosys statistics are read from `stat -json`; Vivado reports are parsed from text, as in most existing flows. Table columns are read by position from both ends because Vivado versions add or remove middle columns.
- **Fail loudly**: a missing or malformed report is an error (exit 2), never a silent pass. A gate whose metric the tool cannot give (WNS from Yosys) is `SKIP`, not `PASS`.
- **Real report quirks handled**: post-synthesis rows marked `Slice LUTs*`, UltraScale `CLB LUTs` naming, and `NA` timing when no clock is constrained (reported as an error, not a pass).
- **Fixtures are always labelled**: sample reports carry a `FIXTURE` marker that ends up in the JSON report (`is_fixture: true`).
- **Small dependency set**: PyYAML only; no framework, database or frontend.

## Limitations

- Yosys does no timing analysis, so WNS/TNS come only from Vivado reports.
- No board pin constraints: Vivado place and route do not need them, `write_bitstream` does (unconstrained I/O DRC errors).
- Yosys script generation supports Xilinx 7-series targets (`xc7a`, `xc7k`, `xc7s`, `xc7v`, `xc7z`). Other targets produce a configuration error in `generate` and Yosys builds. A Vivado build generates only its own inputs.
- Resource capacities are known for a few parts only (`fpga_flow/config.py`).

## Next steps

- JSON Schema for `project.yaml`, shared with the hardware team.
- Generate register maps (C header, Verilog, docs) from the same spec.
- Pin constraints from a CSV pin map; enable `write_bitstream`.
- nextpnr-xilinx or a Vivado runner in CI for real timing numbers.
- Trend metrics per commit (utilization and WNS over time).

## Layout

```
project.yaml            spec (single source of truth)
rtl/packet_counter.v    packet / beat / error counters (streaming interface)
tb/packet_counter_tb.v  self-checking testbench
fpga_flow/              config, generate, runner, parsers, gates, cli
tests/                  pytest suite + labelled fixtures
Makefile, .github/workflows/ci.yml
```
