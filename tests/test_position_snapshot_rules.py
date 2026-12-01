"""Position snapshots: every rule with hand-checkable numbers (pure functions, no database)."""
from datetime import datetime
from decimal import Decimal as D
import unittest

from services import position_snapshot_rules as rules


def sheet(i, when, gold, cash="0", bank="0"):
    return {"id": i, "taken_at": when, "gold_shop_eq21": D(gold), "gold_custody_eq21": D(0), "gold_intermediary_eq21": D(0), "gold_book_eq21": D(0), "gold_suppliers_eq21": D(0),
            "gold_total_eq21": D(gold), "cash_egp": D(cash), "bank_egp": D(bank)}


class SnapshotFigureTests(unittest.TestCase):
    def test_supplier_gold_is_signed_from_the_shop_point_of_view_in_21k(self):
        # the shop owes 21 g of 18K (= 18 g eq21) and a supplier holds 10 g of 24K for the shop (ledger -10 -> +11.4286 eq21)
        owed = rules.suppliers_eq21([{"karat_value": 18, "grams": "21.000"}, {"karat_value": 24, "grams": "-10.000"}])
        self.assertEqual(owed, D("-6.571"))                           # -(21*18/21) + (10*24/21) = -18 + 11.42857 = -6.571
        self.assertEqual(rules.suppliers_eq21([]), D("0.000"))

    def test_snapshot_total_is_the_exact_sum_of_the_quantised_parts(self):
        summary = {"shop_eq21": "1000.0004", "custody_eq21": "50.0005", "intermediary_eq21": "20.0004", "book_eq21": "0", "unknown_grams": "3.2"}
        snap = rules.build_snapshot(summary, [{"karat_value": 21, "grams": "30.000"}], "1000.005", "250.004")
        self.assertEqual((snap["gold_shop_eq21"], snap["gold_custody_eq21"], snap["gold_intermediary_eq21"], snap["gold_suppliers_eq21"]),
                         (D("1000.000"), D("50.001"), D("20.000"), D("-30.000")))
        self.assertEqual(snap["gold_total_eq21"], D("1000.000") + D("50.001") + D("20.000") + D("-30.000"))
        self.assertEqual((snap["cash_egp"], snap["bank_egp"], snap["unknown_grams"]), (D("1000.01"), D("250.00"), D("3.200")))

    def test_the_money_owed_is_recorded_in_three_columns_floored_at_zero_and_not_inside_the_gold_total(self):
        summary = {"shop_eq21": "1000", "custody_eq21": "0", "intermediary_eq21": "0", "book_eq21": "0", "unknown_grams": "0"}
        snap = rules.build_snapshot(summary, [], "1000", "250", {"customers": "1200.505", "suppliers": "-40", "marketer": None})
        self.assertEqual((snap["owed_customers_egp"], snap["owed_suppliers_egp"], snap["owed_marketer_egp"]), (D("1200.51"), D("0.00"), D("0.00")))   # a supplier credit is no debt
        self.assertEqual(snap["gold_total_eq21"], D("1000.000"))
        self.assertEqual(rules.opening_snapshot("5000", "0", "1", "1", {"customers": "5", "suppliers": "6", "marketer": "7"})["owed_marketer_egp"], D("7.00"))

    def test_the_opening_balance_keeps_other_parts_at_zero(self):
        snap = rules.opening_snapshot("5000", "-120.5", "200000", "0")
        self.assertEqual(snap["gold_total_eq21"], D("4879.500"))
        self.assertEqual((snap["gold_custody_eq21"], snap["gold_intermediary_eq21"], snap["gold_book_eq21"]), (D("0.000"),) * 3)


class ChoiceAndProfitTests(unittest.TestCase):
    def setUp(self):
        self.sheets = [sheet(1, datetime(2026, 1, 1, 9), "5000", "200000"), sheet(2, datetime(2026, 1, 15, 9), "5100", "210000"), sheet(3, datetime(2026, 2, 1, 9), "5300", "190000")]

    def test_profit_is_the_closing_sheet_minus_the_opening_sheet(self):
        opening, closing, problem = rules.choose(self.sheets, datetime(2026, 1, 1), datetime(2026, 2, 1))
        self.assertIsNone(problem)
        self.assertEqual((opening["id"], closing["id"], opening["before_first"]), (1, 3, False))             # the morning sheet of 1 Jan opens the period, the morning sheet of 1 Feb closes it
        result = rules.profit(opening, closing)
        self.assertEqual((result["gold_total_eq21"], result["cash_egp"]), (D("300.000"), D("-10000")))          # 5300 - 5000 gold, 190000 - 200000 cash

    def test_a_period_before_the_first_sheet_uses_it_and_flags_it(self):
        opening, closing, problem = rules.choose(self.sheets, datetime(2025, 12, 1), datetime(2026, 1, 21))
        self.assertTrue(opening["before_first"])
        self.assertEqual((opening["id"], closing["id"], problem), (1, 2, None))

    def test_no_closing_or_one_sheet_is_reported_never_a_zero_profit(self):
        self.assertEqual(rules.choose([], datetime(2026, 1, 1), datetime(2026, 2, 1))[2], "NO_SNAPSHOT")
        self.assertEqual(rules.choose(self.sheets, datetime(2025, 5, 1), datetime(2025, 6, 1))[2], "NO_CLOSING")
        self.assertEqual(rules.choose(self.sheets[:1], datetime(2026, 1, 1), datetime(2026, 3, 1))[2], "SAME_SNAPSHOT")

    def test_the_morning_sheet_of_each_boundary_day_or_the_latest_earlier_one_is_picked_in_any_input_order(self):
        opening, closing, problem = rules.choose(list(reversed(self.sheets)), datetime(2026, 1, 16), datetime(2026, 2, 1))
        self.assertEqual((opening["id"], closing["id"], problem), (2, 3, None))                 # no sheet on 16 Jan: the latest earlier one (15 Jan) stands for it
        self.assertEqual(rules.choose(list(reversed(self.sheets)), datetime(2026, 1, 16), datetime(2026, 1, 31))[2], "SAME_SNAPSHOT")


class SinceFirstSheetTests(unittest.TestCase):
    """Owner 2026-12-01: a period that holds one sheet only (today) must not ask the owner to widen it by hand: the profit is shown from the FIRST sheet ever taken (the opening balance)."""

    def setUp(self):
        self.sheets = [sheet(1, datetime(2026, 11, 9, 9), "5000", "200000"), sheet(2, datetime(2026, 11, 20, 9), "5100", "210000"), sheet(3, datetime(2026, 12, 1, 9), "5300", "190000")]

    def test_today_with_one_sheet_is_measured_from_the_first_sheet_to_the_latest_one(self):
        start, end = datetime(2026, 12, 1), datetime(2026, 12, 2)
        self.assertEqual(rules.choose(self.sheets, start, end)[2], "SAME_SNAPSHOT")                  # the plain rule cannot measure it
        opening, closing = rules.since_first(self.sheets, start, end)
        self.assertEqual((opening["id"], closing["id"]), (1, 3))
        self.assertTrue(opening["since_first"])
        self.assertFalse(opening["before_first"])
        self.assertEqual(rules.profit(opening, closing)["gold_total_eq21"], D("300.000"))

    def test_input_order_does_not_matter(self):
        opening, closing = rules.since_first(list(reversed(self.sheets)), datetime(2026, 12, 1), datetime(2026, 12, 2))
        self.assertEqual((opening["id"], closing["id"]), (1, 3))

    def test_one_sheet_ever_or_a_closing_that_is_the_first_sheet_gives_nothing_to_measure(self):
        self.assertIsNone(rules.since_first(self.sheets[:1], datetime(2026, 12, 1), datetime(2026, 12, 2)))     # a single sheet is never a zero profit
        self.assertIsNone(rules.since_first(self.sheets, datetime(2026, 11, 9), datetime(2026, 11, 10)))        # the latest sheet before the end IS the first one
        self.assertIsNone(rules.since_first([], datetime(2026, 12, 1), datetime(2026, 12, 2)))


class NewCustomerDebtTests(unittest.TestCase):
    """Owner 2026-11-29: only the customer debts that ENTERED from 1 Nov 2026 count as the shop's money."""

    def test_an_old_balance_alone_counts_nothing_and_a_new_charge_counts_in_full(self):
        self.assertEqual(rules.new_customer_debt(D("100"), []), D("0"))
        self.assertEqual(rules.new_customer_debt(D("100"), [D("50")]), D("50"))
        self.assertEqual(rules.new_customer_debt(D("0"), [D("100"), D("30")]), D("130"))

    def test_a_payment_settles_the_older_debt_first_and_then_the_new_one(self):
        self.assertEqual(rules.new_customer_debt(D("100"), [D("50"), D("-30")]), D("50"))       # the 30 paid the old 100
        self.assertEqual(rules.new_customer_debt(D("100"), [D("50"), D("-120")]), D("30"))      # 100 old gone, 20 of the new paid
        self.assertEqual(rules.new_customer_debt(D("0"), [D("100"), D("-40")]), D("60"))

    def test_a_credit_the_customer_already_had_is_used_before_any_new_debt(self):
        self.assertEqual(rules.new_customer_debt(D("-50"), [D("80")]), D("30"))
        self.assertEqual(rules.new_customer_debt(D("-50"), [D("30")]), D("0"))

    def test_an_overpayment_becomes_credit_and_never_a_negative_debt(self):
        self.assertEqual(rules.new_customer_debt(D("0"), [D("10"), D("-30"), D("15")]), D("0"))   # 10 paid, 20 credit, the 15 charge eats the credit
        self.assertEqual(rules.new_customer_debt(D("0"), [D("10"), D("-30"), D("25")]), D("5"))

    def test_the_total_runs_per_customer_in_time_order(self):
        rows = [{"customer_id": 1, "kind": "BASE", "amount": D("100"), "occurred_at": None, "id": None},
                {"customer_id": 1, "kind": "TX", "amount": D("-30"), "occurred_at": datetime(2026, 11, 3), "id": 9},
                {"customer_id": 1, "kind": "TX", "amount": D("50"), "occurred_at": datetime(2026, 11, 2), "id": 8},          # earlier than the payment although listed after it
                {"customer_id": 2, "kind": "TX", "amount": D("40"), "occurred_at": datetime(2026, 11, 4), "id": 10}]
        self.assertEqual(rules.new_customer_debts(rows), D("90"))                                   # customer 1: old 100, +50, then -30 pays the old one -> 50; customer 2: 40


if __name__ == "__main__":
    unittest.main()
