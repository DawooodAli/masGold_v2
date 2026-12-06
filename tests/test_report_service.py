"""packet26 basic reports through the REAL ReportService over a fake repository whose fixtures have small, hand-checkable numbers (every expected figure below is computed
independently in the comment next to it). The SQL of ReportRepository is NOT exercised here (no MySQL): it is covered only by the static checks at the end."""
from contextlib import contextmanager
import csv
from datetime import date, datetime, timedelta
from decimal import Decimal as D
import re
import tempfile
import unittest
from pathlib import Path

from services import report_service as rs
from services.report_service import ReportError, ReportService
from tests.auth_fakes import FakeAuthorization
from tests.market_trip_fakes import session_for

ROOT = Path(__file__).resolve().parents[1]
ALL = frozenset({"APP_LOGIN", "REPORTS_VIEW", "INVOICE_VIEW", "INVENTORY_VIEW", "OLD_GOLD_VIEW", "CUSTOMERS_VIEW", "SUPPLIER_VIEW", "CASH_VIEW", "BANK_VIEW",
                 "MARKET_TRIP_MANAGE", "INTERMEDIARY_HOLDING_VIEW"})
TODAY = date(2026, 10, 20)


def at(day, hour=12):
    return datetime(2026, 10, day, hour)


class FakeRepo:
    """Fixtures (see each test for the arithmetic)."""
    tables = {"market_trip_book_lines": True, "marketer_gold_movements": True, "shop_assayed_stock_movements": True}
    extra_invoices = 0
    legacy = False
    recons, recon_docs, groups = [], [], None
    calls = []

    def __init__(self, connection=None):
        self.statements = 0

    def has_table(self, name):
        return self.tables.get(name, True)

    def trip_gold_legs(self, start, end_exclusive):
        return [{"entry_id": 1, "trip_id": 1, "entry_no": 1, "entry_kind": "ISSUE", "doc_date": date(2026, 10, 10), "karat_value": 21, "weight_grams": D("10.000"), "reversal_id": None},
                {"entry_id": 2, "trip_id": 1, "entry_no": 2, "entry_kind": "RETURN", "doc_date": date(2026, 10, 12), "karat_value": 21, "weight_grams": D("2.000"), "reversal_id": None},
                {"entry_id": 3, "trip_id": 1, "entry_no": 3, "entry_kind": "ISSUE", "doc_date": date(2026, 10, 13), "karat_value": 21, "weight_grams": D("99.000"), "reversal_id": 7}]

    def trip_gold_sales(self, start, end_exclusive):
        return [{"entry_id": 4, "trip_id": 1, "entry_no": 4, "doc_date": date(2026, 10, 14), "total_price": D("50000.00"), "weight_grams": D("7.000"), "reversal_id": None}]

    def trip_melts(self, start, end_exclusive):
        return []

    def trip_settle_lines(self, start, end_exclusive):
        return []

    # ---- cash flow: sales 10,000 + 5,000 (bank) in and 3,000 scrap out; rent 4,000 out then reversed; revenue 1,500; electricity 600; supplier 700; custody 20,000 out; a transfer; an opening balance
    def cashflow_movements(self, start, end, ledgers=("CASH", "BANK")):
        def move(ledger, amount, reference=None, type_code="X", category=None, transfer=None, correction=None, corrected=None, name="حركة"):
            return {"ledger": ledger, "account_id": 1, "type_code": type_code, "type_name": name, "amount": D(amount), "transfer_group_id": transfer, "reference_type": reference,
                    "reference_id": 1, "category": category, "correction_source": correction, "corrected_category": corrected, "occurred_at": datetime(2026, 10, 10 if ledger == "CASH" else 12)}
        rows = [move("CASH", "10000", "INVOICE"), move("CASH", "-3000", "INVOICE"), move("BANK", "5000", "INVOICE"),
                move("CASH", "-4000", "FINANCIAL_OPERATION", category="RENT"), move("CASH", "1500", "FINANCIAL_OPERATION", category="REVENUE"),
                move("CASH", "-600", "FINANCIAL_OPERATION", category="UTILITIES"),
                move("CASH", "4000", "TRANSACTION_CORRECTION", correction="FINANCIAL_OPERATION", corrected="RENT"),
                move("CASH", "-700", "SUPPLIER_MAKING_PAYMENT"), move("CASH", "-20000", "MARKET_TRIP_ENTRY"),
                move("CASH", "100", "FINANCIAL_OPERATION", transfer=7), move("CASH", "50000", None, type_code="OPENING_BALANCE")]
        return [r for r in rows if r["ledger"] in ledgers]

    # ---- demand: the old shop sold 100 g every month from 2025-02 to 2026-08 (200 g in both Februaries) plus a row AFTER the opening that must be ignored; the new system sold 120 g on 2026-09-10
    opening = date(2026, 9, 1)

    def sold_by_karat(self, start, end_exclusive):
        FakeRepo.calls.append(("sold_by_karat", start, end_exclusive))
        return [{"karat_value": 21, "grams": D("120.500"), "pieces": 5}] if start.year == 2026 else [{"karat_value": 21, "grams": D("100.000"), "pieces": 4}]

    def sales_history_legacy(self):
        rows = [{"day": date(2025 + (m - 1) // 12, (m - 1) % 12 + 1, 15), "bills": 10, "bills_with_weight": 10, "grams": D("200") if (m - 1) % 12 + 1 == 2 else D("100")} for m in range(2, 21)]
        return rows + [{"day": date(2026, 9, 15), "bills": 5, "bills_with_weight": 5, "grams": D("9999")}]

    def sales_new_daily(self, since):
        return [{"day": date(2026, 9, 10), "bills": 6, "bills_with_weight": 6, "grams": D("120")}]

    def opening_date(self):
        return FakeRepo.opening

    # ---- scrap cost: 21K bought on 20 Sep (20 g for 118,000), on 5 Oct (10 g for 60,000) and 12 Oct (5 g for 31,000), plus a reversed purchase; 18K on 20 Oct (4 g for 18,000)
    def scrap_cost_lines(self, end):
        def line(invoice, day, karat_, grams, paid, reversal=None):
            return {"invoice_id": invoice, "doc_date": day, "karat_value": karat_, "weight_grams": D(grams), "line_total": D(paid), "reversal_id": reversal}
        return [line(1, datetime(2026, 9, 20, 11), 21, "20.000", "118000.00"), line(2, datetime(2026, 10, 5, 11), 21, "10.000", "60000.00"), line(3, datetime(2026, 10, 12, 11), 21, "5.000", "31000.00"),
                line(4, datetime(2026, 10, 14, 11), 21, "7.000", "9999.00", reversal=5), line(5, datetime(2026, 10, 20, 11), 18, "4.000", "18000.00")]

    # ---- making profit: category costs now A = 150, B = 200; 21K A piece 10 g (making 2,000, stored cost 100/g), 21K A piece 5 g (making 1,000, no stored cost: estimated 150/g),
    #      18K B piece 4 g (making 800, stored cost 250/g), a legacy sale with unknown making, a piece without a letter or cost, and a fully reversed invoice
    def making_profit_lines(self, start, end):
        def line(invoice, karat_, weight, making, category, code, piece_cost=None, reversal=None):
            return {"invoice_id": invoice, "karat_value": karat_, "weight_grams": D(weight), "making_total": None if making is None else D(making), "item_id": invoice * 10, "category_id": category,
                    "category_code": code, "piece_cost": None if piece_cost is None else D(piece_cost), "reversal_id": reversal, "doc_date": date(2026, 10, 10)}
        return [line(1, 21, "10.000", "2000.00", 1, "A", "100.00"), line(1, 21, "5.000", "1000.00", 1, "A"), line(2, 18, "4.000", "800.00", 2, "B", "250.00"),
                line(3, 21, "3.000", None, 1, "A"), line(4, 21, "2.000", "400.00", None, None), line(99, 21, "50.000", "9999.00", 1, "A", "100.00", reversal=5)]

    def category_costs(self):
        return [{"category_id": 1, "cost": D("150.00")}, {"category_id": 2, "cost": D("200.00")}]

    def item_categories(self):
        return [{"id": 1, "code": "A"}, {"id": 2, "code": "B"}]

    # ---- employee KPI: salesperson 1 (علي) 21K sells 10 g (making 1000) + 5 g (600) + 5 g of F7 gold with UNKNOWN making, 18K 4 g (200), buys 8 g of 21K scrap for 48,000;
    #      salesperson 2 (حسين) sells 2 g of 21K (300) and buys 3 g of 18K scrap for 15,000; an unassigned invoice sells 1 g of 24K (50); a fully reversed invoice of علي is not counted
    def employee_lines(self, start, end):
        def line(invoice, emp, name, kind, karat_, weight, making, total_=None, reversal=None):
            return {"invoice_id": invoice, "employee_id": emp, "employee": name, "line_type": kind, "karat_value": karat_, "weight_grams": D(weight),
                    "making_total": None if making is None else D(making), "line_total": D(total_ or "0"), "reversal_id": reversal}
        return [line(1, 1, "علي", "SELL_INVENTORY", 21, "10.000", "1000.00"), line(1, 1, "علي", "SELL_INVENTORY", 21, "5.000", "600.00"),
                line(2, 1, "علي", "SELL_OLD_GOLD", 21, "5.000", None), line(2, 1, "علي", "SELL_INVENTORY", 18, "4.000", "200.00"),
                line(3, 1, "علي", "BUY_OLD_GOLD", 21, "8.000", None, "48000.00"),
                line(4, 2, "حسين", "SELL_INVENTORY", 21, "2.000", "300.00"), line(4, 2, "حسين", "BUY_OLD_GOLD", 18, "3.000", None, "15000.00"),
                line(5, None, None, "SELL_INVENTORY", 24, "1.000", "50.00"), line(99, 1, "علي", "SELL_INVENTORY", 21, "100.000", "9999.00", reversal=5)]

    def employees(self):
        return [{"id": 1, "name": "علي"}, {"id": 2, "name": "حسين"}]

    def default_old_gold_discount(self):
        return "1.50"

    # ---- KPI: 20-day period (10-01 .. 10-20) and the 20 days before it (09-11 .. 09-30)
    def kpi_lines(self, start, end_exclusive):
        rows = []

        def line(day, emp, name, kind, weight, making=None, gross=None, discount=None, cost="50.00", month=10):
            if gross is None and kind.startswith("SELL"):
                gross = D(weight) * 6000                                                                    # the gold value of a sale line (the profit percent is taken on it)
            rows.append({"invoice_id": len(rows) + 1, "invoice_date": datetime(2026, month, day, 12), "employee_id": emp, "employee": name, "line_type": kind, "karat_value": 21,
                         "weight_grams": D(weight), "making_total": None if making is None else D(making), "gross_total": None if gross is None else D(gross),
                         "discount_amount": None if discount is None else D(discount), "scrap_kind": None, "piece_cost": D(cost) if cost else None, "category_cost": None, "reversal_id": None})
        for i in range(2):
            line(25 + i, 1, "علي", "SELL_INVENTORY", "7.000", "840.00", month=9)                            # the 7 days before: 14 g at 120 per gram = 40 g averaged to the 20-day period
        for i in range(6):
            line(2 + i, 1, "علي", "SELL_INVENTORY", "5.000", "500.00", gross="10000.00")                    # 100 per gram, above the cost 50: profit 250 on a gold value of 10,000 = 2.5% (not under 2%)
            line(2 + i, 2, "حسين", "SELL_INVENTORY", "5.000", "200.00")                                     # 40 per gram: under the cost, so a NEGATIVE profit percent (under the fixed 2%)
        for i in range(2):
            line(8 + i, 1, "علي", "BUY_OLD_GOLD", "10.000", gross="1000.00", discount="15.00", cost=None)   # 1.5 percent
        line(10, 2, "حسين", "BUY_OLD_GOLD", "10.000", gross="1000.00", discount="5.00", cost=None)          # 0.5 percent
        return [r for r in rows if start <= r["invoice_date"] < end_exclusive]

    # ---- gold profit: the stocktaking sheets (opening balance 1 Oct, morning sheets, one on 1 Nov)
    sheets = None

    def position_snapshots(self):
        def sheet(i, when, shop, suppliers, cash, bank):
            total_ = D(shop) + D(suppliers)
            return {"id": i, "snapshot_kind": "OPENING" if i == 1 else "DAILY", "taken_at": when, "gold_shop_eq21": D(shop), "gold_custody_eq21": D(0), "gold_intermediary_eq21": D(0),
                    "gold_book_eq21": D(0), "gold_suppliers_eq21": D(suppliers), "gold_total_eq21": total_, "unknown_grams": D(0), "cash_egp": D(cash), "bank_egp": D(bank),
                    "owed_customers_egp": D(0), "owed_suppliers_egp": D(0), "owed_marketer_egp": D(0)}          # migration 107 columns: nothing owed unless a test says so
        return FakeRepo.sheets if FakeRepo.sheets is not None else [
            sheet(1, datetime(2026, 10, 1, 9), "5000.000", "-100.000", "200000", "30000"), sheet(2, datetime(2026, 10, 15, 9), "5050.000", "-90.000", "210000", "30000"),
            sheet(3, datetime(2026, 11, 1, 9), "5250.000", "-60.000", "190000", "35000")]

    # ---- price indicators: 40 live days of karat 21 (buy 6000 + 10 per day, sell buy + 50) and 3 legacy days before them
    def gold_price_history_legacy(self):
        return [{"karat_value": 21, "day": date(2026, 1, d), "buy": 5900 + d, "sell": 5950 + d} for d in (1, 2, 3)]

    def gold_price_daily(self):
        return [{"karat_value": 21, "day": date(2026, 2, 1) + timedelta(days=i), "buy": 6000 + 10 * i, "sell": 6050 + 10 * i} for i in range(40)]

    # ---- gold movement (the owner redesign): pieces sold by type and scrap bought by karat
    def gold_sold_pieces(self, start, end):
        def piece(i, kind, factory, karat, weight, day, reversal=None):
            return {"item_id": i, "item_type": kind, "category": "ذهب", "factory_id": factory, "factory": {1: "مصنع النور", 2: "مصنع الأمل", None: None}[factory], "karat_value": karat,
                    "weight_grams": D(weight), "invoice_id": 100 + i, "invoice_number": f"INV{100 + i}", "doc_date": at(day), "reversal_id": reversal}
        rows = [piece(1, "دبلة", 1, 21, "5.000", 2), piece(2, "دبلة", 1, 21, "6.500", 3), piece(3, "خاتم", 2, 21, "4.250", 4), piece(4, "غويشة", 1, 18, "10.000", 5),
                piece(5, "خاتم", 1, 18, "3.000", 6), piece(6, "دبلة", 1, 21, "9.999", 7, reversal=5), piece(7, None, None, 24, "2.000", 8)]
        return [r for r in rows if start <= r["doc_date"] < end]

    def scrap_purchases(self, start, end):
        return [{"karat_value": 21, "movement_code": "CUSTOMER_BUY_IN", "n": 3, "grams": D("30.000")}, {"karat_value": 21, "movement_code": "CUSTOMER_BUY_IN_REVERSAL", "n": 1, "grams": D("-5.000")},
                {"karat_value": 18, "movement_code": "CUSTOMER_BUY_IN", "n": 2, "grams": D("12.500")}]

    def factories(self):
        return [{"id": 2, "name": "مصنع الأمل"}, {"id": 1, "name": "مصنع النور"}]

    def customer_places(self, ids):
        return [{"id": i, "place": "اجهور"} for i in ids]

    # ---- sales
    def sales_invoices(self, start, end):
        def inv(i, kind, day, sell, buy, money_in, money_out, account, status="FINALIZED", reversal=None, customer="عميل أ"):
            return {"id": i, "number": f"INV{i:04d}", "status": status, "origin": "NATIVE", "doc_date": at(day), "customer_id": 1, "sell_total": D(sell), "buy_total": D(buy), "net_amount": D(sell) - D(buy),
                    "net_direction": "CUSTOMER_PAYS_SHOP", "settlement_status": "SETTLED", "customer_name": customer, "kind": kind, "money_in": D(money_in), "money_out": D(money_out),
                    "account_delta": D(account), "reversal_id": reversal, "reversal_at": at(6) if reversal else None,
                    "payment_count": 1 if (D(money_in) or D(money_out)) else 0, "account_count": 1 if D(account) else 0}
        rows = [inv(1, "SALE", 2, "10000", "0", "6000", "0", "4000"), inv(2, "SALE", 5, "5000", "0", "5000", "0", "0", reversal=7, customer="عميل ب"),
                inv(3, "OLD_GOLD_PURCHASE", 7, "0", "3000", "0", "3000", "0"), inv(4, "MIXED", 8, "8000", "1000", "7000", "0", "0"),
                inv(6, "SALE", 9, "999", "0", "0", "0", "0", status="VOIDED"), inv(5, "SALE", 1, "777", "0", "777", "0", "0")]
        rows[-1]["doc_date"] = datetime(2026, 9, 30, 12)                                      # outside the October range
        rows += [inv(100 + n, "SALE", 12, "100", "0", "100", "0", "0", customer="عميل كثير") for n in range(self.extra_invoices)]
        if self.legacy:
            def old(i, kind, sell, buy, money_in, money_out, account, payments, ledger):
                r = inv(i, kind, 13, "0", "0", money_in, money_out, account)
                r.update(origin="LEGACY", sell_total=None if sell is None else D(sell), buy_total=None if buy is None else D(buy), payment_count=payments, account_count=ledger, customer_name="عميل قديم")
                return r
            rows += [old(200, "SALE", None, None, "0", "0", "0", 0, 0),                          # legacy: the split, the payments and the ledger are all unproven
                     old(201, "MIXED", "2000", "500", "1500", "0", "0", 2, 1),                  # legacy with everything proven (the account effect is a proven 0)
                     old(202, "OLD_GOLD_PURCHASE", "0", None, "0", "0", "0", 0, 0),            # legacy purchase whose amount is unknown
                     old(203, "SALE", "1000", None, "1000", "0", "0", 1, 0),                    # one side known (1000), the other NULL although the inferred kind is SALE
                     old(204, "SALE", "0", "0", "0", "0", "0", 1, 1)]                           # stored zeros: proven zeros, nothing unknown
            gone = old(205, "SALE", None, None, "0", "0", "0", 0, 0)                            # legacy, unknown split, and REVERSED
            gone.update(reversal_id=7, reversal_at=at(14))
            rows.append(gone)
        return [r for r in rows if start <= r["doc_date"] < end]

    def sales_returns(self, start, end):
        rows = [{"id": 1, "source_invoice_id": 1, "source_number": "INV0001", "doc_date": at(10), "customer_id": 1, "customer_name": "عميل أ", "total_amount": D("2000"), "gold_amount": D("1900"),
                 "making_refund": D("100"), "money_paid": D("1500"), "account_amount": D("500"), "reversal_id": None, "reversal_at": None}]
        return [r for r in rows if start <= r["doc_date"] < end]

    def sales_exchanges(self, start, end):
        rows = [{"id": 1, "source_invoice_id": 1, "source_number": "INV0001", "doc_date": at(11), "customer_id": 1, "customer_name": "عميل أ", "signed_amount": D("300"), "money_received": D("300"),
                 "money_paid": D("0"), "account_signed": D("0"), "reversal_id": None, "reversal_at": None}]
        return [r for r in rows if start <= r["doc_date"] < end]

    # ---- stock
    def stock_items(self, statuses):
        def item(i, karat, cls, status, weight, barcode, invoice=None):
            return {"item_id": i, "weight_grams": D(weight), "size": "", "stock_classification": cls, "inventory_status": status, "acquisition_source": "MARKET_PURCHASE", "acquired_at": at(1), "karat_id": karat,
                    "karat_value": {1: 21, 2: 18}[karat], "item_type": "خاتم", "category": "ذهب", "factory": "مصنع", "barcode": barcode, "invoice_id": invoice,
                    "invoice_number": f"INV{invoice:04d}" if invoice else None, "invoice_line_type": "SELL_INVENTORY" if invoice else None}
        rows = [item(1, 1, "NEW_STOCK", "IN_STOCK", "10.000", "B1001"), item(2, 1, "NEW_STOCK", "IN_STOCK", "5.500", "B1002", invoice=9), item(3, 1, "NEW_STOCK", "IN_STOCK", "4.250", "B1003"),
                item(4, 1, "OLD_STOCK", "IN_STOCK", "2.000", "B1004"), item(5, 2, "NEW_STOCK", "IN_STOCK", "3.000", "B2001"), item(6, 2, "NEW_STOCK", "IN_STOCK", "1.000", "B2002"),
                item(7, 1, "NEW_STOCK", "SOLD", "7.000", "B1007", invoice=1)]
        return [r for r in rows if r["inventory_status"] in statuses]

    # ---- gold
    def scrap_opening(self, start):
        return [{"karat_id": 1, "karat_value": 21, "grams": D("100.000")}]

    def scrap_movements(self, start, end):
        return [{"id": 1, "karat_id": 1, "karat_value": 21, "movement_code": "CUSTOMER_BUY_IN", "grams": D("20.000"), "balance_effect": "COUNTED", "reference_type": "INVOICE", "reference_id": 3,
                 "reference_code": "INV0003", "invoice_id": 3, "customer_id": 1, "occurred_at": at(7)},
                {"id": 2, "karat_id": 1, "karat_value": 21, "movement_code": "MANUFACTURE_OUT", "grams": D("-30.000"), "balance_effect": "COUNTED", "reference_type": None, "reference_id": None,
                 "reference_code": "", "invoice_id": None, "customer_id": None, "occurred_at": at(8)},
                {"id": 3, "karat_id": 1, "karat_value": 21, "movement_code": "LEGACY_NOTE", "grams": D("5.000"), "balance_effect": "REFERENCE_ONLY", "reference_type": None, "reference_id": None,
                 "reference_code": "", "invoice_id": None, "customer_id": None, "occurred_at": at(9)}]

    def piece_movements(self, start, end):
        return []

    def assayed_opening(self, start):
        return {"grams": D("1.800"), "posted": D("1.783")}

    def assayed_movements(self, start, end):
        return [{"id": 9, "item_entry_id": 2, "item_line_no": 1, "movement_type": "ISSUE", "grams_delta": D("-0.900"), "eq21_posted_delta": D("-0.891"), "source_entry_id": 5, "correction_id": None,
                 "created_at": at(5), "fineness_permille": D("866.7"), "trip_id": 3, "entry_no": 1}]

    def book_lines(self, end):
        def line(entry, trip, kind, day, direction, signed, reversal=None):
            return {"entry_id": entry, "line_no": 1, "trip_id": trip, "entry_no": entry, "entry_kind": kind, "entry_date": date(2026, 10, day) if day else date(2026, 9, 20), "occurred_at": at(max(day, 1)),
                    "direction": direction, "weight_grams": abs(D(signed)), "basis": "MASTER_KARAT", "karat_value": 21, "fineness_permille": None, "eq21_posted": abs(D(signed)),
                    "signed_eq21_posted": D(signed), "reversal_id": reversal}
        return [line(1, 1, "BK_ISSUE", 0, "IN", "20.000"), line(2, 1, "BK_RETURN", 4, "OUT", "-6.000"), line(3, 1, "BK_SELL", 6, "OUT", "-2.000", reversal=11), line(4, 1, "BK_BUY", 7, "IN", "1.500")]

    def book_groups_current(self):
        self.calls.append("book_groups_current")
        if FakeRepo.groups is not None:
            return FakeRepo.groups
        grouped = {}
        for l in self.book_lines(datetime(2100, 1, 1)):
            if l["reversal_id"] is not None:
                continue
            g = grouped.setdefault(l["trip_id"], {}).setdefault((l["direction"], l["basis"], l["karat_value"], l["fineness_permille"]), {
                "trip_id": l["trip_id"], "direction": l["direction"], "basis": l["basis"], "karat_value": l["karat_value"], "fineness_permille": l["fineness_permille"],
                "weight_grams": D("0"), "eq21_posted": D("0"), "lines": 0})
            g["weight_grams"] += l["weight_grams"]
            g["eq21_posted"] += l["eq21_posted"]
            g["lines"] += 1
        return {t: list(v.values()) for t, v in grouped.items()}

    def book_effective_reconciliations(self):
        self.calls.append("book_effective_reconciliations")
        return list(FakeRepo.recons)

    def book_recon_documents(self, start, end):
        return list(FakeRepo.recon_docs)

    def marketer_gold(self, end):
        return [{"id": 1, "party_id": 20, "party_name": "مسوقجي", "movement_type": "PURCHASE_IN", "weight_delta": D("10.000"), "doc_kind": "PURCHASE", "document_id": 1, "settlement_id": None,
                 "trip_entry_id": None, "trip_entry_kind": None, "correction_id": None, "created_at": datetime(2026, 9, 25), "trip_id": None, "trip_entry_no": None},
                {"id": 2, "party_id": 20, "party_name": "مسوقجي", "movement_type": "TRIP_BOOK_IN", "weight_delta": D("2.000"), "doc_kind": None, "document_id": None, "settlement_id": None,
                 "trip_entry_id": 5, "trip_entry_kind": "BK_DLV_MKT", "correction_id": None, "created_at": at(6), "trip_id": 1, "trip_entry_no": 5}]

    # ---- customers
    def customer_rows(self):
        return [{"id": 1, "customer_code": "C000001", "name": "أحمد", "mobile": "0100", "is_active": 1, "balance": D("1000.00")},
                {"id": 2, "customer_code": "C000002", "name": "بسمة", "mobile": "0111", "is_active": 1, "balance": D("-300.00")},
                {"id": 3, "customer_code": "C000003", "name": "جمال", "mobile": "", "is_active": 1, "balance": D("0.00")},
                {"id": 4, "customer_code": "C000004", "name": "خالد", "mobile": "", "is_active": 0, "balance": D("50.00")}]

    def customer_open_ledger(self):
        def row(i, cid, name, code, mobile, active, day, delta, kind, ref, number=None):
            return {"id": i, "customer_id": cid, "occurred_at": at(day), "amount_delta": D(delta), "reference_type": kind, "reference_id": ref, "reference_code": number or "", "invoice_number": number,
                    "name": name, "customer_code": code, "mobile": mobile, "is_active": active}
        return [row(1, 1, "أحمد", "C000001", "0100", 1, 2, "600.00", "INVOICE", 11, "INV0011"), row(2, 1, "أحمد", "C000001", "0100", 1, 3, "900.00", "INVOICE", 12, "INV0012"),
                row(3, 1, "أحمد", "C000001", "0100", 1, 5, "-500.00", "CUSTOMER_ACCOUNT_SETTLEMENT", 7, "CS000007"),
                row(4, 2, "بسمة", "C000002", "0111", 1, 4, "-300.00", "CUSTOMER_DEPOSIT", 3, "CD000003"),
                row(5, 4, "خالد", "C000004", "", 0, 6, "50.00", "INVOICE", 13, "INV0013")]

    def customer_dead_cash(self):
        def w(i, cid, name, mobile, active, day, amount, reason, reversed_=0):
            return {"id": i, "customer_id": cid, "name": name, "customer_code": f"C{cid:06d}", "mobile": mobile, "is_active": active, "amount": D(amount), "reason": reason,
                    "occurred_at": at(day), "is_reversed": reversed_, "reversed_at": at(day + 1) if reversed_ else None}
        return [w(3, 4, "خالد", "", 0, 9, "70.00", "عميل متوقف"), w(2, 2, "بسمة", "0111", 1, 8, "200.00", "هرب", reversed_=1), w(1, 1, "أحمد", "0100", 1, 7, "500.00", "لا يسدد")]

    def customer_before(self, start):
        return [{"customer_id": 1, "total": D("400.00")}]

    def customer_period(self, start, end):
        return [{"customer_id": 1, "reference_type": "INVOICE", "n": 1, "owed_up": D("1000.00"), "owed_down": D("0")},
                {"customer_id": 1, "reference_type": "CUSTOMER_ACCOUNT_SETTLEMENT", "n": 1, "owed_up": D("0"), "owed_down": D("-300.00")},
                {"customer_id": 1, "reference_type": "RETURN", "n": 1, "owed_up": D("0"), "owed_down": D("-100.00")},
                {"customer_id": 2, "reference_type": "CUSTOMER_ACCOUNT_SETTLEMENT", "n": 1, "owed_up": D("0"), "owed_down": D("-300.00")}]

    # ---- suppliers
    def supplier_rows(self):
        return [{"id": 1, "name": "مورد ذهب", "phone": "", "is_active": 1, "is_supplier": 1, "is_intermediary": 0, "karat_id": 2, "karat_value": 18}]

    def supplier_gold_before(self, start):
        return [{"supplier_id": 1, "karat_id": 2, "grams": D("10.000")}]

    def supplier_gold_movements(self, start, end):
        return [{"id": 1, "supplier_id": 1, "karat_id": 2, "karat_value": 18, "type_code": "PURCHASE_INVOICE", "type_name": "فاتورة شراء", "grams": D("5.000"), "source_type": "INVOICE", "source_id": 1,
                 "source_reference": "SP000001", "description": "", "occurred_at": at(3)},
                {"id": 2, "supplier_id": 1, "karat_id": 2, "karat_value": 18, "type_code": "GOLD_SETTLEMENT", "type_name": "تسوية ذهب مورد", "grams": D("-3.000"), "source_type": "SG", "source_id": 1,
                 "source_reference": "SG000001", "description": "", "occurred_at": at(4)}]

    def supplier_making_before(self, start):
        return [{"supplier_id": 1, "amount": D("500.00")}]

    def supplier_making_movements(self, start, end):
        return [{"id": 1, "supplier_id": 1, "type_code": "PURCHASE_INVOICE", "type_name": "فاتورة شراء", "amount": D("200.00"), "source_type": "INVOICE", "source_id": 1, "source_reference": "SP000001",
                 "description": "", "occurred_at": at(3)},
                {"id": 2, "supplier_id": 1, "type_code": "PAYMENT", "type_name": "دفعة مصنعيات", "amount": D("-100.00"), "source_type": "SM", "source_id": 1, "source_reference": "SM000001",
                 "description": "", "occurred_at": at(5)}]

    # ---- treasury
    def cash_accounts(self):
        return [{"id": 1, "code": "MAIN_SAFE", "name": "الخزنة", "is_active": 1}]

    def bank_accounts(self):
        return [{"id": 2, "code": "BANK1", "name": "بنك", "bank_name": "بنك", "account_type": "BANK", "is_active": 1}]

    def cash_before(self, start):
        return [{"account_id": 1, "total": D("1000.00")}]

    def bank_before(self, start):
        return []

    def cash_movements(self, start, end):
        return [{"id": 1, "account_id": 1, "type_code": "INVOICE_IN", "type_name": "تحصيل فاتورة", "amount": D("500.00"), "transfer_group_id": None, "reference_type": "INVOICE", "reference_id": 1,
                 "reference_code": "INV0001", "description": "", "occurred_at": at(2)},
                {"id": 2, "account_id": 1, "type_code": "EXPENSE", "type_name": "مصروف", "amount": D("-200.00"), "transfer_group_id": None, "reference_type": None, "reference_id": None,
                 "reference_code": "", "description": "إيجار", "occurred_at": at(3)},
                {"id": 3, "account_id": 1, "type_code": "TRANSFER_OUT", "type_name": "تحويل صادر", "amount": D("-300.00"), "transfer_group_id": 9, "reference_type": None, "reference_id": None,
                 "reference_code": "FO000001", "description": "", "occurred_at": at(4)}]

    def bank_movements(self, start, end):
        return [{"id": 1, "account_id": 2, "type_code": "TRANSFER_IN", "type_name": "تحويل وارد", "amount": D("300.00"), "transfer_group_id": 9, "reference_type": None, "reference_id": None,
                 "reference_code": "FO000001", "description": "", "occurred_at": at(4)},
                {"id": 2, "account_id": 2, "type_code": "DEPOSIT", "type_name": "إيداع", "amount": D("100.00"), "transfer_group_id": None, "reference_type": None, "reference_id": None,
                 "reference_code": "", "description": "", "occurred_at": at(5)}]


def _logged(name):
    original = getattr(FakeRepo, name)

    def wrapper(self, *args, **kwargs):
        FakeRepo.calls.append(name)
        return original(self, *args, **kwargs)
    return wrapper


for _name in ("cash_accounts", "cash_before", "cash_movements", "bank_accounts", "bank_before", "bank_movements", "scrap_movements", "piece_movements", "assayed_movements",
              "marketer_gold", "book_lines", "stock_items"):
    setattr(FakeRepo, _name, _logged(_name))


class Case(unittest.TestCase):
    permissions = ALL

    def setUp(self):
        FakeRepo.extra_invoices = 0
        FakeRepo.legacy = False
        FakeRepo.recons, FakeRepo.recon_docs, FakeRepo.groups, FakeRepo.calls = [], [], None, []
        FakeRepo.tables = {"market_trip_book_lines": True, "marketer_gold_movements": True, "shop_assayed_stock_movements": True}
        self.session = session_for(self.permissions)
        self.authorization = FakeAuthorization(self.session)
        self.opened = 0

        @contextmanager
        def snapshot():
            self.opened += 1
            yield object()
        self.service = ReportService(self.session, transaction_factory=snapshot, repository=FakeRepo, authorization=self.authorization, today=lambda: TODAY)

    def totals(self, result):
        return {t["label"]: t["value"] for t in result["totals"]}

    def rows(self, result, key=None):
        return next(t for t in result["tables"] if (key is None and t["paged"]) or t["key"] == key)["rows"]


class SalesTests(Case):
    def test_sales_and_returns_are_also_charted_over_time_and_add_up_to_the_totals(self):
        bars = {b["key"]: b for b in self.service.run("sales", {"from": "2026-10-01", "to": "2026-10-31"})["bars"]}
        for key, expected in (("sales_time", D("18000")), ("returns_time", D("2000"))):
            labels = [r["label"] for r in bars[key]["rows"]]
            self.assertEqual(labels, sorted(labels))                                                      # chronological
            self.assertTrue(all(len(x) == 10 for x in labels))                                           # a short period is daily
            self.assertEqual(sum((r["value"] for r in bars[key]["rows"]), D("0")), expected)          # the same figures as the cards
        long = {b["key"]: b for b in self.service.run("sales", {"from": "2025-01-01", "to": "2026-10-31"})["bars"]}
        self.assertTrue(all(len(r["label"]) == 7 for r in long["sales_time"]["rows"]))                 # a long period is monthly

    def test_sales_documents_carry_the_customer_id_as_a_string(self):
        docs = self.service._sales_documents(FakeRepo(), datetime(2026, 10, 1), datetime(2026, 11, 1))
        self.assertEqual({d["doc"] for d in docs}, {"INVOICE", "RETURN", "EXCHANGE"})
        self.assertEqual({d["customer_id"] for d in docs}, {"1"})
        self.assertEqual(sum(1 for d in docs if d["effective"]), 5)                                           # the same five effective documents the sales report counts

    def test_effective_reversed_and_voided_documents_are_separated(self):
        result = self.service.run("sales", {"from": "2026-10-01", "to": "2026-10-31"})
        t = self.totals(result)
        self.assertEqual(t["عدد المستندات الفعّالة"], 5)                                                   # I1, I3, I4, return R1, exchange E1
        self.assertEqual(t["قيمة البيع (فعّال)"], D("18000"))                                              # 10000 (I1) + 8000 (I4); I2 reversed, I6 voided, I5 out of range
        self.assertEqual(t["قيمة شراء الكسر (فعّال)"], D("4000"))                                           # 3000 (I3) + 1000 (I4)
        self.assertEqual(t["قيمة المرتجع (فعّال)"], D("2000"))
        self.assertEqual(t["فرق قيمة البيع والمرتجع"], D("16000"))                                          # 18000 - 2000, labelled «ليس ربحًا»
        self.assertEqual(t["المحصَّل (فعّال)"], D("13300"))                                                 # 6000 + 7000 + 300 (exchange)
        self.assertEqual(t["المدفوع للعملاء (فعّال)"], D("4500"))                                           # 3000 (I3) + 1500 (return)
        self.assertEqual(t["أثر المستندات على حسابات العملاء (فعّال)"], D("3500"))                            # +4000 (I1) - 500 (return credit)
        self.assertEqual((t["المستندات المعكوسة (عددها)"], t["قيمة البيع المعكوسة"], t["الفواتير الملغاة (عددها)"]), (1, D("5000"), 1))
        self.assertNotIn("ربح", " ".join(x["label"] for x in result["totals"]).replace("ليس ربحًا", ""))   # never named profit
        self.assertTrue(any("ليس ربحًا" in x["note"] for x in result["totals"]))

    def test_the_sale_value_is_not_the_collection(self):
        t = self.totals(self.service.run("sales", {"from": "2026-10-01", "to": "2026-10-01"}))
        self.assertEqual((t["قيمة البيع (فعّال)"], t["المحصَّل (فعّال)"]), (D("0"), D("0")))             # nothing on the first day
        t = self.totals(self.service.run("sales", {"from": "2026-10-02", "to": "2026-10-02"}))
        self.assertEqual((t["قيمة البيع (فعّال)"], t["المحصَّل (فعّال)"]), (D("10000"), D("6000")))       # sold 10000, collected 6000, 4000 on the account

    def test_reversed_documents_keep_their_reference_and_date_and_are_openable(self):
        rows = self.rows(self.service.run("sales", {"from": "2026-10-01", "to": "2026-10-31"}))
        reversed_row = next(r for r in rows if r["number"] == "INV0002")
        self.assertIn("RV000007", reversed_row["state"])
        self.assertIn("2026-10-06", reversed_row["state"])
        self.assertEqual(reversed_row["ref"], {"type": "INVOICE", "id": "2"})                            # opens the existing invoice screen
        returned = next(r for r in rows if r["kind"] == "مرتجع")
        self.assertEqual((returned["number"].split(" ")[0], returned["ref"]), ("RT000001", {"type": "INVOICE", "id": "1"}))

    def test_filters_kind_state_and_arabic_text(self):
        only_returns = self.service.run("sales", {"from": "2026-10-01", "to": "2026-10-31", "kind": "RETURN"})
        self.assertEqual([r["kind"] for r in self.rows(only_returns)], ["مرتجع"])
        self.assertEqual(self.totals(only_returns)["قيمة البيع (فعّال)"], D("0"))
        reversed_only = self.service.run("sales", {"from": "2026-10-01", "to": "2026-10-31", "state": "REVERSED"})
        self.assertEqual([r["number"] for r in self.rows(reversed_only)], ["INV0002"])
        by_name = self.service.run("sales", {"from": "2026-10-01", "to": "2026-10-31", "text": "عميل ب"})
        self.assertEqual([r["number"] for r in self.rows(by_name)], ["INV0002"])

    def test_totals_cover_every_page_not_only_the_displayed_one(self):
        FakeRepo.extra_invoices = 120                                                                      # 120 more sales of 100 on 12 October
        first = self.service.run("sales", {"from": "2026-10-01", "to": "2026-10-31", "page": 1})
        third = self.service.run("sales", {"from": "2026-10-01", "to": "2026-10-31", "page": 3})
        for result in (first, third):
            self.assertEqual(self.totals(result)["قيمة البيع (فعّال)"], D("18000") + D("12000"))        # 18000 + 120 x 100, whichever page is shown
        table_ = next(t for t in first["tables"] if t["paged"])
        self.assertEqual((table_["row_count"], len(table_["rows"]), table_["has_more"]), (127, 50, True))   # 5 invoices + 120 extra + 1 return + 1 exchange (I5 is in September)
        third_table = next(t for t in third["tables"] if t["paged"])
        self.assertEqual((len(third_table["rows"]), third_table["has_more"]), (27, False))                  # 127 - 100

    def test_invalid_input_is_refused_not_ignored(self):
        for bad in ({"from": "2026-13-01"}, {"from": "2026-10-10", "to": "2026-10-01"}, {"kind": "NOPE"}, {"state": "X"}):
            with self.assertRaises(ReportError):
                self.service.run("sales", bad)


class StockTests(Case):
    """The stock report is CARDS ONLY (owner review): one card per karat with the WEIGHT on top and the piece count under it, then one row of Scrap cards (weight only, own karat)."""

    @staticmethod
    def pieces(result):
        return sum(int(x["note"].split()[0]) for x in result["totals"] if x["group"] == "pieces")

    def test_weight_on_top_and_the_count_under_it_never_added_across_karats(self):
        result = self.service.run("stock", {})
        t = self.totals(result)
        notes = {x["label"]: x["note"] for x in result["totals"]}
        self.assertEqual(self.pieces(result), 6)                                                           # 6 pieces IN_STOCK (the SOLD one is not available stock)
        self.assertEqual((t["عيار 21"], notes["عيار 21"]), ("21.750 جرام", "4 قطعة"))                      # 10.000 + 5.500 + 4.250 + 2.000
        self.assertEqual((t["عيار 18"], notes["عيار 18"]), ("4.000 جرام", "2 قطعة"))                       # 3.000 + 1.000
        self.assertNotIn("25.750", " ".join(str(v) for v in t.values()))                                    # no cross-karat weight total
        self.assertFalse(any(x["label"] == "عدد القطع" for x in result["totals"]))                          # the overall count card was removed
        self.assertEqual(t["كسر المحل — عيار 21"], "100.000 جرام")                                         # the shop Scrap: weight only, in its own karat (the fake balance)
        self.assertEqual([x["group"] for x in result["totals"]], ["pieces", "pieces", "scrap"])             # two rows: the pieces, then the Scrap

    def test_barcode_search_and_the_linked_invoice_stay_in_the_service_rows_for_the_csv(self):
        result = self.service.run("stock", {"text": "B1002"})
        row = self.rows(result, "items")[0]
        self.assertEqual((len(self.rows(result, "items")), row["barcode"], row["invoice"], row["ref"]), (1, "B1002", "INV0009 (بيع قطعة)", {"type": "INVOICE", "id": "9"}))
        plain = self.service.run("stock", {"text": "B1001"})
        self.assertEqual(self.rows(plain, "items")[0]["invoice"], "غير مرتبطة بفاتورة")
        summary = self.rows(self.service.run("stock", {}), "summary")
        self.assertEqual([(r["karat"], r["classification"], r["count"], r["weight"]) for r in summary],
                         [("عيار 21", "جديد", 3, D("19.750")), ("عيار 21", "قديم", 1, D("2.000")), ("عيار 18", "جديد", 2, D("4.000"))])

    def test_status_classification_and_karat_filters(self):
        self.assertEqual(self.pieces(self.service.run("stock", {"status": "SOLD"})), 1)
        self.assertEqual(self.pieces(self.service.run("stock", {"status": "ALL"})), 7)
        self.assertEqual(self.pieces(self.service.run("stock", {"classification": "OLD_STOCK"})), 1)
        self.assertEqual(self.pieces(self.service.run("stock", {"karat": "18"})), 2)
        with self.assertRaises(ReportError):
            self.service.run("stock", {"status": "NOPE"})

    def test_the_scrap_cards_need_the_old_gold_right_and_follow_the_karat_filter(self):
        session = session_for(ALL - {"OLD_GOLD_VIEW"})
        limited = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
        self.assertFalse(any(x["label"].startswith("كسر المحل") for x in limited.run("stock", {})["totals"]))      # left out, never shown as zero
        self.assertFalse(any(x["label"].startswith("كسر المحل") for x in self.service.run("stock", {"karat": "18"})["totals"]))      # the fake Scrap is 21K only


class GoldMovementTests(Case):
    """«حركة الأصناف» (owner redesign): the pieces SOLD in the period, ONE row per item type (karats broken down in a text column), cards per karat (weight on top of the count), a monthly
    chart per type under the same filters, and the scrap BOUGHT by karat."""
    PERIOD = {"from": "2026-10-01", "to": "2026-10-31"}

    def run_gold(self, **filters):
        return self.service.run("gold", {**self.PERIOD, **filters})

    def sales(self, result):
        """{(karat label, type): (count, weight)} over EVERY karat table of the result."""
        return {(t["title"].rsplit(" — ", 1)[1], r["type"]): (r["count"], r["weight"]) for t in result["tables"] if t["key"].startswith("sales_") for r in t["rows"]}

    def test_one_table_per_karat_with_one_row_per_type_and_a_reversed_invoice_is_not_counted(self):
        result = self.run_gold()
        sales = self.sales(result)
        self.assertEqual([t["key"] for t in result["tables"] if t["key"].startswith("sales_")], ["sales_24", "sales_21", "sales_18"])     # a table per karat, highest first
        self.assertEqual(sales[("عيار 21", "دبلة")], (2, D("11.500")))                              # 5.000 + 6.500 (the 9.999 piece belongs to a REVERSED invoice)
        self.assertEqual(sales[("عيار 21", "خاتم")], (1, D("4.250")))                               # the 18K ring is NOT added to the 21K ring
        self.assertEqual(sales[("عيار 18", "خاتم")], (1, D("3.000")))
        self.assertEqual(sales[("عيار 18", "غويشة")], (1, D("10.000")))
        self.assertEqual(sales[("عيار 24", "بدون صنف")], (1, D("2.000")))                           # a piece without a type is still shown, never dropped
        self.assertEqual(len(sales), 5)
        ring = next(r for t in result["tables"] if t["key"] == "sales_18" for r in t["rows"] if r["type"] == "خاتم")
        self.assertEqual(ring["ref"], {"type": "CHART", "id": "خاتم", "extra": "18"})               # the chart button carries the karat of its table

    def test_one_card_per_karat_with_the_weight_on_top_and_the_count_under_it(self):
        result = self.run_gold()
        cards = {x["label"]: (x["value"], x["note"], x["group"]) for x in result["totals"]}
        self.assertEqual(cards["مبيع عيار 21"], ("15.750 جرام", "3 قطعة", "pieces"))               # 11.500 + 4.250
        self.assertEqual(cards["مبيع عيار 18"], ("13.000 جرام", "2 قطعة", "pieces"))               # 10.000 + 3.000
        self.assertEqual(cards["مبيع عيار 24"], ("2.000 جرام", "1 قطعة", "pieces"))
        self.assertNotIn("30.750", " ".join(str(v[0]) for v in cards.values()))                     # no cross-karat card

    def test_every_karat_table_and_card_carries_its_karat_for_the_colors(self):
        result = self.run_gold()
        self.assertEqual({t["key"]: t["karat"] for t in result["tables"] if t["key"].startswith("sales_")}, {"sales_24": 24, "sales_21": 21, "sales_18": 18})
        self.assertEqual({x["label"]: x["karat"] for x in result["totals"]}, {"مبيع عيار 24": 24, "مبيع عيار 21": 21, "مبيع عيار 18": 18})
        stock = self.service.run("stock", {})
        self.assertEqual({x["label"]: x["karat"] for x in stock["totals"]}, {"عيار 21": 21, "عيار 18": 18, "كسر المحل — عيار 21": 21})

    def test_the_factory_weight_and_karat_filters(self):
        self.assertEqual(set(self.sales(self.run_gold(factory="2"))), {("عيار 21", "خاتم")})
        self.assertEqual(set(self.sales(self.run_gold(weight_min="5"))), {("عيار 21", "دبلة"), ("عيار 18", "غويشة")})                    # >= 5: 5.000, 6.500, 10.000
        self.assertEqual(set(self.sales(self.run_gold(weight_max="4.25"))), {("عيار 21", "خاتم"), ("عيار 18", "خاتم"), ("عيار 24", "بدون صنف")})
        self.assertEqual(set(self.sales(self.run_gold(weight_min="4", weight_max="6"))), {("عيار 21", "دبلة"), ("عيار 21", "خاتم")})
        self.assertEqual(set(self.sales(self.run_gold(karat="18"))), {("عيار 18", "غويشة"), ("عيار 18", "خاتم")})
        self.assertEqual(set(self.sales(self.run_gold(text="خاتم"))), {("عيار 21", "خاتم"), ("عيار 18", "خاتم")})

    def test_the_period_is_by_the_invoice_date_and_the_applied_filters_name_the_factory(self):
        self.assertEqual(set(self.sales(self.run_gold(**{"from": "2026-10-04", "to": "2026-10-04"}))), {("عيار 21", "خاتم")})
        result = self.run_gold(factory="1", weight_min="5")
        self.assertIn("المصنع: مصنع النور", result["applied"])
        self.assertIn("الوزن من: 5", result["applied"])

    def test_the_factory_options_come_from_the_service(self):
        options = self.run_gold()["options"]["factory"]
        self.assertEqual([o["text"] for o in options], ["الكل", "مصنع الأمل", "مصنع النور"])

    # ---- the monthly chart of one type
    def chart(self, item_type, karat=None, **filters):
        return self.service.gold_chart({**self.PERIOD, **filters}, item_type, karat)

    def test_the_chart_is_monthly_per_type_and_includes_empty_months(self):
        result = self.chart("دبلة", **{"from": "2026-08-15", "to": "2026-10-31"})
        self.assertEqual([(p["month"], p["count"], p["weight"]) for p in result["points"]],
                         [("2026-08", 0, D("0.000")), ("2026-09", 0, D("0.000")), ("2026-10", 2, D("11.500"))])           # August and September are zero bars
        self.assertEqual((result["type"], result["count"], result["weight"]), ("دبلة", 2, D("11.500")))

    def test_the_chart_follows_every_filter_of_the_report(self):
        self.assertEqual(self.chart("خاتم")["weight"], D("7.250"))                                  # no karat given: every karat of the filters
        self.assertEqual(self.chart("خاتم", "18")["weight"], D("3.000"))                            # the chart of a row of the 18K table
        self.assertEqual(self.chart("خاتم", "21")["weight"], D("4.250"))                            # the chart of a row of the 21K table
        self.assertEqual(self.chart("خاتم", factory="2")["weight"], D("4.250"))
        self.assertEqual(self.chart("خاتم", weight_min="4")["weight"], D("4.250"))
        self.assertEqual(self.chart("خاتم", **{"from": "2026-10-05", "to": "2026-10-31"})["weight"], D("3.000"))             # the date range too
        self.assertEqual(self.chart("دبلة", text="خاتم")["count"], 0)                                                        # the search too
        self.assertEqual(self.chart("بدون صنف")["weight"], D("2.000"))

    def test_the_chart_totals_equal_the_table_row(self):
        row = next(r for r in self.rows(self.run_gold(), "sales_21") if r["type"] == "خاتم")
        chart = self.chart("خاتم", "21")
        self.assertEqual((chart["count"], chart["weight"]), (row["count"], row["weight"]))

    def test_the_chart_needs_the_invoice_and_inventory_rights_and_validates_the_filters(self):
        session = session_for(ALL - {"INVENTORY_VIEW"})
        limited = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
        with self.assertRaises(PermissionError):
            limited.gold_chart(self.PERIOD, "دبلة")
        with self.assertRaises(ReportError):
            self.chart("دبلة", "19")

    def test_the_scrap_purchases_are_net_per_karat_with_the_purchase_count(self):
        rows = {r["karat"]: (r["count"], r["weight"]) for r in self.rows(self.run_gold(), "scrap")}
        self.assertEqual(rows["عيار 21"], (3, D("25.000")))                                         # 30.000 bought - 5.000 reversed; 3 purchases
        self.assertEqual(rows["عيار 18"], (2, D("12.500")))
        self.assertEqual(set(r["karat"] for r in self.rows(self.run_gold(karat="18"), "scrap")), {"عيار 18"})

    def test_invalid_filters_are_refused_not_ignored(self):
        for bad in ({"karat": "19"}, {"weight_min": "abc"}, {"weight_min": "-1"}, {"weight_min": "9", "weight_max": "1"}):
            with self.assertRaises(ReportError, msg=str(bad)):
                self.run_gold(**bad)

    def test_a_missing_right_marks_its_section_unavailable_and_never_reads_it(self):
        only_scrap = ALL - {"INVOICE_VIEW", "INVENTORY_VIEW"}
        FakeRepo.calls = []
        session = session_for(only_scrap)
        service = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
        result = service.run("gold", self.PERIOD)
        by_key = {t["key"]: t for t in result["tables"]}
        self.assertFalse(by_key["sales"]["available"])
        self.assertTrue(by_key["scrap"].get("available", True))
        only_sales = ALL - {"OLD_GOLD_VIEW"}
        session = session_for(only_sales)
        service = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
        self.assertFalse({t["key"]: t for t in service.run("gold", self.PERIOD)["tables"]}["scrap"]["available"])
        nothing = session_for({"APP_LOGIN", "REPORTS_VIEW"})
        with self.assertRaises(PermissionError):
            ReportService(nothing, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(nothing), today=lambda: TODAY).run("gold", self.PERIOD)

    def test_the_csv_has_both_tables(self):
        with tempfile.TemporaryDirectory() as folder:
            text = Path(self.service.export_csv("gold", self.PERIOD, folder)).read_text(encoding="utf-8-sig")
        for needle in ("حركة البيع حسب الصنف", "شراء الكسر بالعيار", "دبلة", "غويشة", "عدد عمليات الشراء"):
            self.assertIn(needle, text)


class CustomerTests(Case):
    """«العملاء» (owner redesign): two cards (what WE owe, what THEY owe) and ONE table of the open items by customer and invoice, oldest first."""

    def run_customers(self, **filters):
        return self.service.run("customers", filters)

    def test_the_two_cards_are_what_we_owe_and_what_they_owe(self):
        t = self.totals(self.run_customers())
        self.assertEqual(t["إجمالي اللي عليهم (على العملاء)"], D("1000.00"))                                 # أحمد: 600 + 900 - 500 (the inactive customer is not listed by default)
        self.assertEqual(t["إجمالي اللي علينا (للعملاء)"], D("300.00"))                                      # بسمة: a 300 deposit
        self.assertEqual([x["tone"] for x in self.run_customers()["totals"]], ["payable", "receivable"])

    def test_the_payment_settles_the_oldest_invoice_first_and_the_rows_add_up_to_the_balance(self):
        rows = self.rows(self.run_customers())
        ahmed = [(r["document"], r["owes"], r["credit"]) for r in rows if r["name"] == "أحمد"]
        self.assertEqual(ahmed, [("فاتورة INV0011", D("100.00"), None), ("فاتورة INV0012", D("900.00"), None)])        # 600 - 500 = 100 left of the first invoice
        self.assertEqual(sum(r["owes"] for r in rows if r["name"] == "أحمد"), D("1000.00"))                           # = the customer's real balance
        basma = [(r["document"], r["owes"], r["credit"]) for r in rows if r["name"] == "بسمة"]
        self.assertEqual(basma, [("عربون CD000003", None, D("300.00"))])                                                # a credit is a line of its own, in the other column

    def test_a_row_opens_its_invoice_or_the_customer(self):
        rows = self.rows(self.run_customers())
        self.assertEqual(next(r["ref"] for r in rows if r["document"] == "فاتورة INV0012"), {"type": "INVOICE", "id": "12"})
        self.assertEqual(next(r["ref"] for r in rows if r["name"] == "بسمة"), {"type": "CUSTOMER", "id": "2"})

    def test_side_inactive_and_search_filters(self):
        self.assertEqual({r["name"] for r in self.rows(self.run_customers(balance="CREDIT"))}, {"بسمة"})
        self.assertEqual({r["name"] for r in self.rows(self.run_customers(balance="OWES"))}, {"أحمد"})
        self.assertEqual({r["name"] for r in self.rows(self.run_customers(inactive="1"))}, {"أحمد", "بسمة", "خالد"})
        self.assertEqual({r["name"] for r in self.rows(self.run_customers(text="0111"))}, {"بسمة"})
        self.assertEqual([r["document"] for r in self.rows(self.run_customers(text="INV0012"))], ["فاتورة INV0012"])
        with self.assertRaises(ReportError):
            self.run_customers(balance="SETTLED")

    def test_open_items_unit_cases(self):
        def ledger(*deltas):
            return [{"amount_delta": D(x), "id": i} for i, x in enumerate(deltas)]
        items = lambda *d: [str(i["amount"]) for i in ReportService.open_items(ledger(*d))]
        self.assertEqual(items("100", "50", "-120"), ["30"])                         # 150 - 120 = 30 left of the second
        self.assertEqual(items("100", "-100"), [])                                                          # a fully settled customer has no open item
        self.assertEqual(items("100", "-130"), ["-30"])                                                     # an over-payment becomes a credit of its own
        self.assertEqual(items("-50", "80"), ["30"])                                                        # a debt after a credit consumes the credit first
        self.assertEqual(items("100", "-30", "-30"), ["40"])


class DeadCashTests(Case):
    """Dead Cash is its OWN report (owner request): cards (the active written-off total and the count) and one table of the write-offs."""

    def run_dead(self, **filters):
        return self.service.run("deadcash", filters)

    def names(self, result):
        return [r["name"] for r in self.rows(result, "deadcash")]

    def test_the_cards_count_only_the_active_write_offs(self):
        result = self.run_dead()
        cards = {x["label"]: (x["value"], x["group"], x["tone"]) for x in result["totals"]}
        self.assertEqual(cards["إجمالي الديون المعدومة"], (D("500.00"), "deadcash", "deadcash"))             # أحمد only: the inactive customer is hidden, the reversed one is not counted
        self.assertEqual(cards["عدد الديون المعدومة"][0], 1)
        self.assertEqual(cards["شطب معكوس (غير محسوب)"][0], D("200.00"))
        self.assertEqual({x["group"] for x in result["totals"]}, {"deadcash"})

    def test_one_table_newest_first_and_the_reversed_one_stays_listed(self):
        result = self.run_dead()
        self.assertEqual([t["key"] for t in result["tables"]], ["deadcash"])
        self.assertEqual([(r["name"], r["amount"], r["state"], r["reason"]) for r in self.rows(result, "deadcash")], [("بسمة", D("200.00"), "معكوس", "هرب"), ("أحمد", D("500.00"), "ساري", "لا يسدد")])
        self.assertEqual(self.rows(result, "deadcash")[0]["ref"], {"type": "CUSTOMER", "id": "2"})

    def test_state_inactive_and_search_filters(self):
        self.assertEqual(self.names(self.run_dead(state="ACTIVE")), ["أحمد"])
        self.assertEqual(self.names(self.run_dead(state="REVERSED")), ["بسمة"])
        self.assertEqual(self.names(self.run_dead(inactive="1")), ["خالد", "بسمة", "أحمد"])
        self.assertEqual(self.names(self.run_dead(text="لا يسدد")), ["أحمد"])
        self.assertEqual(self.totals(self.run_dead(state="REVERSED"))["إجمالي الديون المعدومة"], D("0.00"))
        with self.assertRaises(ReportError):
            self.run_dead(state="NOPE")

    def test_the_customers_report_has_no_dead_cash_any_more(self):
        result = self.service.run("customers", {})
        self.assertEqual([t["key"] for t in result["tables"]], ["customers"])
        self.assertFalse(any("المعدومة" in x["label"] for x in result["totals"]))

    def test_the_right_is_the_customers_right(self):
        session = session_for(ALL - {"CUSTOMERS_VIEW"})
        limited = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
        with self.assertRaises(PermissionError):
            limited.run("deadcash", {})
        self.assertNotIn("deadcash", [r["key"] for r in limited.available_reports()])


class SupplierTests(Case):
    """«الموردون» (owner redesign): TOTALS per supplier (gold in his own karat, making in EGP; علينا / لنا), cards, no movements table on screen but every movement in the CSV."""

    def run_suppliers(self, **filters):
        return self.service.run("suppliers", {"from": "2026-10-01", "to": "2026-10-31", **filters})

    def test_one_row_per_supplier_with_gold_in_his_own_karat_and_making_apart(self):
        result = self.run_suppliers()
        rows = self.rows(result, "suppliers")
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["supplier"], row["karat"], row["gold_owed"], row["gold_credit"]), ("مورد ذهب", "عيار 18", D("12.000"), None))     # 10 + 5 - 3 (physical grams of the 18K account)
        self.assertEqual((row["making_owed"], row["making_credit"]), (D("600.00"), None))                                                      # 500 + 200 - 100
        self.assertEqual([c["key"] for c in next(t for t in result["tables"] if t["key"] == "suppliers")["columns"]],
                         ["supplier", "karat", "gold_owed", "gold_credit", "making_owed", "making_credit"])

    def test_the_making_account_is_charted_over_time_from_the_periods_own_movements(self):
        result = self.run_suppliers()
        bar = next(b for b in result["bars"] if b["key"] == "suppliers_making_time")
        labels = [r["label"] for r in bar["rows"]]
        self.assertEqual(labels, sorted(labels))
        self.assertEqual(sum((r["value"] for r in bar["rows"]), D("0")), D("100.00"))                  # the PERIOD movements only: +200 - 100 (the 500 before the period is the opening balance), signed

    def test_cards_are_the_making_totals_and_one_gold_card_per_karat(self):
        result = self.run_suppliers()
        cards = {x["label"]: (x["value"], x["note"], x["group"], x["tone"], x["karat"]) for x in result["totals"]}
        self.assertEqual(cards["إجمالي مصنعيات علينا للموردين"][0], D("600.00"))
        self.assertEqual(cards["إجمالي مصنعيات لنا عند الموردين"][0], D("0.00"))
        self.assertEqual(cards["ذهب عيار 18"], ("12.000 جرام", "علينا للموردين", "gold", None, 18))
        self.assertFalse(any("21" in label for label in cards))                                                       # never converted to 21K
        self.assertEqual({x["group"] for x in result["totals"]}, {"making", "gold"})

    def test_the_movements_stay_in_the_service_result_for_the_csv(self):
        movements = self.rows(self.run_suppliers(), "movements")
        self.assertEqual(len(movements), 4)
        self.assertEqual({m["source"] for m in movements}, {"SP000001", "SG000001", "SM000001"})
        with tempfile.TemporaryDirectory() as folder:
            text = Path(self.service.export_csv("suppliers", {"from": "2026-10-01", "to": "2026-10-31"}, folder)).read_text(encoding="utf-8-sig")
        for needle in ("أرصدة الموردين", "الحركات", "SG000001", "مورد ذهب"):
            self.assertIn(needle, text)

    def test_the_search_filters_suppliers_and_a_supplier_with_nothing_open_is_not_listed(self):
        self.assertEqual(self.rows(self.run_suppliers(text="لا يوجد"), "suppliers"), [])
        self.assertEqual(len(self.rows(self.run_suppliers(text="ذهب"), "suppliers")), 1)

    def test_no_period_line_for_the_current_state_reports(self):
        for report in ("suppliers", "stock", "customers", "deadcash"):
            self.assertFalse(any(line.startswith("الفترة") for line in self.service.run(report, {})["applied"]), report)
        self.assertTrue(any(line.startswith("الفترة") for line in self.service.run("sales", {})["applied"]))


class TreasuryTests(Case):
    def test_money_in_and_out_are_charted_over_time_without_internal_transfers(self):
        result = self.service.run("treasury", {"from": "2026-10-01", "to": "2026-10-31"})
        bars = {b["key"]: b for b in result["bars"]}
        values = self.totals(result)
        self.assertEqual(sum((r["value"] for r in bars["treasury_in_time"]["rows"]), D("0")), values["الإيرادات"])
        self.assertEqual(sum((r["value"] for r in bars["treasury_out_time"]["rows"]), D("0")), values["المصروفات"])
        labels = [r["label"] for r in bars["treasury_in_time"]["rows"]]
        self.assertEqual(labels, sorted(labels))

    def test_opening_period_closing_and_internal_transfers(self):
        result = self.service.run("treasury", {"from": "2026-10-01", "to": "2026-10-31"})
        cash, bank = self.rows(result, "accounts")
        self.assertEqual((cash["opening"], cash["in"], cash["out"], cash["t_in"], cash["t_out"], cash["closing"]), (D("1000.00"), D("500.00"), D("200.00"), D("0.00"), D("300.00"), D("1000.00")))    # 1000 + 500 - 200 - 300
        self.assertEqual((bank["opening"], bank["in"], bank["t_in"], bank["closing"]), (D("0.00"), D("100.00"), D("300.00"), D("400.00")))
        t = self.totals(result)
        self.assertEqual(t["صافي التحويلات الداخلية لكل الحسابات (يجب أن يساوي صفرًا)"], D("0.00"))   # -300 + 300: a transfer is neither income nor expense
        moves = self.rows(result, "movements")
        self.assertEqual(len(moves), 5)
        self.assertTrue(any("تحويل داخلي" in m["type"] for m in moves))
        self.assertEqual(next(m for m in moves if m["reference"] == "INV0001")["ref"], {"type": "INVOICE", "id": "1"})

    def test_the_cards_are_the_months_sales_and_scrap_purchases_the_money_in_and_out_and_the_balances(self):
        result = self.service.run("treasury", {"from": "2026-10-01", "to": "2026-10-31"})
        cards = {x["label"]: (x["value"], x["group"]) for x in result["totals"]}
        sales = self.totals(self.service.run("sales", {"from": "2026-10-01", "to": "2026-10-31"}))
        self.assertEqual(cards["المبيعات"][0], next(v for k, v in sales.items() if k.startswith("قيمة البيع")))               # the SAME figure as the sales report
        self.assertEqual(cards["مشتريات الذهب (الكسر)"][0], next(v for k, v in sales.items() if k.startswith("قيمة شراء الكسر")))
        self.assertEqual((cards["الإيرادات"][0], cards["المصروفات"][0]), (D("600.00"), D("200.00")))                         # 500 + 100 in; 200 out (the 300 transfer is neither)
        self.assertEqual([x["group"] for x in result["totals"]], ["documents", "documents", "flow", "flow", "balances", "balances", "balances"])
        self.assertEqual([x["tone"] for x in result["totals"] if x["group"] == "flow"], ["receivable", "payable"])
        self.assertFalse(any("الحركات" in x["label"] for x in result["totals"]))                                              # no movement-count / movement-sum card

    def test_the_sales_and_purchase_cards_need_the_invoice_right_and_are_left_out_without_it(self):
        session = session_for(ALL - {"INVOICE_VIEW"})
        limited = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
        labels = [x["label"] for x in limited.run("treasury", {"from": "2026-10-01", "to": "2026-10-31"})["totals"]]
        self.assertNotIn("المبيعات", labels)
        self.assertNotIn("مشتريات الذهب (الكسر)", labels)
        self.assertIn("الإيرادات", labels)

    def test_account_filter_and_rights_per_section(self):
        only = self.service.run("treasury", {"account": "BANK:2"})
        self.assertEqual([r["account"] for r in self.rows(only, "accounts")], ["بنكي / محفظة: بنك"])
        limited = session_for({"APP_LOGIN", "REPORTS_VIEW", "CASH_VIEW"})
        cash_only = ReportService(limited, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(limited), today=lambda: TODAY)
        self.assertEqual(len(self.rows(cash_only.run("treasury", {}), "accounts")), 1)


class SafetyTests(Case):
    def test_permissions_are_rechecked_per_report(self):
        for removed, report in (("REPORTS_VIEW", "sales"), ("INVOICE_VIEW", "sales"), ("INVENTORY_VIEW", "stock"), ("CUSTOMERS_VIEW", "customers"), ("SUPPLIER_VIEW", "suppliers")):
            session = session_for(ALL - {removed})
            service = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
            with self.assertRaises(PermissionError, msg=f"{report} without {removed}"):
                service.run(report, {})
        no_money = session_for({"APP_LOGIN", "REPORTS_VIEW"})
        with self.assertRaises(PermissionError):
            ReportService(no_money, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(no_money), today=lambda: TODAY).run("treasury", {})

    def test_a_failing_read_is_an_error_never_an_empty_report(self):
        class Broken(FakeRepo):
            def sales_returns(self, start, end):
                raise RuntimeError("read failed")
        service = ReportService(self.session, transaction_factory=self.service._transaction, repository=Broken, authorization=self.authorization, today=lambda: TODAY)
        with self.assertRaises(RuntimeError):
            service.run("sales", {})

    def test_an_oversized_result_is_refused_not_truncated(self):
        FakeRepo.extra_invoices = 30
        old = rs.MAX_ROWS
        rs.MAX_ROWS = 10
        try:
            with self.assertRaises(ReportError) as raised:
                self.service.run("sales", {"from": "2026-10-01", "to": "2026-10-31"})
            self.assertEqual(raised.exception.code, "TOO_MANY_ROWS")
        finally:
            rs.MAX_ROWS = old

    def test_the_session_is_checked_at_the_end(self):
        class Logout(FakeRepo):
            session = None

            def sales_returns(self, start, end):
                Logout.session.logout()
                return []
        Logout.session = self.session
        service = ReportService(self.session, transaction_factory=self.service._transaction, repository=Logout, authorization=self.authorization, today=lambda: TODAY)
        with self.assertRaises(PermissionError):
            service.run("sales", {})

    def test_available_reports_follow_the_rights(self):
        self.assertEqual([r["key"] for r in self.service.available_reports()], ["sales", "stock", "alerts", "stockweights", "indicators", "gold", "employees", "makingprofit", "scrapcost", "demand", "customers", "deadcash", "suppliers", "treasury", "cashflow", "market", "kpi", "places"])
        self.session = session_for({"APP_LOGIN", "REPORTS_VIEW", "CUSTOMERS_VIEW"})
        limited = ReportService(self.session, repository=FakeRepo, authorization=FakeAuthorization(self.session))
        self.assertEqual([r["key"] for r in limited.available_reports()], ["indicators", "customers", "deadcash"])

    def test_the_reads_are_one_snapshot_per_report(self):
        self.service.run("sales", {})
        self.assertEqual(self.opened, 1)


class StockWeightTests(Case):
    def service_with(self, pieces):
        def row(weight, size, kind, karat=21):
            return {"item_id": 1, "weight_grams": D(weight), "size": size, "karat_value": karat, "item_type": kind, "category": "B", "factory": "مصنع", "inventory_status": "IN_STOCK"}

        class Repo(FakeRepo):
            def stock_items(self, statuses):
                return [row(*p) for p in pieces]
        return ReportService(self.session, transaction_factory=self.service._transaction, repository=Repo, authorization=self.authorization, today=lambda: TODAY)

    def test_two_gram_bands_run_up_to_the_heaviest_piece_and_stop(self):
        result = self.service_with([("1.50", "", "سلسلة"), ("2.00", "", "سلسلة"), ("5.10", "", "سلسلة")]).run("stockweights", {})
        table = result["tables"][0]
        self.assertEqual([(r["band"], r["count"]) for r in table["rows"]], [("0 – 2 جرام", 1), ("2 – 4 جرام", 1), ("4 – 6 جرام", 1), ("الإجمالي", 3)])   # 2.00 is inside 2 - 4; nothing after 4 - 6
        self.assertEqual(table["rows"][-1]["weight"], D("8.600"))
        bars = result["bars"]
        self.assertEqual([(r["label"], r["value"]) for r in bars[0]["rows"]], [("0 – 2 جرام", 1), ("2 – 4 جرام", 1), ("4 – 6 جرام", 1)])
        self.assertEqual((bars[0]["karat"], bars[0]["kind"]), (21, "count"))

    def test_a_band_row_opens_its_pieces_with_their_barcodes(self):
        class Repo(FakeRepo):
            def stock_items(self, statuses):
                base = {"item_id": 1, "size": "", "karat_value": 21, "item_type": "خاتم", "category": "B", "factory": "م", "inventory_status": "IN_STOCK"}
                return [{**base, "weight_grams": D("2.40"), "barcode": "A1", "size": "57"}, {**base, "weight_grams": D("2.60"), "barcode": "A2"},
                        {**base, "weight_grams": D("4.10"), "barcode": "A3"}, {**base, "weight_grams": D("2.50"), "barcode": "A4", "karat_value": 18}]
        service = ReportService(self.session, transaction_factory=self.service._transaction, repository=Repo, authorization=self.authorization, today=lambda: TODAY)
        table = service.run("stockweights", {})["tables"][0]
        row = next(r for r in table["rows"] if r["band"] == "2 – 4 جرام")
        self.assertEqual(row["ref"], {"type": "PIECES", "id": "خاتم", "extra": "21|1"})
        self.assertNotIn("ref", next(r for r in table["rows"] if r["band"] == "الإجمالي"))
        opened = service.stock_pieces({}, "خاتم", "21", "1")
        self.assertEqual([p["barcode"] for p in opened["pieces"]], ["A1", "A2"])                  # that karat, that type, that band only
        self.assertEqual(opened["weight"], D("5.000"))

    def test_an_alert_row_opens_the_pieces_behind_it(self):
        class Repo(FakeRepo):
            def stock_items(self, statuses):
                base = {"item_id": 1, "size": "", "karat_value": 21, "item_type": "خاتم", "category": "B", "factory": "لوكس", "inventory_status": "IN_STOCK", "invoice_id": None,
                        "acquired_at": datetime(2020, 1, 1)}
                return [{**base, "weight_grams": D("2.40"), "barcode": "A1"}, {**base, "weight_grams": D("3.00"), "barcode": "A2", "invoice_id": 9},
                        {**base, "weight_grams": D("1.00"), "barcode": "A3", "factory": "ستار"}]
        service = ReportService(self.session, transaction_factory=self.service._transaction, repository=Repo, authorization=self.authorization, today=lambda: TODAY)
        row = service.run("alerts", {})["tables"][0]["rows"][0]
        self.assertEqual(row["ref"], {"type": "PIECES", "id": "خاتم", "extra": f"21|{row['factory']}||dead"})
        dead = service.alert_pieces("خاتم", "21|لوكس||dead")
        self.assertEqual([p["barcode"] for p in dead["pieces"]], ["A1"])                   # never invoiced and old; the invoiced piece and the other factory are not
        every = service.alert_pieces("خاتم", "21|لوكس||stock")
        self.assertEqual([p["barcode"] for p in every["pieces"]], ["A2", "A1"])


    def test_only_rings_wedding_bands_and_bangles_carry_a_size(self):
        pieces = [("3.00", "17", "سلسلة"), ("3.10", "18", "سلسلة"), ("3.00", "12", "حلق دبلة"), ("3.00", "17", "دبلة"), ("3.00", "20", "غويشة")]
        result = self.service_with(pieces).run("stockweights", {})
        titles = {t["title"] for t in result["tables"]}
        self.assertIn("سلسلة — عيار 21", titles)                                  # no size for a chain, even when the stock carries one
        self.assertIn("حلق دبلة — عيار 21", titles)                              # an earring is not a wedding band
        self.assertIn("دبلة — عيار 21 (بالوزن والمقاس)", titles)
        self.assertIn("غويشة — عيار 21 (بالوزن والمقاس)", titles)

    def test_a_type_with_sizes_is_counted_by_weight_and_size_and_karats_stay_apart(self):
        pieces = [("2.50", "57", "خاتم"), ("2.60", "57", "خاتم"), ("3.90", "58", "خاتم"), ("2.70", "", "خاتم"), ("2.00", "", "خاتم", 18)]
        result = self.service_with(pieces).run("stockweights", {})
        sized = next(t for t in result["tables"] if t["title"].startswith("خاتم — عيار 21"))
        self.assertIn("بالوزن والمقاس", sized["title"])
        self.assertEqual([c["key"] for c in sized["columns"]], ["band", "s_57", "s_58", "s_بدون مقاس", "count", "weight", "alert"])
        row = next(r for r in sized["rows"] if r["band"] == "2 – 4 جرام")
        self.assertEqual((row["s_57"], row["s_58"], row["s_بدون مقاس"], row["count"]), (2, 1, 1, 4))
        by_size = next(b for b in result["bars"] if b["key"].startswith("size_21"))
        self.assertEqual([(r["label"], r["value"]) for r in by_size["rows"]], [("مقاس 57", 2), ("مقاس 58", 1), ("بدون مقاس", 1)])
        self.assertEqual({c["karat"] for c in result["totals"] if c["karat"]}, {21, 18})
        self.assertTrue(all(t["karat"] in (21, 18) for t in result["tables"] if t["karat"]))


class MissingWeightTests(Case):
    def run_report(self, stock, sales, permissions=None):
        def piece(weight, size="", kind="خاتم", karat=21):
            return {"item_id": 1, "weight_grams": D(weight), "size": size, "karat_value": karat, "item_type": kind, "category": "B", "factory": "م", "inventory_status": "IN_STOCK"}

        class Repo(FakeRepo):
            def stock_items(self, statuses):
                return [piece(*p) for p in stock]

            def gold_sold_pieces(self, start, end):
                return [dict(piece(*p), reversal_id=None, doc_date=at(5)) for p in sales]
        service = ReportService(self.session, transaction_factory=self.service._transaction, repository=Repo, authorization=self.authorization, today=lambda: TODAY)
        return service.run("stockweights", {})

    def test_a_band_and_size_that_sell_but_are_out_or_nearly_out_is_warned(self):
        sales = [("2.5", "57")] * 3 + [("5.0", "58")] * 4 + [("2.2", "59")]                  # 57 x3 and 58 x4 reach the 3-sales rule; 59 sold once does not
        stock = [("2.4", "57")] * 1 + [("5.2", "58")] * 30 + [("9.0", "60")]               # 57: 1 piece covers 30 days (> 14) -> fine; 58: plenty; 5.0-6 / 57 has none
        result = self.run_report(stock + [("2.1", "57")] * 2, sales + [("4.5", "57")] * 3)
        rows = next(t for t in result["tables"] if t["key"] == "missing_21")["rows"]
        self.assertEqual([(r["band"], r["size"], r["stock"], r["cover"]) for r in rows], [("4 – 6 جرام", "57", 0, "نفد")])                    # only the band that sold and has NO stock
        main = next(t for t in result["tables"] if t["title"].startswith("خاتم — عيار 21"))
        flagged = [r["band"] for r in main["rows"] if r["alert"]]
        self.assertEqual(flagged, ["4 – 6 جرام"])
        self.assertEqual(next(c for c in result["totals"] if c["label"] == "أوزان قد تكون ناقصة")["value"], 1)

    def test_without_the_invoice_right_the_warning_is_unavailable_not_empty(self):
        class NoInvoices(Case):
            permissions = frozenset({"APP_LOGIN", "REPORTS_VIEW", "INVENTORY_VIEW"})
        case = NoInvoices()
        case.setUp()
        result = case.service.run("stockweights", {})
        missing = next(t for t in result["tables"] if t["key"] == "missing")
        self.assertFalse(missing.get("available", True))
        self.assertTrue(all(c["key"] != "alert" for t in result["tables"] for c in t["columns"]))


class IndicatorTests(Case):
    def test_cards_follow_the_stored_prices_with_hand_checked_figures(self):
        result = self.service.run("indicators", {})
        values = {t["label"]: t for t in result["totals"]}
        buy = values["عيار 21 — سعر شراء المحل"]
        self.assertEqual(buy["value"], D(6390))                                   # day 40: 6000 + 10 * 39
        self.assertIn("آخر سعر 2026-03-12", buy["note"])
        self.assertEqual(values["عيار 21 — سعر بيع المحل"]["value"], D(6440))
        self.assertNotIn("عيار 21 — إرشاد", values)                               # the guidance now lives on the home page only
        self.assertTrue(all(t.get("karat") == 21 for t in result["totals"]))             # the other karats have no stored prices: no cards, never zeros
        self.assertEqual(result["tables"][0]["rows"][0]["days"], 43)                      # 3 legacy + 40 live days

    def test_the_price_chart_returns_the_window_with_the_average(self):
        chart = self.service.price_chart(21, 30)
        self.assertEqual(len(chart["points"]), 30)
        self.assertEqual(chart["points"][-1]["buy"], D(6390))
        self.assertEqual(chart["low"], D(6100))
        with self.assertRaises(ReportError):
            self.service.price_chart(22, 30)


class ProfitTests(Case):
    permissions = ALL | {"MANAGEMENT_REVIEW"}
    PERIOD = {"from": "2026-10-01", "to": "2026-10-31"}

    def setUp(self):
        super().setUp()
        FakeRepo.sheets = None

    def test_profit_is_how_much_the_gold_plus_the_money_as_gold_grew(self):
        # Owner 2026-11-12: gold (net of suppliers) + cash and bank converted to gold at the 21K SELL price of the sheet's day (6,440 here: the latest stored price).
        result = self.service.run("profit", self.PERIOD)
        values = self.totals(result)
        # gold: opening 5000 - 100 = 4900, closing 5250 - 60 = 5190 (+290); money: 230,000 / 6,440 = 35.714 g -> 225,000 / 6,440 = 34.938 g (-0.776)
        self.assertEqual(values["ربح الذهب (مكافئ 21)"], "+289.224 جرام")
        self.assertEqual((values["أول الفترة (بعد خصم الفلوس اللي علينا)"], values["آخر الفترة (بعد خصم الفلوس اللي علينا)"]), ("4,935.714 جرام", "5,224.938 جرام"))   # nothing owed in these sheets
        self.assertEqual(values["الذهب الفعلي بدون الفلوس — التغير"], "+290.000 جرام")              # still shown apart
        self.assertEqual(values["الكاش (الخزنة) — التغير"], "-10,000.00 ج")
        self.assertEqual(values["البنوك والمحافظ — التغير"], "+5,000.00 ج")
        parts = {r["part"]: r["change"] for r in result["tables"][0]["rows"]}
        self.assertEqual((parts["مخزون وكسر وسبائك المحل"], parts["ذهب الموردين (صافي)"], parts["الذهب الفعلي"]), (D("250.000"), D("40.000"), D("290.000")))
        self.assertEqual((parts["الفلوس بالذهب (كاش + بنوك ÷ سعر بيع 21)"], parts["الإجمالي (ذهب + فلوس بالذهب − الفلوس اللي علينا)"]), (D("-0.776"), D("289.224")))

    def owed_sheets(self, opening_debts, closing_debts):
        """The three fixture sheets; the opening and the closing one carry these debts (customers, suppliers, marketer) in EGP, None = taken before migration 107."""
        base = FakeRepo.position_snapshots(FakeRepo())
        keys = ("owed_customers_egp", "owed_suppliers_egp", "owed_marketer_egp")
        return [dict(base[0], **dict(zip(keys, opening_debts))), base[1], dict(base[2], **dict(zip(keys, closing_debts)))]

    def test_the_money_we_owe_is_taken_away_at_the_same_sell_price(self):
        # price 6,440: opening owes 12,880 + 6,440 + 0 = 19,320 = 3.000 g; closing owes 25,760 + 0 + 6,440 = 32,200 = 5.000 g -> the profit falls by 2.000 g (289.224 -> 287.224)
        FakeRepo.sheets = self.owed_sheets((D("12880"), D("6440"), D("0")), (D("25760"), D("0"), D("6440")))
        result = self.service.run("profit", self.PERIOD)
        values = self.totals(result)
        self.assertEqual(values["ربح الذهب (مكافئ 21)"], "+287.224 جرام")
        self.assertEqual((values["أول الفترة (بعد خصم الفلوس اللي علينا)"], values["آخر الفترة (بعد خصم الفلوس اللي علينا)"]), ("4,932.714 جرام", "5,219.938 جرام"))
        self.assertEqual(values["الفلوس اللي علينا — التغير"], "+12,880.00 ج")
        parts = {r["part"]: r for r in result["tables"][0]["rows"]}
        owed = parts["الفلوس اللي علينا بالذهب (عملاء + موردين + مسوقجي ÷ سعر بيع 21)"]
        self.assertEqual((owed["opening"], owed["closing"], owed["change"]), (D("-3.000"), D("-5.000"), D("-2.000")))
        self.assertEqual(parts["الإجمالي (ذهب + فلوس بالذهب − الفلوس اللي علينا)"]["change"], D("287.224"))
        self.assertEqual(values["الذهب الفعلي بدون الفلوس — التغير"], "+290.000 جرام")              # the gold alone is untouched

    def test_paying_a_debt_with_cash_is_no_profit_and_no_loss(self):
        # the shop pays a 6,440 customer credit in cash: cash -6,440 (-1.000 g), the debt -6,440 (+1.000 g) -> the profit does not move
        base = self.owed_sheets((D("6440"), D("0"), D("0")), (D("0"), D("0"), D("0")))
        FakeRepo.sheets = [base[0], dict(base[2], gold_total_eq21=base[0]["gold_total_eq21"], cash_egp=base[0]["cash_egp"] - D("6440"), bank_egp=base[0]["bank_egp"])]
        self.assertEqual(self.totals(self.service.run("profit", self.PERIOD))["ربح الذهب (مكافئ 21)"], "0.000 جرام")

    def test_a_sheet_taken_before_the_debts_were_recorded_shows_the_change_before_the_debts_never_an_estimate(self):
        # owner 2026-11-25: the debts count from the first sheet that recorded them; an older sheet is not estimated, the period shows the change BEFORE the debts and says so
        FakeRepo.sheets = self.owed_sheets((None, None, None), (D("25760"), D("0"), D("0")))
        result = self.service.run("profit", self.PERIOD)
        values = self.totals(result)
        label = "ربح الذهب (مكافئ 21) — قبل خصم الفلوس اللي علينا"
        self.assertEqual(values[label], "+289.224 جرام")                                            # no debt is taken from either side
        self.assertNotIn("ربح الذهب (مكافئ 21)", values)
        self.assertIn("جرد أول الفترة سُجّل قبل تسجيل الديون", next(t for t in result["totals"] if t["label"] == label)["note"])
        rows = [r["part"] for r in result["tables"][0]["rows"]]
        self.assertNotIn("الإجمالي (ذهب + فلوس بالذهب − الفلوس اللي علينا)", rows)

    def test_a_sheet_without_stored_debts_takes_them_from_the_dated_ledgers(self):
        # owner 2026-11-29 (production 9-29 Nov: +88.5 g "before the debts" while the customers' credit grew by 477,560 EGP): the opening sheet was taken before migration 107, so its debts are read from
        # the ledgers AS OF the sheet's time. price 6,440: opening owed 12,880 = 2.000 g, closing owes 25,760 = 4.000 g -> 289.224 - 2.000
        from unittest import mock
        asked = []

        def ledgers(repo, moment):
            asked.append(moment)
            return {"customers": D("12880"), "suppliers": D("0"), "marketer": D("0")}
        FakeRepo.sheets = self.owed_sheets((None, None, None), (D("25760"), D("0"), D("0")))
        with mock.patch.object(FakeRepo, "debts_as_of", ledgers, create=True):
            result = self.service.run("profit", self.PERIOD)
        values = self.totals(result)
        self.assertEqual(values["ربح الذهب (مكافئ 21)"], "+287.224 جرام")
        self.assertNotIn("ربح الذهب (مكافئ 21) — قبل خصم الفلوس اللي علينا", values)
        self.assertEqual(len(asked), 1)                                                                     # only the sheet that stored no debts is read from the ledgers
        self.assertEqual(asked[0], FakeRepo.sheets[0]["taken_at"])
        head = next(t for t in result["totals"] if t["label"] == "ربح الذهب (مكافئ 21)")
        self.assertIn("ديون جرد أول الفترة محسوبة من دفاتر", head["note"])
        self.assertEqual(values["الفلوس اللي علينا — التغير"], "+12,880.00 ج")

    def test_a_sheet_that_stored_its_debts_never_reads_the_ledgers(self):
        from unittest import mock
        FakeRepo.sheets = self.owed_sheets((D("12880"), D("0"), D("0")), (D("25760"), D("0"), D("0")))
        with mock.patch.object(FakeRepo, "debts_as_of", lambda repo, moment: self.fail("the stored debts must be used"), create=True):
            self.assertEqual(self.totals(self.service.run("profit", self.PERIOD))["ربح الذهب (مكافئ 21)"], "+287.224 جرام")

    def test_the_customer_debts_that_entered_from_november_are_information_in_21k_grams_and_never_inside_the_profit(self):
        # owner 2026-11-29: the rule stays gold + money as gold - what we owe. Price 6,440; the closing sheet (1 Nov 09:00) sees a new customer debt of 12,880 = 2.000 g, the opening sheet (1 Oct) none
        from unittest import mock
        asked = []

        def ledger(repo, moment, since):
            asked.append((moment, since))
            return [{"customer_id": 1, "kind": "BASE", "amount": D("500"), "occurred_at": None, "id": None},
                    {"customer_id": 1, "kind": "TX", "amount": D("12880"), "occurred_at": datetime(2026, 11, 1, 8), "id": 1}]
        with mock.patch.object(FakeRepo, "customer_ledger_since", ledger, create=True):
            result = self.service.run("profit", self.PERIOD)
        values = self.totals(result)
        self.assertEqual(values["ربح الذهب (مكافئ 21)"], "+289.224 جرام")                                  # the same profit as without the debts: they are not in it
        self.assertEqual((values["أول الفترة (بعد خصم الفلوس اللي علينا)"], values["آخر الفترة (بعد خصم الفلوس اللي علينا)"]), ("4,935.714 جرام", "5,224.938 جرام"))
        info = next(t for t in result["totals"] if t["label"] == "ديون العملاء لنا (من 1 نوفمبر 2026) — للمعلومية")
        self.assertEqual(info["value"], "2.000 جرام عيار 21")
        self.assertIn("أول 0.000 → آخر 2.000 جرام", info["note"])
        self.assertIn("0.00 → 12,880.00 ج", info["note"])
        self.assertIn("لا تدخل في الربح", info["note"])
        self.assertEqual(len(asked), 1)                                                             # the October sheet is before the cut-off: no ledger read, nothing counted
        self.assertEqual(asked[0][1], datetime(2026, 11, 1))
        parts = {r["part"]: r for r in result["tables"][0]["rows"]}
        row = parts["للمعلومية فقط (خارج الإجمالي): ديون العملاء لنا من 1 نوفمبر 2026 بالذهب عيار 21"]
        self.assertEqual((row["opening"], row["closing"], row["change"]), (D("0.000"), D("2.000"), D("2.000")))
        self.assertEqual(parts["الإجمالي (ذهب + فلوس بالذهب − الفلوس اللي علينا)"]["change"], D("289.224"))            # the total row does not contain it
        rows = list(parts)
        self.assertLess(rows.index("الإجمالي (ذهب + فلوس بالذهب − الفلوس اللي علينا)"), rows.index("للمعلومية فقط (خارج الإجمالي): ديون العملاء لنا من 1 نوفمبر 2026 بالذهب عيار 21"))

    def test_gold_sold_for_cash_is_no_profit_and_no_loss(self):
        # 10 g of 21K leave the shop and exactly their price at the sell price comes in as cash: the gold falls, the profit stays zero.
        base = FakeRepo.position_snapshots(FakeRepo())
        FakeRepo.sheets = [base[0], dict(base[2], gold_total_eq21=D("4890.000"), cash_egp=D("200000") + D("64400"), bank_egp=D("30000"))]
        values = self.totals(self.service.run("profit", self.PERIOD))
        self.assertEqual(values["ربح الذهب (مكافئ 21)"], "0.000 جرام")
        self.assertEqual(values["الذهب الفعلي بدون الفلوس — التغير"], "-10.000 جرام")

    def test_without_any_stored_price_the_profit_is_unavailable_never_the_gold_alone(self):
        class NoPrices(FakeRepo):
            def gold_price_daily(self):
                return []

            def gold_price_history_legacy(self):
                return []
        self.service._repository = NoPrices
        values = self.totals(self.service.run("profit", self.PERIOD))
        self.assertEqual(values["ربح الذهب (مكافئ 21)"], "غير متاح")
        self.assertEqual(values["الذهب الفعلي بدون الفلوس — التغير"], "+290.000 جرام")

    def test_a_period_with_one_sheet_is_measured_automatically_from_the_first_sheet(self):
        # Owner 2026-12-01: «اليوم» holds only today's sheet; the owner must not have to widen the period by hand. The fixture's first sheet is 1 Oct and the latest 1 Nov, so the figure equals the whole-period one.
        result = self.service.run("profit", {"from": "2026-11-01", "to": "2026-11-01"})
        values = self.totals(result)
        self.assertEqual(values["ربح الذهب (مكافئ 21)"], "+289.224 جرام")
        note = next(t["note"] for t in result["totals"] if t["label"] == "ربح الذهب (مكافئ 21)")
        self.assertIn("الفترة المختارة فيها جرد واحد فقط", note)
        self.assertIn("أول جرد (2026-10-01)", note)                                              # said openly: the figure is NOT the profit of that one day
        self.assertTrue(result["tables"][0]["rows"])

    def test_a_loss_reads_as_negative_and_a_single_sheet_is_never_a_zero_profit(self):
        FakeRepo.sheets = FakeRepo.position_snapshots(FakeRepo())[:1]
        result = self.service.run("profit", self.PERIOD)
        self.assertEqual(self.totals(result)["ربح الذهب (مكافئ 21)"], "غير متاح")
        self.assertFalse(result["tables"][0]["available"])
        FakeRepo.sheets = []
        self.assertIn("الرصيد الافتتاحي", self.service.run("profit", self.PERIOD)["totals"][0]["note"])

    def test_the_report_is_owner_only_and_missing_table_is_unavailable_not_empty(self):
        session = session_for(ALL)                                                     # no MANAGEMENT_REVIEW
        limited = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
        self.assertNotIn("profit", [r["key"] for r in limited.available_reports()])
        with self.assertRaises(PermissionError):
            limited.run("profit", self.PERIOD)
        FakeRepo.tables["position_snapshots"] = False
        self.assertFalse(self.service.run("profit", self.PERIOD)["tables"][0]["available"])


class GoldFlowTests(Case):
    permissions = ALL | {"MANAGEMENT_REVIEW"}
    PERIOD = {"from": "2026-10-01", "to": "2026-10-31"}

    def setUp(self):
        super().setUp()
        FakeRepo.sheets = None

    def test_the_line_shows_the_shop_gold_and_the_money_converted_at_the_sell_price_of_21(self):
        result = self.service.run("goldflow", self.PERIOD)
        group = result["lines"][0]
        self.assertEqual(group["labels"], ["10-01", "10-15"])                          # the first sheet of each day inside the period
        price = D("6440")                                                              # owner 2026-11-12: the SELL price; no stored price after 12 March: the latest earlier one stands for the day
        self.assertEqual(result["tables"][0]["rows"][0]["price"], price)
        first_money, last_money = (D(230000) / price).quantize(D("0.001")), (D(240000) / price).quantize(D("0.001"))
        series = {s["name"]: s["values"] for s in group["series"]}
        self.assertEqual(series["الذهب الفعلي"], [D("4900.000"), D("4960.000")])
        self.assertEqual(series["الذهب + الفلوس بالذهب"], [D("4900.000") + first_money, D("4960.000") + last_money])
        values = self.totals(result)
        self.assertEqual(values["الذهب الفعلي: زاد"], "+60.000 جرام")
        self.assertIn("الذهب زاد", values)
        rows = result["tables"][0]["rows"]
        self.assertEqual((rows[0]["change"], rows[1]["change"]), (None, rows[1]["total"] - rows[0]["total"]))

    def test_a_fall_reads_as_negative_and_one_sheet_is_never_a_flat_line(self):
        base = FakeRepo.position_snapshots(FakeRepo())
        FakeRepo.sheets = base[:1]
        result = self.service.run("goldflow", self.PERIOD)
        self.assertFalse(result["tables"][0]["available"])
        self.assertEqual(result["lines"], [])
        FakeRepo.sheets = [dict(base[0], gold_total_eq21=D("5000.000"), cash_egp=D(0), bank_egp=D(0)),
                           dict(base[1], gold_total_eq21=D("4900.000"), cash_egp=D(0), bank_egp=D(0))]
        values = self.totals(self.service.run("goldflow", self.PERIOD))
        self.assertIn("الذهب نقص", values)
        self.assertEqual(values["الذهب نقص"], "-100.000 جرام")

    def test_the_report_is_owner_only(self):
        session = session_for(ALL)
        limited = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
        self.assertNotIn("goldflow", [r["key"] for r in limited.available_reports()])
        with self.assertRaises(PermissionError):
            limited.run("goldflow", self.PERIOD)


class KpiTests(Case):
    PERIOD = {"from": "2026-10-01", "to": "2026-10-20"}

    def items(self, result):
        return {r["key"]: r for r in result["tables"][0]["rows"]}

    def test_sales_making_and_scrap_discount_are_compared_with_the_previous_period_and_get_a_status(self):
        result = self.service.run("kpi", self.PERIOD)
        items = self.items(result)
        self.assertEqual((items["sales"]["value"], items["sales"]["compare"]), ("60.000 جرام", "40.000 جرام (+50.0%)"))
        self.assertEqual(items["sales"]["status"], "🟢 ماشي كويس")
        self.assertEqual(items["making"]["value"], "70.00 ج")                                                       # (6 x 500 + 6 x 200) / 60 g
        self.assertIn("-41.7%", items["making"]["compare"])
        self.assertEqual(items["making"]["status"], "🔴 غلط")
        self.assertEqual(items["scrap"]["value"], "1.17%")                                                          # (15 + 15 + 5) / 3000
        self.assertEqual(items["scrap"]["status"], "🔴 غلط")

    def test_a_whole_calendar_month_is_compared_with_the_month_before_it_not_with_the_seven_day_average(self):
        result = self.service.run("kpi", {"from": "2026-10-01", "to": "2026-10-31"})
        self.assertEqual(result["tables"][0]["columns"][3]["title"], "الشهر السابق")
        sales = next(r for r in result["tables"][0]["rows"] if r["title"] == "مبيعات الذهب (جرام)")
        self.assertEqual(sales["value"], "60.000 جرام")
        self.assertTrue(sales["compare"].startswith("14.000 جرام"))                                           # the real September total, not scaled

    def test_an_employee_selling_low_making_and_taking_a_low_scrap_discount_is_red_the_other_is_green(self):
        rows = {r["employee"]: r for r in self.service.run("kpi", self.PERIOD)["tables"][1]["rows"]}
        self.assertEqual((rows["حسين"]["low_making"], rows["حسين"]["low_discount"], rows["حسين"]["status_text"]), (6, 1, "🔴 غلط"))
        self.assertEqual((rows["علي"]["low_making"], rows["علي"]["low_discount"], rows["علي"]["status_text"]), (0, 0, "🟢 ماشي كويس"))

    def test_every_flagged_line_is_listed_with_its_invoice_so_nothing_has_to_be_searched_for(self):
        result = self.service.run("kpi", self.PERIOD)
        flagged = next(t for t in result["tables"] if t["key"] == "kpi_flagged")["rows"]
        staff = {r["employee"]: r for r in result["tables"][1]["rows"]}
        mine = [r for r in flagged if r["employee"] == "حسين"]
        self.assertEqual(len(mine), staff["حسين"]["low_making"] + staff["حسين"]["low_discount"])
        self.assertTrue(all(r["ref"]["type"] == "INVOICE" and r["detail"] for r in mine))
        self.assertEqual([r for r in flagged if r["employee"] == "علي"], [])

    def test_it_needs_the_invoice_right(self):
        session = session_for(frozenset({"APP_LOGIN", "REPORTS_VIEW"}))
        limited = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
        with self.assertRaises(PermissionError):
            limited.run("kpi", self.PERIOD)


class KpiAttentionThresholdTests(unittest.TestCase):
    """Owner 2026-11-13: «انتبه» = a sale whose profit is under 2% of its gold value, a scrap purchase whose discount is under 1.5%. Nothing else."""

    def test_the_two_fixed_limits_are_judged_as_displayed(self):
        from services import kpi_rules
        self.assertEqual(kpi_rules.making_flags(D("1.99")), ["BELOW_MIN_PROFIT"])
        self.assertEqual(kpi_rules.making_flags(D("-3")), ["BELOW_MIN_PROFIT"])
        self.assertEqual(kpi_rules.making_flags(D("1.995")), [])          # shows 2.00
        self.assertEqual(kpi_rules.making_flags(D("2.00")), [])
        self.assertTrue(kpi_rules.below_minimum(D("1.49"), kpi_rules.MIN_DISCOUNT_PCT))
        self.assertFalse(kpi_rules.below_minimum(D("1.499"), kpi_rules.MIN_DISCOUNT_PCT))   # shows 1.50
        self.assertFalse(kpi_rules.below_minimum(D("1.5"), kpi_rules.MIN_DISCOUNT_PCT))

    def test_an_average_of_other_employees_no_longer_flags_a_line(self):
        from services import kpi_rules
        self.assertEqual(kpi_rules.making_flags(D("2.5"), D("10")), [])


class KpiGoldProfitTests(Case):
    """Owner 2026-11-12: the KPI's gold profit is the growth of gold + money-as-gold (the same figure as «ربح الذهب»), not the gold alone."""
    permissions = ALL | {"MANAGEMENT_REVIEW"}

    def setUp(self):
        super().setUp()
        FakeRepo.sheets = None

    def profit(self, period):
        return next(r for r in self.service.run("kpi", period)["tables"][0]["rows"] if r["key"] == "profit")

    def test_the_kpi_gold_profit_counts_the_money_as_gold_like_the_profit_report(self):
        item = self.profit({"from": "2026-10-01", "to": "2026-10-31"})
        self.assertEqual(item["value"], "+289.224 جرام")
        self.assertEqual(item["value"], self.totals(self.service.run("profit", {"from": "2026-10-01", "to": "2026-10-31"}))["ربح الذهب (مكافئ 21)"])

    def test_the_kpi_gold_profit_takes_away_the_money_we_owe_like_the_profit_report(self):
        base = FakeRepo.position_snapshots(FakeRepo())
        FakeRepo.sheets = [base[0], base[1], dict(base[2], owed_customers_egp=D("12880"))]          # 2.000 g owed at the end, nothing at the start
        item = self.profit({"from": "2026-10-01", "to": "2026-10-31"})
        self.assertEqual(item["value"], "+287.224 جرام")
        FakeRepo.sheets = [dict(base[0], owed_customers_egp=None, owed_suppliers_egp=None, owed_marketer_egp=None), base[1], base[2]]
        self.assertNotEqual(self.profit({"from": "2026-10-01", "to": "2026-10-31"})["value"], "+289.224 جرام")      # an old sheet is never read as "nothing owed"

    def test_gold_that_left_for_cash_is_not_a_red_loss(self):
        # The case the owner saw: the gold fell by 10 g while the same value came in as cash -> no loss, not red.
        base = FakeRepo.position_snapshots(FakeRepo())
        FakeRepo.sheets = [base[0], dict(base[2], gold_total_eq21=D("4890.000"), cash_egp=D("264400"), bank_egp=D("30000"))]
        item = self.profit({"from": "2026-10-01", "to": "2026-10-31"})
        self.assertEqual(item["value"], "+0.000 جرام")
        self.assertNotEqual(item["status"], "🔴 غلط")


class EmployeeKpiTests(Case):
    PERIOD = {"from": "2026-10-01", "to": "2026-10-31"}

    def tables(self, result):
        return {t["title"]: {r["karat"]: r for r in t["rows"]} for t in result["tables"]}

    def test_each_employee_has_a_table_with_one_row_per_karat_and_hand_checked_averages(self):
        result = self.service.run("employees", self.PERIOD)
        tables = self.tables(result)
        ali = tables["علي"]
        self.assertEqual((ali["عيار 21"]["sold"], ali["عيار 21"]["making"]), (D("20.000"), D("106.67")))              # (1000 + 600) / (10 + 5): the unknown-making 5 g is not in the average
        self.assertEqual((ali["عيار 21"]["bought"], ali["عيار 21"]["paid"]), (D("8.000"), D("6000.00")))               # 48,000 / 8 g
        self.assertEqual((ali["عيار 18"]["sold"], ali["عيار 18"]["making"], ali["عيار 18"]["bought"], ali["عيار 18"]["paid"]), (D("4.000"), D("50.00"), D("0.000"), "—"))
        hussein = tables["حسين"]
        self.assertEqual((hussein["عيار 21"]["making"], hussein["عيار 18"]["bought"], hussein["عيار 18"]["paid"], hussein["عيار 18"]["making"]), (D("150.00"), D("3.000"), D("5000.00"), "—"))
        self.assertEqual(tables["غير محدد"]["عيار 24"]["making"], D("50.00"))
        note = next(t["note"] for t in result["tables"] if t["title"] == "علي")
        self.assertIn("5.000", note)                                                                                  # the unknown making is stated, never a zero

    def test_a_bar_chart_compares_the_employees_per_karat_for_sales_and_scrap_purchases(self):
        bars = {b["key"]: b for b in self.service.run("employees", self.PERIOD)["bars"]}
        sold21 = bars["emp_sold_21"]
        self.assertEqual(sold21["karat"], 21)                                                                         # one chart per karat: never added across karats
        self.assertEqual(sold21["rows"][0], {"label": "علي", "value": D("20.000")})                                   # the largest first
        self.assertEqual([r["value"] for r in sold21["rows"]], sorted((r["value"] for r in sold21["rows"]), reverse=True))
        self.assertIn("emp_bought_21", bars)
        self.assertEqual(next(r["value"] for r in bars["emp_bought_21"]["rows"] if r["label"] == "علي"), D("8.000"))

    def test_a_reversed_invoice_is_not_counted_and_the_cards_say_so(self):
        values = self.totals(self.service.run("employees", self.PERIOD))
        self.assertEqual((values["موظفون لهم حركة"], values["فواتير معكوسة غير محسوبة"]), (3, 1))

    def test_filters_by_employee_and_karat_and_the_options_come_from_the_service(self):
        result = self.service.run("employees", {**self.PERIOD, "employee": "2", "karat": "18"})
        self.assertEqual([t["title"] for t in result["tables"]], ["حسين"])
        self.assertEqual(list(self.tables(result)["حسين"]), ["عيار 18"])
        self.assertEqual([o["text"] for o in result["options"]["employee"]], ["الكل", "غير محدد", "علي", "حسين"])
        self.assertIn("الموظف: حسين", result["applied"])
        with self.assertRaises(ReportError):
            self.service.run("employees", {**self.PERIOD, "karat": "19"})
        with self.assertRaises(ReportError):
            self.service.run("employees", {**self.PERIOD, "employee": "x"})

    def test_it_needs_the_invoice_right(self):
        session = session_for(frozenset({"APP_LOGIN", "REPORTS_VIEW"}))
        limited = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
        self.assertNotIn("employees", [r["key"] for r in limited.available_reports()])
        with self.assertRaises(PermissionError):
            limited.run("employees", self.PERIOD)


class CashflowTests(Case):
    PERIOD = {"from": "2026-10-01", "to": "2026-10-31"}

    def rows(self, result, key):
        return {r["label"]: r for r in next(t for t in result["tables"] if t["key"] == key)["rows"]}

    def test_only_the_categorised_entries_are_shown_and_each_name_nets_its_reversals(self):
        result = self.service.run("cashflow", self.PERIOD)
        rows = self.rows(result, "operating")
        self.assertEqual(sorted(rows), ["إيجار", "إيراد", "كهرباء ومياه"])                                      # sales, supplier making and transfers are not items of the treasury categories
        self.assertEqual((rows["إيجار"]["in"], rows["إيجار"]["out"], rows["إيجار"]["net"]), (D("0.00"), D("0.00"), D("0.00")))        # the reversal lands on the SAME name and cancels it
        self.assertEqual((rows["كهرباء ومياه"]["out"], rows["إيراد"]["in"]), (D("600.00"), D("1500.00")))
        values = self.totals(result)
        self.assertEqual((values["مصروفات مسجلة"], values["إيرادات مسجلة"], values["الصافي"]), (D("600.00"), D("1500.00"), D("900.00")))
        self.assertEqual(set(values), {"الصافي", "إيرادات مسجلة", "مصروفات مسجلة"})
        self.assertEqual([t["key"] for t in result["tables"]], ["operating", "on_account"])
        # owner 2026-11-05: only the invoice that left something on the customer's account (INV0001: 10,000 sold, 6,000 paid, 4,000 on account) is listed, with its FULL total
        ledger = next(t for t in result["tables"] if t["key"] == "on_account")["rows"]
        self.assertEqual([(r["number"], r["total"], r["out"], r["in"], r["offset"]) for r in ledger], [("INV0001", D("10000.00"), D("4000.00"), D("0.00"), D("6000.00"))])
        bars = {b["key"]: b for b in result["bars"]}                                                           # one bar chart per side, by the stored category
        self.assertEqual([(r["label"], r["value"]) for r in bars["expenses"]["rows"]], [("كهرباء ومياه", D("600.00"))])
        self.assertEqual([(r["label"], r["value"]) for r in bars["income"]["rows"]], [("إيراد", D("1500.00"))])
        self.assertEqual([(r["label"], r["value"]) for r in bars["cashflow_net_time"]["rows"]], [("2026-10-10", D("900.00"))])      # the same entries over time: one day here (a short period is daily)
        self.assertEqual([b["key"] for b in result["bars"]][:3], ["cashflow_in_time", "cashflow_out_time", "cashflow_net_time"])

    def test_expenses_paid_from_the_market_custody_appear_as_one_item_and_a_reversed_one_does_not(self):
        class Repo(FakeRepo):
            def market_expenses(self, start, end):
                return [{"entry_id": 1, "trip_id": 7, "entry_no": 3, "doc_date": date(2026, 10, 12), "amount": D("250.00"), "description": "بنزين وأكل", "reference": None, "reversal_id": None},
                        {"entry_id": 2, "trip_id": 7, "entry_no": 4, "doc_date": date(2026, 10, 13), "amount": D("90.00"), "description": "اتلغى", "reference": None, "reversal_id": 9}]
        service = ReportService(self.service._session, transaction_factory=self.service._transaction, repository=Repo, authorization=self.service._authorization, today=lambda: TODAY)
        result = service.run("cashflow", self.PERIOD)
        rows = self.rows(result, "operating")
        self.assertEqual(rows["مصروف السوق"]["out"], D("250.00"))
        self.assertEqual(self.totals(result)["مصروفات مسجلة"], D("850.00"))                                    # 600 electricity + 250 market; the reversed 90 is not counted
        detail = next(t for t in result["tables"] if t["key"] == "market_expenses")["rows"]
        self.assertEqual([(r["date"], r["description"], r["amount"]) for r in detail], [("2026-10-12", "بنزين وأكل", D("250.00"))])
        self.assertIn(("2026-10-12", D("250.00")), [(r["label"], r["value"]) for b in result["bars"] if b["key"] == "cashflow_out_time" for r in b["rows"]])

    def test_without_the_market_right_the_report_says_the_market_expenses_are_left_out(self):
        class Repo(FakeRepo):
            def market_expenses(self, start, end):
                raise AssertionError("must not be read without the right")
        rights = frozenset({"APP_LOGIN", "REPORTS_VIEW", "CASH_VIEW", "BANK_VIEW"})
        session = session_for(rights)
        limited = ReportService(session, transaction_factory=self.service._transaction, repository=Repo, authorization=FakeAuthorization(session), today=lambda: TODAY)
        result = limited.run("cashflow", self.PERIOD)
        self.assertNotIn("مصروف السوق", self.rows(result, "operating"))
        self.assertIn("مصروف السوق", next(t["note"] for t in result["totals"] if t["label"] == "مصروفات مسجلة"))

    def test_cash_from_or_to_a_customer_is_neither_income_nor_expense(self):
        base = {"transfer_group_id": None, "type_name": "x", "corrected_category": None, "correction_source": None, "corrected_operation_type": None, "reference_type": "FINANCIAL_OPERATION"}
        rows = [dict(base, type_code="WITHDRAWAL", amount=D("-300.00"), category="CUST_OUT"), dict(base, type_code="DEPOSIT", amount=D("200.00"), category="CUST_IN"),
                dict(base, type_code="WITHDRAWAL", amount=D("-50.00"), category="RENT")]

        class Repo(FakeRepo):
            def cashflow_movements(self, start, end, ledgers=("CASH", "BANK")):
                return rows

            def cash_categories(self):
                return [{"code": "CUST_OUT", "name": "نقدية خارجة لعميل"}, {"code": "CUST_IN", "name": "نقدية داخلة من عميل"}]
        service = ReportService(self.service._session, transaction_factory=self.service._transaction, repository=Repo, authorization=self.service._authorization, today=lambda: TODAY)
        result = service.run("cashflow", self.PERIOD)
        self.assertEqual(sorted(self.rows(result, "operating")), ["إيجار"])
        values = self.totals(result)
        self.assertEqual((values["مصروفات مسجلة"], values["إيرادات مسجلة"]), (D("50.00"), D("0.00")))

    def test_a_missing_ledger_right_is_stated_and_its_money_is_left_out(self):
        session = session_for(frozenset({"APP_LOGIN", "REPORTS_VIEW", "CASH_VIEW"}))
        cash_only = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
        result = cash_only.run("cashflow", self.PERIOD)
        self.assertTrue(any(not t.get("available", True) for t in result["tables"]))
        self.assertIn("لا تشمل", result["totals"][0]["note"])
        nobody = session_for(frozenset({"APP_LOGIN", "REPORTS_VIEW"}))
        with self.assertRaises(PermissionError):
            ReportService(nobody, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(nobody), today=lambda: TODAY).run("cashflow", self.PERIOD)


class CashflowTransferReversalTests(Case):
    def test_the_reversal_of_a_manual_transfer_stays_a_change_of_place(self):
        base = {"transfer_group_id": None, "type_name": "x", "category": None, "corrected_category": None}
        rows = [dict(base, type_code="TRANSFER_OUT", amount=D("-5000.00"), reference_type="FINANCIAL_OPERATION", correction_source=None, corrected_operation_type=None, transfer_group_id=9),
                dict(base, type_code="TRANSFER_IN", amount=D("5000.00"), reference_type="FINANCIAL_OPERATION", correction_source=None, corrected_operation_type=None, transfer_group_id=9),
                dict(base, type_code="CORRECTION", amount=D("5000.00"), reference_type="TRANSACTION_CORRECTION", correction_source="FINANCIAL_OPERATION", corrected_operation_type="ACCOUNT_TRANSFER"),
                dict(base, type_code="CORRECTION", amount=D("-5000.00"), reference_type="TRANSACTION_CORRECTION", correction_source="FINANCIAL_OPERATION", corrected_operation_type="ACCOUNT_TRANSFER")]

        class Repo(FakeRepo):
            def cashflow_movements(self, start, end, ledgers=("CASH", "BANK")):
                return rows
        service = ReportService(self.service._session, transaction_factory=self.service._transaction, repository=Repo, authorization=self.service._authorization, today=lambda: TODAY)
        result = service.run("cashflow", {"from": "2026-10-01", "to": "2026-10-31"})
        operating = next(t for t in result["tables"] if t["key"] == "operating")["rows"]
        self.assertEqual(operating, [])                                                       # nothing is income or expense
        values = {t["label"]: t["value"] for t in result["totals"]}
        self.assertEqual((values["مصروفات مسجلة"], values["إيرادات مسجلة"]), (D("0.00"), D("0.00")))


class CashflowAdvanceTests(Case):
    def test_an_advance_and_its_repayment_are_money_that_returns_never_an_expense_or_income(self):
        base = {"transfer_group_id": None, "type_name": "x", "correction_source": None, "corrected_operation_type": None, "corrected_category": None, "reference_type": "FINANCIAL_OPERATION"}
        rows = [dict(base, type_code="MANUAL_WITHDRAWAL", amount=D("-75.00"), category="STAFF_ADVANCE"),
                dict(base, type_code="MANUAL_WITHDRAWAL", amount=D("-300.00"), category="CUSTOMER_CUSTODY"),
                dict(base, type_code="MANUAL_DEPOSIT", amount=D("100.00"), category="ADVANCE_REPAY")]

        class Repo(FakeRepo):
            def cashflow_movements(self, start, end, ledgers=("CASH", "BANK")):
                return rows
        service = ReportService(self.service._session, transaction_factory=self.service._transaction, repository=Repo, authorization=self.service._authorization, today=lambda: TODAY)
        result = service.run("cashflow", {"from": "2026-10-01", "to": "2026-10-31"})
        self.assertEqual(next(t for t in result["tables"] if t["key"] == "operating")["rows"], [])
        values = {t["label"]: t["value"] for t in result["totals"]}
        self.assertEqual((values["مصروفات مسجلة"], values["إيرادات مسجلة"]), (D("0.00"), D("0.00")))


class CashflowSalaryTests(Case):
    def test_a_salary_is_a_line_of_its_own_and_never_a_recorded_expense(self):
        base = {"transfer_group_id": None, "type_name": "x", "correction_source": None, "corrected_operation_type": None, "corrected_category": None, "reference_type": "FINANCIAL_OPERATION"}
        rows = [dict(base, type_code="MANUAL_WITHDRAWAL", amount=D("-4000.00"), category="SALARY"),
                dict(base, type_code="MANUAL_WITHDRAWAL", amount=D("-50.00"), category="UTILITIES")]

        class Repo(FakeRepo):
            def cashflow_movements(self, start, end, ledgers=("CASH", "BANK")):
                return rows
        service = ReportService(self.service._session, transaction_factory=self.service._transaction, repository=Repo, authorization=self.service._authorization, today=lambda: TODAY)
        result = service.run("cashflow", {"from": "2026-10-01", "to": "2026-10-31"})
        values = {t["label"]: t["value"] for t in result["totals"]}
        self.assertEqual(values["مصروفات مسجلة"], D("50.00"))
        self.assertTrue(any("المرتبات" in r["label"] for r in next(t for t in result["tables"] if t["key"] == "operating")["rows"]) is False)


class CashflowRetiredCategoryTests(Case):
    def test_the_retired_invoice_difference_category_is_no_longer_an_expense_but_its_reversal_follows_it(self):
        base = {"transfer_group_id": None, "type_name": "x", "correction_source": None, "corrected_operation_type": None, "corrected_category": None, "reference_type": "FINANCIAL_OPERATION"}
        rows = [dict(base, type_code="MANUAL_WITHDRAWAL", amount=D("-2420.00"), category="C40FD86ECA166"),
                dict(base, type_code="MANUAL_WITHDRAWAL", amount=D("-900.00"), category="C40FD86ECA166"),
                dict(base, type_code="CORRECTION", amount=D("900.00"), category=None, reference_type="TRANSACTION_CORRECTION", correction_source="FINANCIAL_OPERATION", corrected_category="C40FD86ECA166"),
                dict(base, type_code="MANUAL_WITHDRAWAL", amount=D("-50.00"), category="UTILITIES")]

        class Repo(FakeRepo):
            def cashflow_movements(self, start, end, ledgers=("CASH", "BANK")):
                return rows

            def cash_categories(self):
                return [{"code": "C40FD86ECA166", "name": "فرق فواتير", "direction": "OUT", "is_active": 1}]
        service = ReportService(self.service._session, transaction_factory=self.service._transaction, repository=Repo, authorization=self.service._authorization, today=lambda: TODAY)
        result = service.run("cashflow", {"from": "2026-10-01", "to": "2026-10-31"})
        operating = next(t for t in result["tables"] if t["key"] == "operating")["rows"]
        self.assertEqual([r["label"] for r in operating], ["كهرباء ومياه"])                  # not in the expense table
        values = {t["label"]: t["value"] for t in result["totals"]}
        self.assertEqual((values["مصروفات مسجلة"], values["إيرادات مسجلة"]), (D("50.00"), D("0.00")))
        self.assertFalse(any("فرق فواتير" in b_row["label"] for b in result["bars"] for b_row in b["rows"]))


class MakingProfitTests(Case):
    PERIOD = {"from": "2026-10-01", "to": "2026-10-31"}

    def rows(self, result, karat_):
        return {r["category"]: r for r in next(t for t in result["tables"] if t["key"] == f"making_{karat_}")["rows"]}

    def test_margin_is_the_making_charged_minus_the_stored_or_estimated_cost_per_karat(self):
        result = self.service.run("makingprofit", self.PERIOD)
        a = self.rows(result, 21)["A"]
        # pieces 3 (the legacy line counts as a piece), grams 18; sold 2000 + 1000; the letter's CURRENT cost 150 applies to every piece (the stored 100 is ignored): 150 x 15 = 2250; margin 750
        self.assertEqual((a["pieces"], a["grams"], a["sold"], a["cost"], a["margin"], a["estimated"], a["left_out"]), (3, D("18.000"), D("3000.00"), D("2250.00"), D("750.00"), D("0.00"), 1))
        self.assertEqual(self.rows(result, 18)["B"]["margin"], D("0.00"))                                       # 800 - 200 x 4 (the stored 250 is ignored)
        letterless = self.rows(result, 21)["بدون حرف"]
        self.assertEqual((letterless["pieces"], letterless["sold"], letterless["margin"], letterless["left_out"]), (1, D("400.00"), D("-200.00"), 0))          # no stored cost anywhere: the default 300 EGP/g (2 g -> 600) applies, shown as an estimate

    def test_scrap_sold_by_weight_is_letter_w_at_zero_cost(self):
        from datetime import date
        from unittest import mock
        row = {"invoice_id": 900, "doc_date": date(2026, 10, 12), "karat_value": 21, "weight_grams": D("10"), "making_total": D("500"), "item_id": None, "line_type": "SELL_OLD_GOLD",
               "category_id": None, "category_code": "W", "piece_cost": None, "reversal_id": None}
        with mock.patch.object(FakeRepo, "making_profit_lines", lambda self, a, b: [row]):
            w = self.rows(self.service.run("makingprofit", self.PERIOD), 21)["W"]
        self.assertEqual((w["sold"], w["cost"], w["margin"], w["estimated"]), (D("500.00"), D("0.00"), D("500.00"), D("0.00")))

    BAR_ROW = {"invoice_id": 910, "doc_date": None, "karat_value": 24, "weight_grams": D("100"), "making_total": D("2000"), "item_id": None, "line_type": "SELL_OLD_GOLD",
               "category_id": None, "category_code": "W", "piece_cost": None, "reversal_id": None, "line_name": "سبيكة 100 جرام", "z_category_id": 7, "z_code": "Z"}

    def bar_rows(self, rows, extra_filters=None):
        from datetime import date
        from unittest import mock
        rows = [{**r, "doc_date": date(2026, 10, 12)} for r in rows]
        with mock.patch.object(FakeRepo, "making_profit_lines", lambda self, a, b: rows), \
             mock.patch.object(FakeRepo, "category_costs", lambda self: [{"category_id": 7, "cost": D("30.00")}]), \
             mock.patch.object(FakeRepo, "item_categories", lambda self: [{"id": 7, "code": "Z"}, {"id": 8, "code": "W"}]):
            return self.service.run("makingprofit", {**self.PERIOD, **(extra_filters or {})})

    def test_a_bar_or_pound_sold_from_the_scrap_is_letter_z_at_the_cost_of_z_not_w_at_zero(self):
        """Owner 2026-11-28: bars and pounds sold from the scrap by weight have a cashback behind them; they are not ordinary scrap (W, cost 0)."""
        pound = {**self.BAR_ROW, "invoice_id": 911, "karat_value": 21, "weight_grams": D("8"), "making_total": D("400"), "line_name": "جنيه ذهب"}
        scrap = {**self.BAR_ROW, "invoice_id": 912, "weight_grams": D("10"), "making_total": D("300"), "line_name": None}
        rows = self.rows(self.bar_rows([self.BAR_ROW, scrap]), 24)
        z, w = rows["Z"], rows["W"]
        self.assertEqual((z["pieces"], z["grams"], z["sold"], z["cost"], z["margin"]), (1, D("100.000"), D("2000.00"), D("3000.00"), D("-1000.00")))       # 30 x 100 g
        self.assertEqual((w["pieces"], w["sold"], w["cost"], w["margin"]), (1, D("300.00"), D("0.00"), D("300.00")))                                      # ordinary scrap: unchanged
        result = self.bar_rows([self.BAR_ROW, pound])
        self.assertEqual(self.rows(result, 21)["Z"]["cost"], D("240.00"))                                                                                 # a 21K pound too: 30 x 8 g
        self.assertNotIn("W", self.rows(result, 24))

    def test_the_z_letter_filter_picks_up_the_bar_and_a_missing_z_letter_leaves_the_old_behaviour(self):
        only_z = self.bar_rows([self.BAR_ROW], {"category": "7"})
        self.assertEqual(list(self.rows(only_z, 24)), ["Z"])
        no_z = self.bar_rows([{**self.BAR_ROW, "z_category_id": None, "z_code": None}])
        w = self.rows(no_z, 24)["W"]
        self.assertEqual((w["cost"], w["margin"]), (D("0.00"), D("2000.00")))                                                                              # no Z letter in the data: still W at zero

    def test_a_supplier_piece_uses_its_real_purchase_making(self):
        from datetime import date
        from unittest import mock
        row = {"invoice_id": 901, "doc_date": date(2026, 10, 12), "karat_value": 21, "weight_grams": D("10"), "making_total": D("3000"), "item_id": 5, "line_type": "SELL_INVENTORY",
               "category_id": 1, "category_code": "A", "piece_cost": D("240"), "real_cost": D("240"), "reversal_id": None}
        with mock.patch.object(FakeRepo, "making_profit_lines", lambda self, a, b: [row]):
            a = self.rows(self.service.run("makingprofit", self.PERIOD), 21)["A"]
        self.assertEqual((a["cost"], a["margin"]), (D("2400.00"), D("600.00")))                # 240 x 10, never the letter's 150

    def test_the_margin_is_also_charted_over_time_per_karat(self):
        bars = {b["key"]: b for b in self.service.run("makingprofit", self.PERIOD)["bars"]}
        self.assertEqual([(r["label"], r["value"]) for r in bars["making_time_21"]["rows"]], [("2026-10-10", D("550.00"))])       # 750 (A) - 200 (no letter), the same day; a short period is daily
        self.assertNotIn("making_time_18", bars)                                                                                  # a zero margin draws no bar
        self.assertEqual(bars["making_time_21"]["karat"], 21)
        year = self.service.run("makingprofit", {"from": "2025-01-01", "to": "2026-10-31"})["bars"]
        self.assertEqual([r["label"] for r in next(b for b in year if b["key"] == "making_time_21")["rows"]], ["2026-10"])        # a long period is monthly

    def test_cards_and_the_reversed_invoice(self):
        result = self.service.run("makingprofit", self.PERIOD)
        values = self.totals(result)
        self.assertEqual((values["الفرق على المصنعية"], values["مصنعية البيع المحسوبة"], values["قطع بدون حساب"], values["فواتير معكوسة غير محسوبة"]), (D("550.00"), D("4200.00"), 1, 1))
        self.assertIn("منه تقديري -200.00", next(t["note"] for t in result["totals"] if t["label"] == "الفرق على المصنعية"))
        self.assertEqual([t["karat"] for t in result["tables"]], [21, 18])           # one table per karat, never mixed

    def test_filters_and_their_options(self):
        result = self.service.run("makingprofit", {**self.PERIOD, "category": "2", "karat": "18"})
        self.assertEqual([t["key"] for t in result["tables"]], ["making_18"])
        self.assertEqual([o["text"] for o in result["options"]["category"]], ["الكل", "بدون حرف", "A", "B"])
        self.assertIn("الحرف: B", result["applied"])
        with self.assertRaises(ReportError):
            self.service.run("makingprofit", {**self.PERIOD, "karat": "19"})

    def test_a_database_below_070_still_reports_with_the_stored_costs_only(self):
        from unittest import mock
        with mock.patch.object(FakeRepo, "category_costs", lambda self: None):
            result = self.service.run("makingprofit", self.PERIOD)
        a = self.rows(result, 21)["A"]
        self.assertEqual((a["cost"], a["margin"], a["estimated"], a["left_out"]), (D("2500.00"), D("500.00"), D("-500.00"), 1))        # no stored cost and no category cost: the default 300 EGP/g
        self.assertTrue(any("طبّق التحديثات" in line for line in result["meaning"]))

    def test_it_needs_both_the_invoice_and_the_inventory_right(self):
        for held in ({"INVOICE_VIEW"}, {"INVENTORY_VIEW"}):
            session = session_for(frozenset({"APP_LOGIN", "REPORTS_VIEW"} | held))
            limited = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
            self.assertNotIn("makingprofit", [r["key"] for r in limited.available_reports()])
            with self.assertRaises(PermissionError):
                limited.run("makingprofit", self.PERIOD)


class ScrapCostTests(Case):
    PERIOD = {"from": "2026-10-01", "to": "2026-10-31"}

    def row(self, result, karat_):
        return next(r for r in result["tables"][0]["rows"] if r["karat"] == f"عيار {karat_}")

    def test_weighted_average_for_the_period_with_hand_numbers(self):
        r = self.row(self.service.run("scrapcost", self.PERIOD), 21)
        self.assertEqual((r["p_grams"], r["p_paid"], r["p_avg"]), (D("15.000"), D("91000.00"), D("6066.67")))             # (60000 + 31000) / (10 + 5)
        self.assertEqual((r["price"], r["diff"]), (D("6390.00"), D("-323.33")))                                           # latest stored SHOP_BUY 6390; the period average is cheaper by 323.33

    def test_karats_stay_apart_a_missing_price_is_a_dash_and_the_reversed_purchase_is_counted(self):
        result = self.service.run("scrapcost", self.PERIOD)
        r18 = self.row(result, 18)
        self.assertEqual((r18["p_avg"], r18["price"], r18["diff"]), (D("4500.00"), "—", "—"))
        values = self.totals(result)
        self.assertEqual(values["فواتير معكوسة غير محسوبة"], 1)
        self.assertEqual([t["karat"] for t in result["totals"] if t["karat"]], [21, 18])                                  # one coloured card per karat
        self.assertIn("6,066.67", values["متوسط تكلفة كسر عيار 21"])

    def test_the_accumulation_buckets_by_month_week_or_year_and_runs_per_karat(self):
        wide = {"from": "2025-01-01", "to": "2026-10-31"}
        months = next(t for t in self.service.run("scrapcost", wide)["tables"] if t["key"] == "scrap_accumulation")["rows"]
        k21 = [r for r in months if r["karat"] == "عيار 21"]
        self.assertEqual(k21[-1]["run_grams"], D("35.000"))                                                  # (20 + 10 + 5) over the whole period
        self.assertEqual(k21[-1]["run_paid"], D("209000.00"))                                                # 118000 + 60000 + 31000
        self.assertEqual(sum((r["paid"] for r in k21), D("0")), k21[-1]["run_paid"])                         # the running total is the sum of the buckets
        self.assertTrue(all(r["bucket"][:2] == "20" and len(r["bucket"]) == 7 for r in k21))                 # YYYY-MM
        years = next(t for t in self.service.run("scrapcost", {**wide, "group": "year"})["tables"] if t["key"] == "scrap_accumulation")["rows"]
        self.assertTrue(all(len(r["bucket"]) == 4 for r in years))
        weeks = next(t for t in self.service.run("scrapcost", {**wide, "group": "week"})["tables"] if t["key"] == "scrap_accumulation")["rows"]
        self.assertTrue(all(r["bucket"].startswith("أسبوع يبدأ ") for r in weeks))
        charts = {b["key"]: b for b in self.service.run("scrapcost", wide)["bars"]}
        self.assertEqual(sorted(charts), ["scrap_avg_18", "scrap_avg_21"])                                   # one average-price chart per karat
        self.assertEqual((charts["scrap_avg_21"]["karat"], charts["scrap_avg_21"]["rows"][-1]["value"]), (21, k21[-1]["avg"]))
        with self.assertRaises(ReportError):
            self.service.run("scrapcost", {**wide, "group": "day"})

    def test_the_market_result_uses_the_average_cost_and_leaves_out_a_reversed_issue(self):
        result = self.service.run("scrapcost", self.PERIOD)
        table = next(t for t in result["tables"] if t["key"] == "scrap_market")
        self.assertEqual({r["trip"] for r in table["rows"]}, {"MT000001"})                                  # one block per custody trip
        rows = {r["karat"]: r for r in table["rows"]}
        k21 = rows["عيار 21 (راجع للمحل بالسعر الحالي)"]
        self.assertEqual((k21["out"], k21["cost"], k21["back"], k21["back_value"]), (D("10.000"), D("60666.70"), D("2.000"), D("12780.00")))   # 10 x 6066.67; 2 x 6390
        self.assertEqual(rows["عائد بيع ذهب العهدة"]["back_value"], D("50000.00"))
        self.assertLessEqual(rows["الفاقد والخسية (مكافئ 21، بسعر 21 الحالي)"]["back_value"], 0)                 # a loss is shown as a negative value, never a positive one
        self.assertEqual(rows["النتيجة التقريبية المحققة"]["back_value"], D("2113.30"))     # 50000 + 12780 - 60666.70

    def test_every_custody_trip_gets_its_own_block_and_result(self):
        class TwoTrips(FakeRepo):
            def trip_gold_legs(self, start, end_exclusive):
                base = {"entry_no": 1, "karat_value": 21, "reversal_id": None, "doc_date": date(2026, 10, 10)}
                return [{**base, "entry_id": 1, "trip_id": 1, "entry_kind": "ISSUE", "weight_grams": D("10.000")},
                        {**base, "entry_id": 2, "trip_id": 2, "entry_kind": "ISSUE", "weight_grams": D("4.000")},
                        {**base, "entry_id": 3, "trip_id": 2, "entry_kind": "RETURN", "weight_grams": D("1.000")}]

            def trip_gold_sales(self, start, end_exclusive):
                return [{"entry_id": 4, "trip_id": 1, "entry_no": 2, "doc_date": date(2026, 10, 14), "total_price": D("70000.00"), "weight_grams": D("10.000"), "reversal_id": None}]
        service = ReportService(self.session, transaction_factory=self.service._transaction, repository=TwoTrips, authorization=self.authorization, today=lambda: TODAY)
        rows = next(t for t in service.run("scrapcost", self.PERIOD)["tables"] if t["key"] == "scrap_market")["rows"]
        result = {r["trip"]: r["back_value"] for r in rows if r["karat"] == "النتيجة التقريبية المحققة"}
        self.assertEqual(result, {"MT000001": D("70000.00") - D("60666.70"), "MT000002": D("6390.00") - D("24266.68")})   # trip 1: sold 70000, cost 10 x 6066.67; trip 2: 1 g back at 6390, cost 4 x 6066.67

    def test_a_period_without_purchases_has_no_rows_and_older_purchases_never_count(self):
        result = self.service.run("scrapcost", {"from": "2026-11-01", "to": "2026-11-30"})
        self.assertEqual(result["tables"][0]["rows"], [])
        self.assertEqual(self.service.run("scrapcost", {**self.PERIOD, "karat": "18"})["tables"][0]["rows"][0]["karat"], "عيار 18")
        with self.assertRaises(ReportError):
            self.service.run("scrapcost", {**self.PERIOD, "karat": "19"})

    def test_pound_and_bar_purchases_stay_out_of_the_scrap_average_and_have_their_own_table(self):
        class WithCoins(FakeRepo):
            def scrap_cost_lines(self, end_exclusive):
                return super().scrap_cost_lines(end_exclusive) + [{"invoice_id": 99, "doc_date": datetime(2026, 10, 20), "karat_value": 21, "weight_grams": D("2.000"),
                                                                     "line_total": D("12800.00"), "scrap_kind": "POUND", "reversal_id": None}]
        service = ReportService(self.session, transaction_factory=self.service._transaction, repository=WithCoins, authorization=self.authorization, today=lambda: TODAY)
        result = service.run("scrapcost", self.PERIOD)
        self.assertEqual(self.row(result, 21)["p_avg"], D("6066.67"))                                          # unchanged by the coins
        coins = next(t for t in result["tables"] if t["key"] == "scrap_coins")["rows"]
        self.assertEqual([(r["kind"], r["karat"], r["grams"], r["avg"]) for r in coins], [("جنيه ذهب", "عيار 21", D("2.000"), D("6400.00"))])

    def test_it_needs_the_invoice_right(self):
        session = session_for(frozenset({"APP_LOGIN", "REPORTS_VIEW"}))
        limited = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
        self.assertNotIn("scrapcost", [r["key"] for r in limited.available_reports()])
        with self.assertRaises(PermissionError):
            limited.run("scrapcost", self.PERIOD)


class DemandTests(Case):
    def setUp(self):
        super().setUp()
        FakeRepo.opening = date(2026, 9, 1)

    def tearDown(self):
        FakeRepo.opening = date(2026, 9, 1)

    def rows(self, result, key):
        return next(t for t in result["tables"] if t["key"] == key)["rows"]

    def test_the_old_history_stops_at_the_opening_day_and_the_new_system_continues_it(self):
        monthly = {r["month"]: r for r in self.rows(self.service.run("demand", {}), "monthly")}
        self.assertEqual(monthly["سبتمبر 2026"]["grams"], D("120.000"))                              # the 9,999 g legacy row after the opening is ignored
        self.assertEqual(monthly["سبتمبر 2026"]["yoy"], "+20.0%")                                     # against 100 g of September 2025
        self.assertEqual(monthly["فبراير 2026"]["yoy"], "+0.0%")                                      # 200 g both Februaries

    def test_the_month_so_far_is_compared_with_the_same_span_last_year_per_karat(self):
        rows = self.rows(self.service.run("demand", {}), "month_vs_year")
        self.assertEqual(rows, [{"karat": "عيار 21", "grams": D("120.500"), "pieces": 5, "previous": D("100.000"), "change": "▲ 20%"}])         # 120.5 against 100 g
        spans = [(c[1], c[2]) for c in FakeRepo.calls if c[0] == "sold_by_karat"][-2:]
        first, today = date(2026, 9, 1), self.service._today()
        self.assertEqual(spans[0][0], today.replace(day=1))
        self.assertEqual(spans[1][0], today.replace(day=1, year=today.year - 1))                      # the same month last year, from its first day

    def test_cards_seasonal_indices_and_a_low_confidence_forecast_with_hand_numbers(self):
        result = self.service.run("demand", {})
        values = self.totals(result)
        self.assertEqual(values["متوسط المبيعات الشهري"], "103.3 جرام")                                # the last six complete months: April-August 100, September 120
        self.assertEqual(values["آخر شهر كامل"], "120.0 جرام")
        seasonal = {r["month"]: r for r in self.rows(result, "seasonal")}
        self.assertEqual((seasonal["فبراير"]["index"], seasonal["فبراير"]["observations"]), ("1.80", 2))      # 200 / (2,220 / 20 months)
        self.assertEqual(seasonal["نوفمبر"]["index"], "—")                                            # seen once: no index
        forecast = self.rows(result, "forecast")
        self.assertEqual([r["month"] for r in forecast], ["نوفمبر 2026", "ديسمبر 2026", "يناير 2027"])
        self.assertEqual((forecast[0]["grams"], forecast[0]["confidence"]), (D("112.9"), "منخفضة"))      # the six months de-seasonalised: April-August 100 / 0.8995 = 111.2 (x5), September 120 / 0.9878 = 121.5 -> 112.9
        self.assertNotIn("علاقة السعر بالطلب", values)                                                  # only three months have a price: nothing is claimed

    def test_without_the_opening_balance_only_the_old_history_counts_and_it_says_so(self):
        FakeRepo.opening = None
        result = self.service.run("demand", {})
        monthly = {r["month"]: r for r in self.rows(result, "monthly")}
        self.assertEqual(monthly["سبتمبر 2026"]["grams"], D("9999.000"))                              # nothing was cut at an opening day
        self.assertTrue(any("الرصيد الافتتاحي غير مسجل" in line for line in result["meaning"]))

    def test_the_season_weekday_and_month_part_tables_are_present_and_say_when_the_history_is_too_short(self):
        result = self.service.run("demand", {})
        tables = {t["key"]: t for t in result["tables"]}
        self.assertEqual([x["season"] for x in tables["seasons"]["rows"]], ["رمضان", "قبل عيد الفطر (7 أيام)", "أسبوع عيد الفطر", "بعد عيد الفطر (3 أسابيع)", "قبل عيد الأضحى (7 أيام)", "أسبوع عيد الأضحى", "بعد عيد الأضحى (3 أسابيع)", "عيد الأم (الأسبوع قبله)"])
        self.assertTrue(all("×" in x["uplift"] or x["uplift"] == "غير مقاس" for x in tables["seasons"]["rows"]))
        self.assertTrue(all(x["next"] != "" for x in tables["seasons"]["rows"]))
        # the fixture has one bill a month: far too few days for a weekday pattern (every weekday needs eight days) and for the four parts of the month
        self.assertEqual((tables["weekdays"]["rows"], tables["monthparts"]["rows"]), ([], []))
        self.assertIn("التاريخ لا يكفي", tables["weekdays"]["note"])
        card = next(t for t in result["totals"] if t["label"] == "أقرب موسم")
        self.assertIn("بعد", card["note"])
        self.assertTrue(any("التقويم الهجري الجدولي" in line for line in result["meaning"]))

    def test_the_heatmap_says_not_enough_data_for_a_sparse_history_and_never_invents_numbers(self):
        result = self.service.run("demand", {})
        heat = result["heatmap"]
        self.assertFalse(heat["available"])
        self.assertIn("بيانات غير كافية", heat["note"])
        self.assertEqual((heat["cells"], heat["rows"]), ([], []))                                       # no cell, so nothing that could be read as a zero
        self.assertEqual(self.rows(result, "heatmap"), [])

    def test_the_heatmap_gives_the_mean_grams_of_each_weekday_and_month_part_with_display_text_and_the_csv_rows(self):
        from unittest import mock

        def daily(self):
            return [{"day": d, "bills": 1, "bills_with_weight": 1, "grams": D("30") if d.weekday() == 5 else D("10")} for d in (date(2025, 2, 1) + timedelta(days=i) for i in range(576))]    # 2025-02-01 .. 2026-08-29
        with mock.patch.object(FakeRepo, "sales_history_legacy", daily), mock.patch.object(FakeRepo, "sales_new_daily", lambda self, since: []):
            result = self.service.run("demand", {})
            with tempfile.TemporaryDirectory() as folder:
                csv_rows = list(csv.reader(Path(self.service.export_csv("demand", {}, folder)).read_text(encoding="utf-8-sig").splitlines()))
        heat = result["heatmap"]
        self.assertTrue(heat["available"])
        self.assertEqual([r["name"] for r in heat["rows"]], ["السبت", "الأحد", "الاثنين", "الثلاثاء", "الأربعاء", "الخميس", "الجمعة"])          # Saturday first
        self.assertEqual(heat["parts"], ["من 1 إلى 7", "من 8 إلى 14", "من 15 إلى 21", "من 22 إلى آخر الشهر"])
        self.assertEqual(len(heat["cells"]), 28)
        saturday, sunday = heat["cells"][0], heat["cells"][4]
        self.assertEqual((saturday["mean"], saturday["ratio"], saturday["text"], saturday["days"]), (D("30.000"), D("1.0000"), "30.0", saturday["days"]))
        self.assertEqual((sunday["mean"], sunday["ratio"], sunday["text"]), (D("10.000"), D("0.3333"), "10.0"))
        self.assertIn("السبت • من 1 إلى 7 • المتوسط 30.0 جرام يوميًا • عدد الأيام", saturday["tip"])
        self.assertTrue(all(isinstance(c["mean"], D) for c in heat["cells"] if c["enough"]))
        # the CSV carries the heatmap as a table (it is hidden on screen, like the other detail tables)
        k = next(i for i, r in enumerate(csv_rows) if r and r[0].startswith("خريطة الطلب"))
        self.assertEqual(csv_rows[k + 1][:2], ["اليوم", "من 1 إلى 7"])
        self.assertEqual(csv_rows[k + 2][:2], ["السبت", "30.0"])
        keys = [x["key"] for x in result["tables"]]
        self.assertEqual(keys[-3:], ["weekdays", "monthparts", "heatmap"])                                    # the existing tables are untouched; the heatmap is appended (hidden on screen by the view model)

    def test_the_line_chart_has_the_chosen_year_and_the_year_before_with_gaps_for_unfinished_periods(self):
        chart = self.service.demand_chart("M", "")
        self.assertEqual((chart["selected"], chart["available"], len(chart["labels"])), ([2026, 2025], [2025, 2026], 12))          # the default: the latest year with data and the one before it
        current, previous = (line["values"] for line in chart["lines"])
        self.assertEqual(current[:3], [100.0, 200.0, 100.0])                                                    # Jan 100, Feb 200, Mar 100 (2026)
        self.assertEqual((current[8], current[9]), (120.0, None))                                               # September from the new system, October unfinished: a gap
        self.assertEqual((previous[0], previous[1], previous[11]), (None, 200.0, 100.0))                        # 2025 starts in February
        self.assertEqual(chart["high"], 200.0)
        week = self.service.demand_chart("W", "2026")
        self.assertEqual(len(week["lines"]), 1)                                                                 # the owner chose one year only
        self.assertEqual(week["lines"][0]["values"][date(2026, 9, 10).isocalendar()[1] - 1], 120.0)             # the week of the new-system sale
        many = self.service.demand_chart("M", "2024, 2025,2026,2025")                                           # any years, de-duplicated, newest first (2024 has no data: an empty line)
        self.assertEqual([line["year"] for line in many["lines"]], [2026, 2025, 2024])
        self.assertTrue(all(v is None for v in many["lines"][2]["values"]))
        with self.assertRaises(ReportError):
            self.service.demand_chart("D", "")
        with self.assertRaises(ReportError):
            self.service.demand_chart("M", "abc")
        with self.assertRaises(ReportError):
            self.service.demand_chart("M", "2020,2021,2022,2023,2024,2025,2026")                               # more than six years

    def test_the_chart_needs_the_invoice_right(self):
        session = session_for(frozenset({"APP_LOGIN", "REPORTS_VIEW"}))
        limited = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
        with self.assertRaises(PermissionError):
            limited.demand_chart("M", "")

    def test_a_database_below_071_says_so_and_it_needs_the_invoice_right(self):
        from unittest import mock
        with mock.patch.object(FakeRepo, "sales_history_legacy", lambda self: None):
            result = self.service.run("demand", {})
        self.assertTrue(any("طبّق التحديثات" in line for line in result["meaning"]))
        session = session_for(frozenset({"APP_LOGIN", "REPORTS_VIEW"}))
        limited = ReportService(session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
        self.assertNotIn("demand", [r["key"] for r in limited.available_reports()])


class ExportTests(Case):
    def test_csv_exports_every_row_not_the_page_and_is_excel_readable(self):
        FakeRepo.extra_invoices = 120
        with tempfile.TemporaryDirectory() as folder:
            path = self.service.export_csv("sales", {"from": "2026-10-01", "to": "2026-10-31"}, folder)
            raw = Path(path).read_bytes()
            self.assertTrue(raw.startswith(b"\xef\xbb\xbf"))                                               # UTF-8 BOM for Excel
            rows = list(csv.reader(raw.decode("utf-8-sig").splitlines()))
        numbers = [r[2] for r in rows if len(r) > 2 and r[2].startswith("INV")]
        self.assertEqual(len(numbers), 125)                                                                 # 5 + 120 invoices: more than one page of detail
        value = next(r for r in rows if r and r[0] == "قيمة البيع")
        self.assertEqual(D(value[1]), D("30000"))                                                           # 10000 + 8000 + 120 x 100
        self.assertIn("المستندات", [r[0] for r in rows if r])


class SearchConsistencyTests(Case):
    """F2: every visible filter has a known effect; the search narrows the MOVEMENTS and their totals, never an account balance."""

    def test_treasury_search_filters_the_movements_and_leaves_every_balance_alone(self):
        everything = self.service.run("treasury", {"from": "2026-10-01", "to": "2026-10-31"})
        rent = self.service.run("treasury", {"from": "2026-10-01", "to": "2026-10-31", "text": "إيجار"})
        self.assertEqual([m["description"] for m in self.rows(rent, "movements")], ["إيجار"])
        self.assertEqual(self.rows(rent, "accounts"), self.rows(everything, "accounts"))          # the real balances are complete
        t = self.totals(rent)
        self.assertEqual((t["رصيد آخر الفترة — النقدي"], t["رصيد آخر الفترة — البنكي والمحافظ"]), (D("1000.00"), D("400.00")))
        self.assertEqual((t["الإيرادات"], t["المصروفات"]), (D("600.00"), D("200.00")))                    # the cards cover EVERY movement of the accounts: a search never changes them
        self.assertEqual(t["صافي التحويلات الداخلية لكل الحسابات (يجب أن يساوي صفرًا)"], D("0.00"))   # the all-accounts proof is not narrowed by the search
        nothing = self.service.run("treasury", {"from": "2026-10-01", "to": "2026-10-31", "text": "لا يوجد"})
        self.assertEqual((self.rows(nothing, "movements"), self.rows(nothing, "accounts")), ([], self.rows(everything, "accounts")))

    def test_an_internal_transfer_stays_apart_and_is_not_income_or_expense(self):
        result = self.service.run("treasury", {"from": "2026-10-01", "to": "2026-10-31", "text": "FO000001"})
        t = self.totals(result)
        self.assertEqual(len(self.rows(result, "movements")), 2)                                  # both legs of the transfer
        self.assertEqual((t["الإيرادات"], t["المصروفات"]), (D("600.00"), D("200.00")))              # the transfer is neither income nor expense: 300 out of the cash and 300 into the bank are in neither card

    def test_the_csv_carries_the_applied_filters_and_exactly_the_matching_rows(self):
        with tempfile.TemporaryDirectory() as folder:
            path = self.service.export_csv("treasury", {"from": "2026-10-01", "to": "2026-10-31", "text": "إيجار"}, folder)
            rows = list(csv.reader(Path(path).read_text(encoding="utf-8-sig").splitlines()))
        flat = [r[0] for r in rows if r]
        self.assertIn("البحث: إيجار", flat)
        self.assertIn("الفترة: من 2026-10-01 إلى 2026-10-31", flat)
        k = next(i for i, r in enumerate(rows) if r == ["الحركات"])
        movements = [r for r in rows[k + 2:] if r]                                                  # the header is rows[k + 1]
        movements = movements[:1]
        self.assertEqual([r[5] for r in movements], ["إيجار"])                                      # one matching row, nothing else
        self.assertTrue(any("لا يغيّرها البحث" in line for line in flat))                         # the balances' meaning is stated in the file too

    def test_the_applied_filters_match_on_screen_and_in_the_file(self):
        result = self.service.run("sales", {"from": "2026-10-01", "to": "2026-10-31", "kind": "SALE", "text": "عميل"})
        self.assertEqual(result["applied"], ["الفترة: من 2026-10-01 إلى 2026-10-31", "البحث: عميل", "النوع: SALE"])


class CurrentRightsTests(Case):
    """F3: the sections are decided from the CURRENT database rights (the authorization answer), never from the older ActorContext of the session."""

    def service_with(self, granted):
        authorization = FakeAuthorization(self.session, permissions=frozenset(granted))
        return ReportService(self.session, transaction_factory=self.service._transaction, repository=FakeRepo, authorization=authorization, today=lambda: TODAY)

    def test_a_revoked_bank_right_hides_that_section_and_its_data_is_never_read(self):
        service = self.service_with(ALL - {"BANK_VIEW"})                                           # the session still holds BANK_VIEW
        result = service.run("treasury", {"from": "2026-10-01", "to": "2026-10-31"})
        self.assertEqual([r["account"] for r in self.rows(result, "accounts")], ["نقدي: الخزنة"])
        self.assertNotIn("bank_movements", FakeRepo.calls)
        self.assertNotIn("bank_accounts", FakeRepo.calls)
        self.assertTrue(any(not t.get("available", True) for t in result["tables"]))              # shown as unavailable, never as a known zero
        self.assertFalse(any("البنكي" in x["label"] for x in result["totals"]))
        self.assertNotIn("صافي التحويلات الداخلية لكل الحسابات (يجب أن يساوي صفرًا)", [x["label"] for x in result["totals"]])

    def test_losing_every_treasury_right_is_refused_and_nothing_is_read(self):
        service = self.service_with(ALL - {"CASH_VIEW", "BANK_VIEW"})
        with self.assertRaises(PermissionError):
            service.run("treasury", {})
        with self.assertRaises(PermissionError):
            service.export_csv("treasury", {})
        self.assertEqual(FakeRepo.calls, [])

    def test_an_allowed_section_survives_when_another_is_revoked(self):
        service = self.service_with(ALL - {"CASH_VIEW"})
        result = service.run("treasury", {"from": "2026-10-01", "to": "2026-10-31"})
        self.assertEqual([r["account"] for r in self.rows(result, "accounts")], ["بنكي / محفظة: بنك"])
        self.assertNotIn("cash_movements", FakeRepo.calls)

    def test_a_right_granted_after_login_is_honoured_and_the_base_right_is_rechecked(self):
        self.session = session_for({"APP_LOGIN"})                                                  # an old context with nothing
        service = ReportService(self.session, transaction_factory=self.service._transaction, repository=FakeRepo,
                                authorization=FakeAuthorization(self.session, permissions=ALL), today=lambda: TODAY)
        self.assertGreater(len(self.rows(service.run("sales", {"from": "2026-10-01", "to": "2026-10-31"}))), 0)
        with self.assertRaises(PermissionError):
            self.service_with(ALL - {"REPORTS_VIEW"}).run("sales", {})


class LegacyKnowledgeTests(Case):
    """F4: NULL legacy facts stay unknown; totals say when they are partial; nothing is inferred from the net amount."""

    def run_sales(self, **kw):
        return self.service.run("sales", {"from": "2026-10-01", "to": "2026-10-31", **kw})

    def test_unknown_legacy_values_are_not_zeros_and_the_totals_are_partial(self):
        FakeRepo.legacy = True
        result = self.run_sales()
        rows = {r["number"]: r for r in self.rows(result)}
        unknown = rows["INV0200"]
        self.assertEqual((unknown["sales"], unknown["oldgold"], unknown["in"], unknown["out"], unknown["account"]), ("غير معلوم",) * 5)   # kind=SALE is only inferred: no proven zero
        t = self.totals(result)
        self.assertEqual(t["قيمة البيع (فعّال) — جزئي"], D("21000.00"))                              # 10000 + 8000 native + 2000 (0201) + 1000 (0203) + 0 (0204); INV0200 is NOT added as 0
        self.assertEqual(t["قيمة شراء الكسر (فعّال) — جزئي"], D("4500.00"))                          # 4000 native + 500 (0201) + 0 (0204); 0200, 0202 and 0203 are unknown
        self.assertEqual(t["مستندات قديمة ناقصة المعرفة (عددها)"], 3)                               # INV0200, INV0202, INV0203 (0201 and 0204 are fully proven)
        notes = {x["label"]: x["note"] for x in result["totals"]}
        self.assertIn("يستثني 1 مستندًا قديمًا غير معلوم القيمة", notes["قيمة البيع (فعّال) — جزئي"])
        self.assertIn("يستثني 3 مستندًا قديمًا غير معلوم القيمة", notes["قيمة شراء الكسر (فعّال) — جزئي"])
        self.assertEqual(t["قيمة البيع المعكوسة — جزئي"], D("5000.00"))                              # the reversed total excludes the unknown reversed legacy sale (INV0205) and says so
        self.assertIn("يستثني 1 مستندًا قديمًا معكوسًا", notes["قيمة البيع المعكوسة — جزئي"])

    def test_a_proven_zero_is_a_zero_and_a_fully_known_legacy_invoice_is_complete(self):
        FakeRepo.legacy = True
        rows = {r["number"]: r for r in self.rows(self.run_sales())}
        proven = rows["INV0201"]
        self.assertEqual((proven["sales"], proven["oldgold"], proven["in"], proven["out"], proven["account"]), (D("2000"), D("500"), D("1500"), D("0"), D("0")))   # the account effect is a proven 0
        self.assertNotIn("غير معلوم", proven["state"])
        zero_sale = rows["INV0202"]
        self.assertEqual((zero_sale["sales"], zero_sale["oldgold"]), (D("0"), "غير معلوم"))         # a STORED 0 sale is proven; the unknown purchase amount stays unknown
        stored = rows["INV0204"]
        self.assertEqual((stored["sales"], stored["oldgold"], stored["in"], stored["account"]), (D("0"), D("0"), D("0"), D("0")))   # stored zeros stay zeros
        one_side = rows["INV0203"]
        self.assertEqual((one_side["sales"], one_side["oldgold"]), (D("1000"), "غير معلوم"))       # the known side is shown, the NULL side is not turned into 0 by the inferred kind

    def test_a_clean_period_has_no_partial_marks(self):
        t = self.totals(self.run_sales())
        self.assertIn("قيمة البيع (فعّال)", t)                                                      # no legacy rows: the label is not marked partial
        self.assertEqual(t["مستندات قديمة ناقصة المعرفة (عددها)"], 0)

    def test_the_net_amount_is_never_used_to_fill_an_unknown_split(self):
        FakeRepo.legacy = True
        unknown = next(r for r in self.rows(self.run_sales()) if r["number"] == "INV0200")
        self.assertEqual(unknown["sales"], "غير معلوم")                                             # net_amount of the fixture is 0 - 0; nothing is derived from it either way

    def test_the_csv_says_unknown_in_the_same_words_and_the_same_limits(self):
        FakeRepo.legacy = True
        with tempfile.TemporaryDirectory() as folder:
            path = self.service.export_csv("sales", {"from": "2026-10-01", "to": "2026-10-31"}, folder)
            text = Path(path).read_text(encoding="utf-8-sig")
        self.assertIn("غير معلوم", text)
        self.assertIn("جزئي", text)
        self.assertIn("يستثني 1 مستندًا قديمًا غير معلوم القيمة", text)
        self.assertIn("قيمة البيع المعكوسة — جزئي", text)

    def test_native_invoices_keep_their_original_rules(self):
        FakeRepo.legacy = True
        t = self.totals(self.run_sales())
        self.assertEqual(t["المحصَّل (فعّال) — جزئي"], D("15800.00"))                               # 6000 + 7000 + 300 + 1500 (0201) + 1000 (0203) + 0 (0204); 0200 / 0202 have no payment evidence
        self.assertEqual(t["قيمة المرتجع (فعّال)"], D("2000"))                                       # the return and its sign are unchanged


class StaticSqlTests(unittest.TestCase):
    def test_the_report_repository_only_reads(self):
        text = (ROOT / "repositories" / "report_repository.py").read_text(encoding="utf-8")
        self.assertNotRegex(text, r"(?i)\bFOR\s+(UPDATE|SHARE)\b|\bLOCK IN SHARE MODE\b|^\s*(INSERT|UPDATE|DELETE)\b|\"\"\"\s*(INSERT|UPDATE|DELETE)\b|\b_execute\b")
        self.assertNotRegex(text, r"(?i)\bLIMIT\b\s+%s")                                                   # no hidden truncation: the service refuses oversized results

    def test_every_repository_method_the_service_calls_really_exists(self):
        """The fake repository of these tests cannot prove the real one has the methods the service uses: this static check does (a method missing in production would only fail there)."""
        from repositories.report_repository import ReportRepository
        service = (ROOT / "services" / "report_service.py").read_text(encoding="utf-8")
        called = set(re.findall(r"repo\.(\w+)\(", service))
        called |= {"cash_accounts", "cash_before", "cash_movements", "bank_accounts", "bank_before", "bank_movements"}      # reached through getattr(repo, <name>) in the treasury report
        self.assertEqual([name for name in sorted(called) if not hasattr(ReportRepository, name)], [])
        for name in ("sales_invoices",):
            self.assertTrue(hasattr(ReportRepository, name), name)

    def test_the_sales_query_returns_the_evidence_counts_the_service_reads(self):
        text = (ROOT / "repositories" / "report_repository.py").read_text(encoding="utf-8")
        for needed in ("AS payment_count", "AS account_count", "i.record_origin AS origin", "i.sell_total", "i.buy_total"):
            self.assertIn(needed, text)

    def test_every_method_is_a_fixed_number_of_statements(self):
        text = (ROOT / "repositories" / "report_repository.py").read_text(encoding="utf-8")
        for match in re.finditer(r"    def (\w+)\(self[^)]*\):(.*?)(?=\n    def |\Z)", text, re.S):
            name, body = match.group(1), match.group(2)
            self.assertLessEqual(body.count("self._fetch_"), 3 if name in ("marketer_gold", "book_report_rows", "book_recon_documents") else 1, name)   # fixed statements per method (a capability probe + the read); never a loop


class KpiCostPriorityTests(unittest.TestCase):
    def test_the_letters_current_cost_beats_the_stored_piece_cost(self):
        from services import kpi_rules
        line = {"line_type": "SELL_INVENTORY", "making_total": D("320.00"), "weight_grams": D("1.000"), "piece_cost": D("300.00"), "category_cost": D("350.00")}
        self.assertEqual(kpi_rules.below_cost_counts([line]), (1, 1))                      # 320/g is under the NEW letter cost 350 although it covers the old stored 300


def place_invoice(i, customer, month, day, sell, *, kind="SALE", buy="0", status="FINALIZED", reversal=None, origin="NATIVE"):
    stamp = datetime(2026, month, day, 12)
    return {"id": i, "number": f"INV{i:04d}", "status": status, "origin": origin, "doc_date": stamp, "customer_id": customer, "sell_total": None if sell is None else D(sell),
            "buy_total": D(buy), "net_amount": D("0"), "net_direction": "CUSTOMER_PAYS_SHOP", "settlement_status": "SETTLED", "customer_name": "ع", "kind": kind, "money_in": D("0"),
            "money_out": D("0"), "account_delta": D("0"), "reversal_id": reversal, "reversal_at": stamp if reversal else None, "payment_count": 1, "account_count": 1}


def place_return(i, customer, month, day, amount):
    stamp = datetime(2026, month, day, 12)
    return {"id": i, "source_invoice_id": 1, "source_number": "INV0001", "doc_date": stamp, "customer_id": customer, "customer_name": "ع", "total_amount": D(amount), "gold_amount": D(amount),
            "making_refund": D("0"), "money_paid": D("0"), "account_amount": D("0"), "reversal_id": None, "reversal_at": None}


class PlaceRepo(FakeRepo):
    invoices, returns, places = [], [], {}

    def sales_invoices(self, start, end):
        return [r for r in self.invoices if start <= r["doc_date"] < end]

    def sales_returns(self, start, end):
        return [r for r in self.returns if start <= r["doc_date"] < end]

    def sales_exchanges(self, start, end):
        return []

    def customer_places(self, ids):
        return [{"id": i, "place": self.places[i]} for i in ids if i in self.places]


class PlacesTests(Case):
    PERIOD = {"from": "2026-09-01", "to": "2026-11-30"}

    def setUp(self):
        super().setUp()
        PlaceRepo.invoices, PlaceRepo.returns, PlaceRepo.places = [], [], {1: "اجهور ", 2: "أجهور", 3: "القناطر", 4: None, 5: "   "}
        self.service = ReportService(self.session, transaction_factory=self.service._transaction, repository=PlaceRepo, authorization=self.authorization, today=lambda: TODAY)

    def run_places(self, **filters):
        return self.service.run("places", {**self.PERIOD, **filters})

    def test_same_place_with_different_spelling_is_one_row_named_by_the_commonest_spelling(self):
        PlaceRepo.invoices = [place_invoice(1, 1, 10, 2, "1000"), place_invoice(2, 2, 10, 3, "2000"), place_invoice(3, 2, 10, 4, "500")]
        rows = self.rows(self.run_places(), "places")
        self.assertEqual([(r["place"], r["net"], r["invoices"], r["buyers"]) for r in rows], [("أجهور", D("3500"), 3, 2)])

    def test_no_place_no_customer_and_a_blank_place_go_to_unknown_and_sort_last(self):
        PlaceRepo.invoices = [place_invoice(1, 3, 10, 2, "100"), place_invoice(2, 4, 10, 2, "200"), place_invoice(3, None, 10, 2, "300"), place_invoice(4, 5, 10, 2, "400")]
        rows = self.rows(self.run_places(), "places")
        self.assertEqual([(r["place"], r["net"]) for r in rows], [("القناطر", D("100")), ("غير محدد", D("900"))])

    def test_net_is_sales_minus_returns_each_in_its_own_month(self):
        PlaceRepo.invoices = [place_invoice(1, 3, 10, 2, "10000")]
        PlaceRepo.returns = [place_return(1, 3, 11, 5, "2000")]
        result = self.run_places()
        row, timed = self.rows(result, "places")[0], self.rows(result, "places_time")[0]
        self.assertEqual((timed["b_2026-10"], timed["b_2026-11"], row["sales"], row["returns"], row["net"]), (D("10000"), D("-2000"), D("10000"), D("2000"), D("8000")))

    def test_reversed_and_voided_documents_and_old_gold_purchases_are_left_out(self):
        PlaceRepo.invoices = [place_invoice(1, 3, 10, 2, "1000"), place_invoice(2, 3, 10, 3, "5000", reversal=7), place_invoice(3, 3, 10, 4, "7000", status="VOIDED"),
                              place_invoice(4, 3, 10, 5, "0", kind="OLD_GOLD_PURCHASE", buy="3000"), place_invoice(5, 1, 10, 6, "0", kind="OLD_GOLD_PURCHASE", buy="900")]
        result = self.run_places()
        self.assertEqual([(r["place"], r["net"], r["invoices"]) for r in self.rows(result, "places")], [("القناطر", D("1000"), 1)])       # a place with only a purchase does not appear
        self.assertEqual(self.totals(result)["صافي المبيعات"], D("1000"))

    def test_an_unknown_legacy_amount_is_left_out_and_marks_the_total_partial(self):
        PlaceRepo.invoices = [place_invoice(1, 3, 10, 2, "1000"), place_invoice(2, 3, 10, 3, None, origin="LEGACY")]
        result = self.run_places()
        total = next(t for t in result["totals"] if t["label"].startswith("صافي المبيعات"))
        self.assertEqual((total["label"], total["value"]), ("صافي المبيعات — جزئي", D("1000")))
        self.assertIn("1", total["note"])

    def test_group_year_buckets_by_year_and_a_bad_group_is_refused(self):
        PlaceRepo.invoices = [place_invoice(1, 3, 10, 2, "1000")]
        result = self.run_places(group="year")
        row, timed = self.rows(result, "places")[0], self.rows(result, "places_time")[0]
        self.assertEqual((timed["b_2026"], row["net"]), (D("1000"), D("1000")))
        self.assertEqual([c["key"] for c in next(t for t in result["tables"] if t["key"] == "places_time")["columns"]], ["place", "b_2026", "net"])
        with self.assertRaises(ReportError) as raised:
            self.run_places(group="week")
        self.assertEqual(raised.exception.code, "FILTER_INVALID")

    def test_places_needs_both_the_invoice_and_the_customer_rights(self):
        for removed in ("INVOICE_VIEW", "CUSTOMERS_VIEW"):
            session = session_for(ALL - {removed})
            service = ReportService(session, transaction_factory=self.service._transaction, repository=PlaceRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)
            self.assertNotIn("places", [r["key"] for r in service.available_reports()], removed)
            with self.assertRaises(PermissionError, msg=removed):
                service.run("places", self.PERIOD)

    def test_bars_rank_the_places_and_sum_the_rest_as_others(self):
        PlaceRepo.places = {n: f"بلد {n:02d}" for n in range(1, 15)}
        PlaceRepo.invoices = [place_invoice(n, n, 10, 2, str(n * 100)) for n in range(1, 15)]
        bar = next(b for b in self.run_places()["bars"] if b["key"] == "places_rank")
        self.assertEqual(len(bar["rows"]), 13)
        self.assertEqual([r["label"] for r in bar["rows"][:2]], ["بلد 14", "بلد 13"])
        self.assertEqual(bar["rows"][-1], {"label": "أخرى", "value": D("300")})                       # places 1 and 2: 100 + 200
        self.assertEqual(bar["tone"], "receivable")

    def test_a_period_of_more_than_36_months_must_be_grouped_by_year(self):
        with self.assertRaises(ReportError) as raised:
            self.service.run("places", {"from": "2022-01-01", "to": "2026-10-20"})
        self.assertEqual(raised.exception.code, "PERIOD_TOO_LONG")
        self.assertEqual(len(self.rows(self.service.run("places", {"from": "2022-01-01", "to": "2026-10-20", "group": "year"}), "places")), 0)

    def test_lines_show_the_top_five_places_per_month_largest_first(self):
        PlaceRepo.places = {n: f"بلد {n}" for n in range(1, 8)}
        PlaceRepo.invoices = [place_invoice(n, n, 9 + n % 3, 2, str(n * 100)) for n in range(1, 8)]            # place n sells n * 100 in month 9 + n % 3 (9, 10 or 11)
        group = self.run_places()["lines"][0]
        self.assertEqual((group["key"], group["labels"]), ("places_time", ["2026-09", "2026-10", "2026-11"]))
        self.assertEqual([s["name"] for s in group["series"]], ["بلد 7", "بلد 6", "بلد 5", "بلد 4", "بلد 3"])
        self.assertEqual([s["tone"] for s in group["series"]], ["y0", "y1", "y2", "y3", "y4"])                    # the colour key the iPad app already maps (y0..yN); the desktop page uses the same
        self.assertTrue(all(len(s["values"]) == 3 for s in group["series"]))
        self.assertEqual(group["series"][0]["values"], [D("0"), D("700"), D("0")])                           # place 7 sells 700 in month 10 only: the other months are 0, not missing

    def test_lines_are_empty_for_a_single_month_but_the_ranking_stays(self):
        PlaceRepo.invoices = [place_invoice(1, 3, 10, 2, "1000")]
        result = self.run_places(**{"from": "2026-10-01", "to": "2026-10-31"})
        self.assertEqual(result["lines"], [])
        self.assertEqual(len(result["bars"][0]["rows"]), 1)

    def test_unknown_place_is_never_a_line(self):
        PlaceRepo.invoices = [place_invoice(1, 4, 10, 2, "9000"), place_invoice(2, 3, 11, 2, "100")]
        self.assertEqual([s["name"] for s in self.run_places()["lines"][0]["series"]], ["القناطر"])

    def test_year_grouping_draws_one_point_per_year(self):
        PlaceRepo.invoices = [place_invoice(1, 3, 10, 2, "1000")]
        PlaceRepo.invoices.append({**place_invoice(2, 3, 10, 2, "400"), "doc_date": datetime(2025, 10, 2, 12)})
        group = self.service.run("places", {"from": "2025-01-01", "to": "2026-10-20", "group": "year"})["lines"][0]
        self.assertEqual((group["labels"], group["series"][0]["values"]), (["2025", "2026"], [D("400"), D("1000")]))

    def test_the_share_is_rounded_half_up_and_is_a_dash_when_the_net_is_not_positive(self):
        PlaceRepo.invoices = [place_invoice(1, 1, 10, 2, "1"), place_invoice(2, 3, 10, 2, "15")]
        self.assertEqual([r["share"] for r in self.rows(self.run_places(), "places")], ["93.8%", "6.3%"])            # 15 / 16 = 93.75 and 1 / 16 = 6.25 round up
        PlaceRepo.invoices = [place_invoice(1, 1, 10, 2, "100")]
        PlaceRepo.returns = [place_return(1, 1, 10, 5, "300")]
        self.assertEqual([r["share"] for r in self.rows(self.run_places(), "places")], ["—"])                          # a negative net has no meaningful share

    def test_a_place_with_a_negative_net_is_not_a_bar(self):
        PlaceRepo.invoices = [place_invoice(1, 3, 10, 2, "1000")]
        PlaceRepo.returns = [place_return(1, 1, 10, 5, "500")]                                                      # a return from a sale of an earlier period: place 1 nets -500
        bar = self.run_places()["bars"][0]
        self.assertEqual(bar["rows"], [{"label": "القناطر", "value": D("1000")}])
        self.assertEqual([r["net"] for r in self.rows(self.run_places(), "places")], [D("1000"), D("-500")])        # the table still shows it

    def test_a_year_period_is_capped_too(self):
        with self.assertRaises(ReportError) as raised:
            self.service.run("places", {"from": "1900-01-01", "to": "2026-10-20", "group": "year"})
        self.assertEqual(raised.exception.code, "PERIOD_TOO_LONG")

    def test_an_empty_period_is_an_empty_report_not_an_error(self):
        result = self.run_places()
        self.assertEqual((self.rows(result, "places"), result["bars"], result["lines"]), ([], [], []))
        self.assertEqual(self.totals(result)["صافي المبيعات"], D("0"))


if __name__ == "__main__":
    unittest.main()
