import unittest
from unittest import mock

import verify_fills as vf


def fill(time, tid):
    return {"time": time, "coin": "@107", "tid": tid}


class FakeApi:
    """Serves fills the way userFillsByTime does: oldest first, at most 2000 per response."""

    def __init__(self, fills):
        self.fills = sorted(fills, key=lambda x: (x["time"], x["tid"]))
        self.calls = 0

    def __call__(self, body):
        self.calls += 1
        hits = [x for x in self.fills if body["startTime"] <= x["time"] <= body["endTime"]]
        return hits[:2000]


class TestPull(unittest.TestCase):
    def pull(self, fills):
        api = FakeApi(fills)
        with mock.patch.object(vf, "post", api), mock.patch.object(vf.time, "sleep"):
            return vf.pull(0, 10_000), api

    def test_keeps_fills_that_share_the_page_boundary_timestamp(self):
        # Ten fills share one millisecond, and the 2000-fill page ends partway through them.
        fills = [fill(min(i, 1995), i) for i in range(2005)] + [fill(3000, 9999)]
        got, api = self.pull(fills)
        self.assertGreater(api.calls, 1)
        self.assertEqual([x["tid"] for x in got], [x["tid"] for x in fills])

    def test_returns_each_fill_once(self):
        fills = [fill(i, i) for i in range(4500)]
        got, _ = self.pull(fills)
        self.assertEqual(len(got), 4500)
        self.assertEqual(len({x["tid"] for x in got}), 4500)

    def test_single_short_page(self):
        got, api = self.pull([fill(1, 1), fill(2, 2)])
        self.assertEqual((len(got), api.calls), (2, 1))


if __name__ == "__main__":
    unittest.main()
