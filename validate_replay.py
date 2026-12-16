"""Validation mode: replay observed 14-15 Nov 2026 takeovers through the model and compare with the observed fills.

Usage: python3 validate_replay.py [start_utc end_utc]    (read-only public API, standard library only)

Input is 0xbbb's own fills. Each liquidation fill gives a takeover (size, markPx, realised discount). The model starts from the
balance observed just before the first takeover, then evolves its inventory only from the replayed takeovers and its decay
rule. It is scored on two things: the slippage it predicts for each partial takeover, and its inventory after each takeover
against the balance rebuilt from the backstop's own sells.

What this cannot test: account health, starting positions (not in the fills), the chunk rule, or how takeovers arise.
The replay window ends where the longest liquidation-free window begins, so the half-life fitted on that later window is
tested out of sample. Observed balances are rebuilt from `startPosition` of sells, so they carry the reconstruction caveats in README.md.
"""
import statistics as st, sys
import pm_slippage as m
import verify_fills as vf


def q(v, p): v = sorted(v); return v[min(len(v) - 1, int(p * len(v)))]


def main(a="2026-11-13T18:00", b="2026-11-15T02:00"):
    hype = [x for x in vf.pull(vf.ms(a), vf.ms(b)) if x["coin"] == "@107"]
    bals = vf.rebuild_balance(hype); lo, hi, fit_min = vf.unwind_fit(hype)
    rows = [(x, bal) for x, bal in zip(hype, bals) if "Liquidation" in x["dir"] and bal is not None and x["time"] < lo]
    x0, b0 = rows[0]; t0 = x0["time"]; inv0 = b0 - float(x0["sz"])
    ev = [dict(t_s=(x["time"] - t0) / 1000, seize=float(x["sz"]), price=float(x["liquidation"]["markPx"])) for x, _ in rows]
    width_h = (rows[-1][0]["time"] - t0) / 3.6e6
    print("replay window: %d takeovers over %.2f h, ending before the %.1f min half-life fit window; start balance %.0f HYPE" % (len(rows), width_h, fit_min, inv0))
    variants = [("documented half-life 10 min", 600.0), ("fitted half-life %.1f min (out of sample)" % fit_min, fit_min * 60), ("no decay", 1e18)]
    partial = [i for i, (x, _) in enumerate(rows) if x["dir"] == "Partial Borrow Liquidation"]
    width = m.WIDTH_USDC["HYPE"]
    unsat = sum(rows[i][1] * ev[i]["price"] < width for i in partial)
    print("observed partial takeovers below the $%s width (the only ones where slippage is not at its cap): %d of %d" % (format(width, ","), unsat, len(partial)))
    for name, hl in variants:
        pred = m.replay_events(ev, inv0, m.Params(half_life_s=hl))
        de = [abs(pred[i]["slippage"] - (1 - float(rows[i][0]["px"]) / float(rows[i][0]["liquidation"]["markPx"]))) for i in partial]
        ie = [abs(pred[i]["inventory_after"] - rows[i][1]) / rows[i][1] for i in range(1, len(rows)) if rows[i][1] > 0]
        sat = sum((pred[i]["inventory_after"] * ev[i]["price"] >= width) != (rows[i][1] * ev[i]["price"] >= width) for i in range(len(rows)))
        print("%s:" % name)
        print("   slippage |predicted - realised| over %d partial fills: median %.5f p95 %.5f max %.5f | within 0.001: %.3f" % (
            len(de), st.median(de), q(de, .95), max(de), sum(v < 1e-3 for v in de) / len(de)))
        print("   inventory after takeover, |predicted - observed| / observed: median %.3f p95 %.3f | saturation state wrong in %d of %d takeovers" % (
            st.median(ie), q(ie, .95), sat, len(rows)))


if __name__ == "__main__":
    main(*sys.argv[1:3])
