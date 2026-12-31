# Method and full results

A check of Hyperliquid's documented Portfolio Margin slippage rule against the backstop liquidator's (`0xbbb...b`) public fills,
plus a parametric simulation, a replay of real takeovers through it, and a check on which prices the oracle follows. The repository
states what was checked and what was not. Each section names the script that produces its numbers, and `run_checks.py` runs them all.

**Correction.** An earlier version of these numbers came from a fills pull that dropped 48 of the 17,855 fills in the default window
(17,807 were returned). The paging advanced one millisecond past the last returned timestamp, which loses fills that share the
timestamp at a page boundary. The API docs say to use the last returned timestamp as the next `startTime`; `pull()` now restarts at
it and drops fills already seen by (time, coin, tid). Superseded figures: 572 partial HYPE fills (now 609), 15 full takeovers (now 16),
median gap between a user's chunks 394 s (now 672 s), chunk ratio 96.2% within 0.01 (now 100.0%), 78 BTC fills (now 81), and the replay and
oracle counts. The dropped fills were 37 HYPE partial liquidations, 1 HYPE full takeover, 4 HYPE sells, 3 BTC partials and 3 BTC sells;
that breakdown was measured once with the old code and is not reproducible from this repository.

## Documented rule

From the [Portfolio Margin docs](https://hyperliquid.gitbook.io/hyperliquid-docs/trading/portfolio-margin):

    slippage = max(1%, 0.99 * (1 - (LTV + 2) / 3) * min(1, backstop_inventory / width))
    width = 3M USDC for HYPE, 300k USDC for BTC
    backstop_inventory = oracle value of the backstop's balance of the asset after the takeover
    liquidation_threshold(token) = 0.5 + 0.5 * LTV
    HYPE LTV 0.65, BTC LTV 0.5
    partial liquidation: debt taken over = size * oracle_price * (1 - slippage), in "20% intervals"
    the backstop unwinds collateral "using a TWAP with a half life of 10 minutes"

From the official [Portfolio Margin FAQ](https://hyperliquid.gitbook.io/hyperliquid-docs/support/faq/portfolio-margin) (not on the main docs page):

    partial borrow liquidation: "Occurs every 3 seconds, repeatedly, until the portfolio is no longer in a liquidatable state."
    partial threshold: collateral_value * (LTV + (1 - LTV) * 1/2)      (= 0.5 + 0.5 * LTV)
    full threshold:    collateral_value * (LTV + (1 - LTV) * 2/3)      (= (LTV + 2) / 3 of collateral value)
    full liquidation:  "The entire remaining collateral and debt position is liquidated."
    "Users should not expect a deterministic liquidation sequence."

Evaluating these: saturated slippage is 11.55% for HYPE and 16.50% for BTC; the partial threshold is 82.50% (HYPE) and 75.00% (BTC); the full
threshold is 88.33% (HYPE) and 83.33% (BTC).

## Measured: 14-15 Nov 2026 fills of `0xbbb...b` (`verify_fills.py`)

Window 2026-11-13 18:00 to 2026-11-15 02:00 UTC. The fills span 11-14 18:42:09 to 11-15 01:47:24 and number 17,855 (12,048 HYPE).

| Check | Result |
|---|---|
| HYPE partial liquidations vs the formula | 609 fills. \|realised discount - formula\| median 0.00000, p95 0.00000, max 0.00096. 34 are zero-size fills; excluding them, 575 fills, max 0.00096 |
| Inventory at or above the $3M width | 587 of the 609 fills. All 587 realised 0.1155 to four decimals, the saturated formula value. The other 22 fills, below the width, realised 0.0298 to 0.1133 |
| BTC partial liquidations | 81 fills. Discount min 0.0100 (the 1% floor), max 0.1650 (the saturated formula value) |
| Chunk sizes per liquidated user | 244 users. Ratio of consecutive chunks: median 0.800, 100.0% within 0.01 of 0.8 (n = 199; sizes of 1 HYPE or less are excluded) |
| Gap between one user's chunks | min 3 s, median 672 s, p95 2,403 s |
| Full takeovers ("Backstop Borrow Liquidation") | 16 fills, every one 0.01 HYPE, priced 0.1701 to 0.1750 below mark |
| Backstop sells | 6,116 ticks, median gap 3.0 s. Median fraction of balance sold per tick 0.00029 (a 600 s half-life implies 0.00346) |
| Longest liquidation-free window | 2.88 h. Fitted effective half-life of the HYPE balance 116.3 min |

Method and known defects of the inventory term: the backstop's HYPE balance is rebuilt by anchoring on the `startPosition` of each of its
sells and adding liquidation buys; the formula's inventory is that balance valued at the fill's `markPx`. In the rebuild, 10 of 11,422 sells
differ from their own `startPosition` by more than 2% (cause not investigated), so rebuilt balances during the cascade carry that error. The sample
includes 34 zero-size partial fills; they have a price, so they enter the formula check (excluding them leaves the max error at 0.00096), and they add
nothing to the per-timestamp chunk sizes used in the chunk-ratio check.

## Replay validation (`validate_replay.py`)

The model's own inventory and slippage rules (`replay_events`) are fed the observed takeovers from the first liquidation fill in the data (14 Nov) up to
where the longest liquidation-free window begins, then compared with the fills. The model starts from the observed balance before the first takeover
(12,051 HYPE) and evolves only from the replayed takeovers and its decay rule. 619 takeovers over 0.88 h; 603 are partial fills, and only 20 of those
were below the $3M width, so most slippage predictions are at the cap and test the saturation level, not the ramp.

| Decay used by the model | Slippage \|predicted - realised\| (603 partial fills) | Inventory after takeover, \|predicted - observed\| / observed | Saturation state wrong |
|---|---|---|---|
| Documented 10-minute half-life | median 0.00000, p95 0.03038, max 0.04941; 76.5% within 0.001 | median 51.2%, p95 73.1% | 125 of 619 |
| 116.3 min fitted on the later liquidation-free window (out of sample) | median 0.00000, p95 0.00000, max 0.00112; 99.0% within 0.001 | median 2.4%, p95 5.7% | 0 of 619 |
| No decay | median 0.00000, p95 0.00000, max 0.00165; 99.2% within 0.001 | median 13.8%, p95 20.7% | 0 of 619 |

Reading: the documented 10-minute half-life does not describe the observed inventory path in this window; a 116-minute decay does, including out of
sample in time. Slippage alone barely separates the variants because most fills are saturated. Not tested: account health, starting positions (not in
the fills), the chunk rule, or why takeovers occur. The fitted half-life comes from one liquidation-free window that has no inflows, and one cascade is a
single regime. The observed balances inherit the reconstruction defects above.

## Spot versus external price (`oracle_divergence.py`)

The question: when HyperCore spot sits well away from an external price, does the liquidation oracle price follow spot or the external price?

Proxies, all approximations, and why each is weak:

* **oracle** = `markPx` of a liquidation fill. Inferred, not confirmed, to be the oracle price used in the formula, and not confirmed to equal `borrow_oracle_price`.
* **spot** = the backstop's own bid-side sell price nearest in time (within 4 s). It includes the backstop's own impact and is not a mid.
* **external** = Coinbase HYPE-USD one-minute [low, high], a third-party spot stand-in for the CEX perpetual mids the docs name. "Inside the range" is a weak criterion
  (a one-minute range can be wide) and a one-minute candle cannot resolve a fast move inside the minute.
* The historical borrow oracle and perp oracle are not served, so the documented median of three inputs cannot be tested.

Window search: `python3 oracle_divergence.py scan 2026-11-01T00:00 2026-12-16T12:00`. The public history of `0xbbb...b` begins 2026-11-14 18:42:09 UTC. Days with the most
liquidation fills: 21 Nov 872, 14 Nov 691, 4 Dec 684, 5 Dec 368, 3 Dec 233, 20 Nov 153; every other day has fewer than 20. The three windows below cover those days.

| Window | Liquidation fills matched | `markPx` inside Coinbase range (max bps outside) | Sell fills > 20 bps outside range | Liquidation fills at > 20 bps divergence (distinct timestamps) | Closer to range / closer to spot |
|---|---|---|---|---|---|
| 14-15 Nov | 619 | 98.1% (4.66) | 228 of 11,423 (all below) | 23 (5) | 23 / 0 |
| 20-21 Nov | 716 | 94.6% (25.49) | 8 of 2,066 (all below) | 8 (1) | 0 / 8 |
| 3-5 Dec | 453 | 97.4% (23.30) | 5 of 3,418 (4 below, 1 above) | 0 | no fill at > 20 bps |

Reading: mixed and too thin to conclude. The only fills taken while spot was more than 20 bps below the external range come from 6 distinct timestamps in two
windows and point opposite ways: the oracle proxy stayed with the external range on 14 Nov and tracked the spot sell price on 21 Nov. The 21 Nov case may reflect an
external move that a one-minute candle does not show. The 3-5 Dec window had no divergent fill, though `markPx` was up to 23.30 bps outside the Coinbase range at times when
the sell price was not more than 20 bps away; this is unexplained. No statistical inference is attempted. The question is open.

## Documented, measured, and where they disagree

* **Cadence (documented, not observed).** The FAQ says partial borrow liquidation occurs every 3 seconds, repeatedly. Per-user gaps between chunks were 3 s at the minimum but 672 s at the median (p95 2,403 s), so a steady 3 s cadence per user was not observed. The cause is unknown; this repository does not explain it.
* **Unwind speed (documented, not observed).** The docs say a 10-minute half-life. The balance decayed with an effective half-life of about 116 minutes over one liquidation-free window. Other windows and regimes were not measured.
* **Full takeovers (documented threshold, undocumented pricing).** The threshold comes from the FAQ and was not tested against fills. All 16 observed full takeovers were 0.01 HYPE, priced 0.1701 to 0.1750 below mark against 0.1155 from the partial formula. They say nothing about large full takeovers, and the pricing rule is not documented.
* **Chunk rule (inferred).** The 0.800 ratio is consistent with 20% of the remaining collateral, but a user's starting position was never observed. The per-tick amount rule beyond "20% intervals" is not documented.
* **Not reproduced.** A 2.77x seizure multiplier from the project's preliminary notes could not be derived or found in the docs. No seizure multiplier, residual solvency margin or bad-debt behaviour is claimed here; the docs do not describe bad-debt handling.
* **Not checked.** BTC inventory was not reconstructed, so BTC is checked only at its extremes (floor and saturation).

## Simulator

`pm_slippage.py` steps one or more accounts through partial and full liquidations against a shared backstop inventory.
`simulate_pool(accounts, price, inventory, Params(...))` processes accounts in list order within a tick, adds seized collateral to the
shared inventory immediately. Each tick first decays the existing inventory with `half_life_s`, then processes the accounts, so collateral seized in a tick starts decaying at the next tick. `simulate()` is the one-account wrapper. Every
behaviour the docs do not state is a `Params` field. Defaults reproduce the documented formula and add no feedback.

| Parameter | Default | Status |
|---|---|---|
| `chunk_rule`, `chunk_frac` | `fraction_of_remaining`, 0.20 | "20% intervals" is documented. The remaining-collateral reading is inferred from the 0.800 ratio. `fraction_of_original` is the alternative. The per-tick amount rule is not documented |
| `tick_s` | 3.0 s | From the FAQ ("every 3 seconds"). Not observed as a steady per-user cadence (median gap 672 s) |
| `cooldown_ticks` | 1 | Assumed. 1 makes every account eligible each tick |
| `half_life_s` | 600 s | Documented value. The observed unwind in one window was slower, so treat it as free |
| `full_trigger` | `(LTV + 2) / 3` | From the FAQ, not tested against fills. Set a float to override or `float("inf")` to disable |
| `full_discount` | `None` (partial formula) | Assumed. The 16 observed full takeovers (all 0.01 HYPE) priced 0.1701 to 0.1750 below mark; the rule is unknown |
| `spot_impact_per_usd`, `spot_recovery_half_life_s` | 0, `None` | Assumed. Each USD of inventory sold widens a spot-vs-external gap by this fraction, with optional recovery |
| `oracle_pass_through` | 0.0 | Assumed. 0 means the oracle ignores the gap, 1 means it equals spot. The measured evidence is mixed and thin; no value is claimed |
| `external_price` | constant | Assumed. Exogenous price path as a function of time in seconds |

`replay_events(events, inventory0, Params)` is the validation mode: it replays observed takeovers through the same inventory and slippage rules
(`validate_replay.py` drives it with real fills). Simulator outputs are illustrations of the stated assumptions, not measurements and not
predictions; the model is validated only for the inventory path and the slippage formula, as in the replay table.

## Running the simulator (`simulate_cli.py`)

    python3 simulate_cli.py examples/hype_cascade.json                       # the worked example
    python3 simulate_cli.py examples/hype_cascade.json --half-life measured  # 116.3 min instead of the documented 10 min
    python3 simulate_cli.py my_state.json --all-ticks --json

The input is a JSON file: `asset` (`HYPE` or `BTC`), `price` (USD), `backstop_inventory_tokens`, `accounts` (`name`, `collateral` in tokens, `debt` in USDC),
and optionally `steps` and `params` (any `Params` field above except `external_price`). `examples/hype_cascade.json` holds two illustrative HYPE accounts
just above the 82.50% partial threshold, against the 12,051 HYPE the backstop held before the 14 Nov cascade. They are not observed accounts. The output is the
simulator's takeover path (tick, time, oracle price, account, partial or full, tokens seized, slippage, backstop inventory in USD), then a summary
(slippage range, peak and final backstop inventory, bad debt, per-account results) and a footer that labels each part by its basis. The entry point only loads
inputs, calls `simulate_pool` and prints; it adds no modelling, and invalid input exits with status 2 and a message.

What each part of the output rests on:

| Output | Basis |
|---|---|
| Slippage on each takeover, saturated 11.55% (HYPE) and 16.50% (BTC), thresholds, width | Documented formula. Matched to 609 real HYPE partial fills (the Measured table), so it holds for partial takeovers, including its saturated cap |
| 20% chunk per takeover, shrinking by 0.800 between consecutive takeovers | "20% intervals" is documented; the 0.800 ratio is measured (100.0% of 199 pairs); reading it as 20% of the remaining collateral is inferred |
| Backstop inventory path | The inventory and slippage rules were replayed on 619 real takeovers (Replay validation). With the documented 600 s half-life the replay is wrong; `--half-life measured` uses the 116.3 min fitted on one liquidation-free window |
| Full-takeover trigger | Documented in the FAQ, not tested against fills |
| Everything else: one takeover per account per 3 s tick, account order within a tick, full-takeover pricing (the partial formula by default), the oracle equal to the input price | Assumptions or parameters. Observed gaps between one user's chunks had a median of 672 s, and the observed full takeovers were all 0.01 HYPE |

What it shows: given the stated assumptions, how fast the backstop inventory builds, how the documented formula's slippage ramps toward its cap as that inventory
approaches the width, and when an account stops being liquidatable. What it does not show: real account behaviour (starting positions and debt are not in the public fills),
timing between a given user's takeovers, other users' flows or price moves, full-takeover pricing for positions above dust, bad-debt handling, or any prediction. Its account-level path is not
validated against observed liquidations.

## Limitations and open questions

* **One cascade.** The measured table, the replay and the 116-minute fit all come from 14-15 Nov 2026 (about 7 hours), mostly HYPE. Other regimes, assets and later parameter changes are untested. The effective half-life may differ in other regimes.
* **Inventory reconstruction.** See the method and the 10 of 11,422 mismatches above. The formula check is insensitive to them (median error 0.00000), and the replay's observed side inherits them.
* **Oracle price.** Every proxy in the oracle section is approximate, the divergence evidence is 6 distinct timestamps that disagree, and the documented median of three inputs was not tested.
* **Data availability.** The info-endpoint docs say `userFillsByTime` "returns at most 2000 fills per response and only the 10000 most recent fills are available", and the generic pagination section says time-range responses return 500 elements; the docs do not reconcile the two. This repository pages in 2000s and observed full pages of 2000. One paged pull of `0xbbb...b` for 1 Nov to 16 Dec returned 33,448 fills, which is more than the documented 10,000, so the cap was not observed to bind as documented. Why the history starts at 2026-11-14 18:42:09 UTC (the cap, retention, or the address's first fill) is unknown, and events before it cannot be checked. The docs do not say how to treat fills that share a timestamp; the dedupe by (time, coin, tid) is this repository's choice, and `pull()` warns if 2000 or more fills share one millisecond. All numbers come from live public endpoints as of 2026-12-16; Coinbase is a third-party source.
* **Validation scope.** The replay takes takeovers as given. Account-level behaviour (starting positions, debt, chunk rule, which accounts are liquidated and in what order) is not validated because the fills do not contain it.
* **Open.** Full-takeover pricing for positions larger than 0.01 HYPE; the per-tick amount rule; why per-user chunk gaps are far longer than the documented 3 seconds; what sets the effective unwind speed and whether it changes in a cascade; whether spot or external prices drive the oracle price when they diverge; and how uncovered debt is allocated (not described in the docs).

## Run

Python 3.10 or newer, standard library only (`requirements.txt`). The data checks call the public Hyperliquid `/info` API and the public Coinbase
Exchange candles endpoint (read-only, no keys). The API rate-limits, and `verify_fills.post` retries with backoff.

    python3 run_checks.py             # everything: tests, simulator illustrations, then the three data checks
    python3 run_checks.py --offline   # tests and simulator illustrations only, no network

Individually (use plain `python3`, not `-I`, so local modules import):

    python3 -m unittest -v            # 33 tests: 20 for the simulator, 10 for simulate_cli.py and 3 for the paging in pull()
    python3 pm_slippage.py            # thresholds, saturated slippage, single-account and two-account illustrations
    python3 verify_fills.py           # the "Measured" table
    python3 validate_replay.py        # the "Replay validation" table
    python3 oracle_divergence.py      # the "Spot versus external price" table (three windows)

`verify_fills.py` and `validate_replay.py` take optional UTC `start end` arguments (default `2026-11-13T18:00 2026-11-15T02:00`).
`oracle_divergence.py` accepts `START END [THRESHOLD_BPS]` for one window, or `scan START END` to list liquidation fills per day.
If the API stops serving the fills, the numbers cannot be reproduced.

## Files

* `pm_slippage.py`: documented math, `Account`/`Params`, `simulate_pool`, `simulate`, `replay_events`.
* `simulate_cli.py`: command-line entry point for the simulator (see "Running the simulator").
* `examples/hype_cascade.json`: the example input.
* `test_pm_slippage.py`: 20 tests.
* `test_simulate_cli.py`: 10 tests of the entry point.
* `test_pull.py`: 3 tests of the paging, including fills that share a page-boundary timestamp.
* `verify_fills.py`: the measured table, plus the shared helpers (`pull`, `rebuild_balance`, `balance_mismatches`, `unwind_fit`).
* `validate_replay.py`: replay validation.
* `oracle_divergence.py`: spot-versus-external check and window scan.
* `run_checks.py`: one-command runner.
* `VERIFICATION.md`: status of every claim.
