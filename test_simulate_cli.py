import contextlib
import io
import json
import os
import tempfile
import unittest

import pm_slippage as pm
import simulate_cli as cli

EXAMPLE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "examples", "hype_cascade.json")


def state(**kw):
    d = {"asset": "HYPE", "price": 60.0, "backstop_inventory_tokens": 12051,
         "accounts": [{"name": "A", "collateral": 40000, "debt": 2020000}]}
    d.update(kw)
    return cli.validate_state(d)


class TestEntryPoint(unittest.TestCase):
    def test_matches_library_directly(self):
        s = state()
        trace, summary, _, _ = cli.run(s)
        acct = pm.Account(40000.0, 2020000.0, "A")
        t2, s2 = pm.simulate_pool([acct], 60.0, 12051.0, pm.Params(), steps=400)
        self.assertEqual(trace, t2)
        self.assertEqual(summary, s2)

    def test_first_slippage_is_the_documented_formula(self):
        trace, _, _, _ = cli.run(state())
        e = trace[0]["events"][0]
        seize = 0.2 * 40000
        decayed = pm.inventory_after(12051.0, 3.0, 600.0)   # each tick decays the existing inventory before accounts are processed
        expect = pm.slippage(pm.LTV["HYPE"], (decayed + seize) * 60.0, pm.WIDTH_USDC["HYPE"])
        self.assertAlmostEqual(e["slippage"], expect, places=12)

    def test_healthy_account_has_no_events(self):
        s = state(accounts=[{"name": "H", "collateral": 40000, "debt": 1000000}])
        trace, summary, _, _ = cli.run(s)
        self.assertEqual(sum(len(t["events"]) for t in trace), 0)
        self.assertIn("(no liquidation event occurred)", cli.render(s, trace, summary, *cli.run(s)[2:]))

    def test_full_takeover_above_full_threshold(self):
        s = state(accounts=[{"name": "F", "collateral": 40000, "debt": 0.90 * 40000 * 60}])
        trace, summary, _, _ = cli.run(s)
        self.assertEqual(trace[0]["events"][0]["kind"], "full")
        self.assertTrue(summary["accounts"]["F"]["full_takeover"])

    def test_params_pass_through(self):
        s = state(params={"half_life_s": 6960.0})
        self.assertEqual(cli.run(s)[3].half_life_s, 6960.0)

    def test_render_labels_every_basis(self):
        s = state()
        out = cli.render(s, *cli.run(s))
        for tag in ("Documented and checked", "Documented, not tested", "Measured", "Assumed", "Not modelled"):
            self.assertIn(tag, out)
        self.assertNotIn("\u2014", out)

    def test_validation_rejects_bad_input(self):
        bad = [{"asset": "ETH"}, {"price": -1}, {"price": True}, {"accounts": []}, {"backstop_inventory_tokens": -0.5},
               {"accounts": [{"name": "A", "collateral": 0, "debt": 1}]},
               {"accounts": [{"name": "A", "collateral": 1, "debt": 1}, {"name": "A", "collateral": 1, "debt": 1}]},
               {"params": {"external_price": 1}}, {"params": {"nope": 1}}, {"steps": 0}, {"steps": 10**9}]
        for patch in bad:
            with self.assertRaises(ValueError, msg=str(patch)):
                state(**patch)
        with self.assertRaises(ValueError):
            cli.validate_state([])

    def test_main_example_and_flags(self):
        for argv in ([EXAMPLE], [EXAMPLE, "--half-life", "measured"], [EXAMPLE, "--half-life", "600", "--all-ticks"]):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                self.assertEqual(cli.main(argv), 0)
            self.assertIn("basis of each part", buf.getvalue())
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(cli.main([EXAMPLE, "--json"]), 0)
        self.assertIn("summary", json.loads(buf.getvalue()))

    def test_main_reports_errors_with_exit_2(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["/nonexistent.json"]), 2)
            self.assertEqual(cli.main([EXAMPLE, "--half-life", "fast"]), 2)
            self.assertEqual(cli.main([EXAMPLE, "--half-life", "-5"]), 2)
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            f.write("{not json")
        try:
            with contextlib.redirect_stderr(err):
                self.assertEqual(cli.main([f.name]), 2)
        finally:
            os.unlink(f.name)

    def test_measured_half_life_changes_the_path(self):
        a = cli.run(state(accounts=[{"name": "A", "collateral": 40000, "debt": 2.1e6}], steps=60))[1]
        b = cli.run(state(accounts=[{"name": "A", "collateral": 40000, "debt": 2.1e6}], steps=60, params={"half_life_s": cli.MEASURED_HALF_LIFE_S}))[1]
        self.assertNotEqual(a["final_inventory_usd"], b["final_inventory_usd"])


if __name__ == "__main__":
    unittest.main()
