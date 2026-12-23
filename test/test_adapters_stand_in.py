import unittest
from decimal import Decimal

from adapters import StandIn
from core import OrderRequest, Side


class Context:
    """Has no `read`, so a stand-in that looks for the sink fails."""

    def __init__(self):
        self.published = {}

    def publish(self, key, value):
        self.published[key] = value


class StandInTest(unittest.TestCase):
    def test_it_offers_orders_only_when_told_to_and_does_nothing_with_them(self):
        order = OrderRequest("order-1", "ABC", Side.BUY, Decimal(1))
        for options, offers in (({}, False), ({"takes_orders": False}, False), ({"takes_orders": True}, True)):
            with self.subTest(options=options):
                adapter, context = StandIn("any", **options), Context()
                self.assertEqual(adapter.name, "any")
                adapter.start(context)
                self.assertEqual(context.published, {"orders": adapter} if offers else {})
                self.assertIsNone(adapter.send(order))
                adapter.stop()


if __name__ == "__main__":
    unittest.main()
