#!/usr/bin/env python3
"""Minimal order gate example. Run from package root: python3 examples/basic_gate.py"""

from __future__ import annotations
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from risk_engine import RiskEngine, Position

risk = RiskEngine()
account = 5_000.0
balance = 5_000.0
open_positions: list[Position] = []

orders = [
    Position("m1", "YES", 400, 0.40, liquidity=80_000, volume_24h=40_000,
             corr_key="event-a", factors={"theme": 0.5}),
    Position("m2", "YES", 400, 0.55, liquidity=80_000, volume_24h=40_000,
             corr_key="event-b", factors={"theme": 0.5}),
    Position("m3", "YES", 400, 0.48, liquidity=80_000, volume_24h=40_000,
             corr_key="event-c", factors={"theme": 0.5}),
]

for order in orders:
    ok, reason, det = risk.check_trade(account, balance, order, open_positions)
    print(f"{order.market_id}: {ok} ({reason})  eff={det.get('effective_corr_exposure', 0):.0f}")
    if ok:
        open_positions.append(order)
        # paper: lock stake
        balance -= order.size
