import unittest
import pm_slippage as m


class Documented(unittest.TestCase):
    def test_hype_numbers(self):
        self.assertAlmostEqual(m.liq_threshold(0.65), 0.825)
        self.assertAlmostEqual(m.full_takeover_ltv(0.65), 0.883333, places=5)
        self.assertAlmostEqual(m.saturated_slippage(0.65), 0.1155, places=6)

    def test_btc_numbers(self):
        self.assertAlmostEqual(m.saturated_slippage(0.5), 0.165, places=6)

    def test_floor_and_scaling(self):
        self.assertEqual(m.slippage(0.65, 1.0, 3e6), 0.01)                 # floor binds at tiny inventory
        self.assertAlmostEqual(m.slippage(0.65, 776_251, 3e6), 0.0299, places=4)   # matches the first fill seen on 14 Nov
        self.assertEqual(m.slippage(0.65, 9e6, 3e6), m.saturated_slippage(0.65))   # saturates at the width

    def test_saturation_duration(self):
        self.assertEqual(m.saturation_duration_s(2e6, 3e6), 0.0)
        self.assertAlmostEqual(m.saturation_duration_s(12e6, 3e6, 600), 1200.0)


class Simulation(unittest.TestCase):
    def test_mild_breach_is_cured_by_partials(self):
        _, sm = m.simulate(1000, 0.83 * 60_000, 60.0, 0.0)
        self.assertFalse(sm["full_takeover"]); self.assertEqual(sm["bad_debt_usd"], 0.0)

    def test_saturation_makes_each_partial_step_worse(self):
        thin, _ = m.simulate(1000, 0.83 * 60_000, 60.0, 0.0)
        thick, _ = m.simulate(1000, 0.83 * 60_000, 60.0, 400_000 / 1.0)   # inventory far above the $3M width
        self.assertGreater(thick[0]["slippage"], thin[0]["slippage"])

    def test_full_takeover_with_observed_discount_leaves_bad_debt(self):
        _, a = m.simulate(1000, 0.885 * 60_000, 60.0, 0.0, m.Params(full_discount=0.175))
        _, b = m.simulate(1000, 0.885 * 60_000, 60.0, 0.0, m.Params(full_discount=0.01))
        self.assertTrue(a["full_takeover"]); self.assertGreater(a["bad_debt_usd"], b["bad_debt_usd"])



def _acct(name, ltv0, tokens=100_000.0, price=60.0):
    return m.Account(tokens, ltv0 * tokens * price, name)


class MultiAccountPool(unittest.TestCase):
    def test_second_account_sees_inventory_from_the_first(self):
        trace, sm = m.simulate_pool([_acct("A", 0.84), _acct("B", 0.84)], 60.0, 0.0)
        a, b = trace[0]["events"]
        self.assertAlmostEqual(a["slippage"], m.slippage(0.65, 0.2 * 100_000 * 60, 3e6))        # inventory = A's chunk
        self.assertAlmostEqual(b["slippage"], m.slippage(0.65, 2 * 0.2 * 100_000 * 60, 3e6))    # inventory = A's + B's
        self.assertGreater(b["slippage"], a["slippage"])
        self.assertEqual(sm["total_bad_debt_usd"], 0.0)

    def test_order_changes_who_pays_the_higher_discount(self):
        small, big = _acct("small", 0.84, 10_000.0), _acct("big", 0.84, 100_000.0)
        t1, _ = m.simulate_pool([small, big], 60.0, 0.0)
        small, big = _acct("small", 0.84, 10_000.0), _acct("big", 0.84, 100_000.0)
        t2, _ = m.simulate_pool([big, small], 60.0, 0.0)
        self.assertGreater(t1[0]["events"][1]["slippage"], t1[0]["events"][0]["slippage"])
        self.assertGreater(t2[0]["events"][1]["slippage"], 0.01)

    def test_inventory_is_sum_of_seizures_less_decay(self):
        trace, _ = m.simulate_pool([_acct("A", 0.84), _acct("B", 0.84)], 60.0, 0.0)
        self.assertAlmostEqual(trace[0]["inventory_usd"], 2 * 0.2 * 100_000 * 60)

    def test_cooldown_spaces_one_accounts_chunks(self):
        p = m.Params(chunk_frac=0.05, cooldown_ticks=3)
        trace, _ = m.simulate_pool([_acct("A", 0.86)], 60.0, 0.0, p, steps=12)
        self.assertEqual([r["tick"] for r in trace if r["events"]][:3], [0, 3, 6])

    def test_healthy_accounts_are_untouched(self):
        trace, sm = m.simulate_pool([_acct("ok", 0.70)], 60.0, 0.0)
        self.assertEqual(sm["accounts"]["ok"]["partial_steps"], 0)
        self.assertEqual(sm["ticks"], 1)


class ConfigurableRules(unittest.TestCase):
    def _sizes(self, rule):
        trace, _ = m.simulate_pool([_acct("A", 0.86)], 60.0, 0.0, m.Params(chunk_rule=rule, chunk_frac=0.05), steps=6)
        return [e["seize"] for r in trace for e in r["events"]]

    def test_remaining_vs_original_chunk_rule(self):
        rem, orig = self._sizes("fraction_of_remaining"), self._sizes("fraction_of_original")
        self.assertAlmostEqual(rem[1] / rem[0], 0.95)
        self.assertAlmostEqual(orig[1] / orig[0], 1.0)

    def test_full_trigger_is_configurable(self):
        _, default = m.simulate(1000, 0.885 * 60_000, 60.0, 0.0)
        _, never = m.simulate(1000, 0.885 * 60_000, 60.0, 0.0, m.Params(full_trigger=float("inf")))
        _, early = m.simulate(1000, 0.84 * 60_000, 60.0, 0.0, m.Params(full_trigger=0.83))
        self.assertTrue(default["full_takeover"]); self.assertFalse(never["full_takeover"]); self.assertTrue(early["full_takeover"])


class InventoryFeedback(unittest.TestCase):
    P0 = 60.0

    def _run(self, **kw):
        p = m.Params(spot_impact_per_usd=1e-7, **kw)
        return m.simulate_pool([_acct("A", 0.80)], self.P0, 100_000.0, p, steps=20, stop_when_healthy=False)

    def test_default_has_no_feedback(self):
        trace, _ = m.simulate_pool([_acct("A", 0.80)], self.P0, 100_000.0, m.Params(), steps=20, stop_when_healthy=False)
        self.assertTrue(all(r["oracle"] == self.P0 and r["spot_gap"] == 0.0 for r in trace))

    def test_gap_builds_but_oracle_ignores_it_without_pass_through(self):
        trace, _ = self._run(oracle_pass_through=0.0)
        self.assertGreater(trace[-1]["spot_gap"], 0.0)
        self.assertEqual(trace[-1]["oracle"], self.P0)

    def test_pass_through_lowers_the_oracle_and_triggers_liquidation(self):
        trace, sm = self._run(oracle_pass_through=1.0)
        self.assertLess(trace[-1]["oracle"], self.P0)
        self.assertGreater(sm["accounts"]["A"]["partial_steps"], 0)       # healthy at 0.80 until the oracle falls

    def test_recovery_shrinks_the_gap(self):
        no_rec, _ = self._run(oracle_pass_through=0.0)
        rec, _ = self._run(oracle_pass_through=0.0, spot_recovery_half_life_s=30.0)
        self.assertLess(rec[-1]["spot_gap"], no_rec[-1]["spot_gap"])



class ReplayEvents(unittest.TestCase):
    def test_decay_and_accumulation(self):
        ev = [dict(t_s=0.0, seize=1000.0, price=60.0), dict(t_s=600.0, seize=500.0, price=60.0)]
        out = m.replay_events(ev, 2000.0, m.Params(half_life_s=600.0))
        self.assertAlmostEqual(out[0]["inventory_after"], 3000.0)
        self.assertAlmostEqual(out[1]["inventory_after"], 3000.0 / 2 + 500.0)       # one half-life elapsed
        self.assertAlmostEqual(out[1]["slippage"], m.slippage(0.65, 2000.0 * 60.0, 3e6))

    def test_slower_decay_keeps_more_inventory(self):
        ev = [dict(t_s=0.0, seize=1.0, price=60.0), dict(t_s=3600.0, seize=1.0, price=60.0)]
        fast = m.replay_events(ev, 100_000.0, m.Params(half_life_s=600.0))[1]["inventory_after"]
        slow = m.replay_events(ev, 100_000.0, m.Params(half_life_s=7000.0))[1]["inventory_after"]
        self.assertGreater(slow, fast)


if __name__ == "__main__":
    unittest.main()
