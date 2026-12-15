"""Quality gates: decide if a build is acceptable, like a SonarQube gate for hardware.

Strict mode fails missing metrics, except for timing on synthesis-only Yosys runs.
"""
from __future__ import annotations

PASS, FAIL, SKIP = "PASS", "FAIL", "SKIP"


def evaluate(metrics: dict, gates: dict, *, strict: bool = False) -> list[dict]:
    checks = [
        ("Timing (WNS)", "wns_ns", ">=", gates["min_wns_ns"], "ns"),
        ("LUT utilization", "lut_percent", "<=", gates["max_lut_percent"], "%"),
        ("FF utilization", "ff_percent", "<=", gates["max_ff_percent"], "%"),
        ("Build errors", "errors", "<=", gates["max_errors"], ""),
    ]
    results = []
    for name, key, op, limit, unit in checks:
        value = metrics.get(key)
        if value is None:
            unsupported = key == "wns_ns" and metrics.get("tool") == "yosys"
            status = FAIL if strict and not unsupported else SKIP
        elif op == ">=":
            status = PASS if value >= limit else FAIL
        else:
            status = PASS if value <= limit else FAIL
        results.append({"gate": name, "value": value, "limit": f"{op} {limit:g}{unit}", "status": status})
    return results


def passed(results: list[dict]) -> bool:
    return all(r["status"] != FAIL for r in results)
