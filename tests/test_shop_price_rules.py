"""Shop price entry (owner 2026-12-03): the pure rules (difference from the automatic price, the 30 EGP range, the 18K / 24K prices, the manager review texts). No database, no Qt."""
from datetime import datetime, timezone
from decimal import Decimal as D
import re
import unittest

from services import shop_price_rules as rules

NO_MARKS = r"[+\-−%]"                      # a sign or a percent mark flips to the wrong side inside Arabic text: differences are said in words
AUTO = {"buy": D("5740"), "sell": D("5800")}


class DifferenceTests(unittest.TestCase):
    def test_the_difference_is_entered_minus_automatic(self):
        result = rules.differences(D("5760"), D("5810"), AUTO)
        self.assertEqual((result["available"], result["diff_buy"], result["diff_sell"], result["out_of_range"]), (True, D("20.00"), D("10.00"), False))
        lower = rules.differences(D("5700"), D("5790"), AUTO)
        self.assertEqual((lower["diff_buy"], lower["diff_sell"]), (D("-40.00"), D("-10.00")))

    def test_exactly_thirty_is_inside_and_a_cent_more_is_outside_for_buy_and_for_sell_separately(self):
        self.assertFalse(rules.differences(D("5770"), D("5800"), AUTO)["out_of_range"])                      # buy +30.00
        self.assertTrue(rules.differences(D("5770.01"), D("5800"), AUTO)["out_of_range"])                    # buy +30.01
        self.assertFalse(rules.differences(D("5740"), D("5770"), AUTO)["out_of_range"])                      # sell -30.00
        outside = rules.differences(D("5740"), D("5769.99"), AUTO)                                           # buy inside, sell outside: outside
        self.assertTrue(outside["out_of_range"])
        self.assertEqual(rules.PRICE_RANGE_EGP, D("30"))

    def test_without_an_automatic_price_nothing_is_compared_and_it_is_never_urgent(self):
        result = rules.differences(D("5760"), D("5810"), None)
        self.assertEqual((result["available"], result["diff_buy"], result["diff_sell"], result["out_of_range"]), (False, None, None, False))
        self.assertEqual(rules.differences(D("5760"), D("5810"), {"buy": None, "sell": None})["available"], False)

    def test_the_difference_is_said_in_words(self):
        self.assertEqual(rules.difference_text(D("12.5")), "أعلى بـ 12.50 ج")
        self.assertEqual(rules.difference_text(D("-1234.5")), "أقل بـ 1,234.50 ج")
        self.assertEqual((rules.difference_text(D("0.00")), rules.difference_text(None)), ("مطابق للتلقائي", "غير متاح"))
        self.assertNotRegex(rules.difference_text(D("-3")), NO_MARKS)


class TypoGuardTests(unittest.TestCase):
    """Owner 2026-12-03: a price more than 10 percent away from the yardstick is refused (the automatic price, else the price in force). Up to 10 percent is never blocked (the 30 EGP line only warns)."""
    PREVIOUS = {"buy": D("6000"), "sell": D("6100")}

    def test_ten_percent_of_the_automatic_price_is_the_edge_for_buy_and_for_sell(self):
        self.assertEqual(rules.PRICE_GUARD_PERCENT, D("10"))
        self.assertFalse(rules.typo_guard(D("6314"), D("5800"), AUTO, None)["blocked"])                      # 5740 + 574 exactly
        self.assertTrue(rules.typo_guard(D("6314.01"), D("6314.01"), AUTO, None)["blocked"])
        self.assertFalse(rules.typo_guard(D("5220"), D("5220"), AUTO, None)["blocked"])                      # buy 5740 - 520 and sell 5800 - 580 exactly
        self.assertTrue(rules.typo_guard(D("5220"), D("5219.99"), AUTO, None)["blocked"])                    # sell 5800 - 580.01

    def test_a_missing_zero_or_an_extra_digit_is_caught(self):
        self.assertTrue(rules.typo_guard(D("581"), D("586"), AUTO, None)["blocked"])
        self.assertTrue(rules.typo_guard(D("57600"), D("58100"), AUTO, None)["blocked"])

    def test_without_an_automatic_price_the_price_in_force_is_the_yardstick_and_without_both_nothing_is_blocked(self):
        far = rules.typo_guard(D("6601"), D("6700"), None, self.PREVIOUS)
        self.assertEqual((far["blocked"], far["basis"]), (True, "PREVIOUS"))                                 # 6000 + 600 = 6600 is the edge
        self.assertFalse(rules.typo_guard(D("6600"), D("6700"), None, self.PREVIOUS)["blocked"])
        first = rules.typo_guard(D("581"), D("586"), None, None)
        self.assertEqual((first["blocked"], first["basis"]), (False, None))                                  # the very first price has nothing to be compared with

    def test_the_automatic_price_wins_over_the_price_in_force(self):
        near_auto_far_previous = rules.typo_guard(D("5760"), D("5810"), AUTO, {"buy": D("9000"), "sell": D("9100")})
        self.assertEqual((near_auto_far_previous["blocked"], near_auto_far_previous["basis"]), (False, "AUTOMATIC"))

    def test_the_refusal_names_the_yardstick_without_signs(self):
        for basis, word in (("AUTOMATIC", "التلقائي"), ("PREVIOUS", "الحالي")):
            text = rules.guard_text(basis)
            self.assertIn(word, text)
            self.assertIn("10 بالمئة", text)
            self.assertNotRegex(text, NO_MARKS)


class KaratQuoteTests(unittest.TestCase):
    ENTERED = (D("5760"), D("5810"))

    def test_the_other_karats_follow_the_automatic_price_plus_the_21k_difference(self):
        auto = {21: AUTO, 18: {"buy": D("4920"), "sell": D("4971")}, 24: {"buy": D("6560"), "sell": D("6628")}}
        out = rules.derive_karat_quotes(*self.ENTERED, auto)
        self.assertEqual(out[21], {"buy": D("5760.0000"), "sell": D("5810.0000"), "method": "ENTERED"})
        self.assertEqual(out[18], {"buy": D("4940.0000"), "sell": D("4981.0000"), "method": "OFFSET"})      # +20 buy, +10 sell
        self.assertEqual(out[24], {"buy": D("6580.0000"), "sell": D("6638.0000"), "method": "OFFSET"})

    def test_an_offset_that_would_turn_the_spread_upside_down_falls_back_to_the_ratio(self):
        """Review 2026-12-03: automatic 21K 6207 / 6232 and 18K 5320 / 5341, the employee enters 21K 6230 / 6231 (buy +23, sell -1): 18K would be 5343 / 5340, sell below buy."""
        auto = {21: {"buy": D("6207"), "sell": D("6232")}, 18: {"buy": D("5320"), "sell": D("5341")}, 24: {"buy": D("7093"), "sell": D("7122")}}
        out = rules.derive_karat_quotes(D("6230"), D("6231"), auto)
        self.assertEqual(out[18], {"buy": D("5340.0000"), "sell": D("5340.8571"), "method": "RATIO"})      # 6230 * 18 / 21, 6231 * 18 / 21
        self.assertEqual((out[24]["method"], out[24]["buy"], out[24]["sell"]), ("OFFSET", D("7116.0000"), D("7121.0000")))
        for karat in (18, 21, 24):
            self.assertLessEqual(out[karat]["buy"], out[karat]["sell"])

    def test_a_karat_without_an_automatic_price_uses_the_fixed_ratio(self):
        auto = {21: AUTO, 18: {"buy": D("4920"), "sell": D("4971")}}
        out = rules.derive_karat_quotes(*self.ENTERED, auto)
        self.assertEqual(out[24], {"buy": D("6582.8571"), "sell": D("6640.0000"), "method": "RATIO"})       # 5760 * 24 / 21, 5810 * 24 / 21
        self.assertEqual(out[18]["method"], "OFFSET")

    def test_without_the_automatic_21k_every_other_karat_uses_the_ratio(self):
        out = rules.derive_karat_quotes(*self.ENTERED, {18: {"buy": D("4920"), "sell": D("4971")}, 24: {"buy": D("6560"), "sell": D("6628")}})
        self.assertEqual((out[18]["method"], out[24]["method"]), ("RATIO", "RATIO"))
        self.assertEqual(out[18]["buy"], D("4937.1429"))                                                  # 5760 * 18 / 21, half up
        self.assertEqual(rules.derive_karat_quotes(*self.ENTERED, None)[24]["method"], "RATIO")


class ReviewTextTests(unittest.TestCase):
    ENTERED = {"buy": D("5760"), "sell": D("5810")}

    def test_a_calm_change_is_not_urgent_and_names_both_prices_and_the_differences(self):
        result = rules.differences(D("5760"), D("5810"), AUTO)
        text = rules.summary(result, self.ENTERED, AUTO, urgent=False)
        self.assertNotIn("تنبيه عاجل", text)
        for part in ("5,760.00", "5,810.00", "5,740.00", "5,800.00", "أعلى بـ 20.00 ج", "أعلى بـ 10.00 ج"):
            self.assertIn(part, text)
        self.assertNotRegex(text, NO_MARKS)

    def test_an_out_of_range_change_starts_with_the_urgent_words(self):
        result = rules.differences(D("5900"), D("5950"), AUTO)
        self.assertTrue(result["out_of_range"])
        self.assertTrue(rules.summary(result, {"buy": D("5900"), "sell": D("5950")}, AUTO, urgent=True).startswith("تنبيه عاجل — "))

    def test_without_an_automatic_price_the_summary_says_so(self):
        result = rules.differences(D("5760"), D("5810"), None)
        text = rules.summary(result, self.ENTERED, None, urgent=False)
        self.assertIn("بدون مقارنة", text)
        self.assertNotIn("تنبيه عاجل", text)

    def test_the_summary_fits_the_column(self):
        self.assertLessEqual(len(rules.summary(rules.differences(D("1E+9"), D("1E+9"), AUTO), {"buy": D("1E+9"), "sell": D("1E+9")}, AUTO, urgent=True)), rules.SUMMARY_LIMIT)

    def test_the_details_keep_exact_decimals_the_methods_and_the_reason(self):
        now = datetime(2026, 12, 3, 9, 0, tzinfo=timezone.utc)
        result = rules.differences(D("5760"), D("5810"), AUTO)
        details = rules.review_details(result, self.ENTERED, AUTO, {"buy": D("5700"), "sell": D("5750")}, {18: "OFFSET", 24: "RATIO"}, "السوق اتحرك", now, auto_at=now)
        self.assertEqual((details["entered"], details["auto"], details["previous"]), (self.ENTERED, AUTO, {"buy": D("5700"), "sell": D("5750")}))
        self.assertEqual((details["diff_buy"], details["diff_sell"], details["out_of_range"], details["auto_available"]), (D("20.00"), D("10.00"), False, True))
        self.assertEqual((details["range_egp"], details["methods"], details["reason"]), (D("30"), {18: "OFFSET", 24: "RATIO"}, "السوق اتحرك"))
        self.assertEqual(details["occurred_at"], now)
        self.assertIsNone(rules.review_details(rules.differences(D("1"), D("2"), None), {"buy": D("1"), "sell": D("2")}, None, None, {}, "", now)["auto"])


if __name__ == "__main__":
    unittest.main()
