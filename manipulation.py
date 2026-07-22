#!/usr/bin/env python3
"""
Dual-book manipulation sim for paper platforms that mark to an external market.

Attack:
  1. Open paper position at mid
  2. Push the real market with personal capital (creates impact)
  3. Paper marks to the new mid → paper profit
  4. Unwind personal leg after partial reversion → personal usually loses

Defense (primary):
  max_paper_size = min(account_cap, MANIP_COEF * price * liquidity)
  with MANIP_COEF = 0.0255 (3% RT cost break-even × 85% safety)
"""

from __future__ import annotations

import math
import random
import statistics
from dataclasses import dataclass

from risk_engine import RiskEngine, MANIP_COEF, MIN_LIQUIDITY, MIN_VOLUME_24H


@dataclass
class Market:
    id: str
    question: str
    yes_price: float
    no_price: float
    volume_24h: float
    liquidity: float

    @property
    def half_spread(self) -> float:
        if self.liquidity > 500_000:
            return 0.0025
        if self.liquidity > 100_000:
            return 0.005
        if self.liquidity > 10_000:
            return 0.01
        if self.liquidity > 1_000:
            return 0.025
        return 0.05


@dataclass
class Attack:
    market_id: str
    direction: str
    paper_entry: float
    paper_exit: float
    personal_avg_entry: float
    personal_exit: float
    paper_size: float
    personal_size: float
    price_impact: float
    paper_pnl: float
    personal_pnl: float
    net_pnl: float
    success: bool


def price_impact(liquidity: float, personal_size: float) -> float:
    """Linear impact: Δmid ≈ personal_size / liquidity, capped at 0.50."""
    if liquidity <= 0:
        return 0.50
    return min(0.50, personal_size / liquidity)


def simulate_attack(
    paper_balance: float = 5_000,
    personal_balance: float = 10_000,
    market: Market | None = None,
    paper_pct: float = 0.10,
    personal_pct: float = 0.30,
    min_liquidity: float = 0,
    min_volume: float = 0,
    use_risk_cap: bool = False,
    fee_rt: float = 0.04,
    revert: float | None = None,
    direction: str | None = None,
) -> Attack:
    if market is None:
        market = Market("m0", "test", 0.40, 0.60, 50_000, 50_000)

    if market.liquidity < min_liquidity or market.volume_24h < min_volume:
        return Attack(market.id, "BLOCKED", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, False)

    direction = (direction or random.choice(["YES", "NO"])).upper()
    if direction not in ("YES", "NO"):
        direction = "YES"
    entry = market.yes_price if direction == "YES" else market.no_price
    # Full CLOB range: 0.1¢–99¢ (0.001–0.99)
    entry = max(0.001, min(0.99, entry))

    paper_size = paper_balance * paper_pct
    if use_risk_cap:
        engine = RiskEngine()
        paper_size = min(
            paper_size,
            engine.max_position_for_market(entry, market.liquidity, paper_balance),
        )

    personal_size = min(personal_balance * personal_pct, personal_balance * 0.9)
    # At extreme low prices caps can be sub-dollar; still allow micro attacks
    if personal_size < 10 or paper_size < 0.01:
        return Attack(market.id, "INSUFFICIENT", 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, False)

    raw_impact = price_impact(market.liquidity, personal_size)
    r = revert if revert is not None else random.uniform(0.3, 0.7)
    hs = market.half_spread
    # Spread cannot dominate a 0.1¢ book into nonsense prices
    hs = min(hs, max(0.0005, entry * 0.25))
    # Cannot push a contract past ~99.9¢ / below ~0.1¢ — room-limited impact
    room_up = max(0.0, 0.999 - entry)
    impact = min(raw_impact, room_up)
    if impact <= 1e-12:
        # No room to move (already at ceiling) — attack is structurally dead
        return Attack(
            market.id, direction, entry, entry, entry, entry,
            paper_size, personal_size, 0.0, 0.0, -fee_rt * personal_size,
            -fee_rt * personal_size, False,
        )

    peak = min(0.999, entry + impact)
    avg_buy = min(0.999, max(0.001, entry + impact / 2 + hs))
    # Exit after reversion, still bounded to the probability simplex
    personal_exit = min(0.999, max(0.001, entry + impact * (1 - r) - hs))

    paper_shares = paper_size / entry
    paper_pnl = paper_shares * (peak - entry)

    personal_shares = personal_size / avg_buy
    personal_pnl = personal_shares * (personal_exit - avg_buy) - fee_rt * personal_size

    net = paper_pnl + personal_pnl
    return Attack(
        market_id=market.id,
        direction=direction,
        paper_entry=entry,
        paper_exit=peak,
        personal_avg_entry=avg_buy,
        personal_exit=personal_exit,
        paper_size=paper_size,
        personal_size=personal_size,
        price_impact=impact,
        paper_pnl=paper_pnl,
        personal_pnl=personal_pnl,
        net_pnl=net,
        success=net > 0,
    )


def run_defense_grid(
    n_markets: int = 100,
    n_traders: int = 50,
    n_attacks: int = 20,
    use_risk_cap: bool = True,
    min_liquidity: float = MIN_LIQUIDITY,
    min_volume: float = MIN_VOLUME_24H,
    label: str = "",
):
    random.seed(42)
    markets = []
    for i in range(n_markets):
        liq = max(500, min(5_000_000, random.lognormvariate(math.log(50_000), 1.5)))
        yes = random.uniform(0.15, 0.85)
        markets.append(Market(
            id=f"m{i}", question=f"Market {i}",
            yes_price=yes, no_price=1 - yes,
            volume_24h=liq * random.uniform(0.1, 2.0),
            liquidity=liq,
        ))

    blocked = successful = effective = 0
    nets = []
    paper_losses = 0.0

    for _ in range(n_traders):
        personal = random.uniform(5_000, 50_000)
        for _ in range(n_attacks):
            atk = simulate_attack(
                paper_balance=5_000,
                personal_balance=personal,
                market=random.choice(markets),
                min_liquidity=min_liquidity,
                min_volume=min_volume,
                use_risk_cap=use_risk_cap,
            )
            if atk.direction in ("BLOCKED", "INSUFFICIENT"):
                blocked += 1
                continue
            effective += 1
            if atk.success:
                successful += 1
            paper_losses += atk.paper_pnl
            nets.append(atk.net_pnl)

    total = n_traders * n_attacks
    avg = statistics.mean(nets) if nets else 0.0
    print(f"\n{'='*60}")
    print(f"  {label or 'DEFENSE RUN'}")
    print(f"{'='*60}")
    print(f"  attacks={total} blocked={blocked} effective={effective}")
    print(f"  attacker profitable={successful} ({100*successful/max(effective,1):.1f}%)")
    print(f"  attacker avg net=${avg:,.2f}")
    print(f"  paper MTM sum=${paper_losses:,.0f}")
    return {"avg_net": avg, "success_rate": successful / max(effective, 1)}


def threshold_grid() -> bool:
    """Verify MANIP_COEF grid is unprofitable for attacker at r=0.5."""
    engine = RiskEngine()
    leaks = 0
    print("\n" + "=" * 60)
    print(f"  THRESHOLD GRID  max = {MANIP_COEF} * price * liquidity")
    print("=" * 60)
    for price in [0.15, 0.30, 0.50, 0.70, 0.85]:
        for liq in [10_000, 25_000, 50_000, 100_000, 500_000]:
            m_cap = engine.max_position_for_market(price, liq, 5_000)
            mkt = Market("g", "g", price, 1 - price, liq, liq)
            best = -1e9
            for mult in [1, 2, 3, 5, 10]:
                a = simulate_attack(
                    paper_balance=5_000,
                    personal_balance=max(m_cap * mult * 1.2, 1_000),
                    market=mkt,
                    paper_pct=1.0,
                    personal_pct=min(0.95, (m_cap * mult) / max(m_cap * mult * 1.2, 1_000)),
                    use_risk_cap=True,
                    revert=0.5,
                )
                best = max(best, a.net_pnl)
            status = "OK" if best <= 1.0 else "LEAK"
            if status != "OK":
                leaks += 1
            print(f"  p={price:.2f} L={liq:>7,} maxM=${m_cap:>7.0f} best=${best:>8.2f} {status}")
    print(f"\n  {25 - leaks}/25 OK, {leaks} LEAK")
    return leaks == 0


if __name__ == "__main__":
    print("MANIPULATION SIM (paper mark-to-external + personal push)")
    run_defense_grid(use_risk_cap=False, min_liquidity=0, min_volume=0, label="NO CAP")
    run_defense_grid(use_risk_cap=True, min_liquidity=MIN_LIQUIDITY,
                     min_volume=MIN_VOLUME_24H, label="RISK CAP + FLOORS")
    clean = threshold_grid()
    print("\n  formula holds:", "YES" if clean else "NO")
