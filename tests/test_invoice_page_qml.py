"""Billing V2 page: real clicks and key presses on the real Main.qml/InvoicePage.qml.

The live database is blocked. The page runs the real InvoiceViewModel and the
real InvoiceService (calculation, rules, finalization flow) over the in-memory
store used by test_invoice_service.py. Screenshots are written when
MASGOLD_UI_REVIEW_DIR is set.
"""
from contextlib import contextmanager
import copy
from decimal import Decimal
import os
from pathlib import Path
import unittest
from unittest.mock import patch

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QPointF, Qt
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication, QKeyEvent
from PySide6.QtQuick import QQuickItem
from PySide6.QtQuickControls2 import QQuickStyle
from PySide6.QtTest import QTest

from app.viewmodels.dashboard_viewmodel import DashboardViewModel
from app.viewmodels.invoice_history_viewmodel import InvoiceHistoryViewModel
from app.viewmodels.invoice_viewmodel import InvoiceViewModel
from app.viewmodels.management_review_viewmodel import ManagementReviewViewModel
from app.viewmodels.operational_balance_viewmodel import OperationalBalanceViewModel
from main import ApplicationController, create_operational_viewmodels
from services.authentication_service import AuthenticationError, AuthenticationResult, GENERIC_ERROR, _VERIFIED
from services.invoice_service import InvoiceService
from tests import click_diagnostics
from tests import test_authentication_qml as authentication_fixture
from tests.test_invoice_service import (
    Authorization, Connection, CustomerRepo, DeadCashRepo, InvoiceRepo, Prices, Store,
)


D = Decimal
SIZES = ((1440, 900), (1280, 800), (1080, 680))
PERMISSIONS = frozenset({"APP_LOGIN", "INVOICE_CREATE", "INVOICE_FINALIZE", "PAYMENT_RECORD", "SETTINGS_MANAGE"})


class UiInvoiceRepo(InvoiceRepo):
    def find_item_id_by_barcode(self, barcode):
        return next((item_id for item_id, item in self.store.items.items()
                     if item["barcode_value"] == barcode), None)


class Approvers:
    """The manager account, as the approval check reads it inside the transaction."""

    def __init__(self, connection):
        pass

    def get_identity(self, user_id, lock=False):
        return {"id": user_id, "is_active": True, "must_change_password": False, "employee_id": None}

    def effective_permissions(self, user_id, lock=False):
        return frozenset({"APP_LOGIN", "INVOICE_SETTLEMENT_APPROVE"})


class UiProviderSettings:
    """Provider settings beside the printer controls, with no DB, HTTP or keyring.

    These page tests exercise printing and navigation. Provider configuration
    operations have their own service/worker tests and are not faked as successful
    writes here: this fixture deliberately implements only the load they need.
    """

    def __init__(self):
        self.load_calls = 0

    def load(self, actor):
        self.load_calls += 1
        return {"base_url": "https://goldtimo.com/api/v1", "timeout": "10",
                "refresh": "60", "stale": "300", "stored": False, "configured": False}


class UiPrinter:
    """InvoicePrintService stand-in: records each print job (never a real printer)."""

    def __init__(self):
        self.calls, self.outcome = [], (True, "تم إرسال الفاتورة للطابعة.")
        self.ready = (True, "")                              # the Bill printer check before حفظ وطباعة
        self.gate = None                                     # a threading.Event keeps the job in flight

    def bill_printer_ready(self):
        return self.ready

    def print_declaration(self, data):
        self.declarations = getattr(self, "declarations", []) + [data]
        return True, "تم إرسال الإقرار للطابعة. ضع ورقة A5 بيضاء."

    def print_invoice(self, invoice_id, *, _expected_actor=None, **mode):
        from services.invoice_print_service import PrintOutcome
        self.calls.append(invoice_id)
        self.modes = getattr(self, "modes", []) + [mode]
        if self.gate is not None:
            self.gate.wait(10)
        printed, message = self.outcome
        return PrintOutcome(invoice_number="", printed=printed, message=message)


class Credentials:
    def verify_credentials(self, username, password):
        if (username, password) != ("manager", "manager-pass"):
            raise AuthenticationError(GENERIC_ERROR)
        return AuthenticationResult(3, None, "المدير", frozenset({"APP_LOGIN", "INVOICE_SETTLEMENT_APPROVE"}))


class Reviews:
    """ManagementReviewService stand-in over the same in-memory store."""

    def __init__(self, store):
        self.store = store

    def counts(self, **kwargs):
        return {"INVENTORY_MATCH": len(self.store.cases),
                "MAKING_PRICE": sum(r["review_type"] == "MAKING_PRICE" for r in self.store.reviews),
                "CASH_SETTLEMENT": sum(r["review_type"] == "CASH_SETTLEMENT" for r in self.store.reviews),
                "OLD_GOLD_DISCOUNT": sum(r["review_type"] == "OLD_GOLD_DISCOUNT" for r in self.store.reviews)}

    def open_reviews(self, **kwargs):
        return {"INVENTORY_MATCH": [], "MAKING_PRICE": [], "CASH_SETTLEMENT": [], "OLD_GOLD_DISCOUNT": []}


class Balances:
    """OperationalBalanceService stand-in: the same in-memory ledgers the invoice writes."""

    def __init__(self, store):
        self.store = store

    def strip(self, **kwargs):
        cash = sum((m["amount_delta"] for m in self.store.cash_movements), D("0.00"))
        repo = InvoiceRepo(type("C", (), {"store": self.store})())
        grams = {row["karat_value"]: row["balance_grams"] for row in repo.old_gold_balances()}
        return {"cash_balance": str(cash),
                "old_gold": [{"karat": k, "grams": str(grams.get(k, D("0.000")))} for k in (21, 18, 24)]}

    def financial_accounts(self, **kwargs):
        cash = sum((m["amount_delta"] for m in self.store.cash_movements), D("0.00"))
        return [{"ledger": "CASH", "account_id": "1", "name": "Main Safe", "account_type": "CASH", "is_active": 1,
                 "balance": cash, "money_in": max(cash, D("0")), "money_out": max(-cash, D("0")),
                 "movement_count": len(self.store.cash_movements), "recent": []}]


class UiDashboard:
    """DashboardService stand-in (the live database stays blocked): today is empty unless a test
    fills `snapshot`."""

    def __init__(self):
        self.calls = 0
        self.snapshot = {"can_see_sales": True, "invoice_count": 0, "sale_invoice_count": 0,
                         "buy_invoice_count": 0, "unidentified_lines": 0, "sell_total": "0.00",
                         "buy_total": "0.00", "sold": [],
                         "old_gold": [{"karat": k, "balance": "0.000", "in": "0.000", "out": "0.000"}
                                      for k in (21, 18, 24)]}

    def today(self, *, _expected_actor=None):
        self.calls += 1
        return copy.deepcopy(self.snapshot)


class InvoicePageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Material, as in the real app, even when another test module created the application first.
        QQuickStyle.setStyle("Material")
        cls.app = QGuiApplication.instance() or QGuiApplication([])
        cls.app.setQuitOnLastWindowClosed(False)
        cls.app.setLayoutDirection(Qt.RightToLeft)
        fonts = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        # The real Cairo when installed (per user or system): widths then match the real app.
        for cairo in (Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft/Windows/Fonts/Cairo.ttf", fonts / "Cairo.ttf"):
            if "Cairo" not in QFontDatabase.families() and cairo.is_file():
                QFontDatabase.addApplicationFont(str(cairo))
        if "Cairo" not in QFontDatabase.families() and (fonts / "arial.ttf").is_file():
            QFontDatabase.addApplicationFont(str(fonts / "arial.ttf"))
            QFont.insertSubstitution("Cairo", "Arial")

    def setUp(self):
        block = patch("database.connection.DatabaseConnection.connect",
                      side_effect=AssertionError("Live database forbidden"))
        block.start()
        self.addCleanup(block.stop)
        self.store, self.prices, self.commits = Store(), Prices(), 0
        self.stock()

        def factory():
            empty = authentication_fixture.EmptyService
            with patch("app.viewmodels.master_data_viewmodel.MasterDataService", empty), \
                    patch("app.viewmodels.inventory_viewmodel.InventoryService", empty), \
                    patch("app.viewmodels.old_gold_conversion_viewmodel.OldGoldConversionService", empty), \
                    patch("app.viewmodels.barcode_viewmodel.BarcodePrintService", empty):
                return create_operational_viewmodels()

        @contextmanager
        def transaction():
            saved = copy.deepcopy(self.store.tables())
            try:
                yield Connection(self.store, self.clock_offset)
                self.commits += 1
            except BaseException:
                for key, value in saved.items():
                    setattr(self.store, key, value)
                raise

        from datetime import timedelta
        self.clock_offset = timedelta(hours=3)
        master = type("Master", (), {"get_employees": lambda s: [
            {"id": 5, "employee_code": "E5", "name": "علي", "notes": None}]})()

        self.printer = UiPrinter()
        self.dashboard = UiDashboard()
        from tests.test_invoice_history import StaticHistory
        self.history = StaticHistory()          # سجل الفواتير over fixtures (never the database)

        def invoice_factory(session):
            service = InvoiceService(session, gold_prices=self.prices,
                                     authorization=Authorization(session, PERMISSIONS),
                                     transaction_factory=transaction, invoice_repository=UiInvoiceRepo,
                                     customer_repository=CustomerRepo, dead_cash_repository=DeadCashRepo,
                                     approver_repository=Approvers, authentication=Credentials())
            return InvoiceViewModel(session, service=service, master_data=master, print_service=self.printer,
                                    preview_delay_ms=20)

        self.controller = ApplicationController(
            self.app, authentication_service=authentication_fixture.FakeAuthentication(),
            operational_factory=factory, gold_price_service=authentication_fixture.EmptyGoldPrices(),
            invoice_factory=invoice_factory,
            printer_settings_factory=self.printer_settings,
            review_factory=lambda session: ManagementReviewViewModel(session, service=Reviews(self.store),
                                                                     balance_service=Balances(self.store)),
            balance_factory=lambda session: OperationalBalanceViewModel(session, service=Balances(self.store)),
            dashboard_factory=lambda session: DashboardViewModel(session, service=self.dashboard),
            history_factory=lambda session: InvoiceHistoryViewModel(session, service=self.history, debounce_ms=20))
        # Inject before opening operational QML can start a provider load worker.
        self.provider_settings = UiProviderSettings()
        self.controller.gold_settings.service = self.provider_settings
        self.wait_until(lambda: self.controller.state == "LOGIN")
        session = self.controller.session
        session._establish(AuthenticationResult(17, 7, "موظف", PERMISSIONS, _VERIFIED), int(session.generation))
        self.controller._open_operational()
        self.root = self.controller.operational_engine.rootObjects()[0]
        self.warnings = []
        self.controller.operational_engine.warnings.connect(
            lambda errors: self.warnings.extend(e.toString() for e in errors))
        self.vm = self.controller.operational_viewmodels["invoiceVM"]
        suppliers_page = self.root.findChild(QObject, "suppliersPage")
        if suppliers_page is not None:
            suppliers_page.setProperty("marketerEnabled", True)                  # production hides the marketer screens (owner 2026-10-29); the older tests drive them
        gate = self.controller.operational_viewmodels["managerGateVM"]          # the manager lock is open for every page test; its own tests lock it
        gate._unlocked = True
        gate.changed.emit()
        self.root.setWidth(1280)
        self.root.setHeight(800)
        self.root.setProperty("currentPage", 1)
        self.wait_until(lambda: len(self.vm.priceRows) == 3 and len(self.vm.salespeople) == 1
                        and len(self.vm.itemTypes) == 3 and not self.vm.busy)

    def assert_provider_settings_loaded(self):
        settings = self.controller.gold_settings
        page = self.root.findChild(QObject, "settingsPage")
        previous = page.property("openSection") if page is not None else ""
        if page is not None:
            page.setProperty("openSection", "gold")                                  # the provider settings load when their card is opened
        self.wait_until(lambda: not settings.busy and bool(settings.data), "offline provider settings not loaded")
        if page is not None:
            page.setProperty("openSection", previous)
        self.assertIs(settings.service, self.provider_settings)
        self.assertGreater(self.provider_settings.load_calls, 0)
        self.assertFalse(settings.isError, settings.message)
        self.assertEqual((settings.data["stored"], settings.data["configured"]), (False, False))

    def grant(self, *codes, revoke=()):
        """Change the signed-in actor's permission set (UI gating reads it) and notify the gated view models."""
        actor = self.controller.session.current_actor()
        object.__setattr__(actor, "permissions", frozenset((set(actor.permissions) | set(codes)) - set(revoke)))
        vms = self.controller.operational_viewmodels
        vms["inventoryVM"].dataChanged.emit()
        vms["oldGoldConversionVM"].busyChanged.emit()

    def stock(self):
        """In-stock pieces with the physical details the counter needs."""
        items = self.store.items
        items["100"].update(item_type_id=2, factory_id=5, factory_name="لوكس", item_notes="فص أزرق")
        items["101"].update(item_type_id=3, factory_id=None)
        items["102"].update(item_type_id=4, factory_id=5, factory_name="لوكس")          # SOLD
        base = {"size": None, "stock_classification": "NEW_STOCK", "inventory_status": "IN_STOCK",
                "category_code": "A", "category_name": None, "item_type_name": "دبلة", "item_type_id": 4,
                "karat_id": 1, "karat_value": 21}
        items.update({
            "103": {**base, "inventory_item_id": "103", "weight_grams": D("3.500"), "factory_id": 5,
                    "factory_name": "لوكس", "size": "18", "barcode_value": None, "item_notes": "محفورة"},
            "104": {**base, "inventory_item_id": "104", "weight_grams": D("3.520"), "factory_id": 5,
                    "factory_name": "لوكس", "size": "17", "barcode_value": "04260925"},
            "105": {**base, "inventory_item_id": "105", "weight_grams": D("3.500"), "factory_id": 6,
                    "factory_name": "النور", "size": "18", "barcode_value": None}})
        self.store.item_types[3] = {"id": 3, "name": "سلسلة", "default_category_id": None, "is_active": 1}
        self.store.factories[6] = {"id": 6, "name": "النور", "is_active": 1}

    def tearDown(self):
        self.vm.shutdown()
        self.controller.operational_viewmodels["reviewsVM"].shutdown()
        self.controller.operational_viewmodels["balancesVM"].shutdown()
        self.controller.operational_viewmodels["dashboardVM"].shutdown()
        self.controller.operational_viewmodels["invoiceHistoryVM"].shutdown()
        for engine in (self.controller.login_engine, self.controller.setup_engine, self.controller.operational_engine):
            for root in (engine.rootObjects() if engine is not None else []):
                root.hide()
        self.root = None
        root = None
        self.controller.authentication.shutdown()
        self.controller.gold_prices.shutdown()
        self.controller.gold_settings.shutdown()          # a Settings visit starts its load worker
        QTest.qWait(30)
        self.controller.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)

    # ------------------------------------------------------------ helpers

    def wait_until(self, predicate, message="timed out"):
        for _ in range(250):
            if predicate():
                return
            QTest.qWait(20)
        self.fail(message)

    @staticmethod
    def child_items(parent):
        """parent.childItems(), refusing anything that is not a QQuickItem.

        The tree walkers twice met a PySide QMetaObject wrapper where a child item was expected (an AttributeError on objectName in
        two different full runs, never reproducible in isolation). The cause is NOT established; the failure stays a failure, but it now
        reports Python type, identity and tree position without asking the wrapper to format itself."""
        children = list(parent.childItems())
        for index, child in enumerate(children):
            if not isinstance(child, QQuickItem):
                ancestors, node = [], parent
                while node is not None and len(ancestors) < 25:
                    ancestors.append(f"{type(node).__name__}:{node.objectName() or '-'}")
                    node = node.parentItem()
                child_type = type(child)
                raise AssertionError(
                    f"UI tree walk met non-QQuickItem {child_type.__module__}.{child_type.__qualname__} "
                    f"id=0x{id(child):x} at child {index} of {len(children)} of "
                    f"{type(parent).__name__} id=0x{id(parent):x} {parent.objectName()!r}; "
                    f"ancestors (nearest first): {' < '.join(ancestors)}")
            yield child

    def reveal_account(self, tab=0):
        """Customers page: open the account tab (0 statement, 3 invoices) and let the file scroll to it, like a click on the tab."""
        from PySide6.QtQml import QQmlExpression, QQmlEngine
        page = self.item("customersPage")
        QQmlExpression(QQmlEngine.contextForObject(page), page, f"showAccountTab({tab})").evaluate()
        QTest.qWait(120)
        body = self.item("customerBodyScroll")
        QQmlExpression(QQmlEngine.contextForObject(body), body,        # the employee scrolls the file to the account
                       "customerBodyScroll.contentItem.contentY = Math.max(0, Math.min(customerAccountHost.mapToItem(customerBody, 0, 0).y - 40,"
                       " customerBodyScroll.contentItem.contentHeight - customerBodyScroll.height))").evaluate()
        QTest.qWait(150)

    def visual_item(self, name, parent=None):
        parent = parent or self.root.contentItem()
        if parent.objectName() == name:
            return parent
        for child in self.child_items(parent):
            found = self.visual_item(name, child)
            if found is not None:
                return found
        return None

    def visible_item(self, name, parent=None):
        """The VISIBLE item with this objectName (repeated rows can share one name)."""
        parent = parent or self.root.contentItem()
        if parent.objectName() == name and parent.property("visible"):
            return parent
        for child in self.child_items(parent):
            found = self.visible_item(name, child)
            if found is not None:
                return found
        return None

    def item(self, name):
        for _ in range(100):
            found = self.root.findChild(QObject, name) or self.visual_item(name)
            if found is not None:
                return found
            QTest.qWait(20)
        self.fail(f"{name} not found")

    def reveal(self, item):
        """The supplier party page has ONE scroll (`partyScroll`): scroll it as the employee does until the item is inside its viewport."""
        flick = item.parentItem()
        while flick is not None and flick.objectName() not in ("partyScroll", "tripDetailScroll", "reportsScroller", "goldSettleFormScroll", "inventoryEntryScroll"):      # the market-trip detail scrolls the same way
            flick = flick.parentItem()
        if flick is None:
            return
        if flick.objectName() == "inventoryEntryScroll":                  # a ScrollView: the Flickable is its content item
            flick = flick.property("contentItem")
        pos = item.mapToItem(flick.property("contentItem"), QPointF(0, 0))
        top, view = flick.property("contentY"), flick.height()
        if pos.y() < top + 4 or pos.y() + item.height() > top + view - 4:
            limit = max(0.0, flick.property("contentHeight") - view)
            flick.setProperty("contentY", float(max(0.0, min(pos.y() - 8, limit))))
            QTest.qWait(40)

    @staticmethod
    def settle_layout(item):
        """Finish the pending layout of every container from the item up to the window before it is measured or clicked. A control that has
        just become visible keeps its own default size and position until its layout is polished at the next frame; on a busy machine two
        position samples 20 ms apart can both come before that frame, so a click landed on the NEIGHBOUR the new control still overlapped
        (the cashback field appearing beside the scrap weight: the typed 40 went into the weight). Polishing is what the next frame does anyway."""
        node = item
        while node is not None:
            try:
                node.ensurePolished()
                node = node.parentItem()
            except RuntimeError:                         # a container being torn down (a closing dialog): nothing left to lay out
                return

    def click(self, item, button=Qt.LeftButton):
        if isinstance(item, str):
            item = self.item(item)
        self.assertTrue(item.property("visible"), item.objectName())
        self.assertTrue(item.property("enabled"), item.objectName())
        self.reveal(item)
        previous = None
        for _ in range(25):                                  # a row that just appeared may still be laid out (a Flow re-lays out one frame later)
            self.settle_layout(item)
            point = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
            if 0 <= point.x() <= self.root.width() and 0 <= point.y() <= self.root.height() and point == previous:
                break
            previous = point
            QTest.qWait(20)
        self.assertTrue(0 <= point.x() <= self.root.width() and 0 <= point.y() <= self.root.height(),
                        f"{item.objectName()} is outside the window")
        record = click_diagnostics.begin(self, item, point)
        QTest.mouseClick(self.root, button, Qt.NoModifier, point)
        QTest.qWait(30)
        click_diagnostics.finish(self, record)

    def run(self, result=None):
        """Unchanged behaviour; a FAILED test additionally prints the click diagnostics (lost clicks, overlay and scroll state) so an intermittent failure carries evidence."""
        before = len(getattr(result, "failures", ())) + len(getattr(result, "errors", ()))
        outcome = super().run(result)
        outcome = result if result is not None else outcome
        if len(outcome.failures) + len(outcome.errors) > before:
            click_diagnostics.report(self)
        return outcome

    def assert_no_live_horizontal_bar(self, scroll):
        """A ScrollView that never scrolls sideways must not keep its default horizontal bar: invisible to the eye, it lies over the bottom 16 px of the
        visible content and takes the clicks meant for a control there."""
        bars = [c for c in scroll.childItems() if "ScrollBar" in c.metaObject().className()
                and c.property("orientation") == Qt.Orientation.Horizontal]
        self.assertTrue(all(not bar.property("visible") for bar in bars),
                        f"a horizontal scroll bar is live on {scroll.objectName()} at {self.root.width()}x{self.root.height()}")

    def assert_inside_window(self, item):
        self.reveal(item)
        point = item.mapToScene(QPointF(0, 0))
        width, height = self.root.width(), self.root.height()
        name = f"{item.objectName()} at {width}x{height}"
        self.assertGreaterEqual(point.x(), -1, name)
        self.assertGreaterEqual(point.y(), -1, name)
        self.assertLessEqual(point.x() + item.width(), width + 1, name)
        self.assertLessEqual(point.y() + item.height(), height + 1, name)

    def type_text(self, text):
        """Real key events carrying Unicode text (QTest.keyClick only covers Latin-1, not Arabic)."""
        for char in text:
            for kind in (QEvent.KeyPress, QEvent.KeyRelease):
                QCoreApplication.sendEvent(self.root, QKeyEvent(kind, 0, Qt.NoModifier, char))
        QTest.qWait(20)

    def type_into(self, name, text):
        self.click(name)
        QTest.keyClick(self.root, Qt.Key_A, Qt.ControlModifier)
        self.type_text(text)
        if name.startswith("legAmount_") or name == "accountAmountField":
            # Money amounts are validated when committed: leave the field as the employee does.
            QTest.keyClick(self.root, Qt.Key_Tab)
            QTest.qWait(40)

    def choose(self, combo_name, target):
        combo = self.item(combo_name)
        self.click(combo)
        self.wait_until(lambda: combo.property("down"), f"{combo_name} popup")
        for _ in range(10):
            highlighted = combo.property("highlightedIndex")
            if highlighted == target:
                break
            QTest.keyClick(self.root, Qt.Key_Down if highlighted < target else Qt.Key_Up)
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: not combo.property("down"), f"{combo_name} closed")

    def select_salesperson(self):
        self.choose("invoiceSalesperson", 0)
        self.wait_until(lambda: self.vm.salespersonId == "5")

    def scan(self, barcode):
        count = self.vm.saleCount
        self.type_into("invoiceBarcodeField", barcode)
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: self.vm.saleCount == count + 1, "barcode not added")
        self.wait_until(lambda: self.item("invoiceBarcodeField").property("activeFocus"), "barcode not refocused")

    def receive(self, amount, leg=0):
        """With sold pieces and no split yet, the amount typed is إجمالي الفاتورة (the one total; the
        single cash leg follows it). Otherwise (old gold only, or a split) it is one leg's real money."""
        self.type_into(f"legAmount_{leg}", amount)

    def total(self, amount):
        """إجمالي الفاتورة (with sold pieces)."""
        self.type_into("legAmount_0", amount)

    def add_old_gold(self, karat, weight):
        count = self.vm.oldGoldCount
        self.click(f"karatChip_{karat}")
        self.type_into("oldGoldWeight", weight)
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: self.vm.oldGoldCount == count + 1, "old gold not added")

    def settle(self):
        QTest.qWait(60)
        self.wait_until(lambda: not self.vm.busy and (self.vm.previewReady or self.vm.previewError), "no preview")

    def pay_full(self):
        self.settle()
        self.click("payFullButton")
        self.settle()

    def printer_settings(self, session):
        """Settings → الطباعة over a temporary ini file and a fixed printer list (no real printer)."""
        import tempfile
        from PySide6.QtCore import QSettings
        from app.viewmodels.printer_settings_viewmodel import PrinterSettingsViewModel
        from config.printer_settings import PrinterSettings
        handle, path = tempfile.mkstemp(suffix=".ini")
        os.close(handle)
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        self.printing_jobs = []
        settings = PrinterSettings(QSettings(path, QSettings.IniFormat))
        bill = type("Bill", (), {"print_test_page": lambda s: (self.printing_jobs.append(
            ("bill", settings.bill_printer())), type("O", (), {"printed": True, "message": ""})())[1]})()
        label = type("Label", (), {"print_test_label": lambda s: self.printing_jobs.append(
            ("label", settings.label_printer()))})()
        return PrinterSettingsViewModel(session, settings=settings,
                                        printers=lambda: ["Brother HL-L2360D series", "ZDesigner GK420t"],
                                        bill_printing=bill, label_printing=label)

    def scroll_settings_to(self, name):
        """Settings scrolls; bring an item into view as the owner would."""
        flick = self.item("settingsScroll").property("contentItem")
        target = self.item(name)
        top = target.mapToItem(flick.property("contentItem"), QPointF(0, 0)).y()
        limit = max(0, flick.property("contentHeight") - flick.height())
        flick.setProperty("contentY", max(0, min(limit, top - 120)))
        QTest.qWait(150)

    def open_settings_dialog(self, page, button, dialog):
        """Open one of the settings windows the way the owner does: go to its page and click its button."""
        self.root.setProperty("currentPage", page)
        self.wait_until(lambda: self.visual_item(button) is not None and self.item(button).property("visible"), "the button is shown")
        QTest.qWait(600)                                                                         # the page and its layout settle before the click
        self.click(button)
        self.wait_until(lambda: self.item(dialog).property("opened"), "the window is open")

    def scroll_dialog_to(self, dialog, name):
        """A settings window scrolls; bring an item into view as the owner would."""
        flick = self.item(dialog).property("contentItem").property("contentItem")
        target = self.item(name)
        top = target.mapToItem(flick.property("contentItem"), QPointF(0, 0)).y()
        limit = max(0, flick.property("contentHeight") - flick.height())
        flick.setProperty("contentY", max(0, min(limit, top - 120)))
        QTest.qWait(150)

    def name_customer(self):
        """Every invoice needs a customer name: tests that don't choose one type a new walk-in name."""
        if self.vm.customerId or self.vm._new_customer["name"]:
            return
        self.type_into("customerNameField", "زبون تجريبي")
        popup = self.item("customerSuggestions")
        QTest.qWait(80)
        if popup.property("opened"):
            QTest.keyClick(self.root, Qt.Key_Escape)
        self.settle()

    def finalize(self, *acknowledge):
        self.name_customer()
        self.wait_until(lambda: self.vm.canFinalize, f"finalize not enabled: {self.vm.blockingProblems} "
                                                     f"{self.vm.previewError!r}")
        self.click("finalizeInvoice")
        dialog = self.item("confirmFinalizeDialog")
        self.wait_until(lambda: dialog.property("opened"), "confirmation not opened")
        QTest.qWait(250)
        for name in acknowledge:
            self.click(name)
        self.snapshot("confirm")
        self.click("confirmFinalize")
        self.wait_until(lambda: self.vm.hasSuccess, f"no success: {self.vm.errorMessage!r}")
        self.wait_until(lambda: not dialog.property("visible"), "confirmation still open")
        self.snapshot("success")

    def snapshot(self, label):
        target = os.getenv("MASGOLD_UI_REVIEW_DIR")
        if target:
            Path(target).mkdir(parents=True, exist_ok=True)
            self.root.grabWindow().save(str(Path(target) / f"billing-{self._testMethodName}-{label}.png"))

    def text(self, name):
        return self.item(name).property("text")

    def rows(self):
        return [r["inventoryItemId"] for r in self.vm.searchResults]

    def facet(self, name, check):
        """Click a cascade chip once its level is shown, then wait until the choice registered."""
        self.wait_until(lambda: self.visual_item(name) is not None and self.visual_item(name).property("visible"),
                        f"{name} not shown")
        QTest.qWait(60)
        self.click(name)
        self.wait_until(check, f"{name} not applied")
        self.wait_until(lambda: not self.vm.searchBusy)

    def combo_index(self, rows, name):
        return next(i for i, row in enumerate(rows) if row["name"] == name)

    def open_search(self):
        QTest.keyClick(self.root, Qt.Key_F3)
        panel = self.item("itemSearchPanel")
        self.wait_until(lambda: panel.property("visible") and not self.vm.searchBusy
                        and len(self.vm.searchFacets["itemTypes"]) > 0)
        return panel

    # ------------------------------------------------------------ 1: the real money is the sale price

    def test_barcode_sale_price_comes_from_the_money_received(self):
        self.select_salesperson()
        self.scan("01260925")
        row = self.vm.saleLinesModel.rows()[0]
        self.assertEqual((row["itemName"], row["barcode"], row["factory"], row["notes"]),
                         ("خاتم", "01260925", "لوكس", "فص أزرق"))
        self.assertIsNone(self.root.findChild(QObject, "agreedTotalField"))   # no price is ever typed
        self.assertIsNone(self.visual_item("agreedTotalField"))
        QTest.keyClick(self.root, Qt.Key_Return)                      # empty barcode → إجمالي الفاتورة
        self.wait_until(lambda: self.item("legAmount_0").property("activeFocus"))
        self.type_text("67010")
        self.settle()
        self.assertEqual((self.text("summaryGoldValue"), self.text("summaryEffectiveSale"),
                          self.text("summaryAverageMaking")), ("65,435 ج", "67,010 ج", "149.90"))
        self.assertEqual(self.text("summaryAverageMakingLabel"), "المتوسط")        # owner 2026-12-23: just «المتوسط», at every size
        self.assertIsNone(self.visual_item("summaryMaking"))                  # no total making for the salesman
        self.assertEqual((self.text("paymentDirectionLabel"), self.text("summaryDueLabel"), self.text("summaryDue")),
                         ("المستلم من العميل", "المستلم من العميل", "67,010 ج"))
        # A different amount is a different price: the average follows at once.
        self.receive("67115")
        self.settle()
        self.wait_until(lambda: self.text("summaryAverageMaking") == "159.90")
        self.receive("67010")
        self.settle()
        self.finalize()
        self.assertEqual(self.store.items["100"]["inventory_status"], "SOLD")
        line = self.store.lines[0][1]
        self.assertEqual((line["making_total"], line["making_per_gram"], line["identification_method"]),
                         (D("1574.00"), None, "SCAN"))
        self.assertEqual(self.store.ledger, [])
        self.assertEqual([m["amount_delta"] for m in self.store.cash_movements], [D("67010.00")])
        balances = self.controller.operational_viewmodels["balancesVM"]
        self.wait_until(lambda: self.text("balanceCash") == "67,010 ج", "cash strip not refreshed")
        self.assertEqual(self.warnings, [])

    # ------------------------------------------------------------ 2-5: cascading search

    def test_cascade_type_karat_factory_weight_only_in_stock(self):
        self.select_salesperson()
        self.open_search()
        types = {t["name"]: t["count"] for t in self.vm.searchFacets["itemTypes"]}
        self.assertEqual(types, {"خاتم": 1, "سلسلة": 1, "دبلة": 3})           # the SOLD دبلة is not counted
        self.facet("searchType_4", lambda: [k["name"] for k in self.vm.searchFacets["karats"]] == ["21"])
        self.facet("searchKarat_21", lambda: {f["name"] for f in self.vm.searchFacets["factories"]} == {"لوكس", "النور"})
        self.facet("searchFactory_5", lambda: self.vm.searchFactoryId == 5)
        self.type_into("itemSearchWeight", "3.5")
        self.type_into("itemSearchTolerance", "0")
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: self.rows() == ["103"] and not self.vm.searchBusy)
        self.assertEqual(self.text("itemSearchPath"), "دبلة ← عيار 21 ← لوكس")
        self.assertFalse(self.item("itemSearchConfirm").property("enabled"))   # one match is still not a choice
        self.snapshot("search")
        self.click("itemSearchRow_0")
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: self.vm.saleCount == 1 and not self.item("itemSearchPanel").property("visible"))
        self.wait_until(lambda: self.item("invoiceBarcodeField").property("activeFocus"))
        self.assertEqual(self.vm.saleLinesModel.rows()[0]["notes"], "محفورة")
        self.assertEqual(self.warnings, [])

    def test_cascade_with_size_instead_of_weight(self):
        self.open_search()
        self.facet("searchType_4", lambda: self.vm.searchTypeId == 4 and self.vm.searchFacets["karats"])
        self.facet("searchKarat_21", lambda: self.vm.searchKaratId == 1)
        self.type_into("itemSearchSize", "17")
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: self.rows() == ["104"] and not self.vm.searchBusy)

    def test_changing_a_level_resets_the_levels_below_and_reset_clears_all(self):
        self.open_search()
        self.facet("searchType_4", lambda: self.vm.searchTypeId == 4 and self.vm.searchFacets["karats"])
        self.facet("searchKarat_21", lambda: self.vm.searchKaratId == 1 and self.vm.searchFacets["factories"])
        self.facet("searchFactory_6", lambda: self.vm.searchFactoryId == 6)
        self.wait_until(lambda: self.rows() == ["105"] and not self.vm.searchBusy)
        self.facet("searchType_2", lambda: self.vm.searchTypeId == 2)     # change الصنف
        self.wait_until(lambda: self.vm.searchKaratId == 0 and self.vm.searchFactoryId == 0)
        self.wait_until(lambda: self.rows() == ["100"] and not self.vm.searchBusy)
        self.assertEqual(self.text("itemSearchPath"), "خاتم")
        self.click("itemSearchReset")
        self.wait_until(lambda: self.vm.searchTypeId == 0 and set(self.rows()) == {"100", "101", "103", "104", "105"})
        self.assertNotIn("102", self.rows())                                  # SOLD never offered
        QTest.keyClick(self.root, Qt.Key_Escape)
        self.wait_until(lambda: not self.item("itemSearchPanel").property("visible"))

    def test_arabic_text_search_is_normalized(self):
        self.store.items["104"]["item_type_name"] = "دبلة"
        self.open_search()
        self.type_into("itemSearchText", "دبله")                               # ة typed as ه
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: set(self.rows()) == {"103", "104", "105"} and not self.vm.searchBusy)

    # ------------------------------------------------------------ 6: manual unidentified sale

    def test_manual_sale_opens_a_review_case_without_inventory_identity(self):
        self.select_salesperson()
        QTest.keyClick(self.root, Qt.Key_F5)
        self.wait_until(lambda: self.item("manualPanel").property("visible"))
        self.choose("manualType", self.combo_index(self.vm.itemTypes, "دبلة"))
        self.click("manualKarat_21")
        self.type_into("manualWeight", "4")
        self.choose("manualFactory", self.combo_index(self.vm.factories, "لوكس"))
        self.click("manualReason_BARCODE_LOST")
        self.type_into("manualNotes", "نقش يدوي")
        self.snapshot("manual")
        self.click("manualAdd")
        self.wait_until(lambda: self.vm.saleCount == 1 and not self.item("manualPanel").property("visible"))
        self.assertEqual(self.vm.saleLinesModel.rows()[0]["tag"], "تحتاج مراجعة")
        self.receive("25500")                                                 # 4 × 6232 = 24928 gold
        self.settle()
        self.finalize()
        kind, line = self.store.lines[0]
        self.assertEqual((kind, line["item_name"], line["factory_name"], line["making_total"]),
                         ("SELL_UNIDENTIFIED", "دبلة", "لوكس", D("572.00")))
        self.assertEqual((self.store.cases[0]["reason_code"], self.store.cases[0]["notes"]), ("BARCODE_LOST", "نقش يدوي"))
        self.assertEqual(self.store.inventory_movements, [])
        reviews = self.controller.operational_viewmodels["reviewsVM"]
        self.wait_until(lambda: reviews.totalCount == 1)
        self.assertIn("الإدارة  •  1", self.text("reviewsNavButton"))

    # ------------------------------------------------------------ 7-8: sale from old-gold stock

    def test_sale_from_old_gold_stock_deducts_grams(self):
        self.select_salesperson()
        QTest.keyClick(self.root, Qt.Key_F7)
        self.wait_until(lambda: self.item("stockSalePanel").property("visible"))
        self.type_into("stockDescription", "دبلة سادة")
        self.click("stockKarat_21")
        self.wait_until(lambda: self.text("stockAvailable") == "المتاح: 100.00")
        self.type_into("stockWeight", "3.2")
        self.snapshot("from-stock")
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: self.vm.saleCount == 1)
        self.assertEqual(self.vm.saleLinesModel.rows()[0]["tag"], "من الكسر")
        self.receive("20500")
        self.settle()
        self.finalize()
        movement = self.store.old_gold[0]
        self.assertEqual((movement["code"], movement["signed_weight"]), ("INVOICE_SALE_OUT", D("-3.200")))
        self.assertEqual(self.store.lines[0][0], "SELL_OLD_GOLD")

    def test_rafayea_sale_with_real_clicks_takes_the_grams_from_the_clasp_stock(self):
        self.select_salesperson()
        self.click("openRafayea")
        self.wait_until(lambda: self.item("stockSalePanel").property("visible"))
        self.assertFalse(self.item("stockType").property("visible"))                  # weight only: no type / factory / size
        self.click("stockKarat_21")
        self.type_into("stockWeight", "3.2")
        self.click("stockAdd")                                                        # the kind is mandatory
        self.wait_until(lambda: "نوع الرفايع" in self.text("stockError"))
        self.type_into("stockDescription", "قفل")
        self.click("stockAdd")
        self.wait_until(lambda: self.vm.saleCount == 1)
        self.assertEqual(self.vm.saleLinesModel.rows()[0]["tag"], "رفايع")
        self.receive("20500")
        self.settle()
        self.finalize()
        self.assertEqual(self.store.lines[0][0], "SELL_RAFAYEA")
        self.assertEqual([(m["karat_id"], m["weight_grams"]) for m in self.store.clasp], [(1, D("3.200"))])
        self.assertEqual(self.store.old_gold, [])

    def test_old_gold_sale_above_the_counted_balance_is_not_blocked(self):
        # Owner 2026-11-03: Scrap may go negative through an F7 sale, so no shortage problem is shown.
        self.select_salesperson()
        QTest.keyClick(self.root, Qt.Key_F7)
        self.wait_until(lambda: self.item("stockSalePanel").property("visible"))
        self.type_into("stockDescription", "غويشة")
        self.click("stockKarat_21")
        self.type_into("stockWeight", "150")
        self.click("stockAdd")
        self.wait_until(lambda: self.vm.saleCount == 1)
        self.receive("1000000")
        self.settle()
        self.assertNotIn("المتاح 100.000 جرام", self.text("invoiceProblems"))

    # ------------------------------------------------------------ 9, 15: weights and old-gold discount

    def test_weight_totals_and_default_discount(self):
        self.scan("01260925")
        self.scan("02260925")
        self.add_old_gold("21", "5")
        self.add_old_gold("18", "2.5")
        self.assertEqual((self.text("soldWeights_21"), self.text("soldWeights_18"), self.text("soldWeights_24")),
                         ("مباع 21K: 10.50 جرام", "مباع 18K: 3.33 جرام", "مباع 24K: —"))
        self.assertEqual(self.text("boughtWeights_21"), "مشترى 21K: 5.00 جرام")
        self.assertEqual(self.text("oldGoldDiscountField"), "1.5")
        self.click("removeOldGold_1")
        self.wait_until(lambda: self.text("boughtWeights_18") == "مشترى 18K: —")
        self.type_into("oldGoldDiscountField", "2")
        QTest.keyClick(self.root, Qt.Key_Return)                               # committed on Enter
        self.wait_until(lambda: self.vm._draft().old_gold_lines[0].discount_value == "2")

    # ------------------------------------------------------------ 10-12: customers

    def test_existing_customer_by_name_and_by_phone(self):
        self.store.customers["12"].update(name="أحمد علي", mobile="01001234567", place="طنطا")
        self.store.ledger.append({"customer_id": 12, "amount_delta": D("3250.00")})
        self.type_into("customerNameField", "احمد")                        # normalized أ/ا
        popup = self.item("customerSuggestions")
        self.wait_until(lambda: popup.property("opened"))
        self.click("customerSuggestion_0")
        self.wait_until(lambda: self.vm.customerId == "12")
        self.assertEqual((self.text("customerMobileField"), self.text("customerPlaceField")), ("01001234567", "طنطا"))
        self.assertEqual(self.text("customerAccount"), "عليه 3,250 ج")
        self.click("customerClear")
        self.wait_until(lambda: self.vm.customerId == "")
        self.type_into("customerMobileField", "0100 123")
        self.wait_until(lambda: popup.property("opened"))
        self.click("customerSuggestion_0")
        self.wait_until(lambda: self.vm.customerId == "12")


    # ------------------------------------------------------------ the «المنطقة» box suggests the places already in the customer cards (owner 2026-12-06)

    def add_places(self):
        for number, place in enumerate(["اجهور"] * 3 + ["أجهور"] + ["القناطر"] * 2 + ["قناطر"], start=30):
            self.store.customers[str(number)] = {"customer_id": str(number), "customer_code": f"C{number:06d}", "name": f"عميل {number}", "mobile": None,
                                                 "place": place, "is_active": 1, "record_origin": "NATIVE", "customer_type_name": None}

    def type_place(self, text):
        self.type_into("customerPlaceField", text)
        self.wait_until(lambda: self.item("placeSuggestions").property("opened"), "the place list did not open")

    def test_the_place_box_suggests_existing_places_and_a_click_picks_one(self):
        self.add_places()
        for width, height in SIZES:
            self.root.setWidth(width)
            self.root.setHeight(height)
            QTest.qWait(150)
            self.type_place("اجه")
            first = self.item("placeSuggestionText_0")
            self.assertEqual((first.property("text"), self.item("placeSuggestionCount_0").property("text")), ("اجهور", "4 عملاء"), f"{width}x{height}")
            self.assert_inside_window(self.item("placeSuggestionList"))
            self.snapshot(f"places-{width}x{height}")
            self.click("placeSuggestion_0")
            self.wait_until(lambda: not self.item("placeSuggestions").property("opened"), "the list stays open after a pick")
            self.assertEqual(self.text("customerPlaceField"), "اجهور")
            self.assertEqual(self.vm._new_customer["place"], "اجهور")
            self.assertTrue(self.item("invoiceBarcodeField").property("activeFocus"), "focus does not move on to the barcode")
            self.type_into("customerPlaceField", "")

    def test_the_scrap_declaration_button_prints_the_scrap_on_screen(self):
        # Owner 2026-12-14: «طباعة إقرار بيع» under the scrap table, only when there is scrap.
        self.select_salesperson()
        self.assertFalse(self.item("printScrapDeclaration").property("visible"))
        self.add_old_gold(21, "10")
        self.settle()
        for width, height in SIZES:
            self.root.setWidth(width)
            self.root.setHeight(height)
            QTest.qWait(150)
            self.settle()
            button = self.item("printScrapDeclaration")
            self.assertTrue(button.property("visible"), f"{width}x{height}")
            self.assert_inside_window(button)
            self.click("printScrapDeclaration")
            self.wait_until(lambda: "الإقرار" in self.text("declarationNote"), "no message after printing")
            self.snapshot(f"declaration-{width}x{height}")
        self.assertEqual(len(self.printer.declarations), 3)
        self.assertEqual([r.item for r in self.printer.declarations[0].rows], ["كسر عيار 21"])

    def test_plain_enter_keeps_the_typed_place_so_a_new_village_can_be_entered(self):
        self.add_places()
        self.type_place("قنا")
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: not self.item("placeSuggestions").property("opened"))
        self.assertEqual((self.text("customerPlaceField"), self.vm._new_customer["place"]), ("قنا", "قنا"))
        self.assertTrue(self.item("invoiceBarcodeField").property("activeFocus"))

    def test_down_then_enter_picks_the_highlighted_place(self):
        self.add_places()
        self.type_place("قنا")
        QTest.keyClick(self.root, Qt.Key_Down)
        self.wait_until(lambda: self.item("placeSuggestionList").property("activeFocus"), "the list did not take the keyboard")
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: self.text("customerPlaceField") == "القناطر", f"picked {self.text('customerPlaceField')!r}")
        self.assertEqual(self.vm._new_customer["place"], "القناطر")

    def test_a_place_nobody_has_opens_no_list_and_escape_closes_one(self):
        self.add_places()
        self.type_into("customerPlaceField", "قرية جديدة")
        QTest.qWait(500)
        self.assertFalse(self.item("placeSuggestions").property("opened"))
        self.type_place("اج")
        QTest.keyClick(self.root, Qt.Key_Escape)
        self.wait_until(lambda: not self.item("placeSuggestions").property("opened"))
        self.assertEqual(self.text("customerPlaceField"), "اج")
        self.vm.changed.emit()                                              # any later screen update must not bring a dismissed list back
        QTest.qWait(300)
        self.assertFalse(self.item("placeSuggestions").property("opened"))

    def test_choosing_an_existing_customer_still_fills_his_place_and_leaves_no_place_list(self):
        self.add_places()
        self.store.customers["12"].update(name="أحمد علي", mobile="01001234567", place="طنطا")
        self.type_into("customerNameField", "احمد")
        self.wait_until(lambda: self.item("customerSuggestions").property("opened"))
        self.click("customerSuggestion_0")
        self.wait_until(lambda: self.vm.customerId == "12")
        self.assertEqual(self.text("customerPlaceField"), "طنطا")
        QTest.qWait(400)
        self.assertFalse(self.item("placeSuggestions").property("opened"))

    # ------------------------------------------------------------ 14: making review

    def test_the_old_sale_range_no_longer_flags_a_review(self):
        # owner 2026-11-12: the sale-making range is gone (only the manager-approval limit and a sale below the gold value are judged)
        self.store.items["100"]["category_id"] = 1
        self.store.categories[1]["sale_making_min_per_gram"] = D("200.00")
        self.select_salesperson()
        self.scan("01260925")
        self.receive("66500")
        self.settle()
        self.finalize()
        self.assertEqual(self.store.invoices[0]["sell_total"], D("66500.00"))
        self.assertEqual(self.store.reviews, [])

    # ------------------------------------------------------------ 16-19: settlement

    def old_gold_payout(self, paid):
        # 10 g × 6207 = 62070 − 1.5% (931.05) = 61138.95 owed to the customer
        self.select_salesperson()
        self.add_old_gold("21", "10")
        self.wait_until(lambda: self.text("paymentDirectionLabel") == "المدفوع للعميل")
        self.receive(paid)
        self.settle()

    def test_the_paid_amount_settles_the_invoice_without_any_settlement_step(self):
        # Owner 2026-10-28: no «تسوية» row, reason or approval; the money typed is what is paid to the customer.
        self.old_gold_payout("61130")
        self.settle()
        self.assertFalse(self.item("settlementDifference").property("visible"))
        self.assertIsNone(self.root.findChild(QObject, "settleDifference"))
        self.assertFalse(self.item("requestApproval").property("visible"))
        self.assertEqual(self.vm.settlementWarning, "")
        self.finalize()
        self.assertEqual(self.store.ledger, [])
        self.assertEqual(self.store.adjustments[0]["amount_signed"], D("-8.95"))
        self.assertEqual(self.store.invoices[0]["settlement_status"], "SETTLED")
        self.assertEqual([p["amount"] for p in self.store.payments], [D("61130.00")])

    def test_a_difference_above_500_only_warns_and_the_invoice_still_saves(self):
        self.old_gold_payout("60000")                                          # 1,138.95 below the amount
        self.wait_until(lambda: "500" in self.vm.settlementWarning)
        self.wait_until(lambda: self.vm.canFinalize, f"blocked: {self.vm.blockingProblems}")
        self.name_customer()
        self.click("finalizeInvoice")                                          # the warning is shown in the save confirmation
        dialog = self.item("confirmFinalizeDialog")
        self.wait_until(lambda: dialog.property("opened"), "confirmation not opened")
        self.assertTrue(self.item("settlementWaiverWarning").property("visible"))
        self.assertIn("500", self.text("settlementWaiverWarning"))
        self.click("confirmFinalize")
        self.wait_until(lambda: self.vm.hasSuccess, f"no success: {self.vm.errorMessage!r}")
        self.assertEqual(self.store.adjustments[0]["amount_signed"], D("-1138.95"))
        self.assertEqual([p["amount"] for p in self.store.payments], [D("60000.00")])

    def test_the_total_is_the_money_paid_plus_the_account_part(self):
        # Owner 2026-10-28: no إجمالي الفاتورة box; the left total = cash + bank / wallet + what stays on the customer.
        self.select_salesperson()
        self.scan("01260925")
        self.assertIsNone(self.visual_item("invoiceTotalField"))
        self.receive("60000")
        self.type_into("accountAmountField", "7010")
        self.wait_until(lambda: self.vm.invoiceTotal == "67010")
        self.settle()
        self.assertEqual(self.vm.invoiceTotalText, "67,010 ج")
        self.finalize()
        self.assertEqual(self.store.invoices[0]["sell_total"], D("67010.00"))
        self.assertEqual([p["amount"] for p in self.store.payments], [D("60000.00")])
        self.assertEqual(self.store.ledger[0]["amount_delta"], D("7010.00"))

    def test_mixed_invoice_the_customer_can_be_chosen_to_pay_the_difference(self):
        """Owner 2026-11-11: the scrap is worth more than the new piece's gold (baseline OUT) but the customer pays the difference, so the sale price and the making are right."""
        self.select_salesperson()
        self.scan("01260925")
        self.add_old_gold("21", "20")
        self.settle()
        self.wait_until(lambda: self.text("paymentDirectionLabel") == "المدفوع للعميل")
        self.click(self.item("directionIn"))
        self.settle()
        self.wait_until(lambda: self.text("paymentDirectionLabel") == "المستلم من العميل")
        self.receive("5000")
        self.settle()
        self.assertEqual(self.text("summaryDueLabel"), "المستلم من العميل")
        self.finalize()
        self.assertEqual([(p["direction"], p["amount"]) for p in self.store.payments], [("IN", D("5000.00"))])

    # ------------------------------------------------------------ 20: cancel / failure

    # ------------------------------------------------------------ real money, direction, account (real clicks)

    def test_exchange_where_the_shop_pays_and_the_direction_is_explicit(self):
        self.select_salesperson()
        self.scan("01260925")
        self.add_old_gold("21", "20")                  # 124,140 − 1.5% = O 122,277.90 > gold 65,436 → OUT
        self.settle()
        self.wait_until(lambda: self.text("paymentDirectionLabel") == "المدفوع للعميل")
        self.assertTrue(self.item("directionOut").property("visible"))           # mixed invoice (owner 2026-11-11): the employee may choose who pays
        self.assertTrue(self.item("directionIn").property("visible"))
        self.receive("55000")
        self.settle()
        self.wait_until(lambda: self.text("summaryEffectiveSale") == "67,280 ج")
        self.assertEqual((self.text("summaryDueLabel"), self.text("summaryDue"), self.text("summaryAverageMaking")),
                         ("المدفوع للعميل", "55,000 ج", "175.42"))
        # F8 never guesses a price when something is sold.
        self.assertFalse(self.item("payFullButton").property("visible"))          # no dead button
        QTest.keyClick(self.root, Qt.Key_F8)                                   # and F8 does nothing
        self.assertEqual(self.text("legAmount_0"), "55000")
        self.snapshot("shop-pays")
        self.finalize()
        self.assertEqual([(p["direction"], p["amount"]) for p in self.store.payments], [("OUT", D("55000.00"))])
        self.assertEqual([m["amount_delta"] for m in self.store.cash_movements], [D("-55000.00")])
        self.assertEqual(self.store.invoices[0]["sell_total"], D("67277.90"))

    def test_exchange_where_the_customer_pays_the_shop(self):
        self.select_salesperson()
        self.scan("01260925")
        self.add_old_gold("21", "5")                   # O 30,569.47 < gold → IN
        self.settle()
        self.wait_until(lambda: self.text("paymentDirectionLabel") == "المستلم من العميل")
        self.receive("36440")
        self.settle()
        self.wait_until(lambda: self.text("summaryEffectiveSale") == "67,010 ج")
        self.assertEqual((self.text("summaryDueLabel"), self.text("summaryAverageMaking")),
                         ("المستلم من العميل", "149.85"))
        self.snapshot("customer-pays")
        self.finalize()
        self.assertEqual([m["amount_delta"] for m in self.store.cash_movements], [D("36440.00")])

    def test_f8_fills_the_full_amount_for_old_gold_only(self):
        self.select_salesperson()
        self.add_old_gold("21", "10")                  # 62,070 − 1.5% = 61,138.95 owed to the customer
        self.settle()
        self.wait_until(lambda: self.item("payFullButton").property("visible"))
        QTest.keyClick(self.root, Qt.Key_F8)
        self.wait_until(lambda: self.text("legAmount_0") == "61140.00", "F8 did not fill")
        self.settle()
        self.assertEqual((self.text("paymentDirectionLabel"), self.text("summaryDue")),
                         ("المدفوع للعميل", "61,140 ج"))
        self.finalize()
        self.assertEqual([m["amount_delta"] for m in self.store.cash_movements], [D("-61140.00")])


    def test_exchange_discount_is_open_and_a_low_one_is_warned_not_blocked(self):
        # Owner decision 2026-10-28: any percent is accepted; one under 1.25% is saved and goes to the manager reviews.
        self.select_salesperson()
        self.scan("01260925")
        self.add_old_gold("21", "5")
        self.receive("36440")
        self.settle()
        self.assertFalse(self.item("discountChangedFlag").property("visible"))
        self.type_into("oldGoldDiscountField", "5.5")                                     # above the old maximum: accepted
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: self.vm._draft().old_gold_lines[0].discount_value == "5.5", "an open discount is applied")
        self.assertEqual(self.text("discountWarning"), "")
        self.type_into("oldGoldDiscountField", "1")                                       # under the minimum: warned, still applied
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: self.vm._draft().old_gold_lines[0].discount_value == "1")
        self.assertEqual(self.text("discountWarning"), "أقل من \u20661.25%\u2069 — ستُراجَع من المدير")
        self.type_into("oldGoldDiscountField", "abc")                                     # malformed: the last value returns
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: self.text("oldGoldDiscountField") == "1")
        self.assertEqual(self.vm._draft().old_gold_lines[0].discount_value, "1")
        self.name_customer()
        self.finalize()
        self.assertEqual([r["review_type"] for r in self.store.reviews], ["OLD_GOLD_DISCOUNT"])

    def test_pound_and_bar_scrap_take_a_cashback_instead_of_a_discount(self):
        self.select_salesperson()
        combo = self.item("scrapKindCombo")
        self.assertEqual(combo.property("currentIndex"), 0)                               # متنوع by default
        self.assertFalse(self.item("cashbackField").property("visible"))
        combo.setProperty("currentIndex", 1)
        combo.activated.emit(1)                                                           # جنيهات
        self.wait_until(lambda: self.item("cashbackField").property("visible"))
        self.assertEqual((self.vm.scrapKind, self.vm.oldGoldKaratId), ("POUND", 1))
        self.type_into("cashbackField", "40")
        self.type_into("oldGoldWeight", "8")
        self.click("addOldGold")
        self.settle()
        self.wait_until(lambda: self.vm.oldGoldCount == 1)
        line = self.vm._draft().old_gold_lines[0]
        self.assertEqual((line.scrap_kind, line.cashback, line.discount_type), ("POUND", "40", None))
        self.assertIn("جنيهات", self.text("oldGoldKarat_0"))
        self.assertEqual(self.text("cashbackField"), "25")                                # the default again for the next line


    def test_header_places_user_left_and_balances_in_the_centre(self):
        self.header_layout_checks("")
        # Realistic large figures must still fit on one line without pushing the price card away.
        balances = self.controller.operational_viewmodels["balancesVM"]
        balances._strip = {"cash_balance": "1250300.50", "old_gold": [
            {"karat": 21, "grams": "1234.567"}, {"karat": 18, "grams": "456.789"}, {"karat": 24, "grams": "78.901"}]}
        balances.changed.emit()
        self.assertEqual(self.text("balanceCash"), "1,250,300 ج")
        self.header_layout_checks("-large")

    def header_layout_checks(self, suffix):
        for width, height in SIZES:
            self.root.setWidth(width)
            self.root.setHeight(height)
            QTest.qWait(150)
            with self.subTest(size=(width, height)):
                x = {name: self.item(name).mapToScene(QPointF(0, 0)).x()
                     for name in ("topUserName", "balanceStrip", "goldPriceArea")}
                for name in ("topUserName", "balanceStrip", "balanceCash", "balanceKarat_21",
                             "balanceKarat_18", "balanceKarat_24", "goldPriceArea", "connectionDot"):
                    self.assert_inside_window(self.item(name))
                    item = self.item(name)
                    if item.property("contentWidth") is not None:                    # never clipped
                        self.assertLessEqual(item.property("contentWidth"), item.width() + 1, f"{name} clipped")
                # Owner 2026-11-18: the logout button is gone; the balances and the Gold Price card moved into the sidebar (physical right), stacked under each other.
                self.assert_inside_window(self.item("logoutButton"))
                self.assertIsNone(self.visible_item("topBar"))                               # the top bar was removed to free the space
                card = self.item("goldPriceArea")
                strip = self.item("balanceStrip")
                self.assertGreater(x["topUserName"], 0)                                      # the user name sits in the sidebar, under الإدارة
                self.assertGreater(self.item("topUserName").mapToScene(QPointF(0, 0)).y(), card.mapToScene(QPointF(0, card.height())).y())
                self.assertGreaterEqual(card.width(), 150)
                for label in card.findChildren(QObject):                          # price card text never clipped
                    if label.property("contentWidth") is not None and label.property("visible"):
                        self.assertLessEqual(label.property("contentWidth"), label.property("width") + 1,
                                             f"price card text clipped: {label.property('text')}")
                # ONE column of boxes: النقدية / 21 / 18 / 24 top to bottom, then the price card, all inside the sidebar.
                names = ("balanceBoxCash", "balanceBox_21", "balanceBox_18", "balanceBox_24")
                centres = [self.item(n).mapToScene(QPointF(self.item(n).width() / 2, self.item(n).height() / 2)) for n in names]
                self.assertLess(max(c.x() for c in centres) - min(c.x() for c in centres), 1.5, "boxes are not in one column")
                ys = [c.y() for c in centres]
                self.assertEqual(ys, sorted(ys))
                self.assertLessEqual(strip.mapToScene(QPointF(0, strip.height())).y(), card.mapToScene(QPointF(0, 0)).y() + 1, "price card is not under the balances")
                # The connection state and the logout button sit under the price card, inside the window.
                self.assertTrue(self.item("connectionDot").property("visible"))
                self.assertFalse(self.item("connectionStatus").property("visible"))                 # the dot alone says «متصل»; an error is spelled out
                self.snapshot(f"header-{width}x{height}{suffix}")

    def test_all_methods_stay_visible_and_unavailable_ones_cannot_save(self):
        self.store.bank_accounts.clear()                                       # no wallet, no bank: never faked
        self.vm.refreshReference()
        self.wait_until(lambda: self.vm._reference.get("bank_accounts") == [])
        self.select_salesperson()
        self.scan("01260925")
        combo = self.item("legMethod_0")
        self.assertEqual(combo.property("count"), 4)
        self.assertEqual([m["text"] for m in self.vm.paymentMethods], ["نقدي", "محفظة", "InstaPay", "تحويل بنكي"])
        self.receive("67010")
        for index, text in ((1, "لا توجد محفظة مفعلة"), (2, "لا يوجد حساب بنكي مفعّل"), (3, "لا يوجد حساب بنكي مفعّل")):
            with self.subTest(method=index):
                self.choose("legMethod_0", index)
                self.wait_until(lambda: self.text("legUnavailable_0") == text)
                self.assertTrue(self.item("legUnavailable_0").property("visible"))
                self.assertFalse(self.item("legAccount_0").property("visible"))
                self.settle()
                self.wait_until(lambda: text in self.text("invoiceProblems"))
                self.assertFalse(self.item("finalizeInvoice").property("enabled"))
                if index == 1:
                    self.snapshot("payment-no-wallet")
        QTest.keyClick(self.root, Qt.Key_F9)                                   # F9 cannot save it either
        QTest.qWait(200)
        self.assertFalse(self.item("confirmFinalizeDialog").property("opened"))
        self.assertEqual((self.store.payments, self.store.bank_movements, self.store.cash_movements), ([], [], []))
        self.choose("legMethod_0", 0)                                          # cash still works
        self.wait_until(lambda: not self.item("legUnavailable_0").property("visible"))
        self.settle()
        self.finalize()
        self.assertEqual([m["amount_delta"] for m in self.store.cash_movements], [D("67010.00")])

    def test_real_accounts_enable_wallet_instapay_and_bank_transfer(self):
        # Fixture: one bank account (7) and one wallet (9): each is preselected for its methods.
        self.select_salesperson()
        self.scan("01260925")
        for index, account in ((1, "9"), (2, "7"), (3, "7")):
            with self.subTest(method=index):
                self.choose("legMethod_0", index)
                self.wait_until(lambda: self.item("legAccount_0").property("visible"))
                self.assertFalse(self.item("legUnavailable_0").property("visible"))
                self.assertEqual(self.vm.paymentLegs[0]["account"], account)
        self.snapshot("payment-bank-transfer-account")


    def test_manual_entry_dialog_explains_the_reasons(self):
        self.select_salesperson()
        QTest.keyClick(self.root, Qt.Key_F5)
        self.wait_until(lambda: self.item("manualPanel").property("visible"))
        self.assertEqual(self.text("manualHint"),
                         "إذا أمكن تحديد القطعة من البحث F3، استخدم القطعة المسجلة بدل الإدخال اليدوي.")
        self.assertEqual([self.text("manualReason_" + c) for c in ("NO_BARCODE", "BARCODE_LOST", "NOT_FOUND", "OTHER")],
                         ["لم يُنشأ لها باركود", "الباركود مفقود أو تالف", "لم أجد القطعة في البحث", "سبب آخر"])
        for code in ("NO_BARCODE", "BARCODE_LOST", "NOT_FOUND", "OTHER"):
            self.assert_inside_window(self.item("manualReason_" + code))
        self.snapshot("manual-entry-reasons")

    # ---- save confirmation: حفظ فقط / حفظ وطباعة / إلغاء; printing only after the save
    def open_confirmation(self):
        self.select_salesperson()
        self.scan("01260925")
        self.receive("67010")
        self.settle()
        self.name_customer()
        self.wait_until(lambda: self.vm.canFinalize)
        QTest.keyClick(self.root, Qt.Key_F9)
        dialog = self.item("confirmFinalizeDialog")
        self.wait_until(lambda: dialog.property("opened"))
        QTest.qWait(250)
        return dialog

    def test_confirmation_offers_save_only_save_and_print_and_cancel(self):
        dialog = self.open_confirmation()
        self.assertEqual([self.text(n) for n in ("confirmFinalize", "confirmSaveAndPrint", "confirmBack")],
                         ["حفظ فقط", "حفظ وطباعة (Enter)", "إلغاء (Esc)"])
        for name in ("confirmFinalize", "confirmSaveAndPrint", "confirmBack"):
            self.assert_inside_window(self.item(name))
        self.snapshot("save-confirmation")
        self.click("confirmBack")                                              # إلغاء: nothing saved
        self.wait_until(lambda: not dialog.property("visible"))
        self.assertEqual((self.store.invoices, self.printer.calls), ([], []))
        self.assertEqual(self.vm.saleCount, 1)                                 # the draft is still there

    def test_a_sale_with_old_gold_can_be_printed_at_its_full_sale_total_by_a_real_click(self):
        # Owner 2026-11-12: the box is offered only for a sale with the customer's old gold, unticked every time.
        dialog = self.open_confirmation()
        self.assertFalse(self.item("printSaleTotal").property("visible"))       # a sale only: nothing to choose
        self.click("confirmBack")
        self.wait_until(lambda: not dialog.property("visible"))
        self.add_old_gold("21", "5")
        self.receive("36440")
        self.settle()
        self.wait_until(lambda: self.vm.mixed and self.vm.canFinalize, f"blocked: {self.vm.blockingProblems}")
        for width, height in ((1440, 900), (1280, 800), (1080, 680)):
            self.root.setWidth(width)
            self.root.setHeight(height)
            QTest.qWait(150)
            QTest.keyClick(self.root, Qt.Key_F9)
            self.wait_until(lambda: dialog.property("opened"), f"confirmation not opened at {width}")
            QTest.qWait(250)
            box = self.item("printSaleTotal")
            self.assertTrue(box.property("visible"))
            self.assertFalse(box.property("checked"))                            # never remembered
            self.assertEqual(box.property("text"), "اطبع إجمالي البيع كامل (بدون خصم الكسر)")
            for name in ("printSaleTotal", "confirmSaveAndPrint", "confirmFinalize", "confirmBack"):
                self.assert_inside_window(self.item(name))
                self.assertFalse(self.item(name).property("contentItem").property("truncated"), f"{name} text cut at {width}x{height}")
            self.click(box)
            self.wait_until(lambda: box.property("checked"), "the box did not tick")
            self.snapshot(f"sale-total-{width}x{height}")
            if (width, height) != (1080, 680):
                self.click("confirmBack")
                self.wait_until(lambda: not dialog.property("visible"))
        self.click("confirmSaveAndPrint")
        self.wait_until(lambda: self.vm.hasSuccess and self.vm.printSucceeded, f"not printed: {self.vm.errorMessage!r}")
        self.assertEqual(len(self.store.invoices), 1)
        self.assertEqual(self.printer.modes, [{"sale_total": True}])

    def test_save_only_finalizes_without_a_print_job(self):
        self.open_confirmation()
        self.click("confirmFinalize")
        self.wait_until(lambda: self.vm.hasSuccess)
        self.wait_until(lambda: not self.item("confirmFinalizeDialog").property("visible"))
        self.assertEqual(len(self.store.invoices), 1)
        self.assertEqual(self.printer.calls, [])
        self.assertFalse(self.item("printStatusBanner").property("visible"))

    def test_save_and_print_finalizes_once_then_prints_the_committed_invoice(self):
        self.open_confirmation()
        self.click("confirmSaveAndPrint")
        self.wait_until(lambda: self.vm.hasSuccess and self.vm.printSucceeded)
        self.wait_until(lambda: not self.item("confirmFinalizeDialog").property("visible"))
        self.assertEqual(len(self.store.invoices), 1)                            # one invoice
        self.assertEqual(len(self.store.payments), 1)                            # one payment
        self.assertEqual(len(self.store.cash_movements), 1)                      # one movement
        self.assertEqual(self.printer.calls, ["901"])                            # the committed invoice id
        self.assertEqual(self.text("printStatusText"), "تم إرسال الفاتورة للطابعة.")
        self.snapshot("saved-and-printed")

    def test_save_and_print_shows_busy_and_ignores_repeated_retry(self):
        import threading
        self.printer.gate = gate = threading.Event()
        self.addCleanup(gate.set)
        self.open_confirmation()
        self.click("confirmSaveAndPrint")
        self.wait_until(lambda: self.vm.hasSuccess and self.vm.printBusy, "print never started")
        self.wait_until(lambda: self.item("printStatusBanner").property("visible"))
        self.assertEqual(self.vm.printStatusText, "جاري إرسال أمر الطباعة...")
        self.assertTrue(self.item("printBusyIndicator").property("visible"))
        self.assertEqual(self.text("printStatusText"), "جاري إرسال أمر الطباعة...")
        self.assert_inside_window(self.item("printStatusBanner"))
        for _ in range(4):                                       # repeated retry signals while the job is in flight
            self.vm.retryPrint()
        QTest.qWait(80)
        self.assertEqual(self.printer.calls, ["901"])            # ONE job
        gate.set()
        self.wait_until(lambda: self.vm.printSucceeded and not self.vm.printBusy)
        self.assertEqual(self.text("printStatusText"), "تم إرسال الفاتورة للطابعة.")
        self.assertFalse(self.item("printBusyIndicator").property("visible"))
        self.assertEqual(self.printer.calls, ["901"])
        self.assertEqual((len(self.store.invoices), len(self.store.payments)), (1, 1))

    def test_printer_failure_keeps_the_invoice_and_offers_retry(self):
        self.printer.outcome = (False, "الطابعة 'Brother HL-L2360D series' غير متاحة أو غير متصلة.")
        self.open_confirmation()
        self.click("confirmSaveAndPrint")
        self.wait_until(lambda: self.vm.hasSuccess and self.vm.printFailed)
        self.wait_until(lambda: not self.item("confirmFinalizeDialog").property("visible"))
        self.assertEqual(len(self.store.invoices), 1)                            # still finalized
        self.assertEqual(self.store.items["100"]["inventory_status"], "SOLD")
        self.assertEqual([m["amount_delta"] for m in self.store.cash_movements], [D("67010.00")])
        self.assertIn("غير متاحة", self.text("printStatusText"))
        self.assertTrue(self.text("printStatusText").startswith("تعذر إرسال الفاتورة للطابعة."))
        self.assertTrue(self.item("printRetry").property("visible"))
        self.snapshot("print-failed")
        self.printer.outcome = (True, "تم إرسال الفاتورة للطابعة.")
        retry, banner = self.item("printRetry"), self.item("printStatusBanner")
        self.assertLessEqual(retry.height(), banner.height())                  # never spills over the banner
        self.click("printRetry")
        self.wait_until(lambda: self.vm.printSucceeded, f"retry: {self.printer.calls} {self.vm.printMessage!r}")
        self.assertEqual(len(self.printer.calls), 2)
        self.assertEqual((len(self.store.invoices), len(self.store.payments), len(self.store.cash_movements)),
                         (1, 1, 1))                                              # retry never reposts anything

    def test_balance_strip_colours_are_distinct_and_zero_is_muted(self):
        self.select_salesperson()
        balances = self.controller.operational_viewmodels["balancesVM"]
        self.wait_until(lambda: balances.ready)
        names = ("balanceCash", "balanceKarat_21", "balanceKarat_18", "balanceKarat_24")
        boxes = ("balanceBoxCash", "balanceBox_21", "balanceBox_18", "balanceBox_24")
        colours = [self.item(n).property("accent").name() for n in boxes]
        self.assertEqual(len(set(colours)), 4)                                   # one stable colour each
        # Fixture: cash 0, 21K 100.000, 18K 0.000, 24K 0.000 → zero figures muted, never hidden.
        self.assertEqual([self.item(n).property("opacity") < 1 for n in names], [True, False, True, True])
        self.assertTrue(all(self.item(n).property("visible") for n in names))
        self.assertTrue(self.item("balanceCash").property("font").bold())        # cash is the most prominent
        self.snapshot("balance-strip-colours")

    def piece_for_23000(self):
        # 3.600 g × 6232 = 22,435.20 gold, so 23,000 is a real commercial amount.
        self.store.items["106"] = {**self.store.items["100"], "inventory_item_id": "106", "weight_grams": D("3.600"),
                                   "barcode_value": "06260925"}
        self.select_salesperson()
        self.scan("06260925")



    def test_save_without_a_customer_name_is_refused_and_focuses_the_name(self):
        self.select_salesperson()
        self.scan("01260925")
        self.receive("67010")
        self.settle()
        self.wait_until(lambda: "اسم العميل مطلوب لإتمام الفاتورة" in self.text("invoiceProblems"))
        self.assertFalse(self.item("finalizeInvoice").property("enabled"))
        QTest.keyClick(self.root, Qt.Key_F9)
        QTest.qWait(200)
        self.assertFalse(self.item("confirmFinalizeDialog").property("opened"))
        self.assertTrue(self.item("customerNameField").property("activeFocus"))
        self.type_into("customerNameField", "   ")                              # whitespace is not a name
        QTest.qWait(80)
        self.settle()
        self.assertFalse(self.vm.canFinalize)
        self.snapshot("save-without-customer")
        self.assertEqual(self.store.invoices, [])

    def test_save_and_print_without_a_bill_printer_saves_nothing_and_offers_settings(self):
        self.printer.ready = (False, "لم يتم تحديد طابعة الفواتير. اخترها من الإعدادات.")
        dialog = self.open_confirmation()
        self.click("confirmSaveAndPrint")
        self.wait_until(lambda: self.text("billPrinterMissing") == "لم يتم تحديد طابعة الفواتير. اخترها من الإعدادات.")
        self.assertTrue(dialog.property("opened"))                              # nothing saved, dialog stays
        self.assertEqual((self.store.invoices, self.printer.calls), ([], []))
        self.snapshot("save-and-print-without-bill-printer")
        self.click("openPrintingSettings")
        self.wait_until(lambda: self.root.property("currentPage") == 6)
        self.wait_until(lambda: not dialog.property("visible"))
        self.assert_provider_settings_loaded()
        self.assertEqual(self.store.invoices, [])
        self.root.setProperty("currentPage", 1)
        self.wait_until(lambda: self.item("finalizeInvoice").property("visible"))
        self.click("finalizeInvoice")                                          # حفظ فقط still works
        self.wait_until(lambda: dialog.property("opened"))
        QTest.qWait(250)
        self.click("confirmFinalize")
        self.wait_until(lambda: self.vm.hasSuccess)
        self.assertEqual((len(self.store.invoices), self.printer.calls), (1, []))

    def test_settings_printing_has_two_independent_printers(self):
        printing = self.controller.operational_viewmodels["printerSettingsVM"]
        self.root.setProperty("currentPage", 6)
        self.root.findChild(QObject, "settingsPage").setProperty("openSection", "printing")
        self.wait_until(lambda: self.visual_item("billPrinterCombo") is not None)
        self.assert_provider_settings_loaded()
        self.scroll_settings_to("billPrinterCombo")
        self.choose("billPrinterCombo", 0)
        self.wait_until(lambda: printing.billPrinter["name"] == "Brother HL-L2360D series")
        self.assertEqual(printing.labelPrinter["name"], "")                    # untouched
        self.scroll_settings_to("labelPrinterCombo")
        self.choose("labelPrinterCombo", 1)
        self.wait_until(lambda: printing.labelPrinter["name"] == "ZDesigner GK420t")
        self.assertEqual(printing.billPrinter["name"], "Brother HL-L2360D series")
        # the label's look (owner 2026-11-13): the new sheet is the default; the old layout is one click away and back
        self.scroll_settings_to("labelStyleCombo")
        self.assertEqual(printing.labelStyle, "v2")
        self.choose("labelStyleCombo", 1)
        self.wait_until(lambda: printing.labelStyle == "legacy")
        self.choose("labelStyleCombo", 0)
        self.wait_until(lambda: printing.labelStyle == "v2")
        self.assertEqual(printing.billStyle, "variant_c")                      # the bill's look is a separate choice
        self.click("testBillPrint")
        # The bill test print runs on a background thread (the UI never freezes): wait for its one job.
        self.wait_until(lambda: len(self.printing_jobs) == 1 and not printing.billTestBusy, "bill test print not done")
        self.scroll_settings_to("testLabelPrint")
        self.click("testLabelPrint")
        self.assertEqual(self.printing_jobs, [("bill", "Brother HL-L2360D series"), ("label", "ZDesigner GK420t")])
        self.assertEqual(self.store.invoices, [])
        for width, height in SIZES:
            self.root.setWidth(width)
            self.root.setHeight(height)
            QTest.qWait(150)
            self.scroll_settings_to("settingsPrinting")
            self.assertIsNotNone(self.visual_item("settingsPrinting"))
            self.scroll_settings_to("labelStyleCombo")
            self.assert_inside_window(self.item("labelStyleCombo"))            # the label style choice is reachable at every size
            self.snapshot(f"settings-printing-{width}x{height}")

    def test_f7_description_is_the_last_field_before_add(self):
        self.select_salesperson()
        QTest.keyClick(self.root, Qt.Key_F7)
        self.wait_until(lambda: self.item("stockSalePanel").property("visible"))
        self.wait_until(lambda: self.item("stockType").property("activeFocus"))   # the first field
        y = {n: self.item(n).mapToScene(QPointF(0, self.item(n).height() / 2)).y()          # vertical centres
             for n in ("stockType", "stockKarat_21", "stockWeight", "stockFactory", "stockSize", "stockNotes",
                       "stockDescription", "stockAdd")}
        self.assertLess(y["stockType"], y["stockKarat_21"])
        self.assertLess(y["stockKarat_21"], y["stockWeight"])
        self.assertLess(y["stockWeight"], y["stockNotes"])
        self.assertLess(y["stockNotes"], y["stockDescription"])                # الوصف is the last input
        self.assertAlmostEqual(y["stockDescription"], y["stockAdd"], delta=6)    # beside إضافة
        self.item("stockNotes").forceActiveFocus()
        QTest.keyClick(self.root, Qt.Key_Tab)
        self.wait_until(lambda: self.item("stockDescription").property("activeFocus"), "Tab from notes")
        self.snapshot("f7-description-last")

    def test_sales_table_has_no_line_total_column(self):
        self.select_salesperson()
        self.scan("01260925")
        self.settle()
        self.assertIsNone(self.visual_item("saleLineTotal_0"))
        self.assertEqual(self.text("saleSize_0"), "—")
        self.assertEqual(self.text("saleNotes_0"), "فص أزرق")
        self.snapshot("sales-table")

    def test_instapay_offers_only_real_accounts_and_posts_to_them(self):
        # Two real bank accounts: the employee must choose (a single one is preselected).
        self.store.bank_accounts[10] = {"id": 10, "name": "حساب ثانٍ", "account_type": "BANK", "bank_name": "QNB",
                                        "account_label": "", "is_active": 1}
        self.vm.refreshReference()
        self.wait_until(lambda: len(self.vm._reference.get("bank_accounts", [])) == 3)
        self.select_salesperson()
        self.scan("01260925")
        self.choose("legMethod_0", 2)                                          # InstaPay
        self.wait_until(lambda: self.item("legAccount_0").property("visible"))
        self.receive("67010")
        self.settle()
        self.wait_until(lambda: "اختر الحساب" in self.text("invoiceProblems"))
        self.assertFalse(self.item("finalizeInvoice").property("enabled"))
        self.choose("legAccount_0", 0)
        self.settle()
        self.finalize()
        payment = self.store.payments[0]
        self.assertEqual((payment["payment_method_id"], payment["bank_account_id"]), (3, 7))
        self.assertEqual([(m["bank_account_id"], m["amount_delta"]) for m in self.store.bank_movements],
                         [(7, D("67010.00"))])
        self.assertEqual(self.store.cash_movements, [])

    def test_balance_strip_shows_only_cash_and_counted_old_gold(self):
        self.select_salesperson()
        balances = self.controller.operational_viewmodels["balancesVM"]
        self.wait_until(lambda: balances.ready)
        self.assertEqual([self.text(n) for n in ("balanceCash", "balanceKarat_21", "balanceKarat_18",
                                                 "balanceKarat_24")],
                         ["0 ج", "100.00", "0.00", "0.00"])
        self.assertEqual([(self.item(b).property("caption"), self.item(b).property("karat"))
                          for b in ("balanceBoxCash", "balanceBox_21", "balanceBox_18", "balanceBox_24")],
                         [("النقدية", ""), ("كسر", "21"), ("كسر", "18"), ("كسر", "24")])
        strip = self.item("balanceStrip")
        texts = [child.property("text") or "" for child in strip.findChildren(QObject)]
        self.assertFalse([t for t in texts if "محفظة" in t or "InstaPay" in t or "بنك" in t])
        self.add_old_gold("21", "10")
        self.settle()
        QTest.keyClick(self.root, Qt.Key_F8)
        self.settle()
        reviews = self.controller.operational_viewmodels["reviewsVM"]
        reloads = reviews._latest.get("accounts", 0)
        self.finalize()
        self.wait_until(lambda: self.text("balanceCash") == "⁦−61,140⁩ ج", "cash not refreshed")
        self.assertGreater(reviews._latest.get("accounts", 0), reloads)          # wallet / bank balances too
        self.assertEqual(self.text("balanceKarat_21"), "110.00")
        self.snapshot("balance-strip")

    def test_cancel_and_failure_write_nothing(self):
        self.select_salesperson()
        self.type_into("customerNameField", "عميل جديد")
        self.scan("01260925")
        self.receive("67010")
        self.settle()
        self.click("finalizeInvoice")
        dialog = self.item("confirmFinalizeDialog")
        self.wait_until(lambda: dialog.property("opened"))
        QTest.qWait(250)
        self.click("confirmBack")
        self.wait_until(lambda: not dialog.property("visible"))
        before = copy.deepcopy(self.store.tables())
        InvoiceRepo.fail_on = "insert_sale_line"
        self.addCleanup(setattr, InvoiceRepo, "fail_on", None)
        self.click("finalizeInvoice")
        self.wait_until(lambda: dialog.property("opened"))
        QTest.qWait(250)
        self.click("confirmFinalize")
        self.wait_until(lambda: self.vm.errorMessage != "")
        self.assertEqual(self.store.tables(), before)                         # no invoice, no customer, no stock change
        self.assertEqual(self.store.new_customers, [])

    # ------------------------------------------------------------ keyboard and layout

    def test_keyboard_only_invoice_at_1080(self):
        self.root.setWidth(1080)
        self.root.setHeight(680)
        self.select_salesperson()
        self.item("invoiceBarcodeField").forceActiveFocus()
        for key in "01260925":
            QTest.keyClick(self.root, key)
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: self.vm.saleCount == 1)
        QTest.keyClick(self.root, Qt.Key_2, Qt.AltModifier)
        self.wait_until(lambda: self.item("oldGoldWeight").property("activeFocus"))
        QTest.keyClick(self.root, Qt.Key_5)
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: self.vm.oldGoldCount == 1)
        QTest.keyClick(self.root, Qt.Key_M, Qt.ControlModifier)                # straight to إجمالي الفاتورة
        self.wait_until(lambda: self.item("legAmount_0").property("activeFocus"))
        for key in "36440":
            QTest.keyClick(self.root, key)
        QTest.keyClick(self.root, Qt.Key_F4)                                   # the customer name, by keyboard
        for key in "زبون":
            QTest.keyClick(self.root, key)
        self.settle()
        QTest.keyClick(self.root, Qt.Key_F9)
        dialog = self.item("confirmFinalizeDialog")
        self.wait_until(lambda: dialog.property("opened"))
        QTest.qWait(250)
        QTest.keyClick(self.root, Qt.Key_Return)
        self.wait_until(lambda: self.vm.hasSuccess, f"keyboard save failed: {self.vm.errorMessage}")
        self.wait_until(lambda: not dialog.property("visible"))
        QTest.keyClick(self.root, Qt.Key_F2)
        self.wait_until(lambda: not self.vm.hasSuccess and self.vm.saleCount == 0)
        self.assertEqual(self.warnings, [])

    def test_one_screen_layout_and_screenshots_at_all_sizes(self):
        self.select_salesperson()
        self.store.customers["12"].update(mobile="01001234567")
        self.store.warnings[12] = {"flag_id": "8"}
        self.type_into("customerNameField", "عميل")
        popup = self.item("customerSuggestions")
        self.wait_until(lambda: popup.property("opened"))
        self.click("customerSuggestion_0")
        self.scan("01260925")
        self.scan("02260925")
        self.add_old_gold("21", "5")
        self.add_old_gold("18", "2.5")
        # The widest money area: direction choice, InstaPay with its account, a second leg, an account amount.
        self.choose("legMethod_0", 2)
        self.total("41000")
        self.type_into("legAmount_0", "30000")
        self.click("addPaymentLeg")
        self.wait_until(lambda: self.visual_item("legAmount_1") is not None)
        self.receive("10000", leg=1)
        self.type_into("accountAmountField", "1000")     # direction follows the money automatically
        self.settle()
        target = os.getenv("MASGOLD_UI_REVIEW_DIR")
        for width, height in SIZES:
            self.root.setWidth(width)
            self.root.setHeight(height)
            QTest.qWait(150)
            for name in ("invoiceSalesperson", "customerNameField", "customerMobileField", "customerPlaceField",
                         "customerAccount", "invoiceBarcodeField", "openItemSearch", "openManualEntry",
                         "openStockSale", "karatChip_21", "oldGoldWeight", "addOldGold", "soldWeights",
                         "boughtWeights", "summaryGoldValue", "summaryEffectiveSale", "summaryAverageMaking",
                         "oldGoldDiscountField", "summaryOldGold",
                         "legMethod_0", "legAccount_0", "legAmount_0", "legMethod_1", "legAmount_1", "removeLeg_1",
                         "accountAmountField", "summaryDueLabel", "summaryDue", "finalizeInvoice",
                         "balanceCash", "balanceKarat_21", "balanceKarat_18", "balanceKarat_24"):
                item = self.item(name)
                self.assertTrue(item.property("visible"), f"{name} hidden at {width}x{height}")
                self.assert_inside_window(item)
            # The final amount and Save keep a full-size panel (never squeezed by the money rows).
            self.assertGreaterEqual(self.item("finalizeInvoice").property("width"), 140, f"save at {width}x{height}")
            due = self.item("summaryDue")
            self.assertLessEqual(due.property("contentWidth"), due.property("width") + 1, f"due at {width}x{height}")
            sale_panel, old_panel = self.item("salePanel"), self.item("oldGoldPanel")
            self.assertGreater(sale_panel.mapToScene(QPointF(0, 0)).x(), old_panel.mapToScene(QPointF(0, 0)).x())
            self.assertGreaterEqual(self.item("saleList").property("height"), 70, f"sale table at {width}x{height}")
            if target:
                Path(target).mkdir(parents=True, exist_ok=True)
                self.root.grabWindow().save(str(Path(target) / f"billing-{width}x{height}.png"))
        self.assertEqual(self.warnings, [])



    def test_live_making_follows_only_the_invoice_total(self):
        """The real ViewModel over the real service: payment rows and the account never move the
        making or its average; only إجمالي الفاتورة does."""
        from tests.test_invoice_service import PRICES
        self.store.items["100"]["weight_grams"] = D("13.430")
        patcher = patch.dict(PRICES, {1: (D("6207.0000"), D("6234.0000"))})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.select_salesperson()
        self.scan("01260925")
        self.name_customer()
        vm = self.vm

        def shown():
            self.settle()
            return vm.summary["goldValue"], vm.summary["effectiveSale"], vm.summary["averageMaking"]

        vm.setInvoiceTotal("85000")
        expected = ("83,725 ج", "85,000 ج", "95.11")
        self.assertEqual(shown(), expected)                                    # A: cash 85,000
        vm.setLegAmount(0, "84000")                                            # B: 1,000 → على العميل
        self.assertEqual((vm.accountAmount, shown()), ("1000", expected))
        vm.setLegAmount(0, "80000")
        vm.addPaymentLeg()
        vm.setLegMethod(1, "MOBILE_WALLET")                                    # C: 80,000 + 5,000 (remainder)
        self.assertEqual((vm.accountAmount, shown()), ("", expected))
        vm.setLegAmount(0, "40000")
        vm.setLegAmount(1, "20000")
        vm.addPaymentLeg()
        vm.setLegMethod(2, "INSTAPAY")
        vm.setLegAccount(2, "7")
        vm.setLegAmount(2, "24000")                                            # D: 40,000 + 20,000 + 24,000 + 1,000
        self.assertEqual([leg["amount"] for leg in vm.paymentLegs], ["40000", "20000", "24000"])
        self.assertEqual((vm.accountAmount, shown()), ("1000", expected))     # the account never moves it
        vm.setInvoiceTotal("90000")                                            # only the total changes it
        self.assertEqual(shown(), ("83,725 ج", "90,000 ج", "467.41"))


if __name__ == "__main__":
    unittest.main()
