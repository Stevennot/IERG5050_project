from unittest import TestCase
from unittest.mock import Mock

from stateguard.checklist_purchase import ChecklistPurchase, compact_read
from stateguard.checklist_ledger import LedgerPurchase, numbered_lines, reconcile
from stateguard.react import RunBudget, ToolError


class ChecklistOffers(TestCase):
    def setUp(self):
        self.tools = Mock()
        self.tools.is_write.return_value = False
        self.purchase = ChecklistPurchase(self.tools, Mock(), "Buy outstanding items.", RunBudget(44, 90))

    def product(self, i, rating, stock):
        return {"product_id": i, "name": f"Item {i}", "product_type": "tent", "rating": rating,
                "inventory_quantity": stock, "price": 30}

    def test_max_rating_requires_stock_for_entire_line(self):
        self.tools.dispatch.return_value = [self.product(1, 5, 1), self.product(2, 4.8, 2), self.product(3, 4.5, 4)]
        answer = self.purchase.best_offer({"product_type": "tent", "quantity": 2})
        self.assertEqual(answer["product"]["product_id"], 2)
        args = self.tools.dispatch.call_args.args[1]["arguments"]
        self.assertEqual((args["product_type"], args["sort_by"]), ("tent", "-rating"))

    def test_go_to_next_page_before_declaring_no_stock(self):
        self.tools.dispatch.side_effect = [[self.product(i, 5, 0) for i in range(20)], [self.product(25, 4.5, 9)]]
        offer = self.purchase.best_offer({"product_type": "tent", "quantity": 2})
        self.assertEqual(offer["product"]["product_id"], 25)
        self.assertEqual(self.tools.dispatch.call_args.args[1]["arguments"]["page_index"], 1)

    def test_insufficient_stock_does_not_stage_purchase(self):
        self.tools.dispatch.return_value = [self.product(1, 5, 1)]
        with self.assertRaisesRegex(ToolError, "No single offer"):
            self.purchase.best_offer({"product_type": "tent", "quantity": 3})
        self.assertTrue(all(not e["write"] for e in self.purchase.events))

    def test_thread_preserves_distinct_replies_and_their_source_ids(self):
        thread = {"email_thread_id": 11, "emails": [
            {"body": body, "subject": "Packing", "email_id": i, "sender": {"name": "J"}, "attachments": []}
            for i, body in enumerate(("I can bring the tents.", "Correction: just one."), 1)]}
        rows = compact_read("gmail", "show_thread", thread)["emails"]
        self.assertEqual([(r["email_id"], r["body"]) for r in rows], [(1, "I can bring the tents."), (2, "Correction: just one.")])


class ChecklistAllocation(TestCase):
    def test_discussion_needs_a_numbered_list_and_a_reply(self):
        run = LedgerPurchase(Mock(), Mock(), "", RunBudget(44, 90))
        run.call = Mock(side_effect=[
            {"email_thread_id": 1, "emails": [{"sender": "A", "body": "Photos from last year"}, {"sender": "B", "body": "Thanks"}]},
            {"email_thread_id": 2, "emails": [{"sender": "A", "body": "- 2 lanterns"}, {"sender": "B", "body": "I can bring them"}]},
        ])
        matches = [{"email_thread_id": i, "email_ids": ids} for i,ids in [(1,[3,4]), (2,[5,6]), (3,[7])]]
        self.assertEqual(set(run.source_candidates(matches)), {2})
        self.assertEqual(run.call.call_count, 2)

    def test_limited_commitment_and_whole_line_have_distinct_effects(self):
        lines = numbered_lines("Trip\n- 3 quantity of lantern\n- 2 cooler")
        emails = [{"sender": "Organizer", "email_id": 4, "body": ""},
                  {"sender": "Participant", "email_id": 5, "body": "I'll bring one lantern and the cooler."}]
        pledges = [{"item": "lantern", "email_id": 5, "scope": "units", "units": 1},
                   {"item": "cooler", "email_id": 5, "scope": "line", "units": 0}]
        self.assertEqual(reconcile(lines, emails, pledges), {"lantern": 2})

    def test_unsupported_source_or_duplicate_cannot_double_count(self):
        emails = [{"sender": "Owner", "email_id": 1, "body": ""},
                  {"sender": "Friend", "email_id": 2, "body": "One lantern."}]
        pledge = {"item": "lantern", "email_id": 2, "scope": "units", "units": 1}
        for invalid in ([pledge, pledge], [{**pledge, "email_id": 9}], [{**pledge, "item": "tent"}]):
            with self.assertRaises(ToolError):
                reconcile({"lantern": 3, "tent": 1}, emails, invalid)

    def test_mixed_unparseable_list_cannot_produce_partial_order(self):
        with self.assertRaises(ToolError):
            numbered_lines("- 3 quantity of lantern\n- an unknown number of tents")
