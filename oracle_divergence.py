"""When HyperCore spot diverges from an external price, which one does the liquidation oracle price follow?

Usage: python3 oracle_divergence.py                         all default windows
       python3 oracle_divergence.py START END [THRESHOLD_BPS]   one window (UTC, e.g. 2026-11-13T18:00)
       python3 oracle_divergence.py scan START END           liquidation fills per day, to find stressed windows
(read-only public APIs, standard library only)

Definitions, all approximations:
  oracle   = `liquidation.markPx` of a 0xbbb borrow-liquidation fill. INFERRED to be the oracle price used in the slippage
             formula (the formula matched fill prices exactly with it). Not confirmed to equal borrow_oracle_price.
  spot     = price of the backstop's own HYPE sells nearest in time (within 4 s). These are taker sells at the bid and include
             the backstop's own impact, so this is a depressed-by-selling spot price, not a mid.
  external = Coinbase HYPE-USD one-minute candle [low, high] containing the fill. Coinbase is a proxy: the docs name CEX perp
             mids (Binance, OKX, Bybit, Gate, MEXC) as inputs, not Coinbase spot.
The historical borrow oracle and perp oracle are not served by the API, so this cannot test the documented median directly.
"""
import bisect, datetime as dt, json, statistics as st, sys, urllib.request
import verify_fills as vf


def cb_candles(a_ms, b_ms):
    out = {}
    for lo in range(a_ms // 60000 * 60, b_ms // 1000 + 60, 300 * 60):
        hi = min(lo + 299 * 60, b_ms // 1000 + 60)
        iso = lambda s: dt.datetime.fromtimestamp(s, dt.timezone.utc).isoformat()
        url = f"https://api.exchange.coinbase.com/products/HYPE-USD/candles?granularity=60&start={iso(lo)}&end={iso(hi)}"
        for c in json.load(urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "curl/8"}), timeout=30)):
            out[c[0]] = (c[1], c[2])                      # (low, high) keyed by the minute start in seconds
    return out


def dist(p, iv): return 0.0 if iv[0] <= p <= iv[1] else (iv[0] - p if p < iv[0] else p - iv[1])
def q(v, p): v = sorted(v); return v[min(len(v) - 1, int(p * len(v)))]


BANNER = ("PROXY ASSUMPTIONS: oracle = liquidation markPx (inferred, not confirmed to be borrow_oracle_price); spot = the backstop's own bid-side\n"
          "sell price (includes its own impact); external = Coinbase one-minute [low, high] (a stand-in for the CEX perpetual mids the docs name).\n"
          "The historical borrow oracle and perp oracle are not served, so the documented median of three inputs is not tested.")
# Windows chosen by `scan` (public history of 0xbbb starts at 2026-11-14 18:42 UTC): the days with the most liquidation fills.
WINDOWS = [("14-15 Nov", "2026-11-13T18:00", "2026-11-15T02:00"), ("20-21 Nov", "2026-11-20T00:00", "2026-11-22T00:00"),
           ("3-5 Dec", "2026-12-03T00:00", "2026-12-06T00:00")]


def analyze(a, b, thr=20.0):
    fills = [x for x in vf.pull(vf.ms(a), vf.ms(b)) if x["coin"] == "@107"]
    cb = cb_candles(min(x["time"] for x in fills), max(x["time"] for x in fills))
    sells = sorted((x["time"], float(x["px"])) for x in fills if x["dir"] == "Sell"); times = [t for t, _ in sells]
    print("HYPE fills", len(fills), "| Coinbase 1m candles", len(cb), "| sell fills", len(sells))
    gap = [(dist(p, cb[t // 60000 * 60]) / p * 1e4, t, p) for t, p in sells if t // 60000 * 60 in cb]
    big = [(t, p_) for g, t, p_ in gap if g > thr]; below = sum(1 for t, p_ in big if p_ < cb[t // 60000 * 60][0])
    print("spot vs Coinbase [low,high], bps outside the range: median %.2f p95 %.2f p99 %.2f max %.2f" % (
        st.median(g for g, _, _ in gap), q([g for g, _, _ in gap], .95), q([g for g, _, _ in gap], .99), max(g for g, _, _ in gap)))
    print("sell fills more than %.0f bps outside the range: %d of %d (%d below the range, %d above)" % (thr, len(big), len(gap), below, len(big) - below))
    rows = []
    for x in fills:
        if "Liquidation" not in x["dir"] or x["time"] // 60000 * 60 not in cb: continue
        i = bisect.bisect_left(times, x["time"]); near = [sells[j] for j in (i - 1, i) if 0 <= j < len(sells)]
        s = min(near, key=lambda z: abs(z[0] - x["time"]))
        if abs(s[0] - x["time"]) <= 4000: rows.append((float(x["liquidation"]["markPx"]), s[1], cb[x["time"] // 60000 * 60], x["time"]))
    if not rows: print("no liquidation fill matched a spot tick and a candle"); return
    print("liquidation fills matched to a spot tick and a candle:", len(rows))
    to_ext = [dist(o, iv) / o * 1e4 for o, s, iv, t in rows]; to_spot = [abs(o / s - 1) * 1e4 for o, s, iv, t in rows]
    print("oracle proxy vs Coinbase range: median %.2f p95 %.2f max %.2f bps | inside range %.3f" % (st.median(to_ext), q(to_ext, .95), max(to_ext), sum(v == 0 for v in to_ext) / len(to_ext)))
    print("oracle proxy vs spot sell price: median %.2f p95 %.2f max %.2f bps" % (st.median(to_spot), q(to_spot, .95), max(to_spot)))
    sel = [(o, s, iv, t) for o, s, iv, t in rows if dist(s, iv) / s * 1e4 > thr]
    if not sel:
        print("no liquidation fill occurred while spot was more than %.0f bps outside the external range: question left open" % thr); return
    e = [dist(o, iv) / o * 1e4 for o, s, iv, t in sel]; sp = [abs(o / s - 1) * 1e4 for o, s, iv, t in sel]
    closer_ext = sum(1 for x_, y_ in zip(e, sp) if x_ < y_)
    print("fills while spot > %.0f bps outside the range: %d fills at %d distinct timestamps in %d distinct minutes" % (thr, len(sel), len({t for *_, t in sel}), len({t // 60000 for *_, t in sel})))
    print("   closer to the external range than to spot: %d of %d | closer to spot: %d of %d" % (closer_ext, len(sel), len(sel) - closer_ext, len(sel)))
    print("   oracle proxy distance to the range: median %.2f max %.2f bps | to the spot sell price: min %.2f median %.2f max %.2f bps" % (st.median(e), max(e), min(sp), st.median(sp), max(sp)))


def scan(a, b):
    day, fills = {}, vf.pull(vf.ms(a), vf.ms(b))
    iso = lambda t: dt.datetime.fromtimestamp(t / 1000, dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
    print("total fills returned:", len(fills), "| first", iso(fills[0]["time"]), "| last", iso(fills[-1]["time"]), "UTC (the docs say only the 10000 most recent are available)")
    for x in fills:
        k = dt.datetime.fromtimestamp(x["time"] / 1000, dt.timezone.utc).strftime("%Y-%m-%d"); d = day.setdefault(k, [0, 0])
        d[0] += "Liquidation" in x["dir"]; d[1] += x["dir"] == "Sell"
    for k in sorted(day): print(k, "liquidation fills", day[k][0], "sell fills", day[k][1])


def main(*args):
    print(BANNER)
    if args[:1] == ("scan",): return scan(*args[1:3])
    if not args:
        for label, a, b in WINDOWS: print("\n== %s (%s to %s UTC)" % (label, a, b)); analyze(a, b)
        return
    analyze(args[0], args[1], float(args[2]) if len(args) > 2 else 20.0)


if __name__ == "__main__":
    main(*sys.argv[1:])
