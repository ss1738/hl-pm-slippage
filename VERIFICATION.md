# Verification record

Run 2026-12-16 with the scripts named in each section, against the Hyperliquid public `/info` API (`userFillsByTime` for
`0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb`), Coinbase public candles, the Portfolio Margin docs and the official Portfolio Margin FAQ.
This file gives the status of every claim; the README has the full tables.

## Correction to earlier results

An earlier pull dropped 48 of 17,855 fills in the default window (it advanced one millisecond past the last returned timestamp and lost fills sharing
that timestamp at page boundaries). All numbers below come from the corrected `pull()`, which restarts at the last returned timestamp and drops fills already seen by (time, coin, tid).
Superseded: 572 partial HYPE fills (now 609), 15 full takeovers (now 16), median per-user chunk gap 394 s (now 672 s), chunk ratio 96.2% within 0.01 (now 100.0%),
78 BTC fills (now 81), 581 / 448 matched oracle fills (now 619 / 453), and the replay figures. The breakdown of the dropped fills (37 HYPE partial, 1 HYPE full, 4 HYPE sells,
3 BTC partial, 3 BTC sells) was measured once with the old code and is not reproducible from this repository.

## Documented

Main docs page: the slippage formula, widths ($3M HYPE, $300k BTC), LTVs (0.65, 0.5), `liquidation_threshold = 0.5 + 0.5 * LTV`, "20% intervals", takeover debt
`size * oracle_price * (1 - slippage)`, the 10-minute half-life TWAP unwind, and that users "should not expect a deterministic liquidation sequence".
Official FAQ (`/support/faq/portfolio-margin`): partial borrow liquidation "occurs every 3 seconds, repeatedly, until the portfolio is no longer in a liquidatable state";
partial threshold `collateral_value * (LTV + (1 - LTV) * 1/2)`; full threshold `collateral_value * (LTV + (1 - LTV) * 2/3)` = `(LTV + 2) / 3`; at full liquidation "the entire remaining
collateral and debt position is liquidated". The FAQ statements were not on the main docs page; an earlier version of this repository missed them and labelled the full threshold a hypothesis.
Info endpoint: `userFillsByTime` "returns at most 2000 fills per response and only the 10000 most recent fills are available"; pagination: use the last returned timestamp as the next `startTime`.

## Measured (`verify_fills.py`)

* The formula matches 609 HYPE partial fills (median error 0.00000, max 0.00096; 587 at saturation, all realising 0.1155 to four decimals; the 22 below the width realised 0.0298 to 0.1133) and reaches 0.1650 on BTC (81 fills, minimum at the 1% floor).
  34 of the 609 are zero-size fills; excluding them leaves 575 fills and max error 0.00096.
* Consecutive chunks per user shrink by a factor of 0.800 (100.0% within 0.01, n = 199, 244 users).
* Gaps between one user's chunks: min 3 s, median 672 s, p95 2,403 s.
* 16 full takeovers, every one 0.01 HYPE, priced 0.1701 to 0.1750 below mark.
* The backstop sold every 3.0 s at a median 0.00029 of its balance per tick, with an effective half-life of 116.3 min over one 2.88 h liquidation-free window.
* Inventory rebuild: 10 of 11,422 sells differ from their own `startPosition` by more than 2%.

## Measured: replay validation (`validate_replay.py`)

* 619 takeovers over 0.88 h (603 partial) replayed through `replay_events` from the observed pre-cascade balance of 12,051 HYPE; 20 of the 603 partial takeovers were below the $3M width.
* Documented 10-minute half-life: median inventory error 51.2% (p95 73.1%), saturation state wrong in 125 of 619, 76.5% of slippage predictions within 0.001.
* 116.3 minute half-life fitted on a later liquidation-free window (out of sample in time): median inventory error 2.4% (p95 5.7%), saturation state wrong in 0 of 619, 99.0% within 0.001, max slippage error 0.00112.
* No decay: median inventory error 13.8% (p95 20.7%), 0 wrong saturation states, 99.2% within 0.001.
* Not tested: account health, starting positions, the chunk rule, takeover ordering. One cascade, one fitted window with no inflows.

## Measured: spot versus external price (`oracle_divergence.py`)

Proxy assumptions: oracle = liquidation `markPx` (inferred, not confirmed to be `borrow_oracle_price`); spot = the backstop's own bid-side sell price (includes its own impact);
external = Coinbase one-minute [low, high], a third-party stand-in for the CEX perpetual mids the docs name. "Inside the range" is a weak criterion and one-minute candles cannot resolve fast moves.
The documented median of three inputs is not tested because the historical borrow and perp oracles are not served.

* Window search (`scan`): public history starts 2026-11-14 18:42:09 UTC; busiest days 21 Nov (872 liquidation fills), 14 Nov (691), 4 Dec (684), 5 Dec (368), 3 Dec (233), 20 Nov (153); the rest under 20.
  One paged pull for 1 Nov to 16 Dec returned 33,448 fills, more than the documented 10,000-fill cap.
* 14-15 Nov: `markPx` inside the Coinbase range for 98.1% of 619 matched fills (max 4.66 bps outside). While spot was more than 20 bps below the range: 23 fills at 5 distinct timestamps, all closer to the range than to the sell price.
* 20-21 Nov: 94.6% of 716 inside (max 25.49 bps outside). While spot was more than 20 bps below the range: 8 fills at 1 timestamp, all closer to the spot sell price (3.54 bps) than to the range (25.49 bps).
* 3-5 Dec: 97.4% of 453 inside (max 23.30 bps outside); no liquidation fill occurred while spot was more than 20 bps outside the range. The 23.30 bps excursion is unexplained.
* Result: about 6 distinct timestamps, pointing in opposite directions. No inference is attempted. The question is open.

## Inferred (not directly observed)

* Chunk size is 20% of the remaining collateral. Only the ratio between consecutive chunks was observed.
* `markPx` in a liquidation fill is the oracle price used in the slippage formula. The formula matched with it, but equality with `borrow_oracle_price` was not tested.

## Documented but contradicted by the measurements

* The FAQ's "every 3 seconds, repeatedly" is not visible per user: gaps between one user's chunks had median 672 s (min 3 s). The cause is unknown.
* The documented 10-minute unwind was not observed; about 116 minutes over one window, checked out of sample in time on one cascade only.

## Unverified

* The full threshold was not tested against fills; all 16 observed full takeovers were 0.01 HYPE, so their 0.1701 to 0.1750 pricing says nothing about larger positions, and the pricing rule is not documented.
* The per-tick amount rule beyond "20% intervals", and bad-debt handling, are not documented and not established.
* A 2.77x multiplier from the project's preliminary notes was not reproduced and is not used. Claims of a thin residual cushion and of a steady 3 s per-user cadence were examined and are not supported.
* BTC inventory was not reconstructed.
* Account-level behaviour (starting positions, debt, which accounts are liquidated and in what order) was not validated; the fills do not contain it.
* Whether spot or external prices drive the oracle price was not established.
* The simulator's feedback parameters (`spot_impact_per_usd`, `oracle_pass_through`, recovery) have no measured values.
* Why the public history starts at 2026-11-14 18:42:09 UTC, and why 33,448 fills were returned against a documented cap of 10,000.
* A calm-period live comparison of the borrow oracle was run ad hoc during development, is not in this repository, and did not separate the inputs.

## Limits of the data

One 7-hour window on one day for the measured table and replay, one asset in depth, public history that starts 2026-11-14 18:42 UTC, and live API retention. Nothing here describes behaviour
in other regimes. The simulator is tested for internal consistency (20 tests) and its inventory and slippage rules are replayed against real takeovers (one cascade); its account-level outputs are not validated against observed liquidations.
