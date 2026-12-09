import unittest
from datetime import datetime
from unittest.mock import Mock, patch

from stateguard.cart_allocation import directly_requests_allocation, partition_quantities, workflow
from stateguard.purchase_stages import CategoryPurchase
from stateguard.react import RunBudget, ToolError


class AllocationChecks(unittest.TestCase):
    def setUp(self):
        self.tools = Mock()
        self.tools.world.task.datetime = datetime(2024, 1, 1)
        self.tools.is_write.side_effect = lambda app, api: api in {"move_product_from_cart_to_wish_list", "place_order"}
        self.tools.dispatch.side_effect = self.dispatch
        self.cart = {1: 1, 2: 2}
        self.wish = {2: 3, 4: 1}
        self.charges = 0
        self.ignore_move = False
        self.lose_reply = False

    @staticmethod
    def lines(items):
        return [{"product_id": i, "quantity": n} for i, n in items.items()]

    def dispatch(self, name, action):
        api, args = action["api"], action["arguments"]
        if api == "show_cart":
            return {"cart_items": self.lines(self.cart)}
        if api == "show_wish_list":
            return self.lines(self.wish)
        if api == "show_product":
            i = args["product_id"]
            return {"product_id": i, "product_type": "lamp", "name": str(i), "price": i, "inventory_quantity": 5}
        if api == "show_payment_cards":
            return [{"payment_card_id": 8, "card_name": "One", "expiry_year": 2030, "expiry_month": 1}]
        if api == "show_addresses":
            return [{"address_id": 9, "name": "Home"}]
        if api == "move_product_from_cart_to_wish_list":
            if not self.ignore_move:
                i = args["product_id"]
                self.wish[i] = self.wish.get(i, 0) + self.cart.pop(i)
            return {}
        if api == "place_order":
            self.charges += 1
            self.cart.clear()
            if self.lose_reply:
                raise ToolError("Service disconnected.")
            return {"order_id": 7}
        if api == "show_order":
            return {"order_id": 7, "payment_card_id": 8, "address_id": 9,
                    "order_items": [{"product_id": 1, "ordered_quantity": 1}]}
        raise AssertionError(api)

    def execute(self):
        proposal = {"buy": self.lines({1: 1}), "address_id": 9, "payment_card_id": 8}
        with patch("stateguard.cart_allocation.structured", side_effect=[{"supported": True}, proposal, {"approved": True}]):
            claim, _ = workflow(Mock(), self.tools, "Buy the cheapest and move the rest to my wish list.", RunBudget(44, 90))
        return claim

    def test_preserves_preexisting_wishlist_and_verifies_order(self):
        self.assertTrue(self.execute().success)
        self.assertEqual((self.cart, self.wish, self.charges), ({}, {2: 5, 4: 1}, 1))

    def test_acknowledged_but_missing_move_stops_before_charge(self):
        self.ignore_move = True
        self.assertFalse(self.execute().success)
        self.assertEqual(self.charges, 0)

    def test_ambiguous_charge_is_reported_and_never_resubmitted(self):
        self.lose_reply = True
        claim = self.execute()
        self.assertFalse(claim.success)
        self.assertIn("uncertain", claim.summary)
        self.assertEqual(self.charges, 1)

    def test_out_of_scope_or_excess_units(self):
        with patch("stateguard.cart_allocation.structured", return_value={"supported": False}):
            self.assertIsNone(workflow(Mock(), self.tools, "Only describe my options.", RunBudget(44, 90)))
        self.tools.dispatch.assert_not_called()
        with self.assertRaises(ToolError):
            partition_quantities({1: 2}, {1: 3}, {})

    def test_explicit_and_qualified_allocations(self):
        self.assertTrue(directly_requests_allocation("Please purchase the blue items from my basket and save the remaining products to my wishlist."))
        self.assertTrue(directly_requests_allocation("I have some items in my cart. For every category, buy the cheapest and move the rest to my wish list."))
        for request in ("If the total is low, buy the lamp in my cart and move the rest to my wishlist.",
                        "Do not buy anything in my cart and move the rest to my wishlist.",
                        "Quote: buy the lamp in my cart and move the rest to my wishlist.",
                        "Buy the lamp in my cart and move the rest to my wishlist using a gift card."):
            self.assertFalse(directly_requests_allocation(request))

    def test_category_uses_classification_and_rejects_missing_lines(self):
        run = CategoryPurchase(self.tools, Mock(), "Buy all lamps in my cart.", RunBudget(44, 90))
        with patch("stateguard.purchase_stages.structured", return_value={"category": "lamp"}) as resolve:
            self.assertEqual(run.selection(), self.lines(self.cart))
            with self.assertRaisesRegex(ToolError, "all catalog-matched"):
                run.purchase({"lines": self.lines({1: 1})})
            self.assertEqual(resolve.call_count, 1)
            self.cart = {1: 2}
            self.assertEqual(run.selection(), self.lines(self.cart))
            self.assertEqual(resolve.call_count, 2)
        self.assertEqual(self.charges, 0)
