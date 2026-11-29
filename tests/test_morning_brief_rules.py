"""Morning brief (owner 2026-11-29): the pure rules that turn already-read numbers into at most five risk signals. No database, no Qt."""
from decimal import Decimal as D
import re
import unittest

from services import market_reading
from services import morning_brief_rules as rules

NO_MARKS = r"[+\-−%]"                      # a sign or a percent mark flips to the wrong side inside Arabic text: differences are said in words


class PriceMoveTests(unittest.TestCase):
    def test_price_move_signal_needs_two_percent_and_a_known_position(self):
        fall = rules.price_move_signal(D("-2.8"), D("1240.000"))
        self.assertEqual((fall["severity"], fall["tone"]), (2, "payable"))
        self.assertIn("نزل 2.80 بالمئة", fall["text"])
        self.assertIn("1,240.000", fall["text"])
        self.assertEqual(rules.price_move_signal(D("-5"), D("1240"))["severity"], 1)
        rise = rules.price_move_signal(D("3"), D("1240"))
        self.assertEqual(rise["tone"], "gold")
        self.assertIn("ارتفع", rise["text"])
        self.assertIsNone(rules.price_move_signal(D("1.99"), D("1240")))
        self.assertIsNone(rules.price_move_signal(None, D("1240")))
        self.assertIsNone(rules.price_move_signal(D("-3"), None))

    def test_no_sign_or_percent_mark_in_any_text(self):
        texts = [rules.price_move_signal(D("-2.8"), D("1240.000"))["text"], rules.price_move_signal(D("3"), D("5"))["text"]]
        texts += [s["text"] for s in rules.stock_cover_signals({21: D("100"), 18: D("500"), 24: D("50")}, {21: D("900"), 18: D("30"), 24: D("0")}, 30)]
        texts.append(rules.idle_scrap_signal({21: D("310")}, {21: 20}, 20, D("-1"))["text"])
        for text in texts:
            self.assertNotRegex(text, NO_MARKS)


class RoundingTests(unittest.TestCase):
    def test_shown_numbers_round_half_up_not_half_even(self):
        self.assertIn("نزل 2.81 بالمئة", rules.price_move_signal(D("-2.805"), D("1"))["text"])          # half-even would show 2.80
        self.assertIn("1.235 جرام", rules.price_move_signal(D("-3"), D("1.2345"))["text"])              # half-even would show 1.234
        (signal,) = rules.stock_cover_signals({21: D("100")}, {21: D("1200")}, 30)                       # 100 / 40 = 2.5 days
        self.assertIn("2.5 يوم", signal["text"])
        (tie,) = rules.stock_cover_signals({21: D("9")}, {21: D("120")}, 30)                             # 9 / 4 = 2.25 days: half-up shows 2.3 (half-even would show 2.2)
        self.assertIn("2.3 يوم", tie["text"])


class StockCoverTests(unittest.TestCase):
    STOCK = {21: D("100"), 18: D("500"), 24: D("50")}

    def by_karat(self, signals):
        return {int(re.search(r"عيار (\d+)", s["text"]).group(1)): s for s in signals}

    def test_cover_low_high_and_idle_per_karat(self):
        calm = self.by_karat(rules.stock_cover_signals(self.STOCK, {21: D("300"), 18: D("30"), 24: D("0")}, 30))
        self.assertNotIn(21, calm)                                                              # 100 / (300 / 30) = 10 days: fine
        self.assertEqual(calm[18]["severity"], 3)
        self.assertIn("500 يوم", calm[18]["text"])                                              # slow: 500 / (30 / 30)
        self.assertEqual(calm[24]["severity"], 3)
        self.assertIn("ما اتباعش", calm[24]["text"])                                            # no sale at all
        low = self.by_karat(rules.stock_cover_signals(self.STOCK, {21: D("900"), 18: D("30"), 24: D("0")}, 30))
        self.assertEqual(low[21]["severity"], 2)
        self.assertIn("3.3 يوم", low[21]["text"])                                               # 100 / (900 / 30)

    def test_stock_gone_while_selling_is_urgent_and_both_zero_is_silent(self):
        (gone,) = rules.stock_cover_signals({21: D("0")}, {21: D("60")}, 30)
        self.assertEqual(gone["severity"], 1)
        self.assertIn("خلص", gone["text"])
        self.assertEqual(rules.stock_cover_signals({21: D("0")}, {}, 30), [])
        self.assertEqual(rules.stock_cover_signals({}, {21: D("0")}, 30), [])

    def test_cover_needs_at_least_seven_days_of_history(self):
        self.assertEqual(rules.stock_cover_signals({21: D("100")}, {21: D("400")}, 6), [])
        self.assertEqual(rules.stock_cover_signals({21: D("100")}, {21: D("400")}, None), [])
        self.assertEqual(rules.stock_cover_signals({21: D("100")}, {21: D("100")}, 10), [])      # 100 / (100 / 10) = 10 days
        (short,) = rules.stock_cover_signals({21: D("100")}, {21: D("400")}, 10)                 # 100 / (400 / 10) = 2.5 days: the history, not 30, is the divisor
        self.assertIn("2.5 يوم", short["text"])


class IdleScrapTests(unittest.TestCase):
    def test_idle_scrap_only_when_the_price_is_low_or_falling(self):
        signal = rules.idle_scrap_signal({21: D("310")}, {21: 20}, 20, None)
        self.assertEqual(signal["severity"], 2)
        self.assertIn("عيار 21", signal["text"])
        self.assertIn("20 يوم", signal["text"])
        self.assertIsNone(rules.idle_scrap_signal({21: D("310")}, {21: 20}, 80, D("1")))
        self.assertIsNotNone(rules.idle_scrap_signal({21: D("310")}, {21: 20}, 80, D("-1")))
        never = rules.idle_scrap_signal({21: D("310")}, {21: None}, 20, None)
        self.assertIn("من غير ما يخرج", never["text"])
        self.assertIsNone(rules.idle_scrap_signal({21: D("310")}, {21: 5}, 20, D("-1")))         # moved recently
        self.assertIsNone(rules.idle_scrap_signal({21: D("0")}, {21: 99}, 20, D("-1")))          # nothing held

    def test_threshold_constants_are_the_agreed_ones(self):
        self.assertEqual((rules.MAX_SIGNALS, rules.PRICE_MOVE_PCT, rules.COVER_WINDOW_DAYS, rules.COVER_MIN_HISTORY_DAYS), (5, D("2"), 30, 7))
        self.assertEqual((rules.COVER_LOW_DAYS, rules.COVER_HIGH_DAYS, rules.SCRAP_IDLE_DAYS), (D("5"), D("90"), 14))
        self.assertEqual((rules.LOW_THIRD, rules.DISCLAIMER), (market_reading.LOW_THIRD, market_reading.DISCLAIMER))


class AssembleTests(unittest.TestCase):
    def test_count_signal_is_none_for_zero_and_assemble_sorts_by_severity_then_input_order_and_caps_at_five(self):
        self.assertIsNone(rules.count_signal("below_min", "تحت الحد الأدنى", 0, "inventory", 2, "payable"))
        made = rules.count_signal("overdue", "ديون متأخرة", 3, "customers", 2, "payable")
        self.assertEqual((made["key"], made["module"], made["severity"]), ("overdue", "customers", 2))
        self.assertIn("3", made["text"])
        sig = lambda key, severity: {"key": key, "severity": severity, "tone": "", "title": key, "text": key, "module": ""}
        mixed = [sig("a", 3), None, sig("b", 1), sig("c", 2), sig("d", 3), sig("e", 1), sig("f", 2), None, sig("g", 3)]
        result = rules.assemble(mixed)
        self.assertEqual([s["key"] for s in result], ["b", "e", "c", "f", "a"])
        self.assertEqual(len(rules.assemble(mixed, limit=2)), 2)


if __name__ == "__main__":
    unittest.main()
