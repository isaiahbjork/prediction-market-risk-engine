#!/usr/bin/env python3
"""
pm-risk-engine — prediction market risk primitives

Continuous correlation (ρ ∈ [-1, 1] or factor loadings), not binary.
Liquidity-scaled position caps against paper/real dual-book manipulation.
High-accuracy (near-certain) size limits. Neg-risk group exposure.

Use for: paper trading platforms, market makers, portfolio risk, any system
that is short a trader book against event contracts.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Optional


# ============================================================
# CONFIG
# ============================================================

# Anti-manipulation: break-even under impact ≈ size/liq, ~3% RT costs,
# 50% reversion → M < 0.03 * price * liquidity.
# 85% safety margin → 0.03 * 0.85 = 0.0255
MANIP_COEF = 0.0255
MANIP_SAFETY = 0.85  # documented; baked into MANIP_COEF

MIN_LIQUIDITY = 10_000
MIN_VOLUME_24H = 5_000

MAX_POS_PCT = 0.25
MAX_MARKET_PCT = 0.10
MAX_GROUP_PCT = 0.15          # same multi-outcome event group
MAX_CORR_EFFECTIVE_PCT = 0.20 # portfolio effective exposure after ρ
MAX_OPEN_POSITIONS = 20

# Near-certain markets: tighter caps (yield-farm / high-accuracy defense)
HIGH_ACC_LIMITS = (
    (0.90, 0.02),  # 90c+ → 2% of account
    (0.85, 0.03),  # 85c+ → 3%
    (0.80, 0.05),  # 80c+ → 5%
)


# ============================================================
# EXAMPLE CORRELATION GRAPH (hand-labeled; discovery is separate)
# ============================================================
#
# ρ is signed comovement of YES-style legs.
#
# House seats same cycle / state: partial (national swing) — not 0, not 1.
# Person-winner vs party-winner: high but not 1 (other nominees can win).

CORRELATION_EXAMPLES = {
    ("az-03-dem-yes", "az-04-dem-yes"): 0.40,
    ("az-03-dem-yes", "az-06-dem-yes"): 0.40,
    ("az-04-dem-yes", "az-06-dem-yes"): 0.40,
    ("az-03-dem-yes", "az-04-rep-yes"): -0.40,
    ("vance-2028-yes", "party-2028-rep-yes"): 0.85,
    ("vance-2028-yes", "party-2028-dem-yes"): -0.85,
    ("newsom-2028-yes", "party-2028-dem-yes"): 0.80,
    ("vance-2028-yes", "newsom-2028-yes"): -0.55,
}


def example_rho(a: str, b: str) -> float:
    if a == b:
        return 1.0
    key = (a, b) if (a, b) in CORRELATION_EXAMPLES else (b, a)
    return CORRELATION_EXAMPLES.get(key, 0.0)


# ============================================================
# DATA
# ============================================================

@dataclass
class Position:
    market_id: str
    side: str              # "YES" or "NO"
    size: float            # USD stake / notional at risk
    price: float
    # Factor loadings: factor_id → weight in [-1, 1]
    # Positive = position profits when factor resolves true.
    factors: dict[str, float] = field(default_factory=dict)
    corr_key: str = ""     # key into pairwise ρ table
    group_id: str = ""     # multi-outcome event group
    liquidity: float = 0.0
    volume_24h: float = 0.0


# ============================================================
# RISK ENGINE
# ============================================================

class RiskEngine:
    """
    Continuous-correlation risk checks for event-contract books.

    Typical gate order:
      1. Open position count
      2. Min liquidity / volume
      3. Liquidity-scaled max position (manip_coef * price * liq)
      4. High-accuracy price caps (80c+)
      5. Per-trade / per-market concentration
      6. Multi-outcome group exposure
      7. Correlated effective exposure (ρ or factors)
    """

    def __init__(
        self,
        max_pos_pct: float = MAX_POS_PCT,
        max_market_pct: float = MAX_MARKET_PCT,
        max_group_pct: float = MAX_GROUP_PCT,
        max_corr_pct: float = MAX_CORR_EFFECTIVE_PCT,
        max_open: int = MAX_OPEN_POSITIONS,
        min_liquidity: float = MIN_LIQUIDITY,
        min_volume: float = MIN_VOLUME_24H,
        manip_coef: float = MANIP_COEF,
        pairwise_rho: Optional[dict[tuple[str, str], float]] = None,
    ):
        self.max_pos_pct = max_pos_pct
        self.max_market_pct = max_market_pct
        self.max_group_pct = max_group_pct
        self.max_corr_pct = max_corr_pct
        self.max_open = max_open
        self.min_liquidity = min_liquidity
        self.min_volume = min_volume
        self.manip_coef = manip_coef
        self.pairwise_rho = pairwise_rho or dict(CORRELATION_EXAMPLES)

    def max_position_for_market(
        self, price: float, liquidity: float, account_size: float
    ) -> float:
        """min(account max, high-acc cap, manip_coef * price * liquidity)."""
        if price <= 0 or liquidity <= 0:
            return 0.0
        liq_cap = self.manip_coef * price * liquidity
        acct_cap = account_size * self.max_pos_pct
        for thresh, pct in HIGH_ACC_LIMITS:
            if price >= thresh:
                acct_cap = min(acct_cap, account_size * pct)
                break
        return min(liq_cap, acct_cap)

    def high_accuracy_cap(self, price: float, account_size: float) -> float:
        for thresh, pct in HIGH_ACC_LIMITS:
            if price >= thresh:
                return account_size * pct
        return account_size * self.max_pos_pct

    def rho(self, key_a: str, key_b: str) -> float:
        if not key_a or not key_b:
            return 0.0
        if key_a == key_b:
            return 1.0
        if (key_a, key_b) in self.pairwise_rho:
            return self.pairwise_rho[(key_a, key_b)]
        if (key_b, key_a) in self.pairwise_rho:
            return self.pairwise_rho[(key_b, key_a)]
        return 0.0

    def signed_notional(self, pos: Position) -> float:
        return pos.size if pos.side.upper() == "YES" else -pos.size

    def effective_correlated_exposure(
        self, positions: list[Position], candidate: Optional[Position] = None
    ) -> float:
        """
        Effective exposure under continuous correlation.

        Factor model (preferred when loadings exist):
          E_f = Σ size_i * side_i * loading_{i,f}
          effective = sqrt(Σ E_f²)

        Pairwise ρ on corr_key:
          Var = Σ_i Σ_j w_i w_j ρ_ij
          effective = sqrt(max(Var, 0))
        """
        book = list(positions)
        if candidate is not None:
            book.append(candidate)
        if not book:
            return 0.0

        if any(p.factors for p in book):
            factor_exp: dict[str, float] = {}
            for p in book:
                s = self.signed_notional(p)
                if p.factors:
                    for f, load in p.factors.items():
                        factor_exp[f] = factor_exp.get(f, 0.0) + s * load
                else:
                    factor_exp[f"_solo_{p.market_id}"] = (
                        factor_exp.get(f"_solo_{p.market_id}", 0.0) + s
                    )
            return math.sqrt(sum(e * e for e in factor_exp.values()))

        n = len(book)
        w = [self.signed_notional(p) for p in book]
        keys = [p.corr_key or p.market_id for p in book]
        var = 0.0
        for i in range(n):
            for j in range(n):
                var += w[i] * w[j] * self.rho(keys[i], keys[j])
        return math.sqrt(max(var, 0.0))

    def group_exposure(self, positions: list[Position], group_id: str) -> float:
        if not group_id:
            return 0.0
        return sum(p.size for p in positions if p.group_id == group_id)

    def check_trade(
        self,
        account_size: float,
        balance: float,
        candidate: Position,
        open_positions: list[Position],
    ) -> tuple[bool, str, dict]:
        """Returns (allowed, reason, details)."""
        details: dict = {}
        bal = max(balance, 1e-9)
        acct = max(account_size, 1e-9)

        if len(open_positions) >= self.max_open:
            return False, "max_positions", details

        if candidate.liquidity and candidate.liquidity < self.min_liquidity:
            return False, "min_liquidity", {
                "liquidity": candidate.liquidity,
                "min": self.min_liquidity,
            }

        if candidate.volume_24h and candidate.volume_24h < self.min_volume:
            return False, "min_volume", {
                "volume_24h": candidate.volume_24h,
                "min": self.min_volume,
            }

        max_mkt = self.max_position_for_market(
            candidate.price, candidate.liquidity or 1e12, acct
        )
        details["max_position_for_market"] = max_mkt
        if candidate.size > max_mkt + 1e-9:
            return False, "liquidity_or_accuracy_cap", {
                **details,
                "size": candidate.size,
            }

        if candidate.size > bal * self.max_pos_pct + 1e-9:
            return False, "position_size", details

        mkt_exp = sum(
            p.size for p in open_positions if p.market_id == candidate.market_id
        )
        if mkt_exp + candidate.size > bal * self.max_market_pct + 1e-9:
            return False, "market_concentration", {
                "market_exp": mkt_exp,
                "limit": bal * self.max_market_pct,
            }

        if candidate.group_id:
            g_exp = self.group_exposure(open_positions, candidate.group_id)
            if g_exp + candidate.size > bal * self.max_group_pct + 1e-9:
                return False, "group_exposure", {
                    "group_exp": g_exp,
                    "limit": bal * self.max_group_pct,
                }

        eff = self.effective_correlated_exposure(open_positions, candidate)
        limit = bal * self.max_corr_pct
        details["effective_corr_exposure"] = eff
        details["corr_limit"] = limit
        if eff > limit + 1e-9:
            return False, "correlated_exposure", details

        return True, "ok", details


def run_examples(account: float = 5_000) -> None:
    """Walk through House-seat and presidential examples."""
    risk = RiskEngine()
    print("=" * 70)
    print("  CONTINUOUS CORRELATION EXAMPLES")
    print("=" * 70)

    print("\n[1] Three House Dem YES legs  (ρ ≈ 0.40 / factor load 0.45)\n")
    az = [
        Position("az-03", "YES", 400, 0.94, corr_key="az-03-dem-yes",
                 factors={"midterm_dem": 0.45}, liquidity=25_000, volume_24h=10_000),
        Position("az-04", "YES", 400, 0.89, corr_key="az-04-dem-yes",
                 factors={"midterm_dem": 0.45}, liquidity=25_000, volume_24h=10_000),
        Position("az-06", "YES", 400, 0.78, corr_key="az-06-dem-yes",
                 factors={"midterm_dem": 0.45}, liquidity=25_000, volume_24h=10_000),
    ]
    raw = sum(p.size for p in az)
    eff_f = risk.effective_correlated_exposure(az)
    az_pw = [Position(p.market_id, p.side, p.size, p.price, corr_key=p.corr_key) for p in az]
    eff_pw = risk.effective_correlated_exposure(az_pw)
    print(f"    raw notional:       ${raw:,.0f}")
    print(f"    effective (factor): ${eff_f:,.0f}")
    print(f"    effective (ρ=0.4):  ${eff_pw:,.0f}")
    print(f"    binary ρ=1:         ${raw:,.0f}  (overstates)")
    print(f"    binary ρ=0:         ${max(p.size for p in az):,.0f}  (understates)")

    print("\n[2] Person YES + party YES  (shared factor, ρ ≈ 0.85)\n")
    pres = [
        Position("vance", "YES", 500, 0.20, corr_key="vance-2028-yes",
                 factors={"pres_r": 0.90, "pres_vance": 1.0},
                 liquidity=500_000, volume_24h=1_000_000),
        Position("party-r", "YES", 500, 0.41, corr_key="party-2028-rep-yes",
                 factors={"pres_r": 1.0},
                 liquidity=200_000, volume_24h=500_000),
    ]
    print(f"    raw:       ${sum(p.size for p in pres):,.0f}")
    print(f"    effective: ${risk.effective_correlated_exposure(pres):,.0f}")

    print("\n[3] Offset: person YES + opposing party YES\n")
    hedge = [
        Position("vance", "YES", 500, 0.20, factors={"pres_r": 0.90},
                 liquidity=500_000, volume_24h=1_000_000),
        Position("party-d", "YES", 500, 0.59, factors={"pres_r": -1.0},
                 liquidity=200_000, volume_24h=500_000),
    ]
    print(f"    raw:       ${sum(p.size for p in hedge):,.0f}")
    print(f"    effective: ${risk.effective_correlated_exposure(hedge):,.0f}  (partial offset)")

    print("\n[4] Trade gate on partial AZ book\n")
    open3 = az[:2]
    for p in open3:
        p.size = 200
    cand = az[2]
    cand.size = 200
    ok, reason, det = risk.check_trade(account, account, cand, open3)
    print(f"    allowed={ok} reason={reason}")
    print(f"    details={ {k: round(v, 1) if isinstance(v, float) else v for k, v in det.items()} }")
    print()


def _self_test() -> None:
    risk = RiskEngine()
    m = risk.max_position_for_market(0.30, 100_000, 5_000)
    assert abs(m - min(1250, MANIP_COEF * 0.30 * 100_000)) < 1e-6, m

    a = Position("m1", "YES", 100, 0.5, corr_key="x")
    b = Position("m2", "YES", 100, 0.5, corr_key="x")
    assert abs(risk.effective_correlated_exposure([a, b]) - 200) < 1e-6

    c = Position("m3", "YES", 100, 0.5, corr_key="y")
    assert abs(risk.effective_correlated_exposure([a, c]) - math.sqrt(2 * 100**2)) < 1e-6

    d = Position("m4", "NO", 100, 0.5, corr_key="x")
    assert abs(risk.effective_correlated_exposure([a, d])) < 1e-6

    p1 = Position("a", "YES", 400, 0.5, factors={"f": 0.5})
    p2 = Position("b", "YES", 400, 0.5, factors={"f": 0.5})
    assert abs(risk.effective_correlated_exposure([p1, p2]) - 400) < 1e-6
    print("self-test: OK")


if __name__ == "__main__":
    _self_test()
    run_examples()
