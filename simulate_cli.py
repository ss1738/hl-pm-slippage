"""Run the Portfolio Margin liquidation simulator (pm_slippage.py) on a small account state and print the path.

Usage:  python3 simulate_cli.py examples/hype_cascade.json [--half-life documented|measured|SECONDS] [--steps N] [--all-ticks] [--json]

Input is a JSON file: asset, price (USD), backstop_inventory_tokens, accounts [{name, collateral (tokens), debt (USDC)}],
optional params (any Params field of pm_slippage.py except external_price) and steps. Nothing here adds modelling: this file only
loads inputs, calls simulate_pool, and labels each output by its evidential basis. See METHOD.md, section "Running the simulator".
"""
import argparse
import dataclasses
import json
import sys

import pm_slippage as pm

MEASURED_HALF_LIFE_S = 116.3 * 60   # verify_fills.py: one liquidation-free window of the 14-15 Nov 2026 data
DOCUMENTED_HALF_LIFE_S = 600.0
ALLOWED_PARAMS = {f.name for f in dataclasses.fields(pm.Params)} - {"external_price"}
MAX_STEPS = 100_000


def load_state(path):
    with open(path) as f:
        return validate_state(json.load(f))


def validate_state(d):
    """Return a normalised state dict, or raise ValueError with a message naming the offending field."""
    if not isinstance(d, dict):
        raise ValueError("input must be a JSON object")
    asset = d.get("asset", "HYPE")
    if asset not in pm.LTV:
        raise ValueError(f"asset must be one of {sorted(pm.LTV)}, got {asset!r}")
    out = {"asset": asset}
    for key, default, strict in (("price", None, True), ("backstop_inventory_tokens", 0.0, False)):
        v = d.get(key, default)
        if not isinstance(v, (int, float)) or isinstance(v, bool) or (v <= 0 if strict else v < 0):
            raise ValueError(f"{key} must be a number " + ("> 0" if strict else ">= 0"))
        out[key] = float(v)
    accts = d.get("accounts")
    if not isinstance(accts, list) or not accts:
        raise ValueError("accounts must be a non-empty list")
    out["accounts"] = []
    for i, a in enumerate(accts):
        for k in ("collateral", "debt"):
            if not isinstance(a.get(k), (int, float)) or isinstance(a.get(k), bool) or a[k] <= 0:
                raise ValueError(f"accounts[{i}].{k} must be a number > 0")
        out["accounts"].append({"name": str(a.get("name", f"acct{i}")), "collateral": float(a["collateral"]), "debt": float(a["debt"])})
    names = [a["name"] for a in out["accounts"]]
    if len(set(names)) != len(names):
        raise ValueError("account names must be unique")
    params = d.get("params", {})
    bad = set(params) - ALLOWED_PARAMS
    if bad:
        raise ValueError(f"unknown params {sorted(bad)}; allowed: {sorted(ALLOWED_PARAMS)}")
    out["params"] = dict(params)
    steps = d.get("steps", 400)
    if not isinstance(steps, int) or isinstance(steps, bool) or not 1 <= steps <= MAX_STEPS:
        raise ValueError(f"steps must be an integer in 1..{MAX_STEPS}")
    out["steps"] = steps
    return out


def run(state):
    """Call the existing simulator. Returns (trace, summary, starting_ltv_by_account, Params)."""
    p = pm.Params(asset=state["asset"], **state["params"])
    accts = [pm.Account(a["collateral"], a["debt"], a["name"]) for a in state["accounts"]]
    start = {a.name: a.debt / (a.collateral * state["price"]) for a in accts}
    trace, summary = pm.simulate_pool(accts, state["price"], state["backstop_inventory_tokens"], p, steps=state["steps"])
    return trace, summary, start, p


def render(state, trace, summary, start, p, all_ticks=False):
    ltv = pm.LTV[state["asset"]]
    l_liq, l_full = pm.liq_threshold(ltv), (p.full_trigger if p.full_trigger is not None else pm.full_takeover_ltv(ltv))
    width = pm.WIDTH_USDC[state["asset"]]
    L = []
    L.append(f"{state['asset']}: LTV {ltv}, partial threshold {l_liq:.4f}, full threshold {l_full:.4f}, width ${width:,.0f}, "
             f"saturated slippage {pm.saturated_slippage(ltv):.4f}")
    L.append(f"inputs: price ${state['price']:,.2f}, backstop inventory {state['backstop_inventory_tokens']:,.0f} {state['asset']} "
             f"(${state['backstop_inventory_tokens'] * state['price']:,.0f}), half-life {p.half_life_s:g} s, tick {p.tick_s:g} s")
    for n, r in start.items():
        L.append(f"  account {n}: starting debt/collateral {r:.4f} -> " + ("below the partial threshold, not liquidatable" if r < l_liq
                 else "at or above the full threshold" if r >= l_full else "partially liquidatable"))
    shown = [t for t in trace if t["events"] or all_ticks]
    L.append("")
    L.append("path (ticks with a liquidation; --all-ticks for every tick)" if not all_ticks else "path (every tick)")
    L.append(f"{'tick':>5} {'t(s)':>7} {'oracle':>8} {'account':>8} {'kind':>8} {'seized':>11} {'slippage':>9} {'backstop inv $':>15}")
    if not any(t["events"] for t in trace):
        L.append("  (no liquidation event occurred)")
    for t in shown:
        if not t["events"]:
            L.append(f"{t['tick']:>5} {t['t']:>7.0f} {t['oracle']:>8.3f} {'':>8} {'':>8} {'':>11} {'':>9} {t['inventory_usd']:>15,.0f}")
        for e in t["events"]:
            L.append(f"{t['tick']:>5} {t['t']:>7.0f} {t['oracle']:>8.3f} {e['account']:>8} {e['kind']:>8} {e['seize']:>11,.2f} "
                     f"{e['slippage']:>9.4f} {t['inventory_usd']:>15,.0f}")
    ev = [e for t in trace for e in t["events"]]
    L.append("")
    L.append(f"summary: {summary['ticks']} ticks simulated ({summary['ticks'] * p.tick_s:,.0f} s), {len(ev)} takeovers, "
             f"slippage range {min((e['slippage'] for e in ev), default=0):.4f} to {max((e['slippage'] for e in ev), default=0):.4f}")
    L.append(f"         backstop inventory ${trace[0]['inventory_usd']:,.0f} at tick 0 -> peak ${summary['peak_inventory_usd']:,.0f}, "
             f"final ${summary['final_inventory_usd']:,.0f}")
    L.append(f"         bad debt ${summary['total_bad_debt_usd']:,.2f} (arises only on a full takeover, whose pricing is assumed)")
    for n, a in summary["accounts"].items():
        fl = "none" if a["final_ltv"] is None else f"{a['final_ltv']:.4f}"
        L.append(f"         account {n}: {a['partial_steps']} partial takeovers, full takeover {'yes' if a['full_takeover'] else 'no'}, final debt/collateral {fl}")
    if len(trace) == state["steps"]:
        L.append(f"         NOTE: stopped at the step limit ({state['steps']}), not because the accounts became healthy")
    L.append("")
    L.append("basis of each part of this output")
    L.append("  Documented and checked: slippage per takeover = documented formula, matched to 609 real HYPE partial fills (METHOD.md, 'Measured'); thresholds and width")
    L.append("  Documented, not tested: full-takeover threshold (FAQ); backstop unwind half-life 600 s (contradicted by the measured 116 min, below)")
    L.append("  Measured (one window, 14-15 Nov 2026): chunk ratio 0.800 between consecutive partial takeovers, which the 20% chunk rule reproduces; "
             "effective unwind half-life 116.3 min (use --half-life measured)")
    L.append("  Assumed: each account is eligible every tick (observed per-user gaps: median 672 s), account order within a tick, full-takeover pricing "
             "(observed ones were all 0.01 HYPE), the oracle equals the input price (no spot feedback)")
    L.append("  Not modelled: real account state, other users' flows, price moves, bad-debt allocation. This is an illustration of the stated assumptions, not a prediction.")
    return "\n".join(L)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("state", help="JSON input file")
    ap.add_argument("--half-life", default=None, help="documented (600 s), measured (116.3 min), or seconds; overrides params.half_life_s")
    ap.add_argument("--steps", type=int, default=None)
    ap.add_argument("--all-ticks", action="store_true")
    ap.add_argument("--json", action="store_true", help="print the trace and summary as JSON")
    a = ap.parse_args(argv)
    try:
        state = load_state(a.state)
        if a.half_life is not None:
            hl = {"documented": DOCUMENTED_HALF_LIFE_S, "measured": MEASURED_HALF_LIFE_S}.get(a.half_life)
            if hl is None:
                try:
                    hl = float(a.half_life)
                except ValueError:
                    raise ValueError("--half-life must be documented, measured or a number of seconds")
                if hl <= 0:
                    raise ValueError("--half-life must be > 0")
            state["params"]["half_life_s"] = hl
        if a.steps is not None:
            state = validate_state({**state, "steps": a.steps})
        trace, summary, start, p = run(state)
    except (OSError, ValueError, TypeError, KeyError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    if a.json:
        print(json.dumps({"trace": trace, "summary": summary, "starting_debt_over_collateral": start}, indent=1))
    else:
        print(render(state, trace, summary, start, p, a.all_ticks))
    return 0


if __name__ == "__main__":
    sys.exit(main())
