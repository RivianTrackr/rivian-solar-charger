import asyncio
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
try:
    import solar_charger as sc
except ImportError:  # a Mac that only shows the menu doesn't have the service's libraries
    sc = None

CAR = {"id": "x", "name": "R2"}


class FakeRivian:
    def __init__(self, state):
        self.state, self.calls = state, 0

    async def subscribe_for_parallax_messages(self, vid, cb, topics):
        self.calls += 1
        if self.state:
            cb({"payload": {"data": {"parallaxMessages": {"rvm": sc.CABLE_TOPIC, "payload": self.state}}}})

        async def stop():
            pass
        return stop


@unittest.skipIf(sc is None, "service libraries not installed")
class CableTest(unittest.TestCase):
    def setUp(self):
        self.decode = sc.parallax.decode_parallax_message
        sc.parallax.decode_parallax_message = lambda rvm, payload: {"connectionState": payload}

    def tearDown(self):
        sc.parallax.decode_parallax_message = self.decode

    def charger(self, state):
        c = sc.Charger.__new__(sc.Charger)
        c.cables, c.cable_stops, c.rivian = {}, {}, FakeRivian(state)
        return c

    def test_disconnected_reads_as_not_connected(self):
        c = self.charger("disconnected")
        self.assertEqual(asyncio.run(c.stream_cable(CAR)), "chrgr_sts_not_connected")

    def test_connected_and_subscribes_once(self):
        c = self.charger("connected")
        for _ in range(2):
            self.assertEqual(asyncio.run(c.stream_cable(CAR)), "stream_connected")
        self.assertEqual(c.rivian.calls, 1)

    def test_old_value_is_read_again(self):
        c = self.charger("disconnected")
        c.cables["x"] = ("connected", time.time() - sc.CABLE_MAX_AGE_S - 1)
        self.assertEqual(asyncio.run(c.stream_cable(CAR)), "chrgr_sts_not_connected")
        self.assertEqual(c.rivian.calls, 1)


if __name__ == "__main__":
    unittest.main()
