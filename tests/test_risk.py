#!/usr/bin/env python3
"""Tests drive shipped risk_engine + manipulation APIs (full price range)."""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from risk_engine import RiskEngine, Position, MANIP_COEF
from manipulation import simulate_attack, Market, price_impact
from quant_suite import threshold_grid_full, monte_carlo_under_cap, factor_stress


def test_manip_formula_mid():
    risk = RiskEngine()
    m = risk.max_position_for_market(0.30, 100_000, 5_000)
    assert abs(m - min(1_250, MANIP_COEF * 0.30 * 100_000)) < 1e-6


def test_cap_at_extreme_low_price():
    risk = RiskEngine()
    # 0.1¢ on $100k liq
    m = risk.max_position_for_market(0.001, 100_000, 5_000)
    expected = MANIP_COEF * 0.001 * 100_000  # 25.5
    assert abs(m - expected) < 1e-6
    assert m < 50


def test_cap_at_extreme_high_price():
    risk = RiskEngine()
    # 99¢ — high-accuracy 2% of $5k = $100 dominates huge liq
    m = risk.max_position_for_market(0.99, 1_000_000, 5_000)
    assert m <= 5_000 * 0.02 + 1e-9


def test_pairwise_identical_key():
    risk = RiskEngine()
    a = Position("m1", "YES", 100, 0.5, corr_key="x")
    b = Position("m2", "YES", 100, 0.5, corr_key="x")
    assert abs(risk.effective_correlated_exposure([a, b]) - 200) < 1e-6


def test_orthogonal():
    risk = RiskEngine()
    a = Position("m1", "YES", 100, 0.5, corr_key="x")
    c = Position("m3", "YES", 100, 0.5, corr_key="y")
    assert abs(risk.effective_correlated_exposure([a, c]) - math.sqrt(2 * 100**2)) < 1e-6


def test_hedge_cancels():
    risk = RiskEngine()
    a = Position("m1", "YES", 100, 0.5, corr_key="x")
    d = Position("m4", "NO", 100, 0.5, corr_key="x")
    assert abs(risk.effective_correlated_exposure([a, d])) < 1e-6


def test_factor_model():
    risk = RiskEngine()
    p1 = Position("a", "YES", 400, 0.5, factors={"f": 0.5})
    p2 = Position("b", "YES", 400, 0.5, factors={"f": 0.5})
    assert abs(risk.effective_correlated_exposure([p1, p2]) - 400) < 1e-6


def test_full_grid_zero_leaks():
    grid = threshold_grid_full(revert=0.5)
    assert 0.001 in grid["prices"] and 0.99 in grid["prices"]
    assert grid["leaks"] == 0, f"leaks={grid['leaks']}"
    assert grid["ok"] == len(grid["cells"])


def test_monte_carlo_capped_negative_ev():
    # Smaller than suite default but multi-seed
    mc = monte_carlo_under_cap(n_seeds=8, attacks_per_seed=80)
    assert mc["n_attacks"] > 100
    assert mc["global_mean"] < 0
    assert mc["seed_median_of_means"] < 0


def test_attack_under_cap_single_cell():
    mkt = Market("m", "q", 0.40, 0.60, 50_000, 50_000)
    nets = []
    for _ in range(50):
        a = simulate_attack(
            paper_balance=5_000,
            personal_balance=20_000,
            market=mkt,
            use_risk_cap=True,
            revert=0.5,
        )
        if a.direction not in ("BLOCKED", "INSUFFICIENT"):
            nets.append(a.net_pnl)
    assert nets and sum(nets) / len(nets) < 0


def test_price_impact_linear():
    assert abs(price_impact(100_000, 1_000) - 0.01) < 1e-9
    assert price_impact(1_000, 10_000) == 0.50


def test_factor_stress_shapes():
    f = factor_stress()
    assert f["house_factor"]["effective"] < f["house_factor"]["raw"]
    assert f["person_party_offset"]["effective"] < f["person_party_aligned"]["effective"]


def test_quant_results_artifact_if_present():
    path = ROOT / "data" / "quant_results.json"
    if not path.exists():
        return
    data = json.loads(path.read_text())
    assert data["threshold_grid"]["leaks"] == 0
    assert data["meta"]["price_min"] == 0.001
    assert data["meta"]["price_max"] == 0.99
    assert data["monte_carlo_capped"]["global_mean"] < 0


if __name__ == "__main__":
    test_manip_formula_mid()
    test_cap_at_extreme_low_price()
    test_cap_at_extreme_high_price()
    test_pairwise_identical_key()
    test_orthogonal()
    test_hedge_cancels()
    test_factor_model()
    test_price_impact_linear()
    test_factor_stress_shapes()
    test_attack_under_cap_single_cell()
    test_full_grid_zero_leaks()
    test_monte_carlo_capped_negative_ev()
    test_quant_results_artifact_if_present()
    print("all tests passed")
