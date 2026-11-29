"""Owner 2026-11-29: an invoice finalized with a MANUAL gold price sends the manager a MANUAL_PRICE review with the difference from the automatic price. Pure rules plus the invoice finalize on the
in-memory store; never a live database."""
from datetime import datetime, timezone
from decimal import Decimal
from types import MappingProxyType
import unittest

from services import manual_price_rules as rules
from services.gold_price_service import BillingKaratPrice, BillingPriceSet
from tests.test_invoice_service import InvoiceServiceTestCase, KARATS, PRICES, Prices, cash, sale
from services.invoice_service import InvoiceDraft

D = Decimal
AUTO_AT = datetime(2026, 11, 29, 11, 50, tzinfo=timezone.utc)


class RulesTests(unittest.TestCase):
    USED = [{"karat": 21, "karat_id": 1, "buy": D("6571.4300"), "sell": D("6628.5700")}, {"karat": 24, "karat_id": 3, "buy": D("7500"), "sell": D("7600")}]

    def test_only_a_manual_price_set_is_manual(self):
        self.assertTrue(rules.is_manual({"source_code": "MANUAL"}))
        self.assertTrue(rules.is_manual({"source_code": "X", "activation_type": "MANUAL"}))
        self.assertFalse(rules.is_manual({"source_code": "GOLDTIMO", "activation_type": "AUTO"}))
        self.assertFalse(rules.is_manual({}) or rules.is_manual(None))

    def test_the_difference_is_manual_minus_automatic_in_money_and_percent(self):
        refs = {1: {"buy": D("6500"), "sell": D("6600"), "provider_timestamp": AUTO_AT}, 3: {"buy": D("7500"), "sell": D("7600")}}
        result = rules.comparison(self.USED, refs)
        r21, r24 = result["rows"]
        self.assertEqual((r21["diff_buy"], r21["diff_sell"], r21["diff_sell_percent"]), (D("71.43"), D("28.57"), D("0.43")))
        self.assertEqual((r24["diff_buy"], r24["diff_sell"]), (D("0.00"), D("0.00")))                      # a zero difference is a real zero, the price WAS available
        self.assertTrue(result["available"] and r21["available"])
        self.assertEqual(r21["auto_at"], AUTO_AT)

    def test_a_lower_manual_price_is_a_negative_difference(self):
        refs = {1: {"buy": D("6700"), "sell": D("6800"), "provider_timestamp": AUTO_AT}}
        r21 = rules.comparison(self.USED[:1], refs)["rows"][0]
        self.assertEqual((r21["diff_buy"], r21["diff_sell"]), (D("-128.57"), D("-171.43")))

    def test_without_an_automatic_price_nothing_is_compared_and_it_is_never_a_zero(self):
        result = rules.comparison(self.USED, {})
        self.assertFalse(result["available"])
        row = result["rows"][0]
        self.assertEqual((row["diff_buy"], row["diff_sell"], row["auto_sell"], row["available"]), (None, None, None, False))
        self.assertEqual(rules.summary("26112905", result), "سعر ذهب يدوي — فاتورة 26112905 • السعر التلقائي غير متاح للمقارنة")

    def test_the_summary_lists_each_karat_with_signed_differences(self):
        refs = {1: {"buy": D("6500"), "sell": D("6600"), "provider_timestamp": AUTO_AT}}
        text = rules.summary("26112905", rules.comparison(self.USED, refs))
        self.assertIn("فاتورة 26112905", text)
        self.assertIn("عيار 21: بيع أعلى بـ 28.57 ج (0.43 بالمئة)، شراء أعلى بـ 71.43 ج", text)       # words, never signs: a sign or a percent mark flips to the wrong side inside Arabic text
        self.assertIn("عيار 24: غير متاح", text)                                                            # one karat had no automatic price
        self.assertLessEqual(len(text), rules.SUMMARY_LIMIT)

    def test_the_difference_is_said_in_words(self):
        self.assertEqual(rules.difference_text(D("28.57"), D("0.43")), "أعلى بـ 28.57 ج (0.43 بالمئة)")
        self.assertEqual(rules.difference_text(D("-1234.5")), "أقل بـ 1,234.50 ج")
        self.assertEqual((rules.difference_text(D("0.00")), rules.difference_text(None)), ("مطابق للتلقائي", "غير متاح"))
        self.assertNotRegex(rules.difference_text(D("-3"), D("-0.1")), r"[+\-−%]")

    def test_a_zero_automatic_price_gives_no_percent_instead_of_dividing_by_zero(self):
        row = rules.comparison(self.USED[:1], {1: {"buy": D("0"), "sell": D("0")}})["rows"][0]
        self.assertEqual((row["diff_sell"], row["diff_sell_percent"]), (D("6628.57"), None))


class RefPrices(Prices):
    """The billing price set of a MANUAL activation, and the automatic reference quotes the engine recorded."""

    def __init__(self, source="MANUAL", references=None, **kwargs):
        super().__init__(**kwargs)
        self.source, self.references, self.asked = source, references or {}, []

    def _set(self, karat_ids):
        base = super()._set(karat_ids)
        return BillingPriceSet(base.price_token, "MANUAL" if self.source == "MANUAL" else "AUTO", base.status, base.warnings, base.requires_acknowledgement, base.prices,
                               MappingProxyType({"source_code": self.source, "activation_type": self.source if self.source == "MANUAL" else "AUTO",
                                                 "reason": "السوق مفتوح والإنترنت واقف", "activated_by_user_id": 17}))

    def reference_prices(self, connection, karat_ids, *, max_age_seconds=900):
        assert connection.in_transaction
        self.asked.append((tuple(karat_ids), max_age_seconds))
        return {k: v for k, v in self.references.items() if k in karat_ids}


class InvoiceFinalizeTests(InvoiceServiceTestCase):
    def use(self, prices):
        self.prices = prices
        self.service._gold_prices = prices

    def reviews(self, kind="MANUAL_PRICE"):
        return [r for r in self.store.reviews if r["review_type"] == kind]

    def test_a_manual_price_invoice_creates_one_review_with_the_difference_from_the_automatic_price(self):
        sell = PRICES[1][1]
        self.use(RefPrices(references={1: {"buy": PRICES[1][0] - D("10"), "sell": sell - D("20"), "provider_timestamp": AUTO_AT}}))
        result = self.finalize(InvoiceDraft(5, "12", (sale("100"),), (), (cash("40000"),)))
        self.assertTrue(result["manual_price_review"])
        (review,) = self.reviews()
        self.assertEqual((review["invoice_id"], review["created_by_user_id"]), (result["invoice_id"], 17))
        self.assertIn(result["invoice_number"], review["summary"])
        self.assertIn("بيع أعلى بـ 20.00 ج", review["summary"])
        details = review["details"]
        self.assertEqual((details["price_source"], details["manual_reason"], details["auto_available"]), ("MANUAL", "السوق مفتوح والإنترنت واقف", True))
        (row,) = details["rows"]
        self.assertEqual((row["karat"], row["diff_sell"], row["diff_buy"], row["available"]), (KARATS[1], D("20.00"), D("10.00"), True))
        self.assertEqual(self.prices.asked, [((1,), rules.MAX_REFERENCE_AGE_SECONDS)])                      # only the karat the invoice uses is compared

    def test_without_a_recent_automatic_price_the_review_says_so_and_the_invoice_is_still_saved(self):
        self.use(RefPrices(references={}))
        result = self.finalize(InvoiceDraft(5, "12", (sale("100"),), (), (cash("40000"),)))
        self.assertTrue(result["invoice_id"])
        (review,) = self.reviews()
        self.assertIn("السعر التلقائي غير متاح للمقارنة", review["summary"])
        self.assertFalse(review["details"]["auto_available"])
        self.assertIsNone(review["details"]["rows"][0]["diff_sell"])

    def test_an_automatic_price_invoice_creates_no_manual_price_review_and_never_asks_for_a_reference(self):
        self.use(RefPrices(source="GOLDTIMO", references={1: {"buy": D("1"), "sell": D("1")}}))
        result = self.finalize(InvoiceDraft(5, "12", (sale("100"),), (), (cash("40000"),)))
        self.assertFalse(result["manual_price_review"])
        self.assertEqual((self.reviews(), self.prices.asked), ([], []))

    def test_a_price_service_without_references_still_finalizes_a_manual_invoice(self):
        class Old(Prices):
            def _set(self, karat_ids):
                base = super()._set(karat_ids)
                return BillingPriceSet(base.price_token, "MANUAL", base.status, base.warnings, base.requires_acknowledgement, base.prices, MappingProxyType({"source_code": "MANUAL"}))
        self.use(Old())
        self.finalize(InvoiceDraft(5, "12", (sale("100"),), (), (cash("40000"),)))
        (review,) = self.reviews()
        self.assertFalse(review["details"]["auto_available"])


if __name__ == "__main__":
    unittest.main()
