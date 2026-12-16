"""Hyperliquid Portfolio Margin borrow-liquidation slippage: documented math plus a parametric tick model.

Sections are labelled DOCUMENTED (stated in the Portfolio Margin docs), MEASURED (reproduced by
verify_fills.py from public 0xbbb fills) or ASSUMPTION (a free parameter; nothing here claims it holds).
Docs: https://hyperliquid.gitbook.io/hyperliquid-docs/trading/portfolio-margin
FAQ:  https://hyperliquid.gitbook.io/hyperliquid-docs/support/faq/portfolio-margin  (partial borrow liquidation every 3 seconds;
      partial threshold collateral_value * (LTV + (1 - LTV) * 1/2); full threshold collateral_value * (LTV + (1 - LTV) * 2/3))
"""
from __future__ import annotations
import math
from dataclasses import dataclass, field
from typing import Callable, List, Optional

# ---- DOCUMENTED -----------------------------------------------------------------
LTV = {"HYPE": 0.65, "BTC": 0.50}
WIDTH_USDC = {"HYPE": 3_000_000, "BTC": 300_000}
SLIPPAGE_FLOOR = 0.01


def liq_threshold(ltv: float) -> float:
    """liquidation_threshold(token) = 0.5 + 0.5 * LTV  (82.5% for HYPE)."""
    return 0.5 + 0.5 * ltv


def slippage(ltv: float, inventory_usd: float, width_usd: float) -> float:
    """slippage = max(1%, 0.99 * (1 - (LTV + 2) / 3) * min(1, backstop_inventory / width))."""
    return max(SLIPPAGE_FLOOR, 0.99 * (1 - (ltv + 2) / 3) * min(1.0, inventory_usd / width_usd))


def saturated_slippage(ltv: float) -> float:
    return slippage(ltv, 1.0, 1.0)


# ---- DOCUMENTED in the FAQ ------------------------------------------------------------
def full_takeover_ltv(ltv: float) -> float:
    """Full borrow liquidation threshold, collateral_value * (LTV + (1 - LTV) * 2/3) = (LTV + 2) / 3 of collateral value
    (FAQ). Documented, but not checked against fills: the observed full takeovers were all 0.01 HYPE."""
    return (ltv + 2) / 3


# ---- Inventory decay ---------------------------------------------------------------
def inventory_after(q0: float, t_s: float, half_life_s: float) -> float:
    """Exponential decay of backstop inventory. The docs say 'TWAP with a half life of 10 minutes' (600 s).
    In one liquidation-free window on 14-15 Nov 2026 the observed decay was slower (see VERIFICATION.md), so
    half_life_s is a free parameter and 600 s is not claimed to describe the observed unwind."""
    return q0 * 2 ** (-t_s / half_life_s)


def saturation_duration_s(q0_usd: float, width_usd: float, half_life_s: float = 600.0) -> float:
    """Seconds until inventory value falls below width (slippage leaves its saturated value)."""
    return 0.0 if q0_usd <= width_usd else half_life_s * math.log2(q0_usd / width_usd)


# ---- Discrete tick simulation: shared backstop inventory, one or more accounts -------------
# Every behaviour below that the docs do not state is a parameter, labelled in Params.
@dataclass
class Account:
    collateral: float             # tokens of the collateral asset
    debt: float                   # USDC
    name: str = ""
    original_collateral: float = field(init=False, default=0.0)
    last_tick: int = field(init=False, default=-10**9)
    full: bool = field(init=False, default=False)
    bad_debt: float = field(init=False, default=0.0)
    partial_steps: int = field(init=False, default=0)

    def __post_init__(self):
        self.original_collateral = self.collateral


@dataclass
class Params:
    asset: str = "HYPE"
    # Partial-liquidation chunk. DOCUMENTED: "20% intervals". INFERRED from fills: consecutive chunks shrank by 0.800
    # (100% of 199 pairs within 0.01), which fits "fraction_of_remaining"; "fraction_of_original" is the alternative reading.
    # The per-tick amount rule itself is not documented.
    chunk_rule: str = "fraction_of_remaining"
    chunk_frac: float = 0.20
    # tick_s: DOCUMENTED (FAQ): partial borrow liquidation 'occurs every 3 seconds, repeatedly'. NOT observed as a steady per-user
    # cadence: gaps between one user's chunks were min 3 s, median 672 s. cooldown_ticks is an ASSUMPTION (1 = eligible every tick).
    tick_s: float = 3.0
    cooldown_ticks: int = 1
    # DOCUMENTED half-life of the unwind (600 s). The observed unwind in one window was slower; keep it a parameter.
    half_life_s: float = 600.0
    # Full takeover. full_trigger defaults to (LTV + 2) / 3, DOCUMENTED in the FAQ; set a float to override or float("inf") to
    # disable. full_discount is an ASSUMPTION: None applies the partial formula. The 16 observed full takeovers were all 0.01 HYPE
    # and priced 0.1701 to 0.1750 below mark; the rule is unknown and may describe dust only.
    full_trigger: Optional[float] = None
    full_discount: Optional[float] = None
    # Inventory feedback (ASSUMPTION, off by default). Selling d USD of inventory widens a spot-vs-external gap by
    # spot_impact_per_usd * d; the gap decays with spot_recovery_half_life_s (None = no recovery). The oracle follows spot
    # by oracle_pass_through (0 = oracle ignores the gap, 1 = oracle equals spot). The measured evidence on whether spot
    # drives the oracle is mixed and thin (see README.md); nothing here claims a value.
    spot_impact_per_usd: float = 0.0
    spot_recovery_half_life_s: Optional[float] = None
    oracle_pass_through: float = 0.0
    external_price: Optional[Callable[[float], float]] = None   # ASSUMPTION: exogenous price path, constant if None


def simulate_pool(accounts: List[Account], price: float, inventory: float, p: Params = Params(), steps: int = 400,
                  stop_when_healthy: bool = True):
    """Collateral and inventory in tokens, debt in USDC. Accounts are processed in list order within a tick (HyperCore's
    real order is not documented). Each tick first decays the existing inventory, then
    processes the accounts; collateral seized in a tick joins the inventory immediately and starts decaying at the next tick."""
    ltv, width = LTV[p.asset], WIDTH_USDC[p.asset]
    l_liq = liq_threshold(ltv)
    l_full = p.full_trigger if p.full_trigger is not None else full_takeover_ltv(ltv)
    inv, gap, trace = inventory, 0.0, []
    for k in range(steps):
        t = k * p.tick_s
        sold = inv * (1 - 2 ** (-p.tick_s / p.half_life_s)); inv -= sold
        ext = p.external_price(t) if p.external_price else price
        if p.spot_recovery_half_life_s:
            gap *= 2 ** (-p.tick_s / p.spot_recovery_half_life_s)
        gap = min(1.0, gap + p.spot_impact_per_usd * sold * ext)
        oracle = ext * (1 - p.oracle_pass_through * gap)
        events = []
        for a in accounts:
            if a.collateral <= 0 or k - a.last_tick < p.cooldown_ticks:
                continue
            r = a.debt / (a.collateral * oracle)
            if r < l_liq:
                continue
            is_full = r >= l_full
            base = a.collateral if p.chunk_rule == "fraction_of_remaining" else a.original_collateral
            seize = a.collateral if is_full else min(a.collateral, p.chunk_frac * base)
            s = p.full_discount if (is_full and p.full_discount is not None) else slippage(ltv, (inv + seize) * oracle, width)
            retired = min(a.debt, seize * oracle * (1 - s))
            if is_full:
                a.bad_debt, retired, a.full = max(0.0, a.debt - retired), a.debt, True
            else:
                a.partial_steps += 1
            a.collateral -= seize; a.debt -= retired; inv += seize; a.last_tick = k
            events.append(dict(account=a.name, kind="full" if is_full else "partial", seize=seize, slippage=s))
        trace.append(dict(tick=k, t=t, oracle=oracle, spot_gap=gap, inventory_usd=inv * oracle, events=events,
                          slippage=events[0]["slippage"] if events else None))
        if stop_when_healthy and all(a.collateral <= 0 or a.debt / (a.collateral * oracle) < l_liq for a in accounts):
            break
    return trace, dict(total_bad_debt_usd=sum(a.bad_debt for a in accounts), peak_inventory_usd=max(r["inventory_usd"] for r in trace),
                       final_inventory_usd=trace[-1]["inventory_usd"], ticks=len(trace),
                       accounts={a.name: dict(partial_steps=a.partial_steps, full_takeover=a.full, bad_debt_usd=a.bad_debt,
                                              final_ltv=(a.debt / (a.collateral * trace[-1]["oracle"]) if a.collateral > 0 else None))
                                 for a in accounts})


def simulate(collateral: float, debt: float, price: float, inventory: float, p: Params = Params(), steps: int = 400):
    """Single-account convenience wrapper around simulate_pool."""
    acct = Account(collateral, debt, "a")
    trace, sm = simulate_pool([acct], price, inventory, p, steps)
    one = sm["accounts"]["a"]
    return trace, dict(final_ltv=one["final_ltv"], full_takeover=one["full_takeover"], bad_debt_usd=one["bad_debt_usd"],
                       partial_steps=one["partial_steps"], peak_inventory_usd=sm["peak_inventory_usd"])


def replay_events(events, inventory0: float, p: Params = Params()):
    """Validation mode. Replay observed takeovers through the model's own inventory and slippage rules.
    events: dicts with t_s (seconds), seize (tokens taken over) and price (oracle USD at that moment), in time order.
    inventory0 is the backstop's balance in tokens just before the first event. Returns, per event, the predicted slippage
    (formula evaluated on the model's inventory after the takeover) and the model's inventory after the takeover (tokens).
    Account health, starting positions and the chunk rule are not modelled here: the events are taken as given."""
    ltv, width = LTV[p.asset], WIDTH_USDC[p.asset]
    inv, last, out = inventory0, events[0]["t_s"], []
    for e in events:
        inv = inventory_after(inv, e["t_s"] - last, p.half_life_s) + e["seize"]; last = e["t_s"]
        out.append(dict(slippage=slippage(ltv, inv * e["price"], width), inventory_after=inv))
    return out


if __name__ == "__main__":
    for a in ("HYPE", "BTC"):
        print(f"{a}: liquidation threshold {liq_threshold(LTV[a]):.4f}  saturated slippage {saturated_slippage(LTV[a]):.5f}")
    for start in (0.83, 0.86, 0.885):
        _, sm = simulate(1000.0, start * 1000.0 * 60.0, 60.0, 0.0)
        print(f"single account, start LTV {start}: {sm}")
    pool = [Account(100_000.0, 0.84 * 100_000 * 60.0, "A"), Account(100_000.0, 0.84 * 100_000 * 60.0, "B")]
    _, sm = simulate_pool(pool, 60.0, 0.0)
    print("two accounts, shared inventory:", {k: v for k, v in sm.items() if k != "accounts"}, sm["accounts"])
