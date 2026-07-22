#!/usr/bin/env python3
"""
Optional: if the personal site RiskAttackHeatmap.tsx is present locally,
assert its BEST_NET matches data/quant_results.json.

Skips cleanly when the site path is not available (e.g. public clone).
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
QUANT = ROOT / "data" / "quant_results.json"

# Local monorepo layout only (not required for the public package)
SITE_CANDIDATES = [
    Path("/Users/zay/isaiah-bjork-website"),
    ROOT.parent.parent / "isaiah-bjork-website",
]

DISPLAY_PRICES = [0.001, 0.01, 0.05, 0.1, 0.2, 0.4, 0.6, 0.8, 0.9, 0.95, 0.99]


def extract_best_net_from_tsx(text: str) -> list[list[float]]:
    m = re.search(
        r"const BEST_NET: number\[\]\[\] = \[([\s\S]*?)\n\]",
        text,
    )
    assert m, "BEST_NET array not found in RiskAttackHeatmap.tsx"
    body = m.group(1)
    rows = []
    for match in re.finditer(r"\[([^\]]+)\]", body):
        nums = [float(x.strip()) for x in match.group(1).split(",") if x.strip()]
        if len(nums) >= 3:
            rows.append(nums)
    return rows


def main() -> int:
    assert QUANT.exists(), f"missing {QUANT} — run python3 quant_suite.py"

    heatmap_ts = None
    for site in SITE_CANDIDATES:
        candidate = site / "app" / "components" / "RiskAttackHeatmap.tsx"
        if candidate.exists():
            heatmap_ts = candidate
            break

    if heatmap_ts is None:
        print("heatmap site component not present; skip site sync check")
        # Still validate quant artifact has the display prices
        data = json.loads(QUANT.read_text())
        prices = {float(p) for p in data["heatmap"]["prices"]}
        for p in DISPLAY_PRICES:
            assert p in prices, f"missing price {p} in quant_results"
        print("quant_results display prices present OK")
        return 0

    data = json.loads(QUANT.read_text())
    prices = data["heatmap"]["prices"]
    mat = data["heatmap"]["best_net"]
    price_idx = {float(p): i for i, p in enumerate(prices)}

    expected = []
    for p in DISPLAY_PRICES:
        i = price_idx[p]
        expected.append([round(float(v), 1) for v in mat[i]])

    actual = extract_best_net_from_tsx(heatmap_ts.read_text())
    assert len(actual) == len(expected), (len(actual), len(expected))

    mismatches = []
    for i, (exp_row, act_row) in enumerate(zip(expected, actual)):
        assert len(exp_row) == len(act_row), (i, len(exp_row), len(act_row))
        for j, (e, a) in enumerate(zip(exp_row, act_row)):
            if abs(e - a) > 0.05:
                mismatches.append(
                    {
                        "price": DISPLAY_PRICES[i],
                        "col": j,
                        "expected": e,
                        "actual": a,
                        "delta": abs(e - a),
                    }
                )

    if mismatches:
        print("MISMATCHES", len(mismatches))
        for m in mismatches[:20]:
            print(m)
        return 1

    print(
        f"heatmap sync OK: {len(expected)} prices × {len(expected[0])} liqs "
        f"match quant_results.json (max |delta| ≤ 0.05)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
