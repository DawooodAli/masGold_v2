"""تغيير العميل: a manager moves a finalized invoice to the right customer (owner 2026-11-25). The rules, the refusals, what moves and what does not, the audit and the lock order. No database."""
from contextlib import contextmanager
from decimal import Decimal as D
from types import SimpleNamespace
import unittest

from services.invoice_customer_service import InvoiceCustomerError, InvoiceCustomerService


class Store:
    def __init__(self):
        self.invoice = {"id": "5", "invoice_number": "26112520", "invoice_status": "FINALIZED", "customer_id": "1", "customer_code_snapshot": "C000001", "customer_name_snapshot": "اسلم بدران"}
        self.customers = {1: {"id": "1", "customer_code": "C000001", "name": "اسلم بدران", "mobile": "010", "place": "الحارث", "is_active": 1, "merged_into_customer_id": None, "customer_type_name": "عادي"},
                          2: {"id": "2", "customer_code": "C000002", "name": "أسلم بدران", "mobile": "011", "place": "الحارث", "is_active": 1, "merged_into_customer_id": None, "customer_type_name": "عادي"},
                          3: {"id": "3", "customer_code": "C000003", "name": "قديم", "mobile": None, "place": None, "is_active": 0, "merged_into_customer_id": None, "customer_type_name": None},
                          4: {"id": "4", "customer_code": "C000004", "name": "مدموج", "mobile": None, "place": None, "is_active": 1, "merged_into_customer_id": 2, "customer_type_name": None}}
        self.balances = {1: D("29400.00"), 2: D("-500.00")}
        self.ledger = [{"id": "50", "customer_id": "1", "amount_delta": D("29400.00")}]
        self.dependents = {"exchange": 0, "return": 0, "correction": 0}
        self.moves, self.audits, self.order, self.renames = [], [], [], []


class Repo:
    store = None

    def __init__(self, connection):
        pass

    def invoice(self, invoice_id, lock=False):
        if lock:
            self.store.order.append(("invoice", int(invoice_id)))
        return dict(self.store.invoice) if int(invoice_id) == 5 else None

    def customer(self, customer_id, lock=False):
        if lock:
            self.store.order.append(("customer", int(customer_id)))
        row = self.store.customers.get(int(customer_id))
        return dict(row) if row else None

    def balance(self, customer_id):
        return self.store.balances.get(int(customer_id), D("0.00"))

    def ledger_rows(self, invoice_id, lock=False):
        return [dict(r) for r in self.store.ledger]

    def dependents(self, invoice_id):
        return dict(self.store.dependents)

    def move(self, invoice, old, customer, effect, *, user_id, reason):
        self.store.moves.append((int(invoice["id"]), None if old is None else int(old["id"]), int(customer["id"]), effect, user_id, reason))
        return (2 if old is not None and effect != 0 else 0), 0

    def rename_snapshot(self, invoice, customer, *, user_id, reason):
        self.store.renames.append((int(invoice["id"]), int(customer["id"]), user_id, reason))

    def audit(self, **values):
        self.store.audits.append(values)


class Session:
    def __init__(self, permissions):
        self.actor = SimpleNamespace(user_id=9, permissions=frozenset(permissions))

    def require_authenticated(self):
        return self.actor

    def current_actor(self):
        return self.actor

    def is_current(self, actor):
        return True


class Authorization:
    def require_permission_for_write(self, connection, actor, permission):
        if permission not in actor.permissions:
            raise PermissionError("denied")
        return actor


def build(permissions=("TRANSACTION_CORRECT",)):
    store = Store()
    repo = type("R", (Repo,), {"store": store})

    @contextmanager
    def transaction():
        yield object()
    return InvoiceCustomerService(Session(permissions), transaction_factory=transaction, repository=repo, authorization=Authorization()), store


class ChangeTests(unittest.TestCase):
    def test_a_manager_moves_the_invoice_with_a_reason_and_one_audit_of_both_customers_and_balances(self):
        service, store = build()
        result = service.change("5", "2", "اسم العميل اتكتب بالغلط", True)
        self.assertEqual((result["customer"], result["ledger_rows_posted"]), ("أسلم بدران", 2))
        self.assertEqual(store.moves, [(5, 1, 2, D("29400.00"), 9, "اسم العميل اتكتب بالغلط")])
        meta = store.audits[0]["metadata"]
        self.assertEqual((meta["old_customer_id"], meta["new_customer_id"], meta["reason"]), (1, 2, "اسم العميل اتكتب بالغلط"))
        self.assertEqual((meta["account_effect"], meta["old_balance"], meta["old_balance_after"], meta["new_balance"], meta["new_balance_after"]),
                         ("29400.00", "29400.00", "0.00", "-500.00", "28900.00"))
        self.assertEqual(len(store.audits), 1)

    def test_the_customers_are_locked_in_ascending_id_order_then_the_invoice(self):
        service, store = build()
        service.change("5", "2", "x", True)
        self.assertEqual(store.order, [("customer", 1), ("customer", 2), ("invoice", 5)])
        service, store = build()
        store.invoice["customer_id"] = "2"
        store.ledger = []
        service.change("5", "1", "x", True)
        self.assertEqual([o for o in store.order if o[0] == "customer"], [("customer", 1), ("customer", 2)])

    def test_an_invoice_without_an_account_entry_moves_no_balance(self):
        service, store = build()
        store.ledger = []
        preview = service.preview("5", "2")
        self.assertEqual(D(preview["account_effect"]), 0)
        self.assertEqual((preview["old_balance"], preview["old_balance_after"]), ("29400.00", "29400.00"))
        service.change("5", "2", "x", True)
        self.assertEqual(store.audits[0]["metadata"]["account_effect"], "0.00")

    def test_a_credit_entry_moves_the_credit_to_the_new_customer(self):
        service, store = build()
        store.ledger = [{"id": "50", "customer_id": "1", "amount_delta": D("-1000.00")}]
        preview = service.preview("5", "2")
        self.assertEqual((preview["old_balance_after"], preview["new_balance_after"]), ("30400.00", "-1500.00"))

    def test_an_invoice_without_an_account_entry_posts_no_ledger_row(self):
        service, store = build()
        store.ledger = []
        result = service.change("5", "2", "x", True)
        self.assertEqual((result["ledger_rows_posted"], store.moves[0][3]), (0, D("0.00")))

    def test_a_second_change_moves_the_net_the_first_change_left_on_the_current_customer(self):
        service, store = build()
        store.invoice["customer_id"] = "2"                                  # already moved once: the original row (+) and the two change rows net per customer
        store.ledger = [{"id": "50", "customer_id": "1", "amount_delta": D("29400.00")}, {"id": "60", "customer_id": "1", "amount_delta": D("-29400.00")},
                        {"id": "61", "customer_id": "2", "amount_delta": D("29400.00")}]
        preview = service.preview("5", "1")
        self.assertEqual(preview["account_effect"], "29400.00")
        service.change("5", "1", "x", True)
        self.assertEqual(store.moves[0][1:4], (2, 1, D("29400.00")))

    def test_a_net_left_on_a_customer_who_is_not_the_invoice_customer_blocks_the_change(self):
        service, store = build()
        store.ledger = [{"id": "50", "customer_id": "1", "amount_delta": D("29400.00")}, {"id": "61", "customer_id": "2", "amount_delta": D("5.00")}]
        with self.assertRaises(InvoiceCustomerError) as caught:
            service.change("5", "2", "x", True)
        self.assertEqual(caught.exception.code, "LEDGER_MISMATCH")

    def test_a_walk_in_invoice_can_be_given_a_customer(self):
        service, store = build()
        store.invoice["customer_id"] = None
        store.ledger = []
        preview = service.preview("5", "2")
        self.assertEqual((preview["old"]["id"], preview["old_balance"]), (None, None))
        service.change("5", "2", "x", True)
        self.assertEqual(store.moves, [(5, None, 2, D("0.00"), 9, "x")])

    def test_the_preview_writes_nothing(self):
        service, store = build()
        service.preview("5", "2")
        self.assertEqual((store.moves, store.audits, store.order), ([], [], []))


class NameOnlyTests(unittest.TestCase):
    """Owner 2026-12-30: an invoice that already has an exchange, a return or a correction / reversal can still get the right NAME on its printed identity.
    Only the invoice's customer snapshot (name, code, mobile, place, type) changes; no account row, no balance, no old-gold row and not the invoice's customer_id move."""

    def depend(self, name="correction"):
        service, store = build()
        store.dependents[name] = 1
        return service, store

    def test_a_dependent_record_no_longer_blocks_the_change_and_only_the_printed_name_changes(self):
        for name in ("exchange", "return", "correction"):
            with self.subTest(name=name):
                service, store = self.depend(name)
                result = service.change("5", "2", "الاسم اتكتب بالغلط", True)
                self.assertEqual(store.moves, [])                                           # no ledger row, no old-gold row, no invoice customer_id
                self.assertEqual(store.renames, [(5, 2, 9, "الاسم اتكتب بالغلط")])
                self.assertEqual((result["customer"], result["ledger_rows_posted"]), ("أسلم بدران", 0))
                meta = store.audits[0]["metadata"]
                self.assertEqual((meta["name_only"], meta["account_effect"], meta["ledger_rows_posted"], meta["old_gold_rows_moved"]), (True, "0.00", 0, 0))
                self.assertEqual(meta["dependents"], [{"exchange": "استبدال", "return": "مرتجع", "correction": "تصحيح أو عكس"}[name]])
                self.assertEqual((meta["old_balance"], meta["old_balance_after"], meta["new_balance"], meta["new_balance_after"]), ("29400.00",) * 2 + ("-500.00",) * 2)

    def test_the_preview_says_name_only_and_moves_no_balance(self):
        service, store = self.depend()
        preview = service.preview("5", "2")
        self.assertEqual((preview["name_only"], preview["account_effect"]), (True, "0.00"))
        self.assertEqual((preview["old_balance"], preview["old_balance_after"], preview["new_balance"], preview["new_balance_after"]), ("29400.00",) * 2 + ("-500.00",) * 2)
        self.assertEqual((store.moves, store.renames, store.audits), ([], [], []))

    def test_without_a_dependent_record_the_whole_invoice_still_moves(self):
        service, store = build()
        self.assertFalse(service.preview("5", "2")["name_only"])

    def test_the_ledger_of_the_corrections_is_not_inspected_in_name_only_mode(self):
        service, store = self.depend()
        store.ledger = [{"id": "50", "customer_id": "1", "amount_delta": D("29400.00")}, {"id": "70", "customer_id": "7", "amount_delta": D("10.00")}]
        service.change("5", "2", "x", True)
        self.assertEqual(len(store.renames), 1)

    def test_the_same_printed_customer_is_no_change_but_a_renamed_invoice_can_be_set_back(self):
        service, store = self.depend()
        with self.assertRaises(InvoiceCustomerError) as caught:
            service.change("5", "1", "x", True)                                              # the invoice already prints customer 1
        self.assertEqual(caught.exception.code, "NO_CHANGE")
        store.invoice["customer_code_snapshot"], store.invoice["customer_name_snapshot"] = "C000002", "أسلم بدران"      # earlier renamed to customer 2
        service.change("5", "1", "x", True)
        self.assertEqual(store.renames, [(5, 1, 9, "x")])

    def test_a_not_finalized_or_unconfirmed_change_is_still_refused(self):
        service, store = self.depend()
        with self.assertRaises(InvoiceCustomerError):
            service.change("5", "2", "x", False)
        store.invoice["invoice_status"] = "VOIDED"
        with self.assertRaises(InvoiceCustomerError) as caught:
            service.change("5", "2", "x", True)
        self.assertEqual(caught.exception.code, "INVOICE_NOT_FINALIZED")
        self.assertEqual(store.renames, [])


class RefusalTests(unittest.TestCase):
    def refused(self, code, args):
        service, store = build()
        with self.assertRaises(InvoiceCustomerError) as caught:
            service.change(*args)
        self.assertEqual(caught.exception.code, code)
        self.assertEqual((store.moves, store.audits), ([], []))

    def test_input_refusals(self):
        for args, code in ((("5", "2", " ", True), "REASON_REQUIRED"), (("5", "2", "x" * 301, True), "REASON_TOO_LONG"), (("5", "2", "x", False), "CONFIRMATION_REQUIRED"),
                           (("5", "", "x", True), "CUSTOMER_REQUIRED"), (("0", "2", "x", True), "INVOICE_NOT_FOUND"), (("9", "2", "x", True), "INVOICE_NOT_FOUND"),
                           (("5", "99", "x", True), "CUSTOMER_NOT_FOUND"), (("5", "1", "x", True), "NO_CHANGE"), (("5", "3", "x", True), "CUSTOMER_INACTIVE"),
                           (("5", "4", "x", True), "CUSTOMER_INACTIVE")):
            with self.subTest(code=code):
                self.refused(code, args)

    def test_an_invoice_that_is_not_finalized_is_refused(self):
        service, store = build()
        store.invoice["invoice_status"] = "VOIDED"
        with self.assertRaises(InvoiceCustomerError) as caught:
            service.change("5", "2", "x", True)
        self.assertEqual(caught.exception.code, "INVOICE_NOT_FINALIZED")

    def test_a_ledger_entry_that_does_not_belong_to_the_invoice_customer_blocks_the_change(self):
        service, store = build()
        store.ledger = [{"id": "50", "customer_id": "7", "amount_delta": D("10.00")}]
        with self.assertRaises(InvoiceCustomerError) as caught:
            service.change("5", "2", "x", True)
        self.assertEqual(caught.exception.code, "LEDGER_MISMATCH")

    def test_the_right_is_required_for_the_preview_and_the_change(self):
        service, store = build(permissions=("INVOICE_VIEW",))
        self.assertFalse(service.can_change())
        with self.assertRaises(PermissionError):
            service.preview("5", "2")
        with self.assertRaises(PermissionError):
            service.change("5", "2", "x", True)
        self.assertEqual(store.moves, [])


if __name__ == "__main__":
    unittest.main()
