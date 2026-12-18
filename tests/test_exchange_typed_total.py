"""Exchange without a making per gram (owner 2026-12-18): the cashier enters only the money really paid in the
settlement bar and who pays. Nothing entered → gold − refund (making 0, EGP-5). Money at or above gold − refund is
the final amount and the replacement making is DERIVED from it; a customer paying less is accepted (the rest is
waived, a warning); only an impossible answer is refused.

Owner-scenario store (tests.test_exchange_review_fixes): 24K SHOP_SELL 7,003 / SHOP_BUY 6,979. Returned ring: 21K
5.000 g (4.375 pure), original invoice making 1,100 inside the refund window."""
from decimal import Decimal as D
import unittest

from services.exchange_service import ExchangeDraft, ExchangeError, ReplacementInput
from tests import test_exchange_service as fx
from tests.test_exchange_review_fixes import OWNER_PRICES, owner_store


def entered(replacement, pay=None, direction=None, account=None, returned=("9",)):
    replacements = replacement if isinstance(replacement, (list, tuple)) else (replacement,)
    payments = () if pay is None else (fx.cash(pay),)
    return ExchangeDraft("500", tuple(returned), tuple(ReplacementInput(r) for r in replacements), payments,
                         account, total_mode=True, final_direction=direction)


class TotalModeTests(fx.ExchangeTestCase):
    def setUp(self):
        super().setUp()
        owner_store(self.store)
        self.service = self.make_service(fx.Prices(prices=OWNER_PRICES))

    def values(self, preview, *keys):
        return tuple(preview[k] for k in keys)

    @staticmethod
    def problems(preview):
        return [p["code"] for p in preview["blocking_problems"]]

    def test_nothing_entered_is_gold_minus_refund_with_no_making(self):
        # 10 g 24K − 4.375 pure = +5.625 pure × 7,003 = 39,391.88; refund 1,100 → 38,291.88 → 38,290 (EGP 5).
        p = self.service.preview(entered("402"))
        self.assertEqual(self.values(p, "complete", "signed_amount", "direction", "making_charge", "making_refund",
                                     "raw_amount", "rounding_adjustment", "total_mode", "suggested_direction"),
                         (True, "38290.00", "CUSTOMER_OWES", "0.00", "1100.00", "38291.88", "-1.88", True,
                          "CUSTOMER_OWES"))
        self.assertEqual(self.problems(p), ["SETTLEMENT_REQUIRED"])          # something must still be settled
        self.assertEqual(p["replacements"][0]["making_per_gram"], "0.00")

    def test_paying_exactly_the_difference_saves_with_no_making(self):
        self.finalize(entered("402", "38290.00"))
        stored = self.store.lifecycle[0]["calculation"]
        self.assertEqual((stored["signed_amount"], stored["making_charge"], stored["rounding_adjustment"]),
                         (D("38290.00"), D("0.00"), D("-1.88")))

    def test_more_than_the_difference_is_accepted_and_the_excess_is_the_derived_making(self):
        # 41,290 − 39,391.88 + 1,100 = 2,998.12 making (299.81 per gram); the amount is the final amount.
        p = self.service.preview(entered("402", "41290.00"))
        self.assertEqual(self.values(p, "complete", "signed_amount", "direction", "making_charge", "making_difference",
                                     "raw_amount", "rounding_adjustment"),
                         (True, "41290.00", "CUSTOMER_OWES", "2998.12", "1898.12", "41290.00", "0.00"))
        self.assertEqual((self.problems(p), p["replacements"][0]["making_per_gram"]), ([], "299.81"))
        self.finalize(entered("402", "41290.00"))
        stored = self.store.lifecycle[0]["calculation"]
        self.assertEqual((stored["signed_amount"], stored["making_charge"], stored["rounding_adjustment"]),
                         (D("41290.00"), D("2998.12"), D("0.00")))
        replacement = next(l for l in self.store.lifecycle_lines if l["role"] == "REPLACEMENT")
        self.assertEqual(replacement["making_per_gram"], D("299.81"))
        self.assertEqual(self.store.cash_movements[0]["delta"], D("41290.00"))

    def test_an_amount_that_is_not_a_multiple_of_five_is_taken_as_it_is(self):
        p = self.service.preview(entered("402", "41292.50"))
        self.assertEqual(self.values(p, "signed_amount", "rounding_adjustment", "making_charge"),
                         ("41292.50", "0.00", "3000.62"))
        self.assertEqual(self.problems(p), [])

    def test_less_than_the_difference_is_accepted_and_the_rest_is_recorded_as_waived(self):
        p = self.service.preview(entered("402", "30000.00"))
        self.assertEqual(self.values(p, "complete", "signed_amount", "making_charge", "waived_amount"),
                         (True, "38290.00", "0.00", "8290.00"))
        self.assertEqual(self.problems(p), [])
        self.finalize(entered("402", "30000.00"))
        self.assertEqual(self.store.lifecycle[0]["waived_amount"], D("8290.00"))
        self.assertEqual(self.store.cash_movements[0]["delta"], D("30000.00"))

    def test_money_in_the_customer_account_counts_like_money(self):
        p = self.service.preview(entered("402", "36000.00", account="5000.00"))
        self.assertEqual(self.values(p, "signed_amount", "making_charge", "account_signed"),
                         ("41000.00", "2708.12", "5000.00"))
        self.assertEqual(self.problems(p), [])

    def test_the_shop_side_follows_gold_minus_refund_by_default(self):
        # 403 (4.5 g 18K): −6,979 gold, refund 1,100 → −8,079 → −8,080 للعميل.
        p = self.service.preview(entered("403"))
        self.assertEqual(self.values(p, "signed_amount", "direction", "suggested_direction", "making_charge"),
                         ("-8080.00", "SHOP_OWES", "SHOP_OWES", "0.00"))
        # The shop pays less than that: the customer is charged the making (−6,000 = −6,979 + 2,079 − 1,100).
        p = self.service.preview(entered("403", "6000.00"))
        self.assertEqual(self.values(p, "signed_amount", "direction", "making_charge"),
                         ("-6000.00", "SHOP_OWES", "2079.00"))
        self.assertEqual(self.problems(p), [])

    def test_the_shop_paying_more_than_the_gold_value_minus_the_refund_is_accepted_and_reviewed(self):
        # 403: −6,979 gold, 1,100 refund → the shop owes 8,079. Paying 9,000 is accepted; the 921 above is an excess.
        p = self.service.preview(entered("403", "9000.00"))
        self.assertEqual(self.values(p, "complete", "signed_amount", "direction", "making_charge", "making_refund",
                                     "excess_paid", "making_difference", "excess_review_required"),
                         (True, "-9000.00", "SHOP_OWES", "0.00", "1100.00", "921.00", "-1100.00", True))
        self.assertEqual(self.problems(p), [])
        self.assertEqual(p["gold_amount"], "6979.00")
        self.assertIn("921.00", p["excess_paid_text"])
        self.finalize(entered("403", "9000.00"))
        stored = self.store.lifecycle[0]["calculation"]
        # The 031 CHECK has no negative making: the excess is recorded with the refund (7 + 1,100 + 921 = 2,021 → −6,979 − 2,021).
        self.assertEqual((stored["signed_amount"], stored["making_charge"], stored["making_refund"],
                          stored["rounding_adjustment"]), (D("-9000.00"), D("0.00"), D("2021.00"), D("0.00")))
        self.assertEqual(self.store.cash_movements[0]["delta"], D("-9000.00"))
        (review,) = [r for r in self.store.reviews if r["review_type"] == "CASH_SETTLEMENT"]
        self.assertEqual(review["details"]["adjustment_signed"], D("-921.00"))
        self.assertIn("EX000001", review["summary"])

    def test_a_shop_payment_within_the_egp5_rounding_is_not_an_excess(self):
        # 403 with no refund window: −6,979 → the rounded amount is 6,980 and paying exactly that is not an excess.
        self.store.invoices["500"]["finalized_at"] = fx.NOW - fx.timedelta(days=30)
        p = self.service.preview(entered("403", "6980.00"))
        self.assertEqual(self.values(p, "complete", "signed_amount", "excess_paid", "rounding_adjustment"),
                         (True, "-6980.00", "0.00", "-1.00"))
        self.assertEqual(self.problems(p), [])
        p = self.service.preview(entered("403", "6985.00"))                      # beyond the rounding: an excess
        self.assertEqual(self.values(p, "excess_paid", "excess_review_required"), ("6.00", True))

    def test_the_shop_paying_out_where_the_customer_owes_is_accepted_and_reviewed(self):
        p = self.service.preview(entered("402", "100.00", "SHOP_OWES"))
        self.assertEqual((p["complete"], p["signed_amount"], p["excess_review_required"]), (True, "-100.00", True))
        self.assertEqual(self.problems(p), [])
        self.finalize(entered("402", "100.00", "SHOP_OWES"))
        self.assertEqual(len([r for r in self.store.reviews if r["review_type"] == "CASH_SETTLEMENT"]), 1)

    def test_the_customer_may_pay_where_the_shop_would_owe(self):
        # 401 is the same weight and karat: gold 0, refund 1,100 → the shop would owe 1,100; the customer pays 100
        # instead (direction chosen): replacement making = 100 + 1,100 = 1,200.
        p = self.service.preview(entered("401", "100.00", "CUSTOMER_OWES"))
        self.assertEqual(self.values(p, "signed_amount", "direction", "making_charge"),
                         ("100.00", "CUSTOMER_OWES", "1200.00"))
        self.assertEqual(self.problems(p), [])

    def test_no_difference_and_nothing_entered_saves_without_money(self):
        self.store.lines["500"][-1]["making_total"] = D("0.00")                 # nothing to refund: 401 is an even swap
        p = self.service.preview(entered("401"))
        self.assertEqual(self.values(p, "signed_amount", "direction", "making_charge"), ("0.00", "NONE", "0.00"))
        self.assertEqual(self.problems(p), [])
        # ...and money paid on top of an even swap is simply the making.
        self.assertEqual(self.values(self.service.preview(entered("401", "50.00")), "signed_amount", "making_charge"),
                         ("50.00", "50.00"))
        self.finalize(entered("401"))
        self.assertEqual(self.store.lifecycle_payments, [])

    def test_a_malformed_direction_is_refused(self):
        with self.assertRaises(ExchangeError) as context:
            self.service.preview(entered("402", "100.00", "SIDEWAYS"))
        self.assertEqual(context.exception.code, "DIRECTION_INVALID")

    def test_the_derived_making_is_spread_over_the_pieces_and_adds_up_exactly(self):
        # 401 (5 g 21K) + 402 (10 g 24K): +10.000 pure × 7,003 = 70,030; refund 1,100 → paid 70,000 → making 1,070.00
        # over 5 g and 10 g: 356.66 + 713.34, never a cent more or less.
        p = self.service.preview(entered(["401", "402"], "70000.00"))
        self.assertEqual(self.values(p, "complete", "gold_amount", "making_charge", "signed_amount"),
                         (True, "70030.00", "1070.00", "70000.00"))
        self.assertEqual([r["making_per_gram"] for r in p["replacements"]], ["71.33", "71.33"])
        self.finalize(entered(["401", "402"], "70000.00"))
        stored = self.store.lifecycle[0]["calculation"]
        self.assertEqual((stored["making_charge"], stored["signed_amount"]), (D("1070.00"), D("70000.00")))

    def test_without_total_mode_the_per_gram_making_still_works(self):
        d = ExchangeDraft("500", ("9",), (ReplacementInput("402", "300"),))
        p = self.service.preview(d)
        self.assertEqual((p["total_mode"], p["making_charge"], p["signed_amount"]), (False, "3000.00", "41290.00"))


class TotalModeReviewTests(fx.ExchangeTestCase):
    """The category making limit (manager review) is judged on the DERIVED per-gram making."""

    def test_a_low_derived_making_opens_the_review_but_does_not_block(self):
        # 301: 12 g 21K (category limit 150/g). +2 g × 6,232 = 12,464; refund 1,500 → 10,964.
        low = self.service.preview(entered("301", "12000.00", returned=("1",)))    # making 1,036 → 86.33 / g
        self.assertEqual((low["complete"], low["making_review_required"]), (True, True))
        high = self.service.preview(entered("301", "14000.00", returned=("1",)))   # making 3,036 → 253 / g
        self.assertEqual((high["complete"], high["making_review_required"]), (True, False))
        self.finalize(entered("301", "12000.00", returned=("1",)))
        (review,) = self.store.reviews
        self.assertEqual(review["review_type"], "MAKING_PRICE")


if __name__ == "__main__":
    unittest.main()
