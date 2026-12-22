import unittest
from decimal import Decimal

from execution import Order, OrderError, OrderState

S = OrderState

MOVES = {
    "approve": lambda order: order.approve(),
    "send": lambda order: order.send(),
    "accept": lambda order: order.accept(),
    "fill": lambda order: order.fill(Decimal("4")),
    "reject": lambda order: order.reject("no funds"),
}

# The moves that bring a new order of 10 into each state.
PATHS = {
    S.CREATED: [],
    S.APPROVED: ["approve"],
    S.SENT: ["approve", "send"],
    S.ACCEPTED: ["approve", "send", "accept"],
    S.PARTIALLY_FILLED: ["approve", "send", "fill"],
    S.FILLED: ["approve", "send", "fill", "fill rest"],
    S.REJECTED: ["approve", "send", "fill", "reject"],
}

# Written out again instead of imported, so that a changed table fails here.
ALLOWED = {
    (S.CREATED, "approve"): S.APPROVED,
    (S.CREATED, "reject"): S.REJECTED,
    (S.APPROVED, "send"): S.SENT,
    (S.APPROVED, "reject"): S.REJECTED,
    (S.SENT, "accept"): S.ACCEPTED,
    (S.SENT, "fill"): S.PARTIALLY_FILLED,
    (S.SENT, "reject"): S.REJECTED,
    (S.ACCEPTED, "fill"): S.PARTIALLY_FILLED,
    (S.ACCEPTED, "reject"): S.REJECTED,
    (S.PARTIALLY_FILLED, "fill"): S.PARTIALLY_FILLED,
    (S.PARTIALLY_FILLED, "reject"): S.REJECTED,
}


def order_in(state):
    order = Order("order-7", Decimal("10"))
    for move in PATHS[state]:
        if move == "fill rest":
            order.fill(order.remaining)
        else:
            MOVES[move](order)
    return order


def snapshot(order):
    return order.id, order.quantity, order.state, order.filled, order.remaining, order.rejection_reason


class OrderTests(unittest.TestCase):
    def assert_refused(self, order, move, call):
        before = snapshot(order)
        with self.assertRaises(OrderError) as caught:
            call(order)
        self.assertEqual(snapshot(order), before)
        self.assertIn(f"can't {move} order 'order-7' while it is {order.state.value}:", str(caught.exception))

    def test_every_combination_of_state_and_move(self):
        for state in OrderState:
            for move, call in MOVES.items():
                with self.subTest(state=state, move=move):
                    order = order_in(state)
                    self.assertIs(order.state, state)
                    if (state, move) in ALLOWED:
                        call(order)
                        self.assertIs(order.state, ALLOWED[state, move])
                    else:
                        self.assert_refused(order, move, call)

    def test_filled_and_rejected_orders_accept_no_further_move(self):
        for state in (S.FILLED, S.REJECTED):
            for move, call in MOVES.items():
                with self.subTest(state=state, move=move):
                    self.assert_refused(order_in(state), move, call)

    def test_an_exact_fill_completes_the_order_from_every_state_that_allows_fills(self):
        for state in (S.SENT, S.ACCEPTED, S.PARTIALLY_FILLED):
            with self.subTest(state=state):
                order = order_in(state)
                order.fill(order.remaining)
                self.assertIs(order.state, S.FILLED)
                self.assertEqual((order.filled, order.remaining), (Decimal("10"), Decimal("0")))

    def test_partial_fills_add_up_to_filled(self):
        order = Order("order-7", Decimal("0.3"))
        order.approve()
        order.send()
        for filled, remaining, state in (
            ("0.1", "0.2", S.PARTIALLY_FILLED),
            ("0.2", "0.1", S.PARTIALLY_FILLED),
            ("0.3", "0", S.FILLED),
        ):
            order.fill(Decimal("0.1"))
            self.assertEqual((order.filled, order.remaining), (Decimal(filled), Decimal(remaining)))
            self.assertIs(order.state, state)

    def test_an_invalid_fill_is_refused_and_changes_nothing(self):
        invalid = [Decimal(text) for text in ("0", "-1", "NaN", "sNaN", "Infinity", "-Infinity", "10.01")]
        for state in (S.SENT, S.ACCEPTED, S.PARTIALLY_FILLED):
            for quantity in [*invalid, 1.0]:
                with self.subTest(state=state, quantity=repr(quantity)):
                    self.assert_refused(order_in(state), "fill", lambda order: order.fill(quantity))

    def test_a_fill_above_the_remaining_but_below_the_total_quantity_is_refused(self):
        self.assert_refused(order_in(S.PARTIALLY_FILLED), "fill", lambda order: order.fill(Decimal("6.01")))

    def test_fills_are_never_rounded(self):
        total = Decimal("1E+30")
        order = Order("order-7", total)
        order.approve()
        order.send()
        order.fill(Decimal("1E-10"))
        self.assertLess(order.remaining, total)
        self.assert_refused(order, "fill", lambda order: order.fill(total))
        self.assert_refused(order, "fill", lambda order: order.fill(Decimal("1E-2000")))
        order.fill(order.remaining)
        self.assertIs(order.state, S.FILLED)
        self.assertEqual(order.filled, total)

    def test_a_rejection_keeps_its_reason_and_the_filled_quantity(self):
        order = order_in(S.PARTIALLY_FILLED)
        self.assertIsNone(order.rejection_reason)
        order.reject("market closed")
        self.assertIs(order.state, S.REJECTED)
        self.assertEqual(order.rejection_reason, "market closed")
        self.assertEqual((order.filled, order.remaining), (Decimal("4"), Decimal("6")))

    def test_an_order_needs_a_positive_finite_quantity(self):
        for quantity in (Decimal("0"), Decimal("-1"), Decimal("NaN"), Decimal("Infinity"), 1.0):
            with self.subTest(quantity=repr(quantity)), self.assertRaisesRegex(ValueError, "order-7"):
                Order("order-7", quantity)


if __name__ == "__main__":
    unittest.main()
