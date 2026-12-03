"""Shop price entry (owner 2026-12-03): the PRICE_CHANGE management review in the repository lists and the readable lines of the manager's page. Pure functions and a fake connection, no database."""
import re
import unittest

from app.viewmodels import management_review_viewmodel as vm
from repositories.management_review_repository import REVIEW_TYPES, ManagementReviewRepository

CALM = {"entered": {"buy": "5760.00", "sell": "5810.00"}, "auto": {"buy": "5740.00", "sell": "5800.00"}, "auto_available": True, "auto_at": "2026-12-03T09:00:00+00:00",
        "diff_buy": "20.00", "diff_sell": "10.00", "out_of_range": False, "range_egp": "30", "previous": {"buy": "5700.0000", "sell": "5750.0000"},
        "methods": {"18": "OFFSET", "24": "RATIO"}, "reason": "السوق اتحرك"}
URGENT = dict(CALM, entered={"buy": "5800.00", "sell": "5850.00"}, diff_buy="60.00", diff_sell="50.00", out_of_range=True)
NO_AUTO = dict(CALM, auto=None, auto_available=False, auto_at=None, diff_buy=None, diff_sell=None, methods={"18": "RATIO", "24": "RATIO"}, previous=None, reason="")
NO_MARKS = r"[+%−]"                                                    # a sign or a percent mark flips to the wrong side inside Arabic text


class Recorder:
    def __init__(self, one=None):
        self.seen, self.one = [], one

    def connection(self):
        recorder = self

        class Cursor:
            def execute(self, query, params=None): recorder.seen.append((" ".join(query.split()), params))
            def fetchone(self): return recorder.one
            def fetchall(self): return []
            def close(self): pass
            rowcount = 1
            lastrowid = 0

        class Connection:
            def cursor(self, **kwargs): return Cursor()

        return Connection()


class RepositoryTests(unittest.TestCase):
    def test_the_type_is_a_review_type_counted_locked_and_closable(self):
        self.assertIn("PRICE_CHANGE", REVIEW_TYPES)
        counts = {"inventory_match": 0, "making_price": 0, "cash_settlement": 0, "old_gold_discount": 0, "inspection": 0, "return_approval": 0, "manual_price": 0, "price_change": 3}
        rec = Recorder(one=counts)
        self.assertEqual(ManagementReviewRepository(rec.connection()).open_counts()["PRICE_CHANGE"], 3)
        self.assertIn("review_type = 'PRICE_CHANGE' AND review_status = 'OPEN'", rec.seen[0][0])
        lock = Recorder(one=None)
        ManagementReviewRepository(lock.connection()).lock_simple_review(8)
        self.assertIn("'PRICE_CHANGE'", lock.seen[0][0])
        close = Recorder()
        ManagementReviewRepository(close.connection()).mark_reviewed(review_id=8, resolved_by_user_id=1, resolved_at=None)
        self.assertIn("'PRICE_CHANGE'", close.seen[0][0])


class ReadableLinesTests(unittest.TestCase):
    def test_the_short_title_names_the_biggest_difference_and_says_urgent(self):
        self.assertEqual(vm.price_change_title(CALM), "سعر عيار 21: شراء أعلى بـ 20.00 ج")
        self.assertEqual(vm.price_change_title(URGENT), "تنبيه عاجل • سعر عيار 21: شراء أعلى بـ 60.00 ج")
        self.assertEqual(vm.price_change_title(NO_AUTO), "سعر عيار 21 • بدون مقارنة")
        self.assertEqual(vm.price_change_title({}), "سعر عيار 21 • بدون مقارنة")
        for details in (CALM, URGENT, NO_AUTO):
            self.assertNotRegex(vm.price_change_title(details), NO_MARKS)

    def test_the_details_show_new_automatic_and_previous_prices_the_differences_the_methods_and_the_reason(self):
        text = vm.review_details("PRICE_CHANGE", CALM)
        for needle in ("السعر الجديد: شراء 5,760.00 ج • بيع 5,810.00 ج", "التلقائي (للمعلومية): شراء 5,740.00 ج • بيع 5,800.00 ج", "الفرق: شراء أعلى بـ 20.00 ج • بيع أعلى بـ 10.00 ج",
                       "السعر السابق: شراء 5,700.00 ج • بيع 5,750.00 ج", "عيار 18 من التلقائي بنفس فرق عيار 21", "عيار 24 بالنسبة من عيار 21 (لا يوجد تلقائي له)", "السبب: السوق اتحرك"):
            self.assertIn(needle, text)
        self.assertNotIn("تنبيه عاجل", text)
        self.assertNotRegex(text, NO_MARKS)

    def test_an_urgent_change_says_so_first_and_an_unavailable_comparison_is_never_a_zero(self):
        self.assertTrue(vm.review_details("PRICE_CHANGE", URGENT).startswith("تنبيه عاجل: أبعد من 30 ج عن التلقائي"))
        text = vm.review_details("PRICE_CHANGE", NO_AUTO)
        self.assertIn("السعر التلقائي غير متاح للمقارنة", text)
        self.assertNotIn("الفرق:", text)
        self.assertNotIn("السعر السابق", text)
        self.assertNotIn("السبب", text)
        self.assertEqual(vm.review_details("PRICE_CHANGE", None), "")


if __name__ == "__main__":
    unittest.main()
