"""Re-run the public-data checks on 0xbbb's fills. Usage: python3 verify_fills.py [start_utc end_utc]
Example: python3 verify_fills.py 2026-11-13T18:00 2026-11-15T02:00   (stdlib only, read-only public API)
HYPE spot is coin '@107' and UBTC is '@142' in the fill stream."""
import collections, datetime as dt, json, math, statistics as st, sys, time, urllib.error, urllib.request
import pm_slippage as m

API, BBB = "https://api.hyperliquid.xyz/info", "0xbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"


def post(body):
    req = urllib.request.Request(API, json.dumps(body).encode(), {"Content-Type": "application/json"})
    for k in range(6):                                   # the public API rate-limits (HTTP 429); back off and retry
        try:
            return json.load(urllib.request.urlopen(req, timeout=60))
        except urllib.error.HTTPError as e:
            if e.code != 429 or k == 5: raise
            time.sleep(2 ** k)


def ms(s): return int(dt.datetime.fromisoformat(s).replace(tzinfo=dt.timezone.utc).timestamp() * 1000)


def pull(a, b):
    """All fills of 0xbbb in [a, b] ms. The API returns at most 2000 per response and says to use the last returned timestamp
    as the next startTime. Fills can share that timestamp, so the next request restarts AT it (not one ms after) and fills already
    seen are dropped by (time, coin, tid). Starting one ms later silently drops same-millisecond fills at every page boundary."""
    seen, out, t = set(), [], a
    while True:
        page = post({"type": "userFillsByTime", "user": BBB, "startTime": t, "endTime": b})
        new = [x for x in page if (x["time"], x["coin"], x["tid"]) not in seen]
        seen.update((x["time"], x["coin"], x["tid"]) for x in new); out += new
        if len(page) < 2000: break
        last = max(x["time"] for x in page)
        if not new and last <= t:                       # a whole page of already-seen fills at one timestamp: step past it
            print("warning: 2000+ fills share timestamp %d; later fills at it may be missing" % last, file=sys.stderr); last = t + 1
        t = last; time.sleep(0.3)
    return sorted(out, key=lambda x: (x["time"], x["tid"]))


def pct(v, p): v = sorted(v); return v[min(len(v) - 1, int(p * len(v)))]


def rebuild_balance(hype):
    """Balance of 0xbbb's HYPE after each fill (None before the first anchor). A sell's `startPosition` is the balance before
    that sell, so each sell re-anchors the running balance; liquidation buys add `sz`."""
    bal, out = None, []
    for x in hype:
        sz, buy = float(x["sz"]), x["side"] == "B"
        if x["dir"] == "Sell": bal = float(x["startPosition"])
        if bal is None: out.append(None); continue
        bal += sz if buy else -sz
        out.append(bal)
    return out


def balance_mismatches(hype, tol=0.02):
    """(mismatches, sells checked): sells where the balance rebuilt from earlier fills differs from the sell's own
    `startPosition` by more than tol. Method of rebuild_balance: anchor on each sell's startPosition, add liquidation buys."""
    bal, bad, n = None, 0, 0
    for x in hype:
        sz, buy = float(x["sz"]), x["side"] == "B"
        if x["dir"] == "Sell":
            sp = float(x["startPosition"])
            if bal is not None:
                n += 1; bad += abs(bal - sp) > tol * max(1.0, sp)
            bal = sp
        if bal is not None: bal += sz if buy else -sz
    return bad, n


def sell_ticks(hype):
    """{timestamp: [HYPE sold, balance before]} for the backstop's sells (one entry per 3 s tick)."""
    tick = collections.defaultdict(lambda: [0.0, 0.0])
    for x in hype:
        if x["dir"] == "Sell":
            tick[x["time"]][0] += float(x["sz"]); tick[x["time"]][1] = max(tick[x["time"]][1], float(x["startPosition"]))
    return tick


def unwind_fit(hype):
    """Effective half-life (minutes) of the HYPE balance over the longest liquidation-free window: (start_ms, end_ms, minutes)."""
    tick = sell_ticks(hype); liq = [x["time"] for x in hype if "Liquidation" in x["dir"]]
    lo, hi = max(zip(liq, liq[1:]), key=lambda p: p[1] - p[0])
    pts = {t: v[1] for t, v in tick.items() if lo + 60000 < t < hi and v[1] > 1000}
    T = [(t - min(pts)) / 60000 for t in pts]; Y = [math.log(v) for v in pts.values()]
    mx, my = sum(T) / len(T), sum(Y) / len(Y)
    slope = sum((p - mx) * (q - my) for p, q in zip(T, Y)) / sum((p - mx) ** 2 for p in T)
    return lo, hi, -math.log(2) / slope


def main(a="2026-11-13T18:00", b="2026-11-15T02:00"):
    fills = pull(ms(a), ms(b)); hype = [x for x in fills if x["coin"] == "@107"]
    span = [dt.datetime.fromtimestamp(f(x["time"] for x in fills) / 1000, dt.timezone.utc).strftime("%m-%d %H:%M:%S") for f in (min, max)]
    print("fills", len(fills), "HYPE fills", len(hype), "| span %s to %s UTC" % tuple(span))
    # 1. documented slippage vs realised discount; inventory rebuilt from sells' startPosition
    rows = []
    for x, bal in zip(hype, rebuild_balance(hype)):
        if x["dir"] == "Partial Borrow Liquidation" and bal is not None:
            mark, px = float(x["liquidation"]["markPx"]), float(x["px"])
            rows.append((1 - px / mark, m.slippage(0.65, bal * mark, 3e6), bal * mark, float(x["sz"])))
    err = [abs(r[0] - r[1]) for r in rows]
    print("1. partial HYPE fills", len(rows), "| |realised - formula| median %.5f p95 %.5f max %.5f" % (st.median(err), pct(err, .95), max(err)))
    nz = [abs(r[0] - r[1]) for r in rows if r[3] > 0]
    print("   zero-size partial fills among those %d: %d | excluding them: %d fills, max error %.5f" % (len(rows), len(rows) - len(nz), len(nz), max(nz)))
    bad, n = balance_mismatches(hype)
    print("   inventory rebuild: %d of %d sells differ from their own startPosition by more than 2%%" % (bad, n))
    sat, uns = [r[0] for r in rows if r[2] >= 3e6], [r[0] for r in rows if r[2] < 3e6]
    print("   fills with inventory >= $3M width: %d | realised discount %.4f-%.4f | below the width: %d fills, realised discount %.4f-%.4f" % (
        len(sat), min(sat), max(sat), len(uns), min(uns), max(uns)))
    # 2. chunk sizing and timing per liquidated user
    users = collections.defaultdict(lambda: collections.defaultdict(float))
    for x in hype:
        if x["dir"] == "Partial Borrow Liquidation": users[x["liquidation"]["liquidatedUser"]][x["time"]] += float(x["sz"])
    ratios, gaps = [], []
    for v in users.values():
        ts, sz = list(v), list(v.values())
        gaps += [(q - p) / 1000 for p, q in zip(ts, ts[1:])]; ratios += [q / p for p, q in zip(sz, sz[1:]) if p > 1 and q > 1]
    print("2. users", len(users), "| chunk ratio median %.3f, within 0.01 of 0.8: %.3f (n=%d)" % (st.median(ratios), sum(abs(r - .8) < .01 for r in ratios) / len(ratios), len(ratios)))
    print("   gap between one user's chunks (s): min %.0f median %.0f p95 %.0f" % (min(gaps), st.median(gaps), pct(gaps, .95)))
    # 3. full takeovers
    bk = [1 - float(x["px"]) / float(x["liquidation"]["markPx"]) for x in hype if x["dir"].startswith("Backstop")]
    fsz = sorted({float(x["sz"]) for x in hype if x["dir"].startswith("Backstop")})
    print("3. full-takeover fills", len(bk), "| distinct sizes (HYPE):", fsz, "| discount min %.4f max %.4f" % (min(bk), max(bk)))
    btc = [1 - float(x["px"]) / float(x["liquidation"]["markPx"]) for x in fills if x["coin"] == "@142" and x["dir"] == "Partial Borrow Liquidation"]
    print("3b. BTC partial fills", len(btc), "| discount min %.4f max %.4f (saturated formula: %.4f)" % (min(btc), max(btc), m.saturated_slippage(0.5)))
    # 4. unwinding cadence, per-tick fraction and effective decay over the longest liquidation-free window
    tick = sell_ticks(hype); ts = sorted(tick)
    print("4. sell ticks", len(ts), "| median gap %.1fs" % st.median((q - p) / 1000 for p, q in zip(ts, ts[1:])),
          "| median fraction of balance per tick %.5f (a 600 s half-life implies %.5f)" % (st.median(a / b for a, b in tick.values() if b > 1000), 1 - 2 ** (-3 / 600)))
    lo, hi, hl = unwind_fit(hype)
    print("   liquidation-free window %.2f h: effective half-life %.1f min (documented: 10)" % ((hi - lo) / 3.6e6, hl))


if __name__ == "__main__":
    main(*sys.argv[1:3])
