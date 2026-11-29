"""Morning brief service (owner 2026-11-29): gathers the numbers from the existing services, permission gated, every part in its own try. Fakes only, no database."""
from contextlib import contextmanager
from datetime import date, timedelta
from decimal import Decimal as D
import json
import unittest

from services import market_reading
from services.morning_brief_service import MorningBriefService

END = date(2026, 11, 29)
CALM = "لا يوجد ما يستدعي الانتباه الآن"
FAILED = "تعذر إعداد الملخص الآن."
PARTIAL = "بعض أجزاء الملخص تعذر إعدادها الآن."


class Actor:
    permissions = frozenset({"APP_LOGIN"})


class Session:
    def __init__(self):
        self.actor = Actor()

    def require_authenticated(self):
        return self.actor

    def is_current(self, actor):
        return actor is self.actor


def snapshot(**over):
    """30 stored days of the 21K SHOP_BUY price: 6,500 up to a week ago, then 6,305 (three percent lower)."""
    series = [{"day": (END - timedelta(days=29 - i)).isoformat(), "buy": "6500.00" if END - timedelta(days=29 - i) <= END - timedelta(days=7) else "6305.00", "sell": "6560.00"} for i in range(30)]
    base = {"can_see_sales": True, "can_see_stock": True, "can_see_balances": True, "price_series": series, "readings": {"gold": {"available": True, "position": 20}},
            "old_gold": [{"karat": 21, "balance": "310.000"}, {"karat": 18, "balance": "0.000"}],
            "below_min": [{"type": "خاتم", "karat": 21, "short_pieces": 2, "short_grams": "0.000"}],
            "dead_stock": {"days": 180, "rows": [{"karat": 21, "pieces": 4, "grams": "20.000", "oldest": 200}]},
            "overdue": {"days": 30, "total": "5000.00", "customers": 2, "rows": []}}
    base.update(over)
    return base


class Harness:
    def __init__(self, snap=None, position="1240.000", can_view=True):
        self.snap, self.position_value, self.can_view = snap if snap is not None else snapshot(), position, can_view
        self.calls, self.fail, self.sold = [], set(), "900.000"
        self.news_items = [{"title": f"خبر {i}", "link": f"https://example.test/{i}", "time": "10:00"} for i in range(5)]
        harness = self

        class Dashboard:
            def __init__(self, session, **kwargs):
                harness.calls.append("dashboard")

            def today(self, *, _expected_actor=None):
                if "dashboard" in harness.fail:
                    raise RuntimeError("boom")
                return harness.snap

        class Position:
            def __init__(self, session):
                pass

            def can_view(self):
                if isinstance(harness.can_view, Exception):
                    raise harness.can_view
                return harness.can_view

            def position(self, *, _expected_actor=None, connection=None):
                harness.calls.append("position")
                if "position" in harness.fail:
                    raise RuntimeError("boom")
                if "position_denied" in harness.fail:
                    raise PermissionError("موضع الذهب للمالك فقط.")
                return {"summary": {"total_eq21": harness.position_value}}

        class Repo:
            def __init__(self, connection):
                pass

            def sold_grams_by_karat(self, days):
                harness.calls.append("repo")
                if "repo" in harness.fail:
                    raise RuntimeError("boom")
                return [{"karat_value": 21, "grams": harness.sold}]

            def last_old_gold_out_days(self):
                return [{"karat_value": 21, "days": 20}, {"karat_value": 18, "days": None}]

            def sales_history_days(self):
                return 30

        class Inventory:
            def __init__(self, connection):
                pass

            def get_stock_weight_by_karat(self):
                harness.calls.append("inventory")
                return [{"karat_value": 21, "weight_grams": "100.000"}]

        @contextmanager
        def transaction():
            yield object()

        def news():
            if "news" in harness.fail:
                raise RuntimeError("boom")
            return {"available": True, "items": harness.news_items}

        self.service = MorningBriefService(Session(), dashboard=Dashboard, position=Position, transaction_factory=transaction, repository=Repo, inventory=Inventory, news=news)

    def brief(self):
        return self.service.brief()


class MorningBriefServiceTests(unittest.TestCase):
    def test_owner_gets_signals_from_every_part(self):
        result = Harness().brief()
        keys = [s["key"] for s in result["signals"]]
        self.assertEqual(set(keys), {"price_move", "cover_21", "idle_scrap", "below_min", "overdue"})      # six candidates, the least urgent (dead stock) is cut by the limit of five
        self.assertEqual(len(keys), 5)
        price = next(s for s in result["signals"] if s["key"] == "price_move")
        self.assertIn("نزل 3.00 بالمئة", price["text"])
        self.assertIn("1,240.000", price["text"])
        self.assertIn("3.3 يوم", next(s for s in result["signals"] if s["key"] == "cover_21")["text"])
        self.assertEqual(len(result["headlines"]), 3)
        self.assertEqual(result["disclaimer"], market_reading.DISCLAIMER)
        self.assertEqual(result["message"], "")

    def test_a_user_without_sales_stock_or_position_rights_gets_no_figures_of_those_parts(self):
        harness = Harness(snap=snapshot(can_see_sales=False, can_see_stock=False, can_see_balances=False), can_view=False)
        harness.snap.pop("overdue")
        result = harness.brief()
        text = json.dumps(result, ensure_ascii=False)
        for forbidden in ("1,240", "سعر شراء المحل", "المخزون", "كسر عيار", "ديون"):
            self.assertNotIn(forbidden, text)
        self.assertEqual(result["signals"], [])
        self.assertNotIn("position", harness.calls)
        self.assertNotIn("inventory", harness.calls)
        self.assertNotIn("repo", harness.calls)

    def test_one_failing_part_does_not_remove_the_others(self):
        harness = Harness()
        harness.fail = {"news"}
        result = harness.brief()
        self.assertEqual(result["headlines"], [])
        self.assertEqual(len(result["signals"]), 5)
        harness = Harness()
        harness.fail = {"repo"}
        keys = {s["key"] for s in harness.brief()["signals"]}
        self.assertTrue({"price_move", "below_min", "overdue"} <= keys)
        self.assertFalse({"cover_21", "idle_scrap"} & keys)

    def test_a_failing_position_only_removes_the_price_line(self):
        harness = Harness()
        harness.fail = {"position"}
        keys = {s["key"] for s in harness.brief()["signals"]}
        self.assertNotIn("price_move", keys)
        self.assertIn("cover_21", keys)

    def test_a_position_right_revoked_after_login_only_removes_the_price_line(self):
        harness = Harness()
        harness.fail = {"position_denied"}                                                  # can_view() still says yes, the database grants say no
        result = harness.brief()
        self.assertNotIn("price_move", {s["key"] for s in result["signals"]})
        self.assertIn("cover_21", {s["key"] for s in result["signals"]})
        self.assertEqual(len(result["headlines"]), 3)

    def test_a_failing_permission_probe_does_not_take_the_other_parts_with_it(self):
        harness = Harness()
        harness.can_view = RuntimeError("boom")                                             # can_view() itself raises
        keys = {s["key"] for s in harness.brief()["signals"]}
        self.assertNotIn("price_move", keys)
        self.assertIn("cover_21", keys)

    def test_a_failed_part_is_never_reported_as_all_calm_even_with_headlines(self):
        harness = Harness(snap=snapshot(below_min=[], dead_stock={"days": 180, "rows": []}, overdue={"customers": 0}, old_gold=[], price_series=[], readings={"gold": {"available": False}}))
        harness.sold = "300.000"
        harness.fail = {"repo"}
        result = harness.brief()
        self.assertEqual(result["signals"], [])
        self.assertEqual(len(result["headlines"]), 3)
        self.assertEqual(result["message"], FAILED)                                         # the stock check did not run: no false all-clear

    def test_signals_with_a_failed_part_say_the_summary_is_incomplete(self):
        harness = Harness()
        harness.fail = {"repo"}
        result = harness.brief()
        self.assertTrue(result["signals"])
        self.assertEqual(result["message"], PARTIAL)

    def test_a_user_who_was_offered_nothing_is_not_told_all_is_calm(self):
        harness = Harness(snap=snapshot(can_see_sales=False, can_see_stock=False, can_see_balances=False), can_view=False)
        harness.snap.pop("overdue")
        result = harness.brief()
        self.assertEqual((result["signals"], result["message"]), ([], ""))
        self.assertEqual(len(result["headlines"]), 3)

    def test_all_parts_failing_returns_the_message_not_an_exception(self):
        harness = Harness()
        harness.fail = {"dashboard", "news"}
        result = harness.brief()
        self.assertEqual((result["signals"], result["headlines"], result["message"]), ([], [], FAILED))

    def test_no_signals_without_failure_says_all_is_calm(self):
        harness = Harness(snap=snapshot(below_min=[], dead_stock={"days": 180, "rows": []}, overdue={"customers": 0}, old_gold=[], price_series=[], readings={"gold": {"available": False}}))
        harness.news_items, harness.sold = [], "300.000"                                   # 100 g at 10 g a day = 10 days: nothing to say
        result = harness.brief()
        self.assertEqual((result["signals"], result["message"]), ([], CALM))

    def test_headlines_are_at_most_three_and_keep_the_snapshot_order(self):
        result = Harness().brief()
        self.assertEqual([h["title"] for h in result["headlines"]], ["خبر 0", "خبر 1", "خبر 2"])
        self.assertEqual(set(result["headlines"][0]), {"title", "link", "time"})

    def test_a_stale_session_is_refused_not_swallowed(self):
        harness = Harness()
        with self.assertRaises(PermissionError):
            harness.service.brief(_expected_actor=Actor())


if __name__ == "__main__":
    unittest.main()
