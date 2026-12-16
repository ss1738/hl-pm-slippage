"""Run every check in order. Usage: python3 run_checks.py [--offline]
--offline runs only the tests and the simulator illustrations (no network). Without it, the three data checks also run
(public Hyperliquid and Coinbase endpoints, read-only, no keys)."""
import os, runpy, sys, unittest

HERE = os.path.dirname(os.path.abspath(__file__))
os.chdir(HERE); sys.path.insert(0, HERE)                 # works from any directory
offline = "--offline" in sys.argv[1:]
print("== unit tests")
res = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.discover(HERE))
print("\n== simulator illustrations (not measurements)")
runpy.run_module("pm_slippage", run_name="__main__")
if not offline:
    import oracle_divergence, validate_replay, verify_fills
    for title, fn in (("measured table (verify_fills)", verify_fills.main), ("replay validation (validate_replay)", validate_replay.main),
                      ("spot vs external price (oracle_divergence)", oracle_divergence.main)):
        print("\n== " + title); fn()
sys.exit(0 if res.wasSuccessful() else 1)
