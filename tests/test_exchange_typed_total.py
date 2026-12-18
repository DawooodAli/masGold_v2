"""Exchange: the cashier types what is PAID (من العميل / للعميل) instead of a making per gram
(owner 2026-12-18). The typed amount is the authoritative final amount (no EGP-5 rounding); the replacement
making is derived from it: making = typed − gold + returned making refund, spread over the replacement pieces.

Owner-scenario store (tests.test_exchange_review_fixes): 24K SHOP_SELL 7,003 / SHOP_BUY 6,979. Returned ring: 21K
5.000 g (4.375 pure), original invoice making 1,100 inside the refund window."""
from decimal import Decimal as D
import unittest

from services.exchange_service import ExchangeDraft, ExchangeError, ReplacementInput
from tests import test_exchange_service as fx
from tests.test_exchange_review_fixes import OWNER_PRICES, owner_store


def typed(replacement, amount, direction=None, payments=(), account=None, returned=("9",)):
    replacements = replacement if isinstance(replacement, (list, tuple)) else (replacement,)
    return ExchangeDraft("500", tuple(returned), tuple(ReplacementInput(r) for r in replacements), tuple(payments),
                         account, total_mode=True, final_amount=amount, final_direction=direction)


class TypedTotalTests(fx.ExchangeTestCase):
    def setUp(self):
        super().setUp()
        owner_store(self.store)
        self.service = self.make_service(fx.Prices(prices=OWNER_PRICES))

    def values(self, preview, *keys):
        return tuple(preview[k] for k in keys)

    @staticmethod
    def problems(preview):
        """Blocking problem codes other than the plain «nothing settled yet» (no money was typed in these previews)."""
        return [p["code"] for p in preview["blocking_problems"] if p["code"] != "SETTLEMENT_REQUIRED"]

    def test_the_typed_amount_is_the_final_amount_and_the_making_is_derived(self):
        # 10 g 24K − 4.375 pure = +5.625 pure × 7,003 = 39,391.88; refund 1,100.
        # making = 41,290 − 39,391.88 + 1,100 = 2,998.12 (299.81 per gram).
        p = self.service.preview(typed("402", "41290"))
        self.assertEqual(self.values(p, "complete", "signed_amount", "direction", "raw_amount", "rounding_adjustment",
                                     "making_charge", "making_refund", "making_difference"),
                         (True, "41290.00", "CUSTOMER_OWES", "41290.00", "0.00", "2998.12", "1100.00", "1898.12"))
        self.assertEqual(self.problems(p), [])
        self.assertEqual((p["total_mode"], p["final_direction"], p["replacements"][0]["making_per_gram"]),
                         (True, "CUSTOMER_OWES", "299.81"))

    def test_the_typed_amount_is_rounded_once_to_five_like_every_customer_amount(self):
        # The screen shows money in multiples of 5: 41,292 is the final 41,290 and the making follows the FINAL amount.
        p = self.service.preview(typed("402", "41292"))
        self.assertEqual(self.values(p, "signed_amount", "rounding_adjustment", "making_charge"),
                         ("41290.00", "0.00", "2998.12"))
        self.assertEqual(self.service.preview(typed("402", "41292.50"))["signed_amount"], "41295.00")

    def test_the_direction_follows_the_gold_unless_the_cashier_chooses(self):
        # 403 is 4.5 g 18K: less pure gold than the returned ring → the shop owes by default.
        p = self.service.preview(typed("403", "8000"))
        self.assertEqual(self.values(p, "complete", "signed_amount", "direction", "final_direction", "making_charge"),
                         (True, "-8000.00", "SHOP_OWES", "SHOP_OWES", "79.00"))
        # Gold −6,979, refund 1,100 → the most the shop can pay out is 8,079; a customer-pays answer is allowed too.
        self.assertEqual(self.service.preview(typed("403", "100", "CUSTOMER_OWES"))["signed_amount"], "100.00")

    def test_below_the_gold_minus_the_refund_the_exchange_stays_incomplete(self):
        p = self.service.preview(typed("402", "38000"))
        self.assertEqual(self.values(p, "complete", "signed_amount", "direction_text"),
                         (False, None, "الحساب غير مكتمل"))
        (problem,) = p["blocking_problems"]
        self.assertEqual(problem["code"], "AMOUNT_BELOW_MINIMUM")
        self.assertIn("38,295.00", problem["message"])         # the exact floor 38,291.88, as the nearest amount he can type
        # The nearest allowed amount leaves only the few pounds of rounding as making.
        at_minimum = self.service.preview(typed("402", "38295"))
        self.assertEqual(self.values(at_minimum, "complete", "making_charge"), (True, "3.12"))
        self.assertEqual(self.problems(at_minimum), [])
        self.assertRefused("AMOUNT_BELOW_MINIMUM", typed("402", "38000", payments=(fx.cash("38000.00"),)))

    def test_too_much_for_the_shop_to_pay_is_refused_the_same_way(self):
        p = self.service.preview(typed("403", "8080"))              # −8,080 < −8,079
        self.assertEqual(p["blocking_problems"][0]["code"], "AMOUNT_BELOW_MINIMUM")
        self.assertIn("8,075.00", p["blocking_problems"][0]["message"])      # the exact limit 8,079 → 8,075 he can type

    def test_nothing_typed_is_incomplete_and_cannot_be_saved(self):
        for amount in ("", None):
            with self.subTest(amount):
                p = self.service.preview(typed("402", amount))
                self.assertEqual((p["complete"], p["signed_amount"], p["making_missing"]), (False, None, True))
                self.assertEqual(p["blocking_problems"][0]["code"], "FINAL_AMOUNT_REQUIRED")
                self.assertEqual(p["gold_amount"], "39391.88")                  # the gold part is still shown
        self.assertRefused("FINAL_AMOUNT_REQUIRED", typed("402", "", payments=(fx.cash("1.00"),)))

    def test_zero_is_a_real_answer_and_means_no_difference(self):
        # Same weight, same karat: gold 0; typing 0 means the making difference nets to zero (making = refund).
        p = self.service.preview(typed("401", "0"))
        self.assertEqual(self.values(p, "complete", "signed_amount", "direction", "making_charge", "making_refund"),
                         (True, "0.00", "NONE", "1100.00", "1100.00"))
        self.assertEqual(self.values(self.service.preview(typed("401", "0", "SHOP_OWES")), "signed_amount", "direction"),
                         ("0.00", "NONE"))                                       # never "-0.00"

    def test_a_malformed_amount_is_refused(self):
        for text in ("abc", "12.345", "-5"):
            with self.subTest(text), self.assertRaises(ExchangeError) as context:
                self.service.preview(typed("402", text))
            self.assertEqual(context.exception.code, "AMOUNT_INVALID")
        with self.assertRaises(ExchangeError) as context:
            self.service.preview(typed("402", "100", "SIDEWAYS"))
        self.assertEqual(context.exception.code, "DIRECTION_INVALID")

    def test_the_derived_making_is_spread_over_the_pieces_and_adds_up_exactly(self):
        # 401 (5 g 21K) + 402 (10 g 24K): +10.000 pure × 7,003 = 70,030; refund 1,100.
        # typed 70,000 → making 1,070.00 over 5 g and 10 g: 356.66 + 713.34, never a cent more or less.
        p = self.service.preview(typed(["401", "402"], "70000"))
        self.assertEqual(self.values(p, "complete", "gold_amount", "making_charge", "signed_amount"),
                         (True, "70030.00", "1070.00", "70000.00"))
        self.assertEqual([r["making_per_gram"] for r in p["replacements"]], ["71.33", "71.33"])
        self.finalize(typed(["401", "402"], "70000", payments=(fx.cash("70000.00"),)))
        stored = self.store.lifecycle[0]["calculation"]
        self.assertEqual((stored["making_charge"], stored["signed_amount"], stored["rounding_adjustment"]),
                         (D("1070.00"), D("70000.00"), D("0.00")))

    def test_finalize_stores_the_typed_amount_and_the_derived_making(self):
        self.finalize(typed("402", "41290", payments=(fx.cash("41290.00"),)))
        stored = self.store.lifecycle[0]["calculation"]
        self.assertEqual((stored["signed_amount"], stored["rounding_adjustment"], stored["making_charge"],
                          stored["making_refund"]), (D("41290.00"), D("0.00"), D("2998.12"), D("1100.00")))
        replacement = next(l for l in self.store.lifecycle_lines if l["role"] == "REPLACEMENT")
        self.assertEqual(replacement["making_per_gram"], D("299.81"))
        self.assertEqual(self.store.cash_movements[0]["delta"], D("41290.00"))

    def test_the_money_settlement_still_follows_the_typed_amount(self):
        self.assertRefused("AMOUNT_MISMATCH", typed("402", "41290", payments=(fx.cash("41291.00"),)))
        self.assertEqual(self.service.preview(typed("402", "41290", payments=(fx.cash("41290.00"),)))
                         ["blocking_problems"], [])

    def test_without_total_mode_the_per_gram_making_still_works(self):
        d = ExchangeDraft("500", ("9",), (ReplacementInput("402", "300"),))
        p = self.service.preview(d)
        self.assertEqual((p["total_mode"], p["making_charge"], p["signed_amount"]), (False, "3000.00", "41290.00"))


class TypedTotalReviewTests(fx.ExchangeTestCase):
    """The category making limit (manager review) is judged on the DERIVED per-gram making."""

    def test_a_low_derived_making_opens_the_review_but_does_not_block(self):
        # 301: 12 g 21K (category limit 150/g). +2 g × 6,232 = 12,464; refund 1,500.
        low = self.service.preview(typed("301", "12000", returned=("1",)))        # making 1,036 → 86.33 / g
        self.assertEqual((low["complete"], low["making_review_required"]), (True, True))
        high = self.service.preview(typed("301", "14000", returned=("1",)))       # making 3,036 → 253 / g
        self.assertEqual((high["complete"], high["making_review_required"]), (True, False))
        self.finalize(typed("301", "12000", payments=(fx.cash("12000.00"),), returned=("1",)))
        (review,) = self.store.reviews
        self.assertEqual(review["review_type"], "MAKING_PRICE")


if __name__ == "__main__":
    unittest.main()
