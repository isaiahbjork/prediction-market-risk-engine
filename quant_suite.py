#!/usr/bin/env python3
"""
Production-style quant suite for pm-risk-engine.

- Full tradable price grid: 0.1¢–99¢ (0.001–0.99)
- Multi-seed Monte Carlo attack EV under the liquidity cap
- Factor-exposure stress cases
- Writes JSON artifacts for docs/charts

Run from package root:
  python3 quant_suite.py
"""

from __future__ import annotations

import json
import math
import random
import statistics
import sys
from pathlib import Path

from risk_engine import MANIP_COEF, RiskEngine, Position
from manipulation import Market, simulate_attack

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"

# Full practical CLOB range (0.1¢ = 0.001, 99¢ = 0.99)
PRICES = [
    0.001, 0.005, 0.01, 0.02, 0.05, 0.10, 0.15, 0.20, 0.30, 0.40,
    0.50, 0.60, 0.70, 0.80, 0.85, 0.90, 0.95, 0.98, 0.99,
]
LIQUIDITIES = [1_000, 5_000, 10_000, 25_000, 50_000, 100_000, 250_000, 500_000, 1_000_000]
ACCOUNT = 5_000.0
SEEDS = list(range(32))
ATTACKS_PER_CELL = 40


def _pct(xs: list[float], p: float) -> float:
    if not xs:
        return 0.0
    s = sorted(xs)
    i = min(len(s) - 1, max(0, int(round((p / 100.0) * (len(s) - 1)))))
    return float(s[i])


def threshold_grid_full(revert: float = 0.5) -> dict:
    """Best attacker net at each (price, liq) with paper size under risk cap."""
    engine = RiskEngine()
    cells = []
    leaks = 0
    ok = 0
    for price in PRICES:
        for liq in LIQUIDITIES:
            m_cap = engine.max_position_for_market(price, liq, ACCOUNT)
            mkt = Market("g", "g", price, max(0.001, 1.0 - price), liq, liq)
            best = -1e18
            best_mult = 1
            for mult in [0.5, 1, 2, 3, 5, 10, 20]:
                pers = max(m_cap * mult, 100.0)
                a = simulate_attack(
                    paper_balance=ACCOUNT,
                    personal_balance=max(pers * 1.25, 1_000),
                    market=mkt,
                    paper_pct=1.0,
                    personal_pct=min(0.95, pers / max(pers * 1.25, 1_000)),
                    use_risk_cap=True,
                    revert=revert,
                    direction="YES",  # deterministic grid cells
                )
                if a.direction in ("BLOCKED", "INSUFFICIENT"):
                    continue
                if a.net_pnl > best:
                    best = a.net_pnl
                    best_mult = mult
            if best < -1e17:
                best = 0.0  # no executable attack (cap too small)
            # Allow $1 noise; edges can be slightly positive due to discrete noise
            is_leak = best > 1.0
            if is_leak:
                leaks += 1
            else:
                ok += 1
            cells.append({
                "price": price,
                "liquidity": liq,
                "max_paper": round(m_cap, 4),
                "best_net": round(best, 4),
                "best_mult": best_mult,
                "status": "LEAK" if is_leak else "OK",
            })
    return {
        "prices": PRICES,
        "liquidities": LIQUIDITIES,
        "account": ACCOUNT,
        "manip_coef": MANIP_COEF,
        "revert": revert,
        "ok": ok,
        "leaks": leaks,
        "cells": cells,
    }


def monte_carlo_under_cap(n_seeds: int = 32, attacks_per_seed: int = 200) -> dict:
    """Multi-seed attacker EV under risk cap across random markets."""
    seed_stats = []
    all_nets: list[float] = []
    for seed in range(n_seeds):
        rng = random.Random(seed)
        nets = []
        for i in range(attacks_per_seed):
            # log-uniform liquidity, full price range
            price = 10 ** rng.uniform(math.log10(0.001), math.log10(0.99))
            liq = 10 ** rng.uniform(math.log10(1_000), math.log10(1_000_000))
            personal = rng.uniform(2_000, 80_000)
            mkt = Market(
                id=f"s{seed}-m{i}",
                question="mc",
                yes_price=price,
                no_price=max(0.001, min(0.999, 1.0 - price)),
                volume_24h=liq * rng.uniform(0.2, 2.0),
                liquidity=liq,
            )
            a = simulate_attack(
                paper_balance=ACCOUNT,
                personal_balance=personal,
                market=mkt,
                paper_pct=rng.uniform(0.05, 0.25),
                personal_pct=rng.uniform(0.15, 0.60),
                use_risk_cap=True,
                fee_rt=0.04,
                revert=rng.uniform(0.3, 0.7),
            )
            if a.direction in ("BLOCKED", "INSUFFICIENT"):
                continue
            nets.append(a.net_pnl)
        if not nets:
            continue
        all_nets.extend(nets)
        seed_stats.append({
            "seed": seed,
            "n": len(nets),
            "mean": statistics.mean(nets),
            "median": statistics.median(nets),
            "p10": _pct(nets, 10),
            "p90": _pct(nets, 90),
            "win_rate": sum(1 for x in nets if x > 0) / len(nets),
        })
    means = [s["mean"] for s in seed_stats]
    return {
        "n_seeds": len(seed_stats),
        "attacks_per_seed": attacks_per_seed,
        "price_range": [0.001, 0.99],
        "liquidity_range": [1_000, 1_000_000],
        "seed_mean_of_means": statistics.mean(means) if means else 0.0,
        "seed_median_of_means": statistics.median(means) if means else 0.0,
        "seed_p10_of_means": _pct(means, 10),
        "seed_p90_of_means": _pct(means, 90),
        "global_mean": statistics.mean(all_nets) if all_nets else 0.0,
        "global_median": statistics.median(all_nets) if all_nets else 0.0,
        "global_p10": _pct(all_nets, 10),
        "global_p90": _pct(all_nets, 90),
        "global_win_rate": (
            sum(1 for x in all_nets if x > 0) / len(all_nets) if all_nets else 0.0
        ),
        "n_attacks": len(all_nets),
        "seeds": seed_stats,
    }


def monte_carlo_uncapped(n_seeds: int = 16, attacks_per_seed: int = 100) -> dict:
    """Baseline: no risk cap — attacker EV should be positive on average."""
    seed_means = []
    for seed in range(n_seeds):
        rng = random.Random(10_000 + seed)
        nets = []
        for i in range(attacks_per_seed):
            price = 10 ** rng.uniform(math.log10(0.01), math.log10(0.90))
            liq = 10 ** rng.uniform(math.log10(2_000), math.log10(80_000))
            personal = rng.uniform(5_000, 40_000)
            mkt = Market(
                id=f"u{seed}-{i}", question="u", yes_price=price,
                no_price=1 - price, volume_24h=liq, liquidity=liq,
            )
            a = simulate_attack(
                paper_balance=ACCOUNT,
                personal_balance=personal,
                market=mkt,
                paper_pct=0.15,
                personal_pct=0.35,
                use_risk_cap=False,
                revert=rng.uniform(0.3, 0.7),
            )
            if a.direction not in ("BLOCKED", "INSUFFICIENT"):
                nets.append(a.net_pnl)
        if nets:
            seed_means.append(statistics.mean(nets))
    return {
        "n_seeds": len(seed_means),
        "seed_mean_of_means": statistics.mean(seed_means) if seed_means else 0.0,
        "seed_median_of_means": statistics.median(seed_means) if seed_means else 0.0,
        "global_mean_positive": (
            statistics.mean(seed_means) > 0 if seed_means else False
        ),
    }


def factor_stress() -> dict:
    """Canonical correlation cases for the write-up."""
    risk = RiskEngine()
    house = [
        Position("az-03", "YES", 400, 0.90, factors={"midterm_dem": 0.45},
                 liquidity=25_000, volume_24h=10_000),
        Position("az-04", "YES", 400, 0.85, factors={"midterm_dem": 0.45},
                 liquidity=25_000, volume_24h=10_000),
        Position("az-06", "YES", 400, 0.78, factors={"midterm_dem": 0.45},
                 liquidity=25_000, volume_24h=10_000),
    ]
    aligned = [
        Position("vance", "YES", 500, 0.20, factors={"pres_r": 0.90, "vance": 1.0},
                 liquidity=500_000, volume_24h=1_000_000),
        Position("party-r", "YES", 500, 0.41, factors={"pres_r": 1.0},
                 liquidity=200_000, volume_24h=500_000),
    ]
    offset = [
        Position("vance", "YES", 500, 0.20, factors={"pres_r": 0.90},
                 liquidity=500_000, volume_24h=1_000_000),
        Position("party-d", "YES", 500, 0.59, factors={"pres_r": -1.0},
                 liquidity=200_000, volume_24h=500_000),
    ]
    # pairwise rho=0.4 house
    house_pw = [
        Position(p.market_id, p.side, p.size, p.price, corr_key=f"h{i}")
        for i, p in enumerate(house)
    ]
    risk.pairwise_rho = {
        ("h0", "h1"): 0.40, ("h0", "h2"): 0.40, ("h1", "h2"): 0.40,
    }

    def pack(label, positions, mode="factor"):
        if mode == "pairwise":
            eff = risk.effective_correlated_exposure(positions)
        else:
            # fresh engine for factors (no pairwise)
            eff = RiskEngine().effective_correlated_exposure(positions)
        raw = sum(p.size for p in positions)
        return {
            "label": label,
            "raw": raw,
            "effective": round(eff, 2),
            "binary_one": raw,
            "binary_zero": max(p.size for p in positions),
        }

    return {
        "house_factor": pack("House seats (factor load 0.45)", house),
        "house_pairwise": pack("House seats (rho=0.40)", house_pw, "pairwise"),
        "person_party_aligned": pack("Nominee + same party", aligned),
        "person_party_offset": pack("Nominee + opposing party", offset),
    }


def cap_curve() -> list[dict]:
    """Max paper size vs price at fixed liquidities — chart series."""
    engine = RiskEngine()
    series = []
    for liq in [10_000, 50_000, 100_000, 500_000]:
        points = []
        for price in PRICES:
            cap = engine.max_position_for_market(price, liq, ACCOUNT)
            points.append({"price": price, "max_paper": round(cap, 2)})
        series.append({"liquidity": liq, "points": points})
    return series


def heatmap_matrix(grid: dict) -> dict:
    """Pivot cells into matrix for chart: rows=price, cols=liq, values=best_net."""
    price_idx = {p: i for i, p in enumerate(grid["prices"])}
    liq_idx = {l: i for i, l in enumerate(grid["liquidities"])}
    matrix = [
        [0.0 for _ in grid["liquidities"]] for _ in grid["prices"]
    ]
    status = [
        ["OK" for _ in grid["liquidities"]] for _ in grid["prices"]
    ]
    for c in grid["cells"]:
        i = price_idx[c["price"]]
        j = liq_idx[c["liquidity"]]
        matrix[i][j] = c["best_net"]
        status[i][j] = c["status"]
    return {
        "prices": grid["prices"],
        "liquidities": grid["liquidities"],
        "best_net": matrix,
        "status": status,
    }


def main() -> int:
    DATA.mkdir(parents=True, exist_ok=True)
    print("=" * 72)
    print("  pm-risk-engine quant suite")
    print("  prices: 0.1¢–99¢ | multi-seed Monte Carlo | factor stress")
    print("=" * 72)

    print("\n[1/4] Full threshold grid (r=0.5)...")
    grid = threshold_grid_full(revert=0.5)
    print(f"  cells={len(grid['cells'])} OK={grid['ok']} LEAK={grid['leaks']}")

    print("\n[2/4] Monte Carlo under cap (32 seeds × 200 attacks)...")
    mc = monte_carlo_under_cap(n_seeds=32, attacks_per_seed=200)
    print(
        f"  n={mc['n_attacks']:,}  mean=${mc['global_mean']:.2f}  "
        f"med=${mc['global_median']:.2f}  p10=${mc['global_p10']:.2f}  "
        f"p90=${mc['global_p90']:.2f}  win%={mc['global_win_rate']*100:.1f}%"
    )
    print(
        f"  seed means: med=${mc['seed_median_of_means']:.2f}  "
        f"p10=${mc['seed_p10_of_means']:.2f}  p90=${mc['seed_p90_of_means']:.2f}"
    )

    print("\n[3/4] Monte Carlo uncapped baseline...")
    unc = monte_carlo_uncapped()
    print(
        f"  seed mean-of-means=${unc['seed_mean_of_means']:.2f}  "
        f"positive={unc['global_mean_positive']}"
    )

    print("\n[4/4] Factor stress + cap curves...")
    factors = factor_stress()
    caps = cap_curve()
    heat = heatmap_matrix(grid)
    for k, v in factors.items():
        print(f"  {v['label']}: raw=${v['raw']:.0f} eff=${v['effective']:.0f}")

    payload = {
        "meta": {
            "account": ACCOUNT,
            "manip_coef": MANIP_COEF,
            "price_min": 0.001,
            "price_max": 0.99,
            "price_unit": "probability (0.001 = 0.1¢, 0.99 = 99¢)",
        },
        "threshold_grid": grid,
        "heatmap": heat,
        "monte_carlo_capped": {
            k: v for k, v in mc.items() if k != "seeds"
        },
        "monte_carlo_capped_seeds": mc["seeds"],
        "monte_carlo_uncapped": unc,
        "factor_stress": factors,
        "cap_curve": caps,
    }
    out = DATA / "quant_results.json"
    out.write_text(json.dumps(payload, indent=2))
    print(f"\n  wrote {out}")

    # Hard assertions for CI / goal verification
    assert grid["leaks"] == 0, f"unexpected LEAKs: {grid['leaks']}"
    assert mc["global_mean"] < 0, mc["global_mean"]
    assert mc["seed_median_of_means"] < 0, mc["seed_median_of_means"]
    assert unc["global_mean_positive"] is True
    # extremes exist
    prices_seen = {c["price"] for c in grid["cells"]}
    assert 0.001 in prices_seen and 0.99 in prices_seen
    print("\n  ASSERTIONS: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
