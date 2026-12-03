"""Shop price entry (owner 2026-12-03): the GoldPriceViewModel and worker side of the sidebar price card. A fake price service, a real Qt event loop, no live database."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

from datetime import datetime, timedelta, timezone
from decimal import Decimal
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtTest import QTest

from app.session import AppSession
from app.viewmodels.gold_price_viewmodel import GoldPriceViewModel
from services.authentication_service import AuthenticationResult, _VERIFIED
from tests.test_gold_price_qml import FakeGoldPrices, QtPriceTestCase

SET = {"APP_LOGIN", "GOLD_PRICE_SET"}


class ShopFake(FakeGoldPrices):
    """The price service with the automatic reference and the shop price entry."""

    def __init__(self):
        super().__init__()
        self.shop = None
        self.reference_prices = ("5740.0000", "5800.0000")
        self.reference_at = datetime.now(timezone.utc) - timedelta(seconds=150)
        self.fail_with = None

    def snapshot(self):
        data = super().snapshot()
        if self.shop:
            data["prices"] = [{"karat": "21", "karat_id": "1", "shop_buy_price_per_gram": self.shop[0], "shop_sell_price_per_gram": self.shop[1], "provider_timestamp": "2026-12-03T09:00:00+00:00",
                               "derived": False, "derived_note": ""}]
        data["reference"] = {"buy21": self.reference_prices[0], "sell21": self.reference_prices[1], "at": self.reference_at.isoformat(), "range_egp": "30"}
        return data

    def set_shop_price(self, buy21, sell21, reason="", *, _expected_actor=None):
        self.actors.append(_expected_actor)
        self.calls.append(("shop", buy21, sell21, reason))
        if self.fail_with:
            raise self.fail_with
        self.shop, self.mode = (f"{Decimal(buy21):.4f}", f"{Decimal(sell21):.4f}"), "MANUAL"
        return self.snapshot()


class ShopPriceViewModelTests(QtPriceTestCase):
    def setUp(self):
        self.block = patch("database.connection.DatabaseConnection.connect", side_effect=AssertionError("Live database forbidden"))
        self.block.start()
        self.addCleanup(self.block.stop)
        self.session = AppSession()
        self.service = ShopFake()
        self.vm = GoldPriceViewModel(self.session, self.service)

    def tearDown(self):
        self.service.gate.set()
        self.session.logout()
        self.vm.shutdown()
        QTest.qWait(20)
        self.vm.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def ready(self, permissions=SET):
        result = AuthenticationResult(17, None, "موظف", frozenset(permissions), _VERIFIED)
        self.assertTrue(self.session._establish(result, int(self.session.generation)))
        self.wait_until(lambda: bool(self.vm.prices) and not self.vm.busy)

    # ---- the entry
    def test_the_price_goes_through_the_worker_with_the_session_actor_and_no_actor_from_qml(self):
        self.ready()
        self.assertTrue(self.vm.canSetPrice)
        self.assertTrue(self.vm.setShopPrice("5760", "5810"))
        self.wait_until(lambda: self.vm.mode == "MANUAL" and not self.vm.busy)
        self.assertEqual(self.service.calls[-1], ("shop", "5760", "5810", ""))
        self.assertIs(self.service.actors[-1], self.session.current_actor())
        self.assertEqual((self.vm.headlineBuy, self.vm.headlineSell), ("5,760", "5,810"))
        self.assertEqual(self.vm.successMessage, "تم اعتماد السعر وإرسال التغيير للمدير")
        self.assertEqual(self.vm.errorMessage, "")

    def test_without_the_right_nothing_is_sent_even_for_a_manager(self):
        self.ready({"APP_LOGIN", "SETTINGS_MANAGE"})
        self.assertFalse(self.vm.canSetPrice)
        self.assertFalse(self.vm.setShopPrice("5760", "5810"))
        self.assertIn("صلاحية", self.vm.errorMessage)
        self.assertEqual([c for c in self.service.calls if c[0] == "shop"], [])

    def test_empty_fields_and_a_logged_out_session_are_refused_in_arabic(self):
        self.ready()
        self.assertFalse(self.vm.setShopPrice("", "5810"))
        self.assertIn("أدخل", self.vm.errorMessage)
        self.assertEqual(self.vm.shopMessage, self.vm.errorMessage)                                  # the card shows it too
        self.session.logout()
        self.assertFalse(self.vm.setShopPrice("5760", "5810"))
        self.assertIn("الدخول", self.vm.errorMessage)
        self.assertEqual([c for c in self.service.calls if c[0] == "shop"], [])

    def test_a_service_refusal_is_shown_in_arabic_and_an_unexpected_failure_is_sanitized(self):
        self.ready()
        self.service.fail_with = ValueError("سعر بيع المحل يجب ألا يقل عن سعر شراء المحل.")
        self.vm.setShopPrice("5810", "5760")
        self.wait_until(lambda: not self.vm.busy)
        self.assertEqual(self.vm.errorMessage, "سعر بيع المحل يجب ألا يقل عن سعر شراء المحل.")
        self.assertEqual((self.vm.shopMessage, self.vm.shopMessageIsError), ("سعر بيع المحل يجب ألا يقل عن سعر شراء المحل.", True))
        self.service.fail_with = RuntimeError("private DB or credential details")
        self.vm.setShopPrice("5760", "5810")
        self.wait_until(lambda: not self.vm.busy)
        self.assertNotIn("private", self.vm.errorMessage)
        self.assertIn("تعذر", self.vm.errorMessage)

    def test_in_manual_mode_the_periodic_read_is_the_refresh_that_records_the_automatic_reference(self):
        self.ready()
        self.vm.setShopPrice("5760", "5810")
        self.wait_until(lambda: self.vm.mode == "MANUAL" and not self.vm.busy)
        before = [c for c in self.service.calls if c == ("refresh",)]
        self.vm.refresh()
        self.wait_until(lambda: not self.vm.busy)
        self.assertEqual(len([c for c in self.service.calls if c == ("refresh",)]), len(before) + 1)      # without it the automatic quotes are never recorded and every comparison says «غير متاح»

    # ---- what the card shows
    def test_the_automatic_price_is_shown_for_information_with_its_age(self):
        self.ready()
        self.assertEqual((self.vm.autoBuy21, self.vm.autoSell21, self.vm.rangeEgp), ("5,740", "5,800", "30"))
        self.assertEqual(self.vm.autoAgeText, "دقيقتين")
        self.service.reference_at = datetime.now(timezone.utc) - timedelta(seconds=20)
        self.vm.refresh()
        self.wait_until(lambda: not self.vm.busy)
        self.assertEqual(self.vm.autoAgeText, "20 ثانية")

    def test_without_an_automatic_price_the_card_shows_dashes_never_a_zero(self):
        self.ready()
        with patch.object(ShopFake, "snapshot", lambda s: {**FakeGoldPrices.snapshot(s), "reference": {"buy21": None, "sell21": None, "at": None, "range_egp": "30"}}):
            self.vm.refresh()
            self.wait_until(lambda: not self.vm.busy)
        self.assertEqual((self.vm.autoBuy21, self.vm.autoSell21, self.vm.autoAgeText), ("—", "—", "—"))

    def test_the_reference_survives_a_manager_activation_that_does_not_carry_one(self):
        self.ready()
        self.assertEqual(self.vm.autoBuy21, "5,740")
        self.vm._completed(self.vm._request, str(self.session.generation), "manual", {"mode": "MANUAL", "status": "FRESH", "prices": [], "warnings": [], "refresh_seconds": 60}, "")
        self.assertEqual(self.vm.autoBuy21, "5,740")

    def test_the_live_difference_is_computed_here_in_words_and_flags_the_range(self):
        self.ready()
        self.assertEqual(self.vm.shopPriceDifference("5760", "5810"), "الفرق عن التلقائي: شراء أعلى بـ 20.00 ج • بيع أعلى بـ 10.00 ج")
        self.assertFalse(self.vm.shopPriceOutOfRange("5760", "5810"))
        far = self.vm.shopPriceDifference("5800", "5850")
        self.assertIn("أبعد من 30 ج", far)
        self.assertTrue(self.vm.shopPriceOutOfRange("5800", "5850"))
        self.assertFalse(self.vm.shopPriceOutOfRange("5770", "5830"))                          # exactly 30 is inside
        for text in (self.vm.shopPriceDifference("5760", "5810"), far):
            self.assertNotRegex(text, r"[+\-−%]")

    def test_the_fields_start_from_the_current_price_without_thousands_separators(self):
        self.ready()
        self.assertEqual((self.vm.entryBuy, self.vm.entrySell), ("6125", "6225"))                   # the fake's 21K price: what the employee overwrites
        self.vm.setShopPrice("5760", "5810")
        self.wait_until(lambda: self.vm.mode == "MANUAL" and not self.vm.busy)
        self.assertEqual((self.vm.entryBuy, self.vm.entrySell), ("5760", "5810"))

    def test_thousands_separators_typed_in_the_fields_are_understood(self):
        self.ready()
        self.assertEqual(self.vm.shopPriceDifference("5,760", "5,810"), "الفرق عن التلقائي: شراء أعلى بـ 20.00 ج • بيع أعلى بـ 10.00 ج")
        self.assertTrue(self.vm.setShopPrice("5,760", " 5,810 "))
        self.wait_until(lambda: self.vm.mode == "MANUAL" and not self.vm.busy)
        self.assertEqual(self.service.calls[-1], ("shop", "5760", "5810", ""))                       # the service gets plain numbers

    # ---- review fixes 2026-12-03
    def test_a_decimal_comma_is_not_a_thousands_separator_and_nothing_is_sent(self):
        self.ready()
        self.assertEqual(self.vm.shopPriceDifference("5810,5", "5900"), "")                           # "5810,5" must never become 58105
        self.assertFalse(self.vm.shopPriceOutOfRange("5810,5", "5900"))
        self.assertFalse(self.vm.setShopPrice("5810,5", "5900"))
        self.assertIn("أدخل", self.vm.errorMessage)
        self.assertEqual([c for c in self.service.calls if c[0] == "shop"], [])
        self.assertNotEqual(self.vm.shopPriceDifference("5,760", "5,810"), "")                        # a real thousands group is understood
        self.assertNotEqual(self.vm.shopPriceDifference("5760\u066b5", "5810"), "")                   # the Arabic decimal separator
        self.assertEqual(self.vm.shopPriceDifference("1,23,456", "5810"), "")                         # a wrong grouping is not guessed

    def test_a_huge_number_never_raises_into_qml_and_is_never_sent(self):
        self.ready()
        self.assertEqual(self.vm.shopPriceDifference("1e30", "1e30"), "")
        self.assertFalse(self.vm.shopPriceOutOfRange("1e30", "1e30"))
        self.assertFalse(self.vm.setShopPrice("1e30", "1e30"))
        self.assertIn("أدخل", self.vm.errorMessage)
        self.assertEqual([c for c in self.service.calls if c[0] == "shop"], [])

    def test_a_save_pressed_during_a_refresh_is_queued_and_sent_exactly_once(self):
        self.ready()
        self.service.gate.clear()
        self.vm.refresh()
        self.wait_until(lambda: self.vm.busy)
        self.assertTrue(self.vm.setShopPrice("5760", "5810"))                                         # the employee is never blocked by the provider call
        self.assertIn("بعد انتهاء", self.vm.shopMessage)
        self.assertTrue(self.vm.shopBusy)
        self.assertFalse(self.vm.setShopPrice("5760", "5810"))                                        # a second press while it waits: one save only
        self.service.gate.set()
        self.wait_until(lambda: self.vm.mode == "MANUAL" and not self.vm.busy and not self.vm.shopBusy)
        self.assertEqual(len([c for c in self.service.calls if c[0] == "shop"]), 1)
        self.assertEqual((self.vm.shopMessage, self.vm.shopMessageIsError), ("تم اعتماد السعر وإرسال التغيير للمدير", False))

    def test_the_shop_message_belongs_to_the_shop_save_only(self):
        self.ready()
        self.vm.setShopPrice("5760", "5810")
        self.wait_until(lambda: self.vm.mode == "MANUAL" and not self.vm.busy)
        self.service.fail = True                                                                       # a later provider refresh fails
        self.vm.refresh()
        self.wait_until(lambda: not self.vm.busy)
        self.assertEqual((self.vm.shopMessage, self.vm.shopMessageIsError), ("تم اعتماد السعر وإرسال التغيير للمدير", False))

    def test_a_new_session_clears_the_queue_the_message_and_changes_the_epoch(self):
        self.ready()
        before = self.vm.entryEpoch
        self.service.gate.clear()
        self.vm.refresh()
        self.wait_until(lambda: self.vm.busy)
        self.vm.setShopPrice("5760", "5810")
        self.session.logout()
        self.assertGreater(self.vm.entryEpoch, before)
        self.assertEqual((self.vm.shopMessage, self.vm.shopBusy), ("", False))
        self.service.gate.set()
        QTest.qWait(150)
        self.assertEqual([c for c in self.service.calls if c[0] == "shop"], [])                       # the previous user's queued price is never sent

    def test_a_price_far_from_the_automatic_one_is_flagged_live_and_refused_before_any_worker_starts(self):
        self.ready()
        self.assertFalse(self.vm.shopPriceBlocked("5760", "5810"))
        self.assertTrue(self.vm.shopPriceBlocked("581", "586"))
        text = self.vm.shopPriceDifference("581", "586")
        self.assertIn("10 بالمئة", text)
        self.assertNotRegex(text, r"[+\-−%]")
        self.assertTrue(self.vm.shopPriceOutOfRange("581", "586"))
        self.assertFalse(self.vm.setShopPrice("581", "586"))
        self.assertIn("10 بالمئة", self.vm.errorMessage)
        self.assertEqual((self.vm.shopMessage, self.vm.shopMessageIsError), (self.vm.errorMessage, True))
        self.assertEqual([c for c in self.service.calls if c[0] == "shop"], [])

    def test_without_an_automatic_price_the_price_in_force_is_the_yardstick_in_the_live_line(self):
        self.ready()
        with patch.object(ShopFake, "snapshot", lambda s: {**FakeGoldPrices.snapshot(s), "reference": {"buy21": None, "sell21": None, "at": None, "range_egp": "30"}}):
            self.vm.refresh()
            self.wait_until(lambda: not self.vm.busy)
        self.assertTrue(self.vm.shopPriceBlocked("612", "622"))                                     # the fake's price in force is 6125 / 6225
        self.assertIn("الحالي", self.vm.shopPriceDifference("612", "622"))
        self.assertFalse(self.vm.shopPriceBlocked("6130", "6230"))

    def test_the_live_difference_never_raises_into_qml(self):
        self.ready()
        self.assertEqual(self.vm.shopPriceDifference("", ""), "")
        self.assertEqual(self.vm.shopPriceDifference("abc", "5810"), "")
        self.assertEqual(self.vm.shopPriceDifference("5810", "5760"), "سعر البيع يجب ألا يقل عن سعر الشراء.")
        self.assertFalse(self.vm.shopPriceOutOfRange("abc", "5810"))
        with patch.object(ShopFake, "snapshot", lambda s: {**FakeGoldPrices.snapshot(s), "reference": {"buy21": None, "sell21": None, "at": None, "range_egp": "30"}}):
            self.vm.refresh()
            self.wait_until(lambda: not self.vm.busy)
        self.assertEqual(self.vm.shopPriceDifference("5760", "5810"), "السعر التلقائي غير متاح للمقارنة")
        self.assertFalse(self.vm.shopPriceOutOfRange("5760", "5810"))


if __name__ == "__main__":
    unittest.main()
