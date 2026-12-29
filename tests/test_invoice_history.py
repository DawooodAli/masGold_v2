"""سجل الفواتير V1: read-only history search, detail (as finalized), timeline and reprint.

The service reads through a fake repository (it records every call, and has no write methods at
all); the ViewModel runs over a static service. A live read-only check of the repository SQL
runs only with MASGOLD_LIVE_READONLY_TESTS=1 (a rolled-back transaction on the dev database).
"""
from contextlib import contextmanager
from datetime import date, datetime
from decimal import Decimal
import inspect
import json
import os
import unittest

from PySide6.QtGui import QGuiApplication
from PySide6.QtTest import QTest

from app.session import AppSession
from app.viewmodels.invoice_history_viewmodel import InvoiceHistoryViewModel
from services.authentication_service import AuthenticationResult, _VERIFIED
from services.invoice_history_service import InvoiceHistoryService, LifecycleEvent

D = Decimal
EMPLOYEE = frozenset({"APP_LOGIN", "INVOICE_VIEW", "INVOICE_REPRINT"})
MANAGER = EMPLOYEE | {"MANAGEMENT_REVIEW"}
FINALIZED_AT = datetime(2026, 9, 27, 21, 51, 10)


def summary_row(number, when, **overrides):
    row = {"invoice_id": number[-2:], "invoice_number": number, "invoice_type": "SELL", "invoice_status": "FINALIZED",
           "record_origin": "NATIVE", "invoice_date": when, "finalized_at": when, "net_amount": D("90000.00"),
           "net_direction": "CUSTOMER_PAYS_SHOP", "settlement_status": "PARTIAL", "sell_total": D("90000.00"),
           "buy_total": D("0.00"), "legacy_bill_number": None, "customer_name_snapshot": "على عبدالرحمن",
           "mobile_snapshot": "01026018015", "employee_name": "علي", "money_received": D("89000.00"),
           "money_paid": D("0.00")}
    row.update(overrides)
    return row


def invoice(**overrides):
    """26092701 as finalized: 90,000 total = 80,000 cash + 9,000 wallet + 1,000 on the account."""
    details = {"L": "1000.00", "P": "89000.00", "N": "90000.00", "effective_sale_total": "90000.00",
               "gold_value_total": "83722.62", "making_total": "6277.38", "average_making_per_gram": "467.41",
               "making_status": "WITHIN_RANGE"}
    row = {
        "invoice_id": "21", "invoice_number": "26092701", "invoice_type": "SELL", "invoice_status": "FINALIZED",
        "record_origin": "NATIVE", "customer_id": "12", "employee_id": "5", "employee_name": "علي",
        "invoice_date": FINALIZED_AT, "finalized_at": FINALIZED_AT, "sell_total": D("90000.00"),
        "buy_total": D("0.00"), "net_amount": D("90000.00"), "net_direction": "CUSTOMER_PAYS_SHOP",
        "settlement_status": "PARTIAL", "notes": None, "finalized_by_name": "المالك",
        "customer_code_snapshot": "C000012", "customer_name_snapshot": "على عبدالرحمن",
        "mobile_snapshot": "01026018015", "place_snapshot": "القناطر",
        "balance_before": D("0.00"), "balance_after": D("1000.00"),
        "lines": [
            {"line_id": "51", "line_number": 1, "line_type": "SELL_INVENTORY", "identification_method": "SCAN",
             "inventory_item_id": "100", "karat_value": 21, "weight_grams": D("10.000"), "quantity": 1,
             "item_name_snapshot": "خاتم", "category_snapshot": "خواتم", "factory_snapshot": "لوكس",
             "size_snapshot": "18", "barcode_snapshot": "01260925", "gold_price_per_gram": D("6234.0000"),
             "making_total": D("4000.00"), "line_total": D("66340.00"), "notes": None},
            {"line_id": "52", "line_number": 2, "line_type": "SELL_UNIDENTIFIED", "identification_method": "MANUAL",
             "inventory_item_id": None, "karat_value": 21, "weight_grams": D("2.430"), "quantity": 1,
             "item_name_snapshot": "حلق", "category_snapshot": None, "factory_snapshot": None,
             "size_snapshot": None, "barcode_snapshot": None, "gold_price_per_gram": D("6234.0000"),
             "making_total": D("1277.38"), "line_total": D("16425.00"), "notes": "الباركود مفقود"},
            {"line_id": "53", "line_number": 3, "line_type": "SELL_OLD_GOLD", "identification_method": None,
             "inventory_item_id": None, "karat_value": 21, "weight_grams": D("1.000"), "quantity": 1,
             "item_name_snapshot": "دبلة", "category_snapshot": None, "factory_snapshot": None,
             "size_snapshot": None, "barcode_snapshot": None, "gold_price_per_gram": D("6234.0000"),
             "making_total": D("1000.00"), "line_total": D("7235.00"), "notes": None},
            {"line_id": "54", "line_number": 4, "line_type": "BUY_OLD_GOLD", "karat_value": 18,
             "weight_grams": D("2.000"), "quantity": 1, "gold_price_per_gram": D("5320.0000"),
             "gross_total": D("10640.00"), "discount_type": "PERCENT", "discount_value": D("1.50"),
             "discount_amount": D("159.60"), "line_total": D("10480.40"), "notes": None}],
        "payments": [
            {"payment_id": "71", "payment_method_code": "PHYSICAL_CASH", "payment_method_name": "نقدي",
             "direction": "IN", "amount": D("80000.00"), "occurred_at": FINALIZED_AT},
            {"payment_id": "72", "payment_method_code": "MOBILE_WALLET", "payment_method_name": "محفظة",
             "direction": "IN", "amount": D("9000.00"), "occurred_at": FINALIZED_AT}],
        "price_snapshots": [{"karat_value": 21, "shop_buy_price_per_gram": D("6207.0000"),
                             "shop_sell_price_per_gram": D("6234.0000"), "source_code_snapshot": "GOLDTIMO",
                             "provider_timestamp": FINALIZED_AT}],
        "events": [
            {"event_id": "302", "event_type": "FINALIZED", "occurred_at": FINALIZED_AT, "performed_by_name": "المالك",
             "related_invoice_id": None, "details_json": json.dumps(details)},
            {"event_id": "301", "event_type": "CREATED", "occurred_at": FINALIZED_AT, "performed_by_name": "المالك",
             "related_invoice_id": None, "details_json": None}],
    }
    row.update(overrides)
    return row


class FakeRepo:
    """Read-only by construction: it has no write methods; every call is recorded."""

    def __init__(self, state):
        self.state = state

    def search_invoice_history(self, **kwargs):
        self.state["calls"].append(("search", kwargs))
        return self.state["rows"][kwargs["offset"]:kwargs["offset"] + kwargs["limit"]]

    def get_invoice(self, invoice_id):
        self.state["calls"].append(("get_invoice", invoice_id))
        row = self.state["invoices"].get(str(invoice_id))
        return None if row is None else json.loads(json.dumps(row, default=str), parse_float=D) and dict(row)

    def get_payment_accounts(self, invoice_id):
        return [{"payment_id": "72", "bank_account_id": "9", "bank_account_name": "محفظة المحل"}]

    def invoice_account_allocation(self, invoice_id, customer_id):
        return self.state["ledger"].get(str(invoice_id), [])

    def get_invoice_id_by_number(self, invoice_number):
        self.state["calls"].append(("exact", invoice_number))
        return next((k for k, v in self.state["invoices"].items() if v["invoice_number"] == invoice_number), None)

    def history_filter_options(self):
        return {"types": ["خاتم", "دبلة", "سبيكة"], "karats": [18, 21, 22, 24]}


class FakePrint:
    def __init__(self, printed=True):
        self.calls, self.printed = [], printed
        self.gate = None                       # a threading.Event: the job stays "in flight" until it is set

    def print_invoice(self, invoice_id, *, _expected_actor=None, **mode):
        self.calls.append(invoice_id)
        self.modes = getattr(self, "modes", []) + [mode]
        if self.gate is not None:
            self.gate.wait(10)
        return type("Outcome", (), {"printed": self.printed,
                                    "message": "ok" if self.printed else "الطابعة غير متصلة."})()


def make(permissions=EMPLOYEE, rows=None, page_size=50, printed=True):
    session = AppSession()
    session._establish(AuthenticationResult(1, 5, "موظف", permissions, _VERIFIED), int(session.generation))
    state = {"calls": [], "rows": rows or [], "invoices": {"21": invoice()},
             "ledger": {"21": [{"transaction_id": "6", "amount_delta": D("1000.00"), "type_code": "SALE_BALANCE_DUE"}]}}

    @contextmanager
    def transaction():
        yield state
    printer = FakePrint(printed)
    from tests.auth_fakes import FakeAuthorization
    service = InvoiceHistoryService(session, transaction_factory=transaction, invoice_repository=FakeRepo,
                                    page_size=page_size, print_service=printer,
                                    authorization=FakeAuthorization(session))
    return service, state, printer


class HistorySearchTests(unittest.TestCase):
    def rows(self, count=3):
        return [summary_row(f"260927{i:02d}", datetime(2026, 9, 27, 20 - i, 0)) for i in range(count)]

    def test_newest_first_order_is_kept_and_summary_has_the_three_money_meanings(self):
        service, state, _ = make(rows=self.rows())
        result = service.search()
        self.assertEqual([r["invoice_number"] for r in result["items"]], ["26092700", "26092701", "26092702"])
        item = result["items"][0]
        self.assertEqual((item["invoice_total"], item["money_moved"]), (D("90000.00"), D("89000.00")))
        self.assertEqual(state["calls"][0][1]["offset"], 0)

    def test_filters_reach_the_repository_and_date_to_is_inclusive(self):
        service, state, _ = make()
        service.search(text="2609", date_from=date(2026, 9, 1), date_to=date(2026, 9, 27), invoice_type="MIXED",
                       settlement_status="PARTIAL")
        kwargs = state["calls"][0][1]
        self.assertEqual((kwargs["text"], kwargs["date_from"], kwargs["date_to_exclusive"], kwargs["invoice_type"],
                          kwargs["settlement_status"]),
                         ("2609", date(2026, 9, 1), date(2026, 9, 28), "MIXED", "PARTIAL"))

    def test_pagination_composes_with_filters(self):
        service, state, _ = make(rows=self.rows(5), page_size=2)
        first = service.search(text="على")
        second = service.search(text="على", page=2)
        last = service.search(text="على", page=3)
        self.assertEqual((len(first["items"]), first["has_more"], second["has_more"], len(last["items"]),
                          last["has_more"]), (2, True, True, 1, False))
        self.assertEqual([c[1]["offset"] for c in state["calls"]], [0, 2, 4])
        self.assertTrue(all(c[1]["text"] == "على" for c in state["calls"]))

    def test_no_results_and_invalid_filters(self):
        service, _, _ = make(rows=[])
        self.assertEqual(service.search(text="999")["items"], [])
        with self.assertRaises(ValueError):
            service.search(date_from=date(2026, 9, 28), date_to=date(2026, 9, 1))
        with self.assertRaises(ValueError):
            service.search(invoice_type="EXCHANGE")

    def test_history_needs_the_invoice_view_permission(self):
        service, _, _ = make(permissions=frozenset({"APP_LOGIN"}))
        with self.assertRaises(PermissionError):
            service.search()
        with self.assertRaises(PermissionError):
            service.filter_options()

    def test_the_type_and_karat_filters_reach_the_repository_only_when_chosen(self):
        service, state, _ = make()
        service.search(item_type=" دبلة ", karat="18")
        service.search(item_type="", karat=0)
        chosen, plain = state["calls"][0][1], state["calls"][1][1]
        self.assertEqual((chosen["item_type"], chosen["karat"]), ("دبلة", 18))
        self.assertNotIn("item_type", plain)
        self.assertNotIn("karat", plain)
        for bad in ("abc", 30):
            with self.assertRaises(ValueError):
                service.search(karat=bad)
        self.assertEqual(service.filter_options(), {"types": ["خاتم", "دبلة", "سبيكة"], "karats": [18, 21, 22, 24]})


class HistoryDetailTests(unittest.TestCase):
    def test_identity_time_customer_and_salesperson_as_finalized(self):
        d = make()[0].detail("21")
        self.assertEqual((d["invoice_number"], d["finalized_at"], d["salesperson"], d["read_only"]),
                         ("26092701", FINALIZED_AT, "علي", True))
        self.assertEqual(d["customer"], {"customer_id": "12", "code": "C000012", "name": "على عبدالرحمن",
                                         "mobile": "01026018015", "place": "القناطر"})

    def test_all_three_sale_kinds_are_listed_with_the_ids_a_future_exchange_needs(self):
        lines = make()[0].detail("21")["sale_lines"]
        self.assertEqual([(l["line_id"], l["kind"], l["inventory_item_id"]) for l in lines],
                         [("51", "INVENTORY", "100"), ("52", "MANUAL", None), ("53", "OLD_GOLD_STOCK", None)])
        first = lines[0]
        self.assertEqual((first["category"], first["factory"], first["karat"], first["weight"], first["quantity"],
                          first["gold_price"], first["gold_value"], first["making_total"]),
                         ("خواتم", "لوكس", 21, D("10.000"), 1, D("6234.0000"), D("62340.00"), D("4000.00")))
        self.assertEqual(lines[1]["notes"], "الباركود مفقود")

    def test_customer_old_gold_is_a_separate_internal_section(self):
        d = make()[0].detail("21")
        self.assertEqual([(l["karat"], l["weight"], l["discount_value"], l["line_total"]) for l in d["old_gold_lines"]],
                         [(18, D("2.000"), D("1.50"), D("10480.40"))])
        self.assertNotIn("54", [l["line_id"] for l in d["sale_lines"]])

    def test_the_three_money_meanings_are_never_collapsed(self):
        d = make()[0].detail("21")
        self.assertEqual((d["invoice_total"], d["money_received"], d["account_signed"]),
                         (D("90000.00"), D("89000.00"), D("1000.00")))
        self.assertEqual([(p["method_code"], p["amount"], p["account_name"]) for p in d["payments"]],
                         [("PHYSICAL_CASH", D("80000.00"), None), ("MOBILE_WALLET", D("9000.00"), "محفظة المحل")])

    def test_making_is_the_saved_value_never_recalculated_from_payments(self):
        """Different stored payment rows for the same finalized invoice: the saved making stays."""
        service, state, _ = make(permissions=MANAGER)
        base = service.detail("21")["economics"]
        state["invoices"]["21"]["payments"] = [{"payment_id": "71", "payment_method_code": "PHYSICAL_CASH",
                                                 "payment_method_name": "نقدي", "direction": "IN",
                                                 "amount": D("40000.00"), "occurred_at": FINALIZED_AT}]
        again = service.detail("21")["economics"]
        self.assertEqual(base, again)
        self.assertEqual((again["gold_value"], again["effective_sale"], again["making_total"], again["average_making"]),
                         (D("83722.62"), D("90000.00"), D("6277.38"), D("467.41")))

    def test_total_making_is_manager_only_average_is_for_everyone_with_history(self):
        employee = make(permissions=EMPLOYEE)[0].detail("21")
        manager = make(permissions=MANAGER)[0].detail("21")
        self.assertIsNone(employee["economics"]["making_total"])
        self.assertEqual(employee["economics"]["average_making"], D("467.41"))
        self.assertEqual(manager["economics"]["making_total"], D("6277.38"))
        self.assertEqual((employee["can_see_manager_details"], manager["can_see_manager_details"]), (False, True))

    def test_historical_price_snapshot_and_missing_economics_stay_unknown(self):
        service, state, _ = make()
        d = service.detail("21")
        self.assertEqual([(p["karat"], p["sell"], p["buy"]) for p in d["price_snapshots"]],
                         [(21, D("6234.0000"), D("6207.0000"))])
        state["invoices"]["21"] = invoice(events=[], price_snapshots=[])        # an older invoice: nothing saved
        old = service.detail("21")
        self.assertEqual((old["economics"]["gold_value"], old["economics"]["average_making"], old["price_snapshots"]),
                         (None, None, []))

    def test_account_part_falls_back_to_the_saved_L_without_a_ledger_row(self):
        service, state, _ = make()
        state["ledger"] = {}
        self.assertEqual(service.detail("21")["account_signed"], D("1000.00"))

    def test_timeline_is_structured_and_deterministic(self):
        timeline = make()[0].detail("21")["timeline"]
        self.assertTrue(all(isinstance(e, LifecycleEvent) for e in timeline))
        self.assertEqual([(e.event_type, e.actor, e.occurred_at) for e in timeline],
                         [("CREATED", "المالك", FINALIZED_AT), ("FINALIZED", "المالك", FINALIZED_AT)])

    def test_missing_invoice(self):
        with self.assertRaises(ValueError):
            make()[0].detail("999")


class SettlementCorrectedTotalTests(unittest.TestCase):
    """Owner 2026-11-17: after a settlement correction (FC) the history shows the CORRECTED amount; the stored one is only the archive note."""
    class Corrections:
        chain = []
        def __init__(self, connection):
            pass
        def invoice_settlement_chain(self, invoice_id):
            return self.chain
        def invoice_settlement_chains(self, ids):
            return {str(i): self.chain for i in ids}
        def bank_account_names(self, ids):
            return {}
        account_delta = D("0")
        def settlement_account_delta(self, invoice_id):
            return self.account_delta

    class Repo(FakeRepo):
        connection = object()

    @staticmethod
    def chain(settled, before, after):
        leg = lambda amount: [{"method_code": "PHYSICAL_CASH", "bank_account_id": None, "amount": amount}]
        return [{"correction_id": 1, "chain_sequence": 1, "money_direction": "IN", "settled_total": D(settled),
                 "before_json": json.dumps({"legs": leg(before), "account": "0", "direction": "IN"}),
                 "after_json": json.dumps({"legs": leg(after), "account": "0", "direction": "IN"})}]

    def service(self, chain):
        from unittest.mock import patch
        self.Corrections.chain = chain
        service, state, _ = make(rows=[summary_row("26092701", FINALIZED_AT, invoice_id="21")])
        service._invoices = self.Repo
        patcher = patch("repositories.correction_repository.CorrectionRepository", self.Corrections)
        patcher.start()
        self.addCleanup(patcher.stop)
        return service

    def test_the_detail_total_and_the_money_follow_the_correction_and_keep_the_stored_total(self):
        d = self.service(self.chain("88950", "89000", "88950")).detail("21")
        self.assertEqual(d["invoice_total"], D("89950.00"))      # 90000.00 stored, minus the 50 the correction took
        self.assertTrue(d["settlement_corrected"])
        self.assertEqual(d["stored_total"], D("90000.00"))
        self.assertEqual([(p["method_code"], p["method_name"], p["amount"]) for p in d["payments"]], [("PHYSICAL_CASH", "نقدي", D("88950"))])
        self.assertEqual(d["money_received"], D("88950"))

    def test_the_account_part_includes_what_the_correction_moved_on_the_customer_account(self):
        self.Corrections.account_delta = D("-300.00")
        self.addCleanup(setattr, self.Corrections, "account_delta", D("0"))
        d = self.service(self.chain("88950", "89000", "88950")).detail("21")
        self.assertEqual(d["account_signed"], D("700.00"))                 # the ledger's +1000.00 of this invoice, -300.00 by the correction

    def test_an_uncorrected_invoice_is_unchanged(self):
        d = self.service([]).detail("21")
        self.assertEqual((d["invoice_total"], d["settlement_corrected"], d["stored_total"]), (D("90000.00"), False, None))

    def test_the_list_row_shows_the_corrected_total_and_money(self):
        item = self.service(self.chain("88950", "89000", "88950")).search()["items"][0]
        self.assertTrue(item["settlement_corrected"])
        self.assertEqual(item["invoice_total"], D("89950.00"))
        self.assertEqual(item["money_moved"], D("88950"))


class HistoryReprintAndImmutabilityTests(unittest.TestCase):
    def test_reprint_uses_the_frozen_print_service_with_the_original_invoice(self):
        service, state, printer = make()
        outcome = service.reprint("21")
        self.assertTrue(outcome.printed)
        self.assertEqual(printer.calls, ["21"])
        self.assertFalse(any(name == "search" for name, _ in state["calls"]))

    def test_reprint_needs_its_permission(self):
        service, _, printer = make(permissions=frozenset({"APP_LOGIN", "INVOICE_VIEW"}))
        with self.assertRaises(PermissionError):
            service.reprint("21")
        with self.assertRaises(PermissionError):
            service.reprint("21", sale_total=True)
        self.assertEqual(printer.calls, [])

    def test_the_full_sale_total_paper_goes_through_the_same_print_service_as_a_reprint(self):
        service, _, printer = make()
        service.reprint("21")
        service.reprint("21", sale_total=True)
        self.assertEqual(printer.calls, ["21", "21"])
        self.assertEqual(printer.modes, [{}, {"sale_total": True, "reprint": True}])

    def test_the_detail_lists_the_full_sale_total_papers_newest_first(self):
        service, state, _ = make()
        events = state["invoices"]["21"]["events"]
        for event_id, when, kind, total in (("303", datetime(2026, 9, 27, 22, 0), "PRINTED", "89000.00"),
                                            ("304", datetime(2026, 9, 28, 10, 5), "REPRINTED", "89000.00")):
            events.append({"event_id": event_id, "event_type": kind, "occurred_at": when, "performed_by_name": "المدير",
                           "related_invoice_id": None, "notes": "طباعة بإجمالي البيع",
                           "details_json": json.dumps({"print_mode": "SALE_TOTAL", "printed_total": total})})
        events.append({"event_id": "305", "event_type": "REPRINTED", "occurred_at": datetime(2026, 9, 29, 9, 0),
                       "performed_by_name": "المدير", "related_invoice_id": None, "details_json": None})   # an ordinary paper
        prints = service.detail("21")["sale_total_prints"]
        self.assertEqual([(p["occurred_at"].day, p["total"]) for p in prints], [(28, D("89000.00")), (27, D("89000.00"))])

    def test_a_printer_failure_changes_nothing(self):
        service, state, _ = make(printed=False)
        before = json.dumps(state["invoices"], default=str, sort_keys=True)
        self.assertFalse(service.reprint("21").printed)
        self.assertEqual(json.dumps(state["invoices"], default=str, sort_keys=True), before)

    def test_history_has_no_mutation_path(self):
        public = {name for name, _ in inspect.getmembers(InvoiceHistoryService, inspect.isfunction)
                  if not name.startswith("_")}
        self.assertEqual(public, {"search", "detail", "reprint", "share_pdf", "find_by_number", "filter_options"})     # all read-only
        self.assertFalse([name for name in dir(FakeRepo) if name.startswith(("update", "insert", "delete", "set"))])


class StaticHistory:
    def __init__(self):
        self.calls = []
        lines = json.dumps([{"t": "SELL_INVENTORY", "k": 21, "w": "10.000", "n": "خاتم", "m": "900", "f": "لوكس", "no": 1, "i": 100}])
        service, _, self.printer = make(permissions=MANAGER, rows=[summary_row("26092701", FINALIZED_AT,
                                                                              invoice_id="21", lines_json=lines)])
        self.real = service

    def search(self, **kwargs):
        self.calls.append(("search", {k: v for k, v in kwargs.items() if k != "_expected_actor"}))
        return self.real.search(**{k: v for k, v in kwargs.items() if k != "_expected_actor"})

    def detail(self, invoice_id, **kwargs):
        self.calls.append(("detail", invoice_id))
        return self.real.detail(invoice_id)

    def reprint(self, invoice_id, sale_total=False, **kwargs):
        self.calls.append(("reprint", invoice_id) if not sale_total else ("reprint_sale_total", invoice_id))
        return self.real.reprint(invoice_id, sale_total=sale_total)

    def share_pdf(self, invoice_id, sale_total=False, **kwargs):
        self.calls.append(("share_pdf_sale_total" if sale_total else "share_pdf", invoice_id))
        return "C:/pdf/invoice.pdf", "26092701", ""

    def find_by_number(self, number, **kwargs):
        self.calls.append(("exact", number))
        return self.real.find_by_number(number)

    def filter_options(self, **kwargs):
        self.calls.append(("options", None))
        return self.real.filter_options()


class HistoryViewModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        session = AppSession()
        session._establish(AuthenticationResult(1, 5, "مدير", MANAGER, _VERIFIED), int(session.generation))
        self.service = StaticHistory()
        self.vm = InvoiceHistoryViewModel(session, service=self.service, debounce_ms=10,
                                          clock=lambda: datetime(2026, 9, 27, 22, 0))
        self.addCleanup(self.vm.shutdown)

    def wait(self, predicate):
        for _ in range(300):
            if predicate():
                return
            QTest.qWait(10)
        self.fail("timed out")

    def test_list_rows_are_formatted_with_total_and_real_money_apart(self):
        self.vm.activate()
        self.wait(lambda: self.vm.results)
        row = self.vm.results[0]
        self.assertEqual((row["number"], row["date"], row["time"], row["total"], row["moved"], row["statusText"],
                          row["typeText"]),
                         ("26092701", "⁦2026-09-27⁩", "21:51", "90,000 ج", "89,000 ج",
                          "مسددة جزئياً", "بيع"))

    def test_each_list_line_says_where_the_sold_piece_came_from(self):
        # Owner 2026-12-29: the list tells a sale from the stock (مخزون) from one taken from the scrap (كسر).
        from app.viewmodels.invoice_history_viewmodel import list_line
        base = {"karat": 21, "weight": Decimal("2.5"), "name": "خاتم", "making": None, "factory": "NR"}
        sources = {t: list_line(dict(base, line_type=t))["source"] for t in
                   ("SELL_INVENTORY", "SELL_OLD_GOLD", "SELL_UNIDENTIFIED", "SELL_RAFAYEA", "BUY_OLD_GOLD")}
        self.assertEqual(sources, {"SELL_INVENTORY": "مخزون", "SELL_OLD_GOLD": "كسر", "SELL_UNIDENTIFIED": "يدوي",
                                   "SELL_RAFAYEA": "رفايع", "BUY_OLD_GOLD": ""})
        self.assertEqual(list_line({"karat": 21, "weight": None, "line_type": ""})["source"], "")      # unknown stays blank

    def test_typing_is_debounced_into_one_search(self):
        for text in ("2", "26", "2609", "26092701"):
            self.vm.setSearchText(text)
        self.wait(lambda: self.service.calls)
        QTest.qWait(60)
        self.assertEqual([c[1]["text"] for c in self.service.calls if c[0] == "search"], ["26092701"])

    def test_today_and_filters(self):
        self.vm.setToday()
        self.wait(lambda: self.service.calls)
        self.assertEqual((self.service.calls[-1][1]["date_from"], self.service.calls[-1][1]["date_to"]),
                         (date(2026, 9, 27), date(2026, 9, 27)))
        self.vm.setTypeFilter("MIXED")
        self.vm.setStatusFilter("PARTIAL")
        # Two searches run on worker threads; their calls may be recorded in either order.
        self.wait(lambda: any(c[1].get("settlement_status") == "PARTIAL" and c[1].get("invoice_type") == "MIXED"
                              for c in self.service.calls if c[0] == "search"))
        self.vm.setDateRange("27-09-2026", "")
        self.assertIn("2026-09-27", self.vm.errorMessage)

    def test_empty_states(self):
        self.service.real = make(rows=[])[0]
        self.vm.activate()
        self.wait(lambda: self.service.calls and not self.vm.busy)
        self.assertEqual(self.vm.emptyText, "لا توجد فواتير اليوم")            # the default view is today
        self.vm.setTypeFilter("BUY")
        self.wait(lambda: not self.vm.busy and self.vm.filtered)
        self.assertEqual(self.vm.emptyText, "لا توجد نتائج مطابقة")

    def test_detail_formatting_sections_and_timeline(self):
        self.vm.openInvoice("21")
        self.wait(lambda: self.vm.detail)
        d = self.vm.detail
        self.assertEqual((d["number"], d["finalizedAt"], d["invoiceTotal"], d["movedLabel"], d["movedAmount"],
                          d["accountText"], d["goldValue"], d["averageMaking"], d["makingTotal"]),
                         ("26092701", "⁦2026-09-27 21:51⁩", "90,000 ج", "المستلم من العميل",
                          "89,000 ج", "على العميل: 1,000 ج", "83,725 ج", "467.41 ج", "6,275 ج"))
        self.assertEqual([l["kindText"] for l in self.vm.saleLines],
                         ["من المخزون — بالباركود", "بيع يدوي (غير محدد في المخزون)", "من رصيد الكسر"])
        self.assertEqual([p["method"] for p in self.vm.payments], ["نقدي", "محفظة — محفظة المحل"])
        self.assertEqual([e["text"] for e in self.vm.timeline], ["تم إنشاء الفاتورة", "تم حفظ الفاتورة نهائياً"])
        self.assertEqual(self.vm.priceSnapshots[0]["sell"], "6,234.00 ج")
        # The price card carries the invoice's OWN finalization time (never now, never a later price time).
        self.assertEqual(self.vm.priceSnapshotTime, "⁦2026-09-27 21:51⁩")
        self.assertEqual(self.vm.priceSnapshotTime, d["finalizedAt"])
        self.vm.closeDetail()
        self.assertFalse(self.vm.detailOpen)
        self.assertEqual(self.vm.priceSnapshotTime, "")

    def test_reprint_reports_success_and_failure_and_is_read_only(self):
        self.vm.openInvoice("21")
        self.wait(lambda: self.vm.detail)
        self.vm.reprint()
        self.wait(lambda: self.vm.reprintMessage and not self.vm.reprintBusy)
        self.assertEqual((self.vm.reprintMessage, self.vm.reprintFailed), ("تم إرسال الفاتورة للطابعة.", False))
        self.service.real._print_service.printed = False
        self.vm.reprint()
        self.wait(lambda: self.vm.reprintFailed)
        self.assertEqual(self.vm.reprintMessage, "تعذر إرسال الفاتورة للطابعة. الطابعة غير متصلة.")
        self.assertEqual([c for c in self.service.calls if c[0] == "reprint"], [("reprint", "21"), ("reprint", "21")])


class HistorySaleTotalPaperTests(HistoryViewModelTests):
    """«طباعة بإجمالي البيع» (owner 2026-11-12): a sale with the customer's old gold printed at its full sale total."""

    def test_a_mixed_invoice_offers_it_and_a_printed_paper_reloads_the_detail(self):
        self.vm.openInvoice("21")
        self.wait(lambda: self.vm.detail)
        self.assertTrue(self.vm.detail["canReprintSaleTotal"])               # the fixture sells pieces and buys old gold
        self.assertEqual((self.vm.detail["saleTotalPrintValue"], self.vm.detail["saleTotalPrintNote"]), ("", ""))
        details_before = len([c for c in self.service.calls if c[0] == "detail"])
        self.vm.reprintSaleTotal()
        self.wait(lambda: self.vm.reprintMessage == "تم إرسال الفاتورة للطابعة.")
        self.wait(lambda: len([c for c in self.service.calls if c[0] == "detail"]) > details_before)
        self.assertIn(("reprint_sale_total", "21"), self.service.calls)
        self.assertEqual(self.service.printer.modes[-1], {"sale_total": True, "reprint": True})
        self.assertFalse(self.vm.reprintFailed)

    def test_a_sale_only_invoice_does_not_offer_it(self):
        self.vm.openInvoice("21")
        self.wait(lambda: self.vm.detail)
        self.vm._detail = dict(self.vm._detail, transaction_kind="SALE")
        self.assertFalse(self.vm.detail["canReprintSaleTotal"])
        self.vm.reprintSaleTotal()
        QTest.qWait(60)
        self.assertNotIn(("reprint_sale_total", "21"), self.service.calls)

    def test_the_last_full_total_paper_is_shown_with_when_who_and_how_many(self):
        self.vm.openInvoice("21")
        self.wait(lambda: self.vm.detail)
        prints = [{"occurred_at": datetime(2026, 11, 12, 14, 3), "actor": "admin", "total": D("69280.00")},
                  {"occurred_at": datetime(2026, 11, 11, 15, 7), "actor": "admin", "total": D("69280.00")}]
        self.vm._detail = dict(self.vm._detail, sale_total_prints=prints)
        self.assertEqual(self.vm.detail["saleTotalPrintValue"], "69,280 ج")
        self.assertEqual(self.vm.detail["saleTotalPrintNote"], "⁦2026-11-12 14:03⁩ • admin • مرتين")


class HistoryReprintInFlightTests(HistoryViewModelTests):
    """UX-PRINT-01: one accepted reprint is one print job; the busy state follows the real call."""

    def setUp(self):
        super().setUp()
        import threading
        self.gate = self.service.printer.gate = threading.Event()
        self.addCleanup(self.gate.set)                  # never leave a worker waiting
        self.vm.openInvoice("21")
        self.wait(lambda: self.vm.detail)

    def reprint_calls(self):
        return [c for c in self.service.calls if c[0] == "reprint"]

    def test_busy_from_the_first_click_and_repeated_activation_is_ignored(self):
        self.vm.reprint()
        self.assertTrue(self.vm.reprintBusy)                         # immediately, before the job finishes
        self.assertEqual(self.vm.reprintMessage, "جاري إرسال أمر الطباعة...")
        self.assertFalse(self.vm.reprintFailed)
        for _ in range(5):                                           # double click, Enter, Space, key repeat
            self.vm.reprint()
        self.wait(lambda: self.service.printer.calls)
        QTest.qWait(80)
        self.assertEqual(self.service.printer.calls, ["21"])          # ONE print job
        self.assertEqual(len(self.reprint_calls()), 1)
        self.gate.set()
        self.wait(lambda: not self.vm.reprintBusy)
        self.assertEqual((self.vm.reprintMessage, self.vm.reprintFailed), ("تم إرسال الفاتورة للطابعة.", False))
        self.assertEqual(self.service.printer.calls, ["21"])          # still one after completion

    def test_failure_clears_the_busy_state_and_allows_a_second_attempt(self):
        self.service.printer.printed = False
        self.vm.reprint()
        self.assertTrue(self.vm.reprintBusy)
        self.vm.reprint()
        self.gate.set()
        self.wait(lambda: not self.vm.reprintBusy)
        self.assertTrue(self.vm.reprintFailed)
        self.assertEqual(self.vm.reprintMessage, "تعذر إرسال الفاتورة للطابعة. الطابعة غير متصلة.")
        self.assertEqual(self.service.printer.calls, ["21"])
        self.service.printer.printed = True                          # the printer is back: not permanently locked
        self.vm.reprint()
        self.wait(lambda: len(self.service.printer.calls) == 2 and not self.vm.reprintBusy)
        self.assertEqual((self.vm.reprintMessage, self.vm.reprintFailed), ("تم إرسال الفاتورة للطابعة.", False))

    def test_a_reprint_writes_nothing_however_often_it_is_triggered(self):
        self.vm.reprint()
        self.vm.reprint()
        self.gate.set()
        self.wait(lambda: not self.vm.reprintBusy)
        self.assertFalse([c for c in self.service.calls if c[0] not in ("detail", "search", "reprint", "exact")])
        self.assertEqual(len(self.reprint_calls()), 1)


# The in-flight class runs only its own tests: the inherited ones must not run against a gated printer.
for _name in dir(HistoryViewModelTests):
    if _name.startswith("test_"):
        setattr(HistoryReprintInFlightTests, _name, None)


class HistoryDefaultAndFilterTests(HistoryViewModelTests):
    """History opens on TODAY only; every filter is one bounded query; exact lookup ignores the range."""

    def searches(self):
        return [c[1] for c in self.service.calls if c[0] == "search"]

    def test_opening_queries_today_only(self):
        self.vm.activate()
        self.wait(lambda: self.searches())
        first = self.searches()[0]
        self.assertEqual((first["date_from"], first["date_to"], first["page"]), (date(2026, 9, 27), date(2026, 9, 27), 1))
        self.assertTrue(self.vm.todayActive)
        self.assertEqual(self.vm.rangeText, "فواتير اليوم")
        self.assertFalse(self.vm.filtered)                               # the default view is not "filtered"

    def test_custom_range_then_today(self):
        self.vm.activate()
        self.vm.setDateRange("2026-09-01", "2026-09-20")
        self.wait(lambda: any(s["date_from"] == date(2026, 9, 1) for s in self.searches()))
        self.assertFalse(self.vm.todayActive)
        self.assertIn("2026-09-01", self.vm.rangeText)
        self.vm.setToday()
        self.wait(lambda: self.vm.todayActive)
        self.assertEqual((self.vm.dateFrom, self.vm.dateTo), ("2026-09-27", "2026-09-27"))

    def test_clear_goes_back_to_today_never_all_history(self):
        self.vm.setDateRange("2026-01-01", "")
        self.vm.clearFilters()
        # Searches run on worker threads: their calls may be recorded in either order.
        self.wait(lambda: any(s["date_from"] == date(2026, 9, 27) for s in self.searches()))
        reset = next(s for s in self.searches() if s["date_from"] == date(2026, 9, 27))
        self.assertEqual((reset["date_to"], reset["invoice_type"], reset["settlement_status"], reset["text"]),
                         (date(2026, 9, 27), None, None, ""))
        self.assertTrue(self.vm.todayActive)
        self.assertTrue(all(s["date_from"] is not None for s in self.searches()))    # never an unbounded query

    def test_every_filter_change_restarts_at_page_1(self):
        self.vm.activate()
        for change in (lambda: self.vm.setTypeFilter("MIXED"), lambda: self.vm.setStatusFilter("SETTLED"),
                       lambda: self.vm.setDateRange("2026-09-01", "2026-09-27"), lambda: self.vm.searchNow()):
            change()
        self.wait(lambda: len(self.searches()) >= 5)
        self.assertEqual({s["page"] for s in self.searches()}, {1})

    def test_type_and_karat_choices_load_once_and_filter_the_search(self):
        self.vm.activate()
        self.wait(lambda: len(self.vm.itemTypeChoices) > 1 and len(self.vm.karatChoices) > 1)
        self.assertEqual(self.vm.itemTypeChoices[0], {"code": "", "text": "كل الأصناف"})
        self.assertIn({"code": "دبلة", "text": "دبلة"}, self.vm.itemTypeChoices)
        self.assertIn({"code": "18", "text": "عيار 18"}, self.vm.karatChoices)
        self.vm.setItemTypeFilter("دبلة")
        self.vm.setKaratFilter("18")
        self.wait(lambda: any(s.get("item_type") == "دبلة" and s.get("karat") == 18 for s in self.searches()))
        self.assertTrue(self.vm.filtered)
        self.vm.setItemTypeFilter("غير موجود")                          # never a name the list does not offer
        self.wait(lambda: self.vm.itemTypeFilter == "" and not self.vm.busy)
        QTest.qWait(60)                                                 # searches run on worker threads
        before = len(self.searches())
        self.vm.clearFilters()
        self.wait(lambda: not self.vm.busy and len(self.searches()) > before)
        self.assertEqual(self.vm.karatFilter, "")
        self.assertTrue(all("karat" not in s and "item_type" not in s for s in self.searches()[before:]))
        self.vm.activate()                                              # a second entry does not read the choices again
        QTest.qWait(60)
        self.assertEqual(len([c for c in self.service.calls if c[0] == "options"]), 1)

    def test_exact_invoice_number_opens_outside_the_active_range(self):
        self.vm.setDateRange("2026-01-01", "2026-01-02")                # a range that excludes the invoice
        self.vm.submitSearch("26092701")
        self.wait(lambda: self.vm.detail and self.vm.detail.get("number") == "26092701")
        exact = [c for c in self.service.calls if c[0] == "exact"]
        self.assertEqual(exact, [("exact", "26092701")])                  # a direct lookup, no date filter


class HistoryNumberLookupTests(HistoryViewModelTests):
    """رقم الفاتورة: a dedicated exact lookup that never touches the range, the list, the filters or the search box."""

    def test_exact_number_opens_the_detail_and_changes_nothing_else(self):
        self.vm.setDateRange("2026-01-01", "2026-01-02")                # a range that excludes the invoice
        self.wait(lambda: any(c[0] == "search" for c in self.service.calls))
        before = (self.vm.dateFrom, self.vm.dateTo, self.vm.searchText, self.vm.typeFilter, self.vm.statusFilter)
        searches = len([c for c in self.service.calls if c[0] == "search"])
        self.vm.openByNumber("26092701")
        self.wait(lambda: self.vm.detail and self.vm.detail.get("number") == "26092701")
        self.assertEqual([c for c in self.service.calls if c[0] == "exact"], [("exact", "26092701")])
        self.assertEqual((self.vm.dateFrom, self.vm.dateTo, self.vm.searchText, self.vm.typeFilter,
                          self.vm.statusFilter), before)              # the filters are never mutated
        self.assertEqual(len([c for c in self.service.calls if c[0] == "search"]), searches)   # not a search
        self.assertEqual(self.vm.lookupMessage, "")

    def test_arabic_and_persian_digits_are_normalized(self):
        for typed in ("٢٦٠٩٢٧٠١", "۲۶۰۹۲۷۰۱", " 2609 2701 "):
            with self.subTest(typed):
                self.service.calls.clear()
                self.vm.closeDetail()
                self.vm.openByNumber(typed)
                self.wait(lambda: self.vm.detail and self.vm.detail.get("number") == "26092701")
                self.assertEqual([c for c in self.service.calls if c[0] == "exact"], [("exact", "26092701")])

    def test_missing_number_is_a_clear_non_destructive_message(self):
        self.vm.activate()
        self.wait(lambda: self.vm.results)
        rows = list(self.vm.results)
        self.vm.openByNumber("99999999")
        self.wait(lambda: self.vm.lookupMessage)
        self.assertEqual(self.vm.lookupMessage, "لم يتم العثور على فاتورة برقم 99999999.")
        self.assertFalse(self.vm.detailOpen)
        self.assertEqual(list(self.vm.results), rows)                      # the list is untouched
        self.vm.clearLookupMessage()
        self.assertEqual(self.vm.lookupMessage, "")

    def test_empty_or_non_numeric_input_never_calls_the_service(self):
        for typed, message in (("", "اكتب رقم الفاتورة."), ("أحمد", "رقم الفاتورة أرقام فقط."),
                               ("26 ; DROP", "رقم الفاتورة أرقام فقط.")):
            self.service.calls.clear()
            self.vm.openByNumber(typed)
            self.assertEqual((self.vm.lookupMessage, [c for c in self.service.calls if c[0] == "exact"]), (message, []))


class HistoryCustomerSearchScopeTests(HistoryViewModelTests):
    """Default اليوم is only the opening scope; an explicit From / To range is always respected."""

    def last_search(self, predicate):
        self.wait(lambda: any(predicate(c[1]) for c in self.service.calls if c[0] == "search"))
        return next(c[1] for c in reversed(self.service.calls) if c[0] == "search" and predicate(c[1]))

    def test_default_today_name_searches_all_history(self):
        self.vm.activate()
        self.vm.setSearchText("على عبدالرحمن")
        call = self.last_search(lambda c: c["text"] == "على عبدالرحمن")
        self.assertEqual((call["date_from"], call["date_to"], call["page"]), (None, None, 1))
        self.assertTrue(self.vm.searchesAllHistory)
        self.assertEqual(self.vm.rangeText, "بحث العميل في كل الفواتير")

    def test_default_today_phone_searches_all_history(self):
        self.vm.activate()
        self.vm.setSearchText("01026018015")
        call = self.last_search(lambda c: c["text"] == "01026018015")
        self.assertEqual((call["date_from"], call["date_to"]), (None, None))

    def test_explicit_range_name_respects_the_range(self):
        self.vm.setDateRange("2026-09-01", "2026-09-20")
        self.vm.setSearchText("على عبدالرحمن")
        call = self.last_search(lambda c: c["text"] == "على عبدالرحمن")
        self.assertEqual((call["date_from"], call["date_to"]), (date(2026, 9, 1), date(2026, 9, 20)))
        self.assertFalse(self.vm.searchesAllHistory)

    def test_explicit_range_phone_respects_the_range(self):
        self.vm.setDateRange("2026-09-01", "2026-09-20")
        self.vm.setSearchText("0102")
        call = self.last_search(lambda c: c["text"] == "0102")
        self.assertEqual((call["date_from"], call["date_to"]), (date(2026, 9, 1), date(2026, 9, 20)))

    def test_partial_invoice_number_keeps_the_current_range(self):
        self.vm.activate()
        self.vm.setSearchText("2609")
        call = self.last_search(lambda c: c["text"] == "2609")
        self.assertEqual((call["date_from"], call["date_to"]), (date(2026, 9, 27), date(2026, 9, 27)))

    def test_exact_invoice_lookup_stays_range_independent(self):
        self.vm.setDateRange("2026-01-01", "2026-01-02")
        self.vm.submitSearch("26092701")
        self.wait(lambda: self.vm.detail and self.vm.detail.get("number") == "26092701")
        self.assertIn(("exact", "26092701"), self.service.calls)

    def test_back_to_today_ends_the_explicit_range(self):
        self.vm.setDateRange("2026-09-01", "2026-09-20")
        self.vm.setToday()
        self.vm.setSearchText("محمد")
        call = self.last_search(lambda c: c["text"] == "محمد")
        self.assertEqual((call["date_from"], call["date_to"]), (None, None))

    def test_history_wide_search_stays_one_bounded_page(self):
        service = InvoiceHistoryService(AppSession(), page_size=50)
        # The service always asks for page_size + 1 rows, whatever the date scope.
        captured = {}

        class Repo:
            def __init__(self, connection):
                pass

            def search_invoice_history(self, **kwargs):
                captured.update(kwargs)
                return []

        session = AppSession()
        session._establish(AuthenticationResult(1, 5, "مدير", MANAGER, _VERIFIED), int(session.generation))

        @contextmanager
        def transaction():
            yield object()
        from tests.auth_fakes import FakeAuthorization
        service = InvoiceHistoryService(session, transaction_factory=transaction, invoice_repository=Repo,
                                        authorization=FakeAuthorization(session))
        service.search(text="على", date_from=None, date_to=None)
        self.assertEqual((captured["limit"], captured["offset"], captured["date_from"]), (51, 0, None))


class HistoryListQueryTests(unittest.TestCase):
    """The real list SQL, run against a capturing connection: one bounded query, content-based kind."""

    class Cursor:
        def __init__(self, log):
            self.log, self.rows = log, []

        def execute(self, sql, params=()):
            self.log.append((" ".join(sql.split()), params))

        def fetchall(self):
            return self.rows

        def fetchone(self):
            return None

        def close(self):
            pass

    class Connection:
        def __init__(self):
            self.log = []

        def cursor(self, dictionary=False):
            return HistoryListQueryTests.Cursor(self.log)

    def test_list_is_one_bounded_date_restricted_query_with_content_kind(self):
        from repositories.invoice_repository import InvoiceRepository
        connection = self.Connection()
        InvoiceRepository(connection).search_invoice_history(
            date_from=date(2026, 9, 27), date_to_exclusive=date(2026, 9, 28), invoice_type="MIXED", limit=51)
        self.assertEqual(len(connection.log), 1)                          # one query per page, no N+1
        sql, params = connection.log[0]
        self.assertIn("i.invoice_date >= %s", sql)                       # the date bound is in SQL
        self.assertIn("i.invoice_date < %s", sql)
        self.assertIn("LIMIT %s OFFSET %s", sql)
        self.assertEqual(params[-2:], (51, 0))
        self.assertIn(date(2026, 9, 27), params)
        # The type filter uses the saved lines (EXISTS on invoice_lines), never i.invoice_type = ...
        self.assertIn("line_type = 'BUY_OLD_GOLD'", sql)
        self.assertNotIn("i.invoice_type = %s", sql)
        self.assertIn("MIXED", params)

    def test_a_fully_reversed_invoice_is_not_listed(self):
        # Owner 2026-12-18: cancelled invoices are removed from the list (still one query, no placeholder added).
        from repositories.invoice_repository import InvoiceRepository
        connection = self.Connection()
        InvoiceRepository(connection).search_invoice_history(limit=51)
        sql, params = connection.log[0]
        self.assertIn("NOT EXISTS (SELECT 1 FROM transaction_corrections rv WHERE rv.correction_type = 'FULL_REVERSAL'", sql)
        self.assertIn("rv.source_type = 'INVOICE' AND rv.source_id = i.id", sql)
        self.assertEqual(sql.count("%s"), len(params))

    def test_the_type_and_karat_filter_is_one_exists_on_the_same_saved_line(self):
        from repositories.invoice_repository import InvoiceRepository
        connection = self.Connection()
        InvoiceRepository(connection).search_invoice_history(item_type="سبيكة", karat=24, limit=51)
        InvoiceRepository(connection).search_invoice_history(limit=51)
        (sql, params), (_, plain) = connection.log
        self.assertIn("EXISTS (SELECT 1 FROM invoice_lines fl JOIN karats fk ON fk.id = fl.karat_id", sql)
        self.assertIn("fk.karat_value = %s", sql)
        def has(seq, part):
            return any(tuple(seq[i:i + len(part)]) == part for i in range(len(seq) - len(part) + 1))
        # (switch "no line filter", karat, karat, folded type): «سبيكة» is searched as «سبيكه» so the spelling never matters.
        self.assertTrue(has(params, (False, 24, 24, "سبيكه")), params)
        self.assertEqual(params[-3:], ("سبيكه", 51, 0))
        self.assertTrue(has(plain, (True, None, None, None)), plain)     # no filter: the EXISTS is switched off

    def test_exact_lookup_is_a_direct_equality_query(self):
        from repositories.invoice_repository import InvoiceRepository
        connection = self.Connection()
        InvoiceRepository(connection).get_invoice_id_by_number("26092701")
        (sql, params), = connection.log
        self.assertIn("WHERE invoice_number = %s", sql)
        self.assertNotIn("LIKE", sql)
        self.assertNotIn("invoice_date", sql)                             # independent of any date range
        self.assertEqual(params, ("26092701",))


@unittest.skipUnless(os.getenv("MASGOLD_LIVE_READONLY_TESTS") == "1", "live read-only check (set MASGOLD_LIVE_READONLY_TESTS=1)")
class LiveRepositoryReadOnlyTests(unittest.TestCase):
    """The real SQL on the dev database, inside a transaction that is always rolled back."""

    def test_search_and_detail_queries(self):
        from dotenv import load_dotenv
        load_dotenv(".env")
        from repositories.invoice_repository import InvoiceRepository
        from services.invoice_service import invoice_transaction
        with invoice_transaction() as connection:
            try:
                repo = InvoiceRepository(connection)
                rows = repo.search_invoice_history(limit=51)
                dates = [r["invoice_date"] for r in rows]
                self.assertEqual(dates, sorted(dates, reverse=True))                     # newest first
                if rows:
                    number = rows[0]["invoice_number"]
                    self.assertEqual([r["invoice_number"] for r in repo.search_invoice_history(text=number)], [number])
                    self.assertTrue(all(r["invoice_number"].startswith(number[:6])
                                        or (r["mobile_snapshot"] or "").startswith(number[:6])
                                        for r in repo.search_invoice_history(text=number[:6])))
                    self.assertEqual(repo.search_invoice_history(text="لا يوجد عميل بهذا الاسم أبداً"), [])
                    page1 = repo.search_invoice_history(limit=2, offset=0)
                    page2 = repo.search_invoice_history(limit=2, offset=2)
                    self.assertFalse({r["invoice_id"] for r in page1} & {r["invoice_id"] for r in page2})
                    # The type filter is content-based (the saved lines), like the detail page.
                    for stored, kind in (("SELL", "SALE"), ("BUY", "OLD_GOLD_PURCHASE"), ("MIXED", "MIXED")):
                        self.assertEqual({r["transaction_kind"] for r in repo.search_invoice_history(invoice_type=stored)}
                                         - {kind}, set())
                    today = repo.search_invoice_history(date_from=rows[0]["invoice_date"].replace(hour=0, minute=0,
                                                                                                    second=0),
                                                        limit=51)
                    self.assertTrue(all(r["invoice_date"] >= today[-1]["invoice_date"] for r in today))
            finally:
                connection.rollback()



class HistoryExactLookupTests(unittest.TestCase):
    """The printed invoice barcode (Code128 of the invoice number) opens that exact invoice."""

    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def setUp(self):
        session = AppSession()
        session._establish(AuthenticationResult(1, 5, "موظف", EMPLOYEE, _VERIFIED), int(session.generation))
        self.service = StaticHistory()
        self.vm = InvoiceHistoryViewModel(session, service=self.service, debounce_ms=10)
        self.addCleanup(self.vm.shutdown)

    def wait(self, predicate):
        for _ in range(300):
            if predicate():
                return
            QTest.qWait(10)
        self.fail("timed out")

    def test_service_exact_lookup_needs_history_permission(self):
        service, state, _ = make()
        self.assertEqual(service.find_by_number("26092701"), "21")
        self.assertIsNone(service.find_by_number("26092799"))
        self.assertEqual([c for c in state["calls"] if c[0] == "search"], [])      # no LIKE search ran
        with self.assertRaises(PermissionError):
            make(permissions=frozenset({"APP_LOGIN"}))[0].find_by_number("26092701")

    def test_exact_number_opens_the_invoice_directly(self):
        self.vm.submitSearch("26092701")
        self.wait(lambda: self.vm.detail)
        self.assertEqual(self.vm.detail["number"], "26092701")
        self.assertEqual([c[0] for c in self.service.calls], ["exact", "detail"])   # no list search at all

    def test_arabic_indic_digits_are_the_same_invoice(self):
        self.vm.submitSearch("٢٦٠٩٢٧٠١")
        self.wait(lambda: self.vm.detail)
        self.assertEqual(self.vm.detail["number"], "26092701")

    def test_partial_number_name_and_phone_stay_a_list_search(self):
        for text in ("260927", "على عبدالرحمن", "01026018015"):
            self.service.calls.clear()
            self.vm.submitSearch(text)
            self.wait(lambda: any(c[0] == "search" for c in self.service.calls))
            QTest.qWait(30)
            self.assertFalse(self.vm.detailOpen, text)                                # never auto-opened
            self.assertEqual(self.vm.errorMessage, "", text)

    def test_unknown_invoice_number_says_so_and_keeps_the_value(self):
        self.vm.submitSearch("26092799")
        self.wait(lambda: self.vm.errorMessage)
        self.assertEqual((self.vm.errorMessage, self.vm.searchText, self.vm.detailOpen),
                         ("لم يتم العثور على الفاتورة", "26092799", False))


if __name__ == "__main__":
    unittest.main()


class EverySaleLineTypeHasAKindTextTests(unittest.TestCase):
    """Invoice 26111503 had a Rafayea sale line and the history detail showed no sale section: the view model's KIND_TEXT lacked its kind, so the whole list raised."""

    def test_every_sale_line_type_the_service_can_return_has_a_display_text(self):
        from app.viewmodels.invoice_history_viewmodel import KIND_TEXT
        from services.invoice_history_service import SALE_LINE_TYPES, InvoiceHistoryService
        for line_type in SALE_LINE_TYPES:
            row = InvoiceHistoryService._sale_line({"line_id": 1, "line_type": line_type, "karat_value": 21, "weight_grams": "2"})
            self.assertIn(row["kind"], KIND_TEXT, line_type)
