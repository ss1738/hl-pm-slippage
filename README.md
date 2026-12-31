# hl-pm-slippage

Checks Hyperliquid's documented Portfolio Margin slippage formula against 17,855 real fills from its backstop liquidator.

The formula holds. The documented unwind speed does not: the docs give a 10-minute half-life, and the fills show about 116 minutes in the window I could measure.

## Results

Fills from 14 to 15 November 2026, pulled from the public Hyperliquid API.

| Question | Documented | Observed |
|---|---|---|
| Does the slippage formula match HYPE partial liquidations? | Formula in the docs | Yes, on 609 fills. Median error 0.00000, largest 0.00096 |
| Is there a cap? | 11.55% for HYPE, 16.50% for BTC | Both reached exactly |
| How much is taken in each step? | "20% intervals" | Each step is 0.800 of the one before |
| How often is one user liquidated? | Every 3 seconds | Median gap of 672 seconds |
| How fast does the backstop sell? | 10-minute half-life | About 116 minutes |

I then replayed 619 real takeovers through the model. With the documented 10-minute half-life, the median inventory error was 51.2%. With the 116-minute value, fitted on a later part of the data, it was 2.4%.

## A mistake I found and fixed

My first pull returned 17,807 fills when there were 17,855. The API returns at most 2,000 fills per request, and I was starting each new request one millisecond after the last fill. Any other fills in that same millisecond were lost.

Each request now starts at the last timestamp and removes fills it has already seen. The missing 48 fills changed several figures, including the median gap between liquidations, which went from 394 to 672 seconds. `test_pull.py` covers this case.

## Run it

Python 3.10 or newer, with nothing to install.

```sh
python3 run_checks.py --offline   # tests and simulator examples, no network
python3 run_checks.py             # also pulls the fills and rebuilds every table
```

To try the liquidation simulator:

```sh
python3 simulate_cli.py examples/hype_cascade.json --half-life measured
```

## Limits

- The main results come from one liquidation cascade of about seven hours, mostly in HYPE. Other market conditions may differ.
- Public fills don't include account balances or debt, so the simulator's per-account results are not validated.
- All 16 full takeovers in the data were for 0.01 HYPE. They say nothing about how large ones are priced.
- Whether the oracle follows spot or external prices is still open. The evidence was thin and pointed both ways.
- The numbers depend on Hyperliquid continuing to serve these fills.

## More detail

- [METHOD.md](METHOD.md): full method, every table, the oracle comparison and simulator parameters
- [VERIFICATION.md](VERIFICATION.md): the status of each claim

## Licence

[Apache-2.0](LICENSE)
