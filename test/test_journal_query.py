"""The audit query explains an order from the journal of a run."""

import ast
import contextlib
import io
import re
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from data import DataEngine
from execution import ExecutionEngine, max_quantity
from journal import JournalError, JournalWriter, UnknownOrderError, explain
from kernel import Kernel
from registry import Registry
from test.test_execution import REQUEST, TIME, TRADE, FakeAdapter, request

ROOT = Path(__file__).resolve().parents[1]


def types(explanation):
    return [record.type for record in explanation.records]


class QueryTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.path = Path(folder.name) / "journal"
        with JournalWriter(cls.path) as journal:
            data, execution, adapter = DataEngine(journal), ExecutionEngine([max_quantity(Decimal(10))]), FakeAdapter()

            def order_as_a_plugin(event):  # three orders on the one trade, and one on a fill
                if event.type == "trade":
                    orders = (("plugin", "10"), ("sibling", "1"), ("first", "1"))
                elif event.type == "order_filled" and event.data["order_id"] == "first":
                    orders = (("follow-up", "1"),)
                else:
                    return
                for id, quantity in orders:
                    data.submit("order_requested", "plugin", TIME,
                                {**REQUEST, "order_id": id, "quantity": Decimal(quantity)})

            def during_send(order):
                if order.id == "plugin":
                    adapter.accept(order.id)
                elif order.id == "first":  # sent while the request is delivered, their cause
                    adapter.accept(order.id)
                    adapter.fill(order.id, "f1", Decimal(1))

            adapter.during_send = during_send
            kernel = Kernel(Registry())
            for module in (data, execution, adapter):
                kernel.add(module)
            kernel.start()
            try:
                data.subscribe(order_as_a_plugin)
                execution.place("fake", request("start-up"))  # stays open
                execution.place("fake", request("large", "11"))
                execution.place("nowhere", request("unsent"))
                execution.place("fake", request("unwanted"))
                adapter.report("order_rejected", "unwanted", reason="no funds\nclosed")
                data.submit("trade", "fake", TIME, TRADE)
                data.submit("order_requested", "plugin", TIME, {**REQUEST, "order_id": "plugin"})  # used id
                adapter.fill("sibling", "f1", Decimal(1))
                adapter.fill("plugin", "f1", Decimal(10))  # long after the hand-over
                adapter.report("order_fee", "plugin", fill_id="f1", fee_id="c1",
                               amount=Decimal("0.5"), currency="USD")
                adapter.report("order_fee", "first", fill_id="f1", fee_id="c2",
                               amount=Decimal("0.1"), currency="USD")
                adapter.accept("retried")  # before any request with this id, so it changes nothing
                # An invalid request creates no order, so the next one with its id does.
                for quantity in ("-1", "2"):
                    data.submit("order_requested", "plugin", TIME,
                                {**REQUEST, "order_id": "retried", "quantity": Decimal(quantity)})
            finally:
                kernel.stop()
            cls.head = journal.head

    def explain(self, id):
        return explain(self.path, id, expected=self.head)

    def test_a_plugin_order_is_explained_from_the_trade_to_the_fee(self):
        before = self.path.read_bytes()
        explanation = self.explain("plugin")
        self.assertEqual(types(explanation), [
            "trade", "order_requested", "order_approved", "order_accepted", "order_filled", "order_fee",
        ])
        sequences = [record.sequence for record in explanation.records]
        self.assertEqual(sequences, sorted(sequences))
        trade, asked = explanation.records[:2]
        self.assertEqual((trade.cause, asked.cause, asked.data["quantity"]), (None, trade.sequence, "10"))
        self.assertEqual(trade.time, TIME)
        self.assertGreater(trade.recorded, TIME)
        self.assertEqual({record.data.get("order_id") for record in explanation.records[1:]}, {"plugin"})
        self.assertEqual(self.path.read_bytes(), before)
        with self.assertRaises(TypeError):
            asked.data["quantity"] = "1"
        text = str(explanation).splitlines()
        self.assertEqual(len(text), 7)
        self.assertIn(f"order_requested from 'plugin' (caused by {trade.sequence})", text[2])
        self.assertIn("amount='0.5'", text[6])

    def test_a_refused_order_has_its_reason(self):
        explanation = self.explain("large")
        self.assertEqual(types(explanation), ["order_requested", "order_refused"])
        reason = "refused by a risk check: quantity 11 is above the maximum 10"
        self.assertEqual(explanation.records[1].data["reason"], reason)
        self.assertIn(reason, str(explanation))

    def test_the_chain_of_causes_is_followed_back_to_the_first_event(self):
        records = self.explain("follow-up").records
        self.assertEqual([(record.type, record.data.get("order_id")) for record in records], [
            ("trade", None),
            ("order_requested", "first"),
            ("order_filled", "first"),
            ("order_requested", "follow-up"),
            ("order_approved", "follow-up"),
        ])
        # Each record led to the next, so the approval, acceptance and fee of "first" are left out.
        self.assertEqual([record.cause for record in records], [None, *(record.sequence for record in records[:-1])])
        self.assertEqual(types(self.explain("first")), [
            "trade", "order_requested", "order_approved", "order_accepted", "order_filled", "order_fee",
        ])

    def test_an_order_that_was_not_sent_has_its_reason(self):
        explanation = self.explain("unsent")
        self.assertEqual(types(explanation), ["order_requested", "order_not_sent"])
        self.assertEqual(explanation.records[1].data["reason"], "not sent: no adapter named 'nowhere' takes orders")

    def test_an_order_the_provider_rejected_has_its_reason(self):
        explanation = self.explain("unwanted")
        self.assertEqual(types(explanation), ["order_requested", "order_approved", "order_rejected"])
        self.assertEqual(explanation.records[2].data["reason"], "no funds\nclosed")
        self.assertEqual(len(str(explanation).splitlines()), 4)  # the line end does not look like another record

    def test_an_open_order_of_start_up_code_begins_at_its_request(self):
        explanation = self.explain("start-up")
        self.assertEqual(types(explanation), ["order_requested", "order_approved"])
        self.assertIsNone(explanation.records[0].cause)

    def test_the_request_that_created_the_order_is_shown(self):
        explanation = self.explain("retried")
        self.assertEqual(types(explanation), ["order_requested", "order_approved"])
        self.assertEqual(explanation.records[0].data["quantity"], "2")

    def test_an_unknown_order_id_is_a_clear_error(self):
        with self.assertRaisesRegex(UnknownOrderError, "no request for order 'nothing'"):
            self.explain("nothing")

    def test_a_changed_journal_is_refused(self):
        changed = self.path.with_name("changed")
        changed.write_bytes(self.path.read_bytes().replace(b"above the maximum", b"below the maximum"))
        with self.assertRaises(JournalError):
            explain(changed, "large")

    def test_a_journal_without_the_expected_records_is_refused(self):
        short = self.path.with_name("short")
        short.write_bytes(b"".join(self.path.read_bytes().splitlines(keepends=True)[:-1]))
        with self.assertRaises(JournalError):
            explain(short, "large", expected=self.head)

    def test_a_cut_last_record_is_reported(self):
        cut = self.path.with_name("cut")
        cut.write_bytes(self.path.read_bytes()[:-1])
        explanation = explain(cut, "retried")
        self.assertEqual(explanation.incomplete, self.head.count)
        self.assertEqual(types(explanation), ["order_requested"])  # its decision was cut off
        self.assertIn(f"record {self.head.count} is incomplete", str(explanation))


class PackageTests(unittest.TestCase):
    def test_the_journal_imports_no_engine_or_kernel(self):
        files = list((ROOT / "journal").rglob("*.py"))
        self.assertTrue(files)
        for path in files:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = [node.module] if isinstance(node, ast.ImportFrom) else [n.name for n in node.names]
                    for name in names:
                        self.assertNotIn(name.split(".")[0], ("data", "execution", "kernel"), path)

    def test_the_example_in_the_documentation_runs(self):
        doc = (ROOT / "docs" / "journal.md").read_text(encoding="utf-8")
        blocks = re.findall(r"```python\n(.*?)```", doc, re.DOTALL)
        self.assertEqual(len(blocks), 1)
        with contextlib.redirect_stdout(io.StringIO()):
            exec(compile(blocks[0], "docs/journal.md", "exec"), {})


if __name__ == "__main__":
    unittest.main()
