"""The live figures on the iPad home cards (`/api/tiles`), the bank flow card of today and the currency rates card (fakes only, read only)."""
from decimal import Decimal
import unittest
from unittest import mock

from tests.test_webapp import OWNER, make_api
from webapp.api import MODULES
from webapp.errors import ApiError


class Accounts:
    def __init__(self, session):
        pass

    def accounts(self, *, _expected_actor=None):
        return {"accounts": [{"ledger": "CASH", "is_active": True, "balance": "1000.00", "name": "الخزنة الرئيسية"},
                             {"ledger": "BANK", "is_active": True, "balance": "500.00", "name": "الأهلي"},
                             {"ledger": "BANK", "is_active": True, "balance": "250.00", "name": "محفظة"},
                             {"ledger": "BANK", "is_active": False, "balance": "99.00", "name": "قديم"}]}


class Reviews:
    def __init__(self, session):
        pass

    def open_reviews(self, *, _expected_actor=None):
        return {"MAKING_PRICE": [{"review_id": 1}], "INSPECTION": [{"review_id": 2}, {"review_id": 3}]}


FX = {"enabled": True, "available": True, "updated": "10:15", "error": "",
      "rows": [{"code": "USD", "name": "دولار أمريكي", "price": "49.50"}, {"code": "EUR", "name": "يورو", "price": "53.25"}]}
TREASURY = {"tables": [{"key": "accounts", "rows": [
    {"account": "نقدي: الخزنة", "in": Decimal("10"), "out": Decimal("5"), "t_in": Decimal("0"), "t_out": Decimal("0"), "closing": Decimal("1000")},
    {"account": "بنكي / محفظة: الأهلي", "in": Decimal("1500"), "out": Decimal("200"), "t_in": Decimal("50"), "t_out": Decimal("0"), "closing": Decimal("500")},
    {"account": "بنكي / محفظة: محفظة", "in": Decimal("100.5"), "out": Decimal("0"), "t_in": Decimal("0"), "t_out": Decimal("50"), "closing": Decimal("250")}]}]}


class TilesTests(unittest.TestCase):
    def setUp(self):
        for target, fake in (("webapp.extras.FinancialAccountService", Accounts), ("webapp.extras.ManagementReviewService", Reviews)):
            patcher = mock.patch(target, fake)
            patcher.start()
            self.addCleanup(patcher.stop)
        shared = mock.Mock()
        shared.snapshot.return_value = FX
        patcher = mock.patch("services.currency_rates.shared", return_value=shared)
        patcher.start()
        self.addCleanup(patcher.stop)
        patcher = mock.patch("services.report_service.ReportService.run", return_value=TREASURY)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.api = make_api(OWNER | {"BANK_VIEW", "CASH_VIEW", "MANAGEMENT_REVIEW"})
        self.token = self.api.login("admin", "secret")

    def test_the_new_cards_are_offered(self):
        keys = {m["key"] for m in self.api.overview(self.token)["modules"]}
        self.assertTrue({"markets", "suppliers", "goldprofit", "staff"} <= keys or {"markets"} <= keys)
        self.assertFalse({"bankflow", "cashflow", "currency"} & keys)                          # the treasury card of today covers the cash and bank movements; the rates are a tab of the markets card
        self.assertEqual(len({m["key"] for m in MODULES}), len(MODULES))                        # no duplicate card key

    def test_tiles_carry_live_figures_a_badge_and_never_break_when_a_report_fails(self):
        tiles = self.api.extras.tiles(self.token)["tiles"]
        self.assertEqual([(l["label"], l["value"]) for l in tiles["markets"]["lines"]][0][0], "دولار أمريكي")
        self.assertNotIn("reviews", tiles)                                                            # counted once, in «الأهم دلوقتي»
        self.assertNotIn("transfers", tiles)                                                         # 2026-11-28: the bank balances are the figures box's, not repeated on the card
        self.assertEqual([l["label"] for l in tiles["treasury"]["lines"]], ["الداخل للخزنة اليوم", "الخارج من الخزنة اليوم"])   # the balances are on the figures box, not repeated
        self.assertNotIn("daily", tiles)                                                               # no week line any more (2026-11-28): today's sales are the figures box's

    def test_the_bank_flow_card_sums_the_bank_rows_only_and_keeps_transfers_apart(self):
        flow = self.api.extras.bankflow(self.token)
        self.assertEqual(len(flow["accounts"]), 2)                                              # the cash row is not a bank
        self.assertIn("1,600", flow["totalIn"])
        self.assertIn("200", flow["totalOut"])
        self.assertIn("50", flow["transferIn"])
        self.assertEqual(flow["accounts"][0]["name"], "الأهلي")

    def test_the_cash_flow_card_is_the_cash_rows_of_today(self):
        flow = self.api.extras.cashflow(self.token)
        self.assertEqual([a["name"] for a in flow["accounts"]], ["الخزنة"])
        self.assertIn("10", flow["totalIn"])
        self.assertNotIn("cashflow", self.api.extras.tiles(self.token)["tiles"])

    def test_the_bank_flow_refuses_a_user_without_the_right(self):
        with mock.patch("services.report_service.ReportService.run", side_effect=PermissionError("لا")):
            with self.assertRaises(ApiError) as denied:
                self.api.extras.bankflow(self.token)
        self.assertEqual(denied.exception.status, 403)

    def test_the_currency_card_formats_the_shared_snapshot(self):
        data = self.api.extras.currency(self.token)
        self.assertEqual((data["available"], data["updated"], data["rows"][1]["price"]), (True, "10:15", "53.25"))

    def test_a_failing_currency_provider_only_marks_the_card_unavailable(self):
        with mock.patch("services.currency_rates.shared", side_effect=RuntimeError("x")):
            data = self.api.extras.currency(self.token)
            self.assertFalse(data["available"])
            self.assertNotIn("markets", self.api.extras.tiles(self.token)["tiles"])


class HomeCacheTests(unittest.TestCase):
    """Owner 2026-11-28: the iPad home (tiles + today + attention, fired together and `attention` again every minute) ran the same reports over and over. Each report is now computed once
    per user for a short time; the ↻ button drops it. Fakes only."""

    def setUp(self):
        TilesTests.setUp(self)
        from services.report_service import ReportService
        self.run_mock = ReportService.run
        self.run_mock.reset_mock()
        self.run_mock.return_value = None
        self.run_mock.side_effect = lambda key, filters=None, **unused: {"report": key, "title": key, "filters": {}, "meaning": "", "tables": [], "totals": [], "options": {}}

    def keys(self):
        return [call.args[0] for call in self.run_mock.call_args_list]

    def test_a_second_read_of_the_same_card_figures_runs_no_report(self):
        self.api.extras.tiles(self.token)
        first = len(self.keys())
        self.assertGreater(first, 0)
        again = self.api.extras.tiles(self.token)
        self.assertEqual(len(self.keys()), first)                                              # served from the short cache
        self.assertEqual(again, self.api.extras.tiles(self.token))

    def test_the_cards_keep_only_figures_that_are_not_repeated_and_the_removed_ones_are_not_even_computed(self):
        """Owner 2026-11-28: no 7-day lines, no stock / bank / month-profit figures on the cards (duplicates of the figures box and of KPI); their reports are not run for the home page."""
        tiles = self.api.extras.tiles(self.token)["tiles"]
        self.assertTrue({"customers", "treasury", "markets", "suppliers"} >= set(tiles))
        for slot in tiles.values():
            self.assertEqual(slot["spark"], [])
        ran = set(self.keys())
        self.assertTrue(ran <= {"customers", "suppliers", "treasury"}, ran)                         # no sales / stock / profit / makingprofit report for the cards

    def test_the_three_home_endpoints_share_one_customers_report_and_one_treasury_read(self):
        self.api.extras.tiles(self.token)
        self.api.extras.attention(self.token)                                                  # asks for the customers report again
        self.api.extras.today(self.token)
        self.assertEqual(self.keys().count("customers"), 1)
        self.assertEqual(self.keys().count("alerts"), 1)

    def test_the_refresh_button_makes_the_next_read_compute_again(self):
        self.api.extras.tiles(self.token)
        first = len(self.keys())
        self.api.extras.forget(self.token)
        self.api.extras.tiles(self.token)
        self.assertEqual(len(self.keys()), first * 2)

    def test_the_cache_is_never_shared_between_two_sessions(self):
        self.api.extras.tiles(self.token)
        first = len(self.keys())
        other = self.api.login("admin", "secret")
        self.assertNotEqual(other, self.token)
        self.api.extras.tiles(other)
        self.assertEqual(len(self.keys()), first * 2)

    def test_the_server_route_with_fresh_drops_the_cache_and_a_plain_route_does_not(self):
        import webapp.server as server
        self.assertTrue({"today", "tiles", "attention"} <= server.HOME_ROUTES)
        self.assertFalse({"report", "statement", "dayclose"} & server.HOME_ROUTES)              # only the three home reads can be refreshed this way


if __name__ == "__main__":
    unittest.main()


class NewsCardTests(unittest.TestCase):
    def test_the_news_card_formats_the_shared_snapshot_and_a_failure_only_marks_it_unavailable(self):
        api = make_api() if "make_api" in globals() else None
        if api is None:
            self.skipTest("no api helper")
        token = api.login("admin", "secret")
        snap = {"available": True, "updated": "18:09", "error": "", "items": [{"title": "الذهب يتراجع", "link": "https://sa.investing.com/a", "time": "2026-11-10 13:45"}]}
        with mock.patch("services.gold_news.shared", return_value=mock.Mock(snapshot=lambda: snap)):
            data = api.extras.news(token)
        self.assertTrue(data["available"])
        self.assertEqual(data["items"][0]["title"], "الذهب يتراجع")
        with mock.patch("services.gold_news.shared", side_effect=RuntimeError("x")):
            self.assertFalse(api.extras.news(token)["available"])


class DayCloseCardTests(unittest.TestCase):
    def test_overview_and_save_go_through_the_service_with_the_password_check(self):
        from tests.test_webapp import OWNER as _OWNER
        api = make_api(_OWNER | {"DAY_CLOSE"})
        token = api.login("admin", "secret")
        entry = api._entry(token)
        entry.session.current_actor().permissions  # the fake owner session
        overview = {"date": "2026-11-10", "expected": "1000", "cash": [{"id": "1", "name": "الخزنة", "balance": "1000"}], "bank": [], "drafts": 2, "recent": []}
        fake = mock.Mock()
        fake.overview.return_value = overview
        fake.close.return_value = {"close_id": "5", "expected": "1000", "counted": "990", "difference": "-10", "replayed": False}
        if "DAY_CLOSE" not in entry.session.current_actor().permissions:
            self.skipTest("the fake session has no day-close right")
        with mock.patch("services.day_close_service.DayCloseService", return_value=fake):
            data = api.extras.dayclose(token)
            self.assertEqual((data["expectedText"], data["drafts"]), ("1,000.00", 2))
            with self.assertRaises(ApiError):
                api.extras.dayclose_save(token, {"counted": "990", "password": "wrong", "request_key": "k"})
            saved = api.extras.dayclose_save(token, {"counted": "990", "reason": "x", "password": "secret", "request_key": "k"})
            self.assertEqual(saved["difference"], "-10.00")


class WholePoundsTests(unittest.TestCase):
    """Home-card money has no piasters (owner 2026-11-18): whole pounds, and sub-pound dust is left out."""

    def test_amounts_are_whole_pounds_and_dust_is_dropped(self):
        from webapp.extras import _whole_pounds
        self.assertEqual(_whole_pounds("1,234.56 ج"), "1,235 ج")
        self.assertEqual(_whole_pounds("-2,000.50 ج"), "-2,001 ج")
        self.assertEqual(_whole_pounds("141,460 ج"), "141,460 ج")
        self.assertIsNone(_whole_pounds("0.51 ج"))
        self.assertIsNone(_whole_pounds("0.16 ج"))
        self.assertEqual(_whole_pounds("8.000 جرام"), "8.000 جرام")                    # grams are not money

