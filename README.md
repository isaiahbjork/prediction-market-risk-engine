# prediction-market-risk-engine

Risk primitives for **prediction-market books**.

**Case study (78 s)** · click the frame to play

[![Prediction-market risk engine case study video, 78 seconds](docs/case-study-poster.jpg)](https://isaiahbjork.github.io/prediction-market-risk-engine/case-study.mp4)

If you run paper trading that marks to an external CLOB, make markets, or hold a portfolio of event contracts, you need more than a 25% max position size. Thin markets can be pushed. Near-certain outcomes can be farmed. Correlated contracts look independent until one factor resolves and the whole book pays at once.

This library is a small, dependency-free Python core for:

1. **Liquidity-scaled position caps** — stop dual-book manipulation  
2. **Continuous correlation** — ρ ∈ [-1, 1] or factor loadings, not binary  
3. **High-accuracy size limits** — tighter caps above ~80¢  
4. **Multi-outcome group exposure** — neg-risk / mutually exclusive sets  
5. **Trade gate** — one `check_trade()` that returns allow / reason / details  

No framework. No API keys. Copy the files or install as a module.

---

## Install / run

```bash
cd prediction-market-risk-engine
python3 risk_engine.py      # self-test + correlation examples
python3 manipulation.py    # attack economics + threshold grid
python3 quant_suite.py      # full 0.1¢–99¢ grid + multi-seed Monte Carlo
python3 tests/test_risk.py  # unit + grid + MC assertions
```

`quant_suite.py` writes `data/quant_results.json` (threshold grid, Monte Carlo summaries, factor stress, cap curves).

---

## Quick use

```python
from risk_engine import RiskEngine, Position

risk = RiskEngine()
open_book = [
    Position("az-03", "YES", 200, 0.90,
             corr_key="az-03-dem-yes",
             factors={"midterm_dem": 0.45},
             liquidity=25_000, volume_24h=10_000),
]
candidate = Position(
    "az-04", "YES", 200, 0.89,
    corr_key="az-04-dem-yes",
    factors={"midterm_dem": 0.45},
    liquidity=25_000, volume_24h=10_000,
)

ok, reason, details = risk.check_trade(
    account_size=5_000,
    balance=5_000,
    candidate=candidate,
    open_positions=open_book,
)
print(ok, reason, details)
```

### Max size vs manipulation

```python
# Break-even under linear impact + ~3% RT costs + 50% reversion:
#   max ≈ 0.03 * price * liquidity
# 85% safety → 0.0255
cap = risk.max_position_for_market(price=0.30, liquidity=100_000, account_size=5_000)
# → min(25% of $5k, 0.0255 * 0.30 * 100_000) = $765
```

### Effective correlated exposure

```python
# Factor form (recommended):
#   E_f = Σ size_i * side_i * loading_i,f
#   effective = sqrt(Σ E_f²)
#
# Pairwise form:
#   Var = w' Σ w ,  effective = sqrt(Var)

eff = risk.effective_correlated_exposure(open_book + [candidate])
```

---

## Why continuous correlation

Binary “correlated / not” fails on real markets:

| Pair | Reality | Rough ρ |
|------|---------|--------|
| Neighboring House seats, same party | Shared swing, different districts | ~0.35–0.50 |
| Nominee YES + that party YES | Nominee win ⇒ party win; party can win without them | ~0.80–0.90 |
| Nominee YES + opposing party YES | Mostly offsetting | ~−0.80 |

Binary either over-blocks multi-district books or under-blocks factor stacking.

---

## Why liquidity-scaled caps

Paper books that mark to an external market create a classic attack:

1. Open large paper size at mid  
2. Push the real book with personal capital  
3. Paper MTM captures full impact  
4. Personal leg pays VWAP + reversion + fees  

If paper size is not capped by **price × liquidity**, the attack is +EV.  
With `max = 0.0255 × price × liquidity` (and account caps), simulated attacker EV is negative across a price/liquidity grid.

See `manipulation.py`.

---

## Layout

```
pm-risk-engine/
  risk_engine.py      # core: Position, RiskEngine, examples
  manipulation.py     # dual-book attack sim + threshold grid
  README.md
  LICENSE             # MIT
  pyproject.toml
  examples/           # optional snippets
  tests/
```

---

## Design notes

- **Discovery of ρ is separate.** The engine consumes a pairwise table or factor loadings. Label by hand, rules, or a model later.
- **Independent factors** for the factor model (`sqrt(Σ E_f²)`). If factors are correlated, extend with a factor covariance matrix.
- **Defaults are opinionated** (25% max, 10% per market, 20% effective corr, $10k min liq). Override in `RiskEngine(...)`.
- **Not production custody.** This is the math layer. Wire it into your order gate and monitoring.

---

## License

MIT — see `LICENSE`.

## Related write-up

[Sizing risk on event contracts](https://isaiahbjork.com/writing/prediction-market-risk-engine)

Built by [Isaiah Bjorklund](https://isaiahbjork.com).
