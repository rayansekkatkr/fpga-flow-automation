"""Quality gates: decide if a build is acceptable, like a SonarQube gate for hardware.

A gate whose metric the tool cannot provide is SKIPPED, never PASSED
(e.g. Yosys reports no timing, so the WNS gate is skipped for Yosys runs).
"""
from __future__ import annotations

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"


def evaluate(metrics: dict, gates: dict) -> list[dict]:
    checks = [
        ("Timing (WNS)", metrics.get("wns_ns"), ">=", gates["min_wns_ns"], "ns"),
        ("LUT utilization", metrics.get("lut_percent"), "<=", gates["max_lut_percent"], "%"),
        ("FF utilization", metrics.get("ff_percent"), "<=", gates["max_ff_percent"], "%"),
        ("Build errors", metrics.get("errors"), "<=", gates["max_errors"], ""),
    ]
    results = []
    for name, value, op, limit, unit in checks:
        if value is None:
            status = SKIP
        elif op == ">=":
            status = PASS if value >= limit else FAIL
        else:
            status = PASS if value <= limit else FAIL
        results.append({"gate": name, "value": value, "limit": f"{op} {limit:g}{unit}", "status": status})
    return results


def passed(results: list[dict]) -> bool:
    return all(r["status"] != FAIL for r in results)
