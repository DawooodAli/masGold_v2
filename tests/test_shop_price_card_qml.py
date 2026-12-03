"""Shop price entry (owner 2026-12-03): the real Main.qml sidebar card with the two price fields, the automatic price line and the save button, clicked with real mouse and key events at 1440x900, 1280x800
and 1080x680. A fake price service, no live database."""
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
os.environ.setdefault("QML_DISABLE_DISK_CACHE", "1")

from pathlib import Path
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QMetaObject, QObject, QPointF, Qt
from PySide6.QtGui import QKeyEvent
from PySide6.QtQml import QQmlExpression
from PySide6.QtTest import QTest

from main import ApplicationController, create_operational_viewmodels
from services.authentication_service import AuthenticationResult, _VERIFIED
from tests import test_authentication_qml as authentication_fixture
from tests.test_gold_price_qml import QtPriceTestCase
from tests.test_shop_price_viewmodel import ShopFake

SIZES = ((1440, 900), (1280, 800), (1080, 680))
SET = {"APP_LOGIN", "GOLD_PRICE_SET"}


class ShopPriceCardTests(QtPriceTestCase):
    def setUp(self):
        self.block = patch("database.connection.DatabaseConnection.connect", side_effect=AssertionError("Live database forbidden"))
        self.block.start()
        self.addCleanup(self.block.stop)
        self.service = ShopFake()
        self.auth = authentication_fixture.FakeAuthentication()

        def factory():
            empty = authentication_fixture.EmptyService
            with patch("app.viewmodels.master_data_viewmodel.MasterDataService", empty), \
                 patch("app.viewmodels.inventory_viewmodel.InventoryService", empty), \
                 patch("app.viewmodels.old_gold_conversion_viewmodel.OldGoldConversionService", empty), \
                 patch("app.viewmodels.barcode_viewmodel.BarcodePrintService", empty):
                return create_operational_viewmodels()
        self.controller = ApplicationController(self.app, authentication_service=self.auth, operational_factory=factory, gold_price_service=self.service)
        self.wait_until(lambda: self.controller.state == "LOGIN")

    def tearDown(self):
        self.service.gate.set()
        self.controller.authentication.shutdown()
        self.controller.gold_prices.shutdown()
        for engine in (self.controller.login_engine, self.controller.setup_engine):
            for root in engine.rootObjects():
                root.hide()
        QTest.qWait(30)
        self.controller.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    def open_card(self, permissions=SET):
        session = self.controller.session
        self.assertTrue(session._establish(AuthenticationResult(17, None, "موظف", frozenset(permissions), _VERIFIED), int(session.generation)))
        self.controller._open_operational()
        self.wait_until(lambda: bool(self.controller.gold_prices.prices) and not self.controller.gold_prices.busy)
        self.root = self.controller.operational_engine.rootObjects()[0]
        self.vm = self.controller.gold_prices
        self.warnings = []
        self.controller.operational_engine.warnings.connect(lambda errors: self.warnings.extend(e.toString() for e in errors))
        QTest.qWait(100)

    def item(self, name):
        found = self.root.findChild(QObject, name)
        self.assertIsNotNone(found, name)
        return found

    def assert_inside(self, name):
        """The item is visible and inside the window. A long label wraps one frame after it appears, so the geometry is polled for up to a second before it is judged."""
        item = self.item(name)
        self.assertTrue(item.property("visible"), name)
        for _ in range(50):
            point = item.mapToScene(QPointF(0, 0))
            if (point.x() >= -1 and point.y() >= -1 and point.x() + item.width() <= self.root.width() + 1 and point.y() + item.height() <= self.root.height() + 1):
                break
            QTest.qWait(20)
        self.assertGreaterEqual(point.x(), -1, name)
        self.assertGreaterEqual(point.y(), -1, name)
        self.assertLessEqual(point.x() + item.width(), self.root.width() + 1, name)
        self.assertLessEqual(point.y() + item.height(), self.root.height() + 1, name)

    def click(self, name):
        QTest.qWait(40)
        item = self.item(name)
        self.assertTrue(item.property("visible"), name)
        self.assertTrue(item.property("enabled"), name)
        self.assert_inside(name)
        point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        QTest.mouseClick(self.root, Qt.LeftButton, Qt.NoModifier, point)
        QTest.qWait(40)

    def type_into(self, name, text):
        self.click(name)
        QTest.keyClick(self.root, Qt.Key_A, Qt.ControlModifier)
        for char in text:
            for kind in (QEvent.KeyPress, QEvent.KeyRelease):
                QCoreApplication.sendEvent(self.root, QKeyEvent(kind, 0, Qt.NoModifier, char))
        QTest.qWait(40)

    def resize(self, width, height):
        self.root.setProperty("width", width)
        self.root.setProperty("height", height)
        QTest.qWait(120)

    def shot(self, name):
        target = os.getenv("MASGOLD_UI_REVIEW_DIR")                                             # an optional look at the real window (not an assertion)
        if target:
            Path(target).mkdir(parents=True, exist_ok=True)
            self.root.grabWindow().save(str(Path(target) / f"{name}.png"))

    # ---- the card
    def test_the_card_shows_two_price_fields_the_automatic_line_and_no_mode_switch_at_all_sizes(self):
        self.open_card()
        for width, height in SIZES:
            self.resize(width, height)
            for name in ("goldPriceArea", "shopBuyField", "shopSellField", "goldTopAutoLine", "goldTopStatus", "logoutButton"):
                self.assert_inside(name)                                                         # the user row below the card is never pushed out of the window
            self.assertFalse(self.item("shopPriceSave").property("visible"))                    # nothing edited yet: no button, no difference line
            self.assertFalse(self.item("shopPriceDiff").property("visible"))
            self.shot(f"shop-price-card-idle-{width}x{height}")
        self.assertEqual((self.item("shopBuyField").property("text"), self.item("shopSellField").property("text")), ("6125", "6225"))     # the current price
        self.assertIn("5,740", self.item("goldTopAutoLine").property("text"))
        self.assertIn("5,800", self.item("goldTopAutoLine").property("text"))
        self.assertIn("للمعلومية", self.item("goldTopAutoLine").property("text"))
        self.assertIsNone(self.root.findChild(QObject, "goldTopMode_AUTO"))                      # the تلقائي / يدوي switch is gone
        self.assertIsNone(self.root.findChild(QObject, "goldTopMode_MANUAL"))
        self.assertEqual(self.warnings, [])

    def test_the_typed_prices_are_centered_in_their_fields(self):
        """Owner 2026-12-03: the price sits in the middle of its field."""
        self.open_card()
        engine = self.controller.operational_engine
        for name in ("shopBuyField", "shopSellField"):
            field = self.item(name)
            centered = QQmlExpression(engine.contextForObject(field), field, "horizontalAlignment === TextInput.AlignHCenter")      # the enum has no Python converter: ask QML itself
            self.assertTrue(centered.evaluate()[0], name)                                                                    # (value, isUndefined)

    def test_typing_two_prices_shows_the_live_difference_and_the_button_saves_them(self):
        self.open_card()
        for width, height in SIZES:
            self.resize(width, height)
            self.type_into("shopBuyField", "5760")
            self.type_into("shopSellField", "5810")
            self.assertEqual(self.item("shopPriceDiff").property("value"), "الفرق عن التلقائي: شراء أعلى بـ 20.00 ج • بيع أعلى بـ 10.00 ج")
            for name in ("shopPriceDiff", "shopPriceSave", "logoutButton"):
                self.assert_inside(name)                                                         # the edit state fits too
            self.shot(f"shop-price-card-edit-{width}x{height}")
            self.type_into("shopBuyField", "6125")                                               # back to the current price: nothing to save
            self.type_into("shopSellField", "6225")
            self.assertFalse(self.item("shopPriceSave").property("visible"))
        self.resize(1080, 680)
        self.type_into("shopBuyField", "5760")
        self.type_into("shopSellField", "5810")
        self.click("shopPriceSave")
        self.wait_until(lambda: self.vm.mode == "MANUAL" and not self.vm.busy)
        self.assertEqual(self.service.calls[-1], ("shop", "5760", "5810", ""))
        self.assertIs(self.service.actors[-1], self.controller.session.current_actor())
        self.assertEqual((self.item("shopBuyField").property("text"), self.item("shopSellField").property("text")), ("5760", "5810"))
        self.assertFalse(self.item("shopPriceSave").property("visible"))                         # saved: the card is quiet again
        self.assertEqual(self.item("shopPriceMessage").property("value"), "تم اعتماد السعر وإرسال التغيير للمدير")
        self.shot("shop-price-card-saved-1080x680")

    def test_beyond_thirty_the_line_changes_colour_and_says_so_but_the_price_can_still_be_saved(self):
        self.open_card()
        self.resize(1080, 680)
        self.type_into("shopBuyField", "5770")
        self.type_into("shopSellField", "5830")
        calm = self.item("shopPriceDiff").property("color")
        self.type_into("shopBuyField", "5800")
        self.type_into("shopSellField", "5850")
        self.assertIn("أبعد من 30 ج", self.item("shopPriceDiff").property("value"))
        self.assertNotEqual(self.item("shopPriceDiff").property("color"), calm)
        self.assert_inside("shopPriceSave")
        self.shot("shop-price-card-urgent-1080x680")
        self.click("shopPriceSave")
        self.wait_until(lambda: self.vm.mode == "MANUAL" and not self.vm.busy)
        self.assertEqual(self.service.calls[-1], ("shop", "5800", "5850", ""))

    def test_a_service_refusal_is_shown_under_the_card_and_the_fields_keep_what_was_typed(self):
        self.open_card()
        self.resize(1080, 680)
        self.service.fail_with = ValueError("سعر بيع المحل يجب ألا يقل عن سعر شراء المحل.")
        self.type_into("shopBuyField", "5810")
        self.type_into("shopSellField", "5760")
        self.click("shopPriceSave")
        self.wait_until(lambda: not self.vm.busy)
        self.assertIn("يجب ألا يقل", self.item("shopPriceMessage").property("value"))
        self.assertEqual((self.item("shopBuyField").property("text"), self.item("shopSellField").property("text")), ("5810", "5760"))
        self.assertTrue(self.item("shopPriceSave").property("visible"))                          # still dirty: the employee can correct and press again
        self.assert_inside("shopPriceMessage")

    def test_the_typed_prices_do_not_survive_a_new_session(self):
        """Review 2026-12-03: the sidebar stays alive across a session change; a price typed by one user must not wait for the next one."""
        self.open_card()
        self.resize(1080, 680)
        self.type_into("shopBuyField", "5900")
        self.type_into("shopSellField", "5950")
        self.assertTrue(self.item("shopPriceSave").property("visible"))
        self.vm._session_changed()
        self.wait_until(lambda: not self.item("shopPriceSave").property("visible"))
        self.wait_until(lambda: (self.item("shopBuyField").property("text"), self.item("shopSellField").property("text")) == ("6125", "6225") and not self.vm.busy)     # the new session reloads the price
        self.assertFalse(self.item("shopPriceMessage").property("visible"))

    def test_a_price_changed_by_a_colleague_while_editing_is_flagged_and_the_typed_text_is_kept(self):
        self.open_card()
        self.resize(1080, 680)
        self.assertFalse(self.item("shopPriceMoved").property("visible"))
        self.type_into("shopBuyField", "5760")
        self.type_into("shopSellField", "5810")
        self.service.shop = ("6300.0000", "6350.0000")                                               # someone else saved meanwhile
        self.vm.refresh()
        self.wait_until(lambda: self.item("shopPriceMoved").property("visible"))
        self.assertIn("6300", self.item("shopPriceMoved").property("value"))
        self.assertIn("6350", self.item("shopPriceMoved").property("value"))
        self.assertEqual((self.item("shopBuyField").property("text"), self.item("shopSellField").property("text")), ("5760", "5810"))
        self.assert_inside("shopPriceMoved")
        self.assert_inside("logoutButton")

    def test_the_enter_key_saves_like_the_button(self):
        self.open_card()
        self.resize(1080, 680)
        self.type_into("shopBuyField", "5760")
        self.type_into("shopSellField", "5810")
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: self.vm.mode == "MANUAL" and not self.vm.busy)
        self.assertEqual(self.service.calls[-1], ("shop", "5760", "5810", ""))

    def test_the_save_button_is_not_dead_while_the_provider_refresh_runs(self):
        self.open_card()
        self.resize(1080, 680)
        self.type_into("shopBuyField", "5760")
        self.type_into("shopSellField", "5810")
        self.service.gate.clear()
        self.vm.refresh()
        self.wait_until(lambda: self.vm.busy)
        self.assertTrue(self.item("shopPriceSave").property("enabled"))
        self.click("shopPriceSave")
        self.assertIn("بعد انتهاء", self.item("shopPriceMessage").property("value"))
        self.assertFalse(self.item("shopPriceSave").property("enabled"))                              # a second click while it waits is not possible
        self.service.gate.set()
        self.wait_until(lambda: self.vm.mode == "MANUAL" and not self.vm.busy and not self.vm.shopBusy)
        self.assertEqual(len([c for c in self.service.calls if c[0] == "shop"]), 1)

    def test_the_difference_line_follows_the_automatic_price_when_it_changes(self):
        self.open_card()
        self.resize(1080, 680)
        self.type_into("shopBuyField", "5760")
        self.type_into("shopSellField", "5810")
        calm = self.item("shopPriceDiff").property("value")
        self.service.reference_prices = ("5700.0000", "5790.0000")                                  # the automatic price moved while the employee was typing
        self.vm.refresh()
        self.wait_until(lambda: self.item("shopPriceDiff").property("value") != calm)
        self.assertIn("أبعد من 30 ج", self.item("shopPriceDiff").property("value"))

    def test_a_price_far_from_the_automatic_one_disables_the_button_and_says_why(self):
        self.open_card()
        self.resize(1080, 680)
        self.type_into("shopBuyField", "581")
        self.type_into("shopSellField", "586")
        self.assertIn("10 بالمئة", self.item("shopPriceDiff").property("value"))
        self.assertTrue(self.item("shopPriceSave").property("visible"))
        self.assertFalse(self.item("shopPriceSave").property("enabled"))
        self.assert_inside("shopPriceDiff")
        self.assert_inside("logoutButton")
        self.shot("shop-price-card-blocked-1080x680")
        self.type_into("shopBuyField", "5760")
        self.type_into("shopSellField", "5810")
        self.assertTrue(self.item("shopPriceSave").property("enabled"))
        self.assertEqual([c for c in self.service.calls if c[0] == "shop"], [])

    def test_the_price_window_no_longer_offers_the_automatic_choice_to_a_manager(self):
        self.open_card({"APP_LOGIN", "SETTINGS_MANAGE", "GOLD_PRICE_SET"})
        dialog = self.item("goldPriceDialog")
        QMetaObject.invokeMethod(dialog, "open")
        self.wait_until(lambda: dialog.property("opened"))
        self.assertFalse(self.item("goldModeAutoChoice").property("visible"))
        self.assertTrue(self.item("goldModeManualChoice").property("visible"))                       # the manager's manual form stays

    def test_a_user_without_the_right_sees_the_price_and_the_automatic_line_but_no_fields(self):
        self.open_card({"APP_LOGIN", "SETTINGS_MANAGE"})
        for width, height in SIZES:
            self.resize(width, height)
            self.assertFalse(self.item("shopBuyField").property("visible"))
            self.assertFalse(self.item("shopSellField").property("visible"))
            self.assertFalse(self.item("shopPriceSave").property("visible"))
            for name in ("goldTopBuy", "goldTopSell", "goldTopAutoLine"):
                self.assert_inside(name)

    def test_the_price_window_no_longer_offers_a_return_to_the_automatic_price(self):
        self.open_card({"APP_LOGIN", "SETTINGS_MANAGE", "GOLD_PRICE_SET"})
        self.service.mode = "MANUAL"
        self.vm.refresh()
        self.wait_until(lambda: self.vm.mode == "MANUAL" and not self.vm.busy)
        dialog = self.item("goldPriceDialog")
        QMetaObject.invokeMethod(dialog, "open")                                                 # the dialog's buttons only exist visibly while it is open
        self.wait_until(lambda: dialog.property("opened"))
        self.assertTrue(self.item("goldConfirmManualButton") is not None and self.item("goldPriceDialog").property("visible"))
        self.assertFalse(self.item("goldReturnAutoButton").property("visible"))                  # the automatic price is information only


if __name__ == "__main__":
    import unittest
    unittest.main()
