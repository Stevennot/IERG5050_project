import unittest
from copy import copy
from datetime import datetime
from unittest.mock import Mock, patch

from stateguard.appworld_tools import AppWorldTools, CheckoutFundsDeclined
from stateguard.checkpoint_workflow import PurchaseRun, ShoppingTools, WalletShoppingTools, check_verdict
from stateguard.react import RunBudget, ToolError
from stateguard.scoped_purchase import ScopedPurchase, directly_requests_receipt
from stateguard.simulation_clock import SimulationClock
from stateguard.purchase_stages import PurchaseStages, card_view


class PurchaseChecks(unittest.TestCase):
    def setUp(self):
        self.tools = Mock()
        self.tools.is_write.side_effect = lambda app, api: api == "place_order"
        self.tools.dispatch.return_value = {"cart_items": [{"product_id": 20, "quantity": 1}, {"product_id": 56, "quantity": 2}]}
        self.run_state = PurchaseRun(self.tools, Mock(), "Buy two of product 56", RunBudget(44, 90))
        self.run_state.review = Mock()
        self.request = {"app": "amazon", "api": "place_order", "arguments": {
            "payment_card_id": 1, "address_id": 2, "expected_lines": [{"product_id": 56, "quantity": 2}]}}

    def test_extra_cart_item_blocks_charge_before_forwarding(self):
        with self.assertRaisesRegex(ToolError, "cart differs"):
            self.run_state.dispatch("call_api", self.request)
        self.assertEqual([call.args[1]["api"] for call in self.tools.dispatch.call_args_list], ["show_cart"])
        self.run_state.review.assert_not_called()

    def test_semantic_review_precedes_commit_and_blocks_duplicate_submission(self):
        self.tools.dispatch.side_effect = [
            {"cart_items": [{"product_id": 56, "quantity": 2}]}, {"order_id": 100},
            {"cart_items": [{"product_id": 56, "quantity": 2}]},
        ]
        self.assertEqual(self.run_state.dispatch("call_api", self.request), {"order_id": 100})
        self.assertNotIn("expected_lines", self.tools.dispatch.call_args_list[1].args[1]["arguments"])
        with self.assertRaisesRegex(ToolError, "submitted already"):
            self.run_state.dispatch("call_api", self.request)
        self.run_state.review.assert_called_once()
        self.assertEqual([call.args[1]["api"] for call in self.tools.dispatch.call_args_list], ["show_cart", "place_order", "show_cart"])

    def test_verdict_is_keyed_and_requires_observed_final_state(self):
        conditions = {"C1": "Order correct", "C2": "Restore staging state"}
        evidence = [{"id": i, "write": i == 2, "ok": i != 4} for i in range(1, 5)]
        verdict = {"C2": {"met": True, "reads": [1, 3]}, "C1": {"met": True, "reads": [3]}}
        self.assertTrue(check_verdict(conditions, verdict, evidence))
        self.assertFalse(check_verdict(conditions, {"C1": verdict["C1"]}, evidence))
        for invalid in (1, 2, 4, 5, True):
            with self.subTest(citation=invalid):
                self.assertFalse(check_verdict(conditions, {k: {"met": True, "reads": [invalid]} for k in conditions}, evidence))


class StagedPurchaseTests(unittest.TestCase):
    def setUp(self):
        self.cart = {20: 2}
        self.orders = []
        self.stock = {20: 3, 56: 5}
        self.fail_stage = False
        tools = Mock()
        tools.is_write.side_effect = lambda app, api: not api.startswith("show_")
        tools.dispatch.side_effect = self.dispatch
        self.run = ScopedPurchase(tools, Mock(), "Purchase the requested items", RunBudget(44, 90))
        self.run.review = Mock()
        self.request = {"lines": [{"product_id": 56, "quantity": 2}, {"product_id": 20, "quantity": 1}], "address_id": 7, "payment_card_id": 8}

    def dispatch(self, name, args):
        api, values = args["api"], args["arguments"]
        if api == "show_cart":
            return {"cart_items": [{"product_id": p, "quantity": q} for p, q in self.cart.items()]}
        if api == "show_product":
            return {"inventory_quantity": self.stock[values["product_id"]]}
        if api == "add_product_to_cart":
            if self.fail_stage and values["quantity"] == 1:
                raise ToolError("Failed stage")
            if values["clear_cart_first"]:
                self.cart.clear()
            self.cart[values["product_id"]] = values["quantity"]
            return {}
        if api == "place_order":
            self.orders.append(self.cart.copy())
            self.cart.clear()
            return {"order_id": 1}
        raise AssertionError(api)

    def test_shared_product_kept_at_original_quantity_after_checkout(self):
        self.assertEqual(self.run.purchase(self.request), {"order_id": 1})
        self.assertEqual(self.orders, [{56: 2, 20: 1}])
        self.assertEqual(self.cart, {20: 2})
        with self.assertRaises(ToolError):
            self.run.purchase(self.request)
        self.assertEqual(len(self.orders), 1)

    def test_only_explicit_funds_decline_reopens_same_purchase(self):
        def decline(name, args):
            if args["api"] == "place_order":
                raise CheckoutFundsDeclined("Insufficient funds before order")
            return self.dispatch(name, args)
        self.run.tools.dispatch.side_effect = decline
        with self.assertRaises(CheckoutFundsDeclined):
            self.run.purchase(self.request)
        self.assertEqual(self.cart, {20: 2})
        self.assertEqual(self.orders, [])
        for extra in ({}, {"address_id": 9, "payment_card_id": 9}, {"lines": [self.request["lines"][0]], "payment_card_id": 9}):
            with self.assertRaises(ToolError):
                self.run.purchase({**self.request, **extra})
        self.run.tools.dispatch.side_effect = self.dispatch
        self.assertEqual(self.run.purchase({**self.request, "payment_card_id": 9}), {"order_id": 1})
        self.assertEqual(len(self.orders), 1)
        self.assertEqual(self.run.review.call_count, 2)

    def test_ambiguous_checkout_never_reopens_for_a_different_card(self):
        def timeout(name, args):
            if args["api"] == "place_order":
                raise ToolError("Response lost")
            return self.dispatch(name, args)
        self.run.tools.dispatch.side_effect = timeout
        with self.assertRaisesRegex(ToolError, "Response lost"):
            self.run.purchase(self.request)
        with self.assertRaisesRegex(ToolError, "cannot be repeated"):
            self.run.purchase({**self.request, "payment_card_id": 9})
        self.assertTrue(self.run.restored)

    def test_file_writes_require_cited_user_request_and_this_order(self):
        self.run.order_id = 1
        self.run.tools.catalog = {}
        receipt = {"app": "amazon", "api": "download_order_receipt", "arguments": {"order_id": 1}}
        with patch("stateguard.scoped_purchase.structured", return_value={"sentence": 0}):
            with self.assertRaisesRegex(ToolError, "did not authorize"):
                self.run.dispatch("call_api", receipt)
        self.run.instruction = "Purchase these items and save my receipt."
        self.run.file_authorized = None
        with patch("stateguard.scoped_purchase.structured", return_value={"sentence": 1}):
            with self.assertRaisesRegex(ToolError, "confirmed order"):
                self.run.dispatch("call_api", {**receipt, "arguments": {"order_id": 2}})
            self.run.tools.dispatch.side_effect = None
            self.run.tools.dispatch.return_value = {"file_path": "~/bills/order.txt"}
            self.run.dispatch("call_api", receipt)
        self.assertEqual(self.run.receipt_path, "~/bills/order.txt")

    def test_direct_receipt_instruction_excludes_conditions_prohibitions_and_quoted_payloads(self):
        self.assertTrue(directly_requests_receipt('Order the camera. Save the receipt in "~/work/".'))
        self.assertTrue(directly_requests_receipt("Please archive a copy of the invoice."))
        for request in ("Order the camera.", 'Use the memo "Save the receipt."',
                        "Save the receipt only if my manager agrees.", "Do not download my invoice.",
                        "Save the receipt. Actually, skip that.", "Draft an email. Save the receipt."):
            self.assertFalse(directly_requests_receipt(request))

    def test_wallet_setting_still_obeys_a_narrower_user_funding_restriction(self):
        self.run.tools.catalog = {"supervisor": {"show_payment_cards": {}}}
        self.run.tools.dispatch.side_effect = None
        self.run.tools.dispatch.return_value = [{"profile_ref": "trial", "card_name": "Trial Card"}]
        request = {"app": "amazon", "api": "add_payment_card", "arguments": {"profile_ref": "trial"}}
        self.run.instruction = "Buy the items using only a card already in my Amazon account."
        with self.assertRaisesRegex(ToolError, "confirmed funding refusal"):
            self.run.dispatch("call_api", request)
        self.run.declined_cards.add(8)
        with patch("stateguard.scoped_purchase.structured", return_value={"allowed": False}):
            with self.assertRaisesRegex(ToolError, "funding restriction"):
                self.run.dispatch("call_api", request)
        self.assertFalse(any(e["operation"] == "amazon.add_payment_card" for e in self.run.events))

    def test_funds_decline_must_match_request_status_body_and_operation(self):
        world = Mock()
        world.task.allowed_apps = []
        adapter = AppWorldTools(world, [], RunBudget(5, 10))
        body = '''{"message":"Your payment card doesn't have enough balance to place the order."}'''
        for status, api, response, expected in (
            (422, "place_order", body, CheckoutFundsDeclined), (500, "place_order", body, ToolError),
            (422, "place_order", "{}", ToolError), (422, "subscribe_prime", body, ToolError)
        ):
            world.requester.request.side_effect = Exception(f"Response status code is {status}:\n{response}")
            with self.assertRaises(ToolError) as error:
                adapter._request("amazon", api)
            self.assertIs(type(error.exception), expected)

    def test_confirmation_uses_order_identity_lines_and_checkout(self):
        self.run.purchase(self.request)
        order = {"order_id": 1, "payment_card_id": 8, "address_id": 7,
                 "order_items": [{"product_id": 56, "ordered_quantity": 2}, {"product_id": 20, "ordered_quantity": 1}]}
        self.run.tools.dispatch.side_effect = None
        self.run.tools.dispatch.return_value = order
        self.run.call("amazon", "show_order", {"order_id": 1})
        self.assertEqual(self.run.order_read, self.run.events[-1]["id"])
        for changes in ({"order_id": 2}, {"payment_card_id": 9}, {"address_id": 4},
                        {"order_items": [{"product_id": 56, "ordered_quantity": 1}]}):
            self.run.tools.dispatch.return_value = {**order, **changes}
            self.run.call("amazon", "show_order", {"order_id": 1})
            self.assertIsNone(self.run.order_read)

    def test_only_import_requested_matching_profile_address(self):
        self.run.instruction = "Deliver the order to my work address."
        self.run.tools.catalog = {"supervisor": {"show_addresses": {}}}
        address = dict(name="Work", street_address="1 Trial St", city="Town",
                       state="CA", country="US", zip_code=12345)
        call = {"app": "amazon", "api": "add_address", "arguments": address}
        self.run.tools.dispatch.side_effect = [[address], [], {"address_id": 4}]
        self.assertEqual(self.run.dispatch("call_api", call), {"address_id": 4})
        self.assertEqual([e["operation"] for e in self.run.events], [
            "supervisor.show_addresses", "amazon.show_addresses", "amazon.add_address"])
        self.run.tools.dispatch.side_effect = [[address], [{**address, "address_id": 4}]]
        self.assertEqual(self.run.dispatch("call_api", call), {"address_id": 4})
        for fields in ({"city": "Elsewhere"}, {"name": "Home"}):
            self.run.tools.dispatch.side_effect = [[address]]
            with self.assertRaises(ToolError):
                self.run.dispatch("call_api", {**call, "arguments": {**address, **fields}})
        self.assertEqual(sum(e["operation"] == "amazon.add_address" for e in self.run.events), 1)

    def test_partial_staging_failure_restores_before_checkout(self):
        self.fail_stage = True
        with self.assertRaisesRegex(ToolError, "Failed stage"):
            self.run.purchase(self.request)
        self.assertEqual(self.cart, {20: 2})
        self.assertEqual(self.orders, [])

    def test_review_sees_staged_cart_and_veto_restores_original(self):
        def veto(operation, effect):
            self.assertEqual(operation, "amazon.place_order")
            self.assertEqual(self.cart, {56: 2, 20: 1})
            self.assertEqual(self.run.events[effect["cart_read_id"] - 1]["operation"], "amazon.show_cart")
            raise ToolError("Checkout veto")
        self.run.review = veto
        with self.assertRaisesRegex(ToolError, "Checkout veto"):
            self.run.purchase(self.request)
        self.assertEqual(self.cart, {20: 2})
        self.assertEqual(self.orders, [])

    def test_overlap_requires_stock_for_both_purchase_and_restoration(self):
        self.stock[20] = 2
        with self.assertRaisesRegex(ToolError, "insufficient stock"):
            self.run.purchase(self.request)
        self.assertEqual(self.cart, {20: 2})
        self.assertEqual(self.orders, [])
        self.assertFalse(any(e["write"] for e in self.run.events))


class SimulationClockTests(unittest.TestCase):
    def test_seller_maximum_compares_sellers_within_the_selected_product_category(self):
        run = PurchaseStages(Mock(), Mock(), "Order a hat from its highest-rated seller", RunBudget(44, 90))
        products = [{"product_id": 22, "seller_id": 5, "product_type": "hat"}]
        self.assertEqual(run.selection_evidence(products), {})
        run.events.append({"id": 1, "operation": "amazon.show_seller", "ok": True})
        run.tools.dispatch.side_effect = [[{"seller_id": 5}] * 20, [{"seller_id": 6}, {"seller_id": 7}],
                                          {"seller_id": 5, "rating": 4.4}, {"seller_id": 6, "rating": 4.8},
                                          {"seller_id": 7, "rating": 4.8}]
        comparison = run.selection_evidence(products)["seller_comparisons_by_product_category"]["hat"]
        self.assertEqual(comparison["highest_rated_seller_ids"], [6, 7])
        self.assertEqual(comparison["public_read_ids"], [2, 3, 4, 5, 6])
        self.assertEqual(run.events[2]["selector"], {"product_type": "hat", "page_limit": 20, "page_index": 1})

    def test_wallet_returns_only_opaque_references_and_requires_explicit_decline_to_link(self):
        world = Mock()
        world.task.allowed_apps = ["amazon", "supervisor"]
        world.task.api_docs = {"amazon": {"add_payment_card": {}, "show_payment_cards": {}},
                               "supervisor": {"show_addresses": {}, "show_payment_cards": {}}}
        adapter = WalletShoppingTools(world, ["amazon"], RunBudget(10, 30))
        raw = {"card_name": "Test", "owner_name": "Fixture", "card_number": "1234567800001122",
               "expiry_year": 2030, "expiry_month": 3, "cvv_number": "000"}
        with patch.object(ShoppingTools, "dispatch", return_value=[raw]) as dispatch:
            read = {"app": "supervisor", "api": "show_payment_cards", "arguments": {}}
            card, = adapter.dispatch("call_api", read)
            self.assertEqual(card["last_four_digits"], "1122")
            self.assertNotIn("card_number", card)
            self.assertNotIn("cvv_number", card)
            self.assertEqual(adapter.dispatch("call_api", read)[0]["profile_ref"], card["profile_ref"])
            link = {"app": "amazon", "api": "add_payment_card", "arguments": {"profile_ref": card["profile_ref"]}}
            with self.assertRaisesRegex(ToolError, "explicit checkout funds decline"):
                adapter.dispatch("call_api", link)
            adapter.events.append({"funding_rejection": "amazon_insufficient_funds"})
            with self.assertRaisesRegex(ToolError, "Unknown wallet reference"):
                adapter.dispatch("call_api", {**link, "arguments": {"profile_ref": "unknown"}})
            dispatch.return_value = {"payment_card_id": 2}
            self.assertEqual(adapter.dispatch("call_api", link), {"payment_card_id": 2})
            self.assertEqual(dispatch.call_args.args[1]["arguments"], raw)

    def test_card_valid_through_expiration_month_and_sensitive_fields_omitted(self):
        card = {"expiry_year": 2024, "expiry_month": 2, "card_number": "00001111", "cvv_number": "000"}
        view = card_view(card, datetime(2024, 2, 29))
        self.assertTrue(view["unexpired_at_task_time"])
        self.assertEqual(view["last_four_digits"], "1111")
        self.assertNotIn("card_number", view)
        self.assertNotIn("cvv_number", view)
        self.assertFalse(card_view(card, datetime(2024, 3, 1))["unexpired_at_task_time"])

    def test_executor_and_separate_review_receive_the_same_date(self):
        class Recorder:
            def __call__(self, messages, tools):
                self.messages = messages

        clock = SimulationClock(Recorder(), "2023-05-18T12:00:00")
        execution = [{"role": "system", "content": "Execute."}]
        clock(execution, [])
        clock(execution, [])
        self.assertEqual(execution[0]["content"].count("2023-05-18"), 1)
        review = copy(clock)
        audit = [{"role": "system", "content": "Verify."}]
        review(audit, [])
        self.assertIn("2023-05-18", audit[0]["content"])
        self.assertIs(review.model.messages, audit)
        self.assertIs(clock.model.messages, execution)
