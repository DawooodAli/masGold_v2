"""InvoicePrintService + bill_overlay: the preprinted-A5 black overlay of a finalized invoice.

Printing must:
- come only from persisted rows (never from live QML/ViewModel state);
- never write to any table, never fail the invoice when the printer fails;
- print only the variable black data (never the stationery's logos/footer);
- show إجمالي الفاتورة as the main amount, the money that actually moved, and NEVER the
  customer's internal account (على العميل / للعميل / ledger balances);
- fit one A5 sheet between the preprinted gold lines: at most 10 sale rows.
"""
from contextlib import contextmanager
from datetime import datetime
from decimal import Decimal
import os
import re
import unittest
from unittest.mock import patch

from app.session import AppSession
from services import bill_overlay
from services.authentication_service import AuthenticationResult, _VERIFIED
from services.bill_overlay import BillCalibration, LayoutError, code128_modules, compose, validate
from services.invoice_print_service import InvoicePrintService, PrintError, configure_bill_printer, write_pdf

D = Decimal
PERMISSIONS = frozenset({"APP_LOGIN", "INVOICE_CREATE", "INVOICE_FINALIZE"})
# 25,000 = 21,800 actually received + 3,200 deferred on the customer's internal account.
# None of these strings is a substring of another, so absence checks are meaningful.
TOTAL, RECEIVED, DEFERRED = D("25000.00"), D("21800.00"), D("3200.00")


def sale_line(index=0, **overrides):
    line = {"line_id": str(index + 1), "line_type": "SELL_INVENTORY", "karat_value": 21,
            "weight_grams": D("3.600"), "quantity": 1, "item_name_snapshot": "خاتم", "barcode_snapshot": "01260925",
            "factory_snapshot": "لوكس", "category_snapshot": "خواتم", "size_snapshot": None,
            "gold_price_per_gram": D("6232.0000"), "making_total": D("564.80"), "gross_total": D("22435.20"),
            "discount_value": None, "line_total": TOTAL, "notes": None}
    line.update(overrides)
    return line


def old_gold_line(index=0):
    return {"line_id": f"b{index}", "line_type": "BUY_OLD_GOLD", "karat_value": 18, "weight_grams": D("2.000"),
            "quantity": 1, "item_name_snapshot": None, "factory_snapshot": None, "discount_value": None,
            "line_total": D("9000.00"), "notes": None}


def invoice_row(**overrides):
    row = {
        "invoice_id": "42", "invoice_number": "26092699", "invoice_type": "SELL", "invoice_status": "FINALIZED",
        "customer_id": "1", "employee_id": "5", "employee_name": "بائع تجريبي",
        "invoice_date": datetime(2026, 9, 26, 12, 0), "finalized_at": datetime(2026, 9, 26, 22, 47, 5),
        "sell_total": TOTAL, "buy_total": D("0.00"), "net_amount": TOTAL,
        "net_direction": "CUSTOMER_PAYS_SHOP", "settlement_status": "PARTIAL", "notes": None,
        "customer_code_snapshot": "C000001", "customer_name_snapshot": "سليا محمد", "mobile_snapshot": "0100",
        "place_snapshot": "القناطر", "balance_before": D("0.00"), "balance_after": DEFERRED,
        "dead_cash_warning_active": 0,
        "lines": [sale_line()],
        "payments": [{"payment_id": "1", "payment_method_code": "PHYSICAL_CASH", "payment_method_name": "نقدي",
                      "direction": "IN", "amount": RECEIVED}],
        "payment_accounts": [{"payment_id": "1", "bank_account_id": None, "bank_account_name": None}],
    }
    row.update(overrides)
    return row


def texts(ops):
    return [op.text for op in ops if op.kind == "text"]


def joined(ops):
    return "\n".join(texts(ops))


class FakeInvoiceRepo:
    def __init__(self, connection):
        self.state = connection
        self.state.setdefault("reads", 0)

    def get_invoice(self, invoice_id):
        self.state["reads"] += 1
        row = self.state["invoices"].get(str(invoice_id))
        return {**row, "lines": list(row["lines"]), "payments": list(row["payments"])} if row else None

    def get_payment_accounts(self, invoice_id):
        row = self.state["invoices"].get(str(invoice_id))
        return row["payment_accounts"] if row else []

    def insert_event(self, **event):
        self.state.setdefault("events", []).append(event)
        return str(len(self.state["events"]))


def make_service(invoices=None, permissions=PERMISSIONS, print_document=None, calibration=None, **kwargs):
    session = AppSession()
    session._establish(AuthenticationResult(1, 5, "بائع", permissions, _VERIFIED), int(session.generation))
    state = {"invoices": invoices if invoices is not None else {"42": invoice_row()}}

    @contextmanager
    def transaction():
        yield state
    return InvoicePrintService(session, transaction_factory=transaction, repository=FakeInvoiceRepo,
                               print_document=print_document, calibration=calibration or BillCalibration(),
                               **kwargs), state


def ops_for(invoice, calibration=None):
    return compose(bill_overlay.build_overlay(invoice), calibration or BillCalibration())


class PrototypeLabelRunsTests(unittest.TestCase):
    def test_the_date_time_and_total_are_three_independent_runs_so_the_printer_cannot_move_the_colon(self):
        ops = ops_for(invoice_row())                                                           # the prototype style (the old program's look)
        by_text = {op.text: op for op in ops if op.kind == "text" and op.spans}
        for label in ("التاريخ", "الوقت", "مبلغ الفاتورة داخل"):
            op = next(o for t, o in by_text.items() if t.startswith(label + " : "))
            self.assertEqual([part[0] for part in op.spans][:2], [label, " : "])               # the word, then a standalone colon, then the value
            self.assertEqual(len(op.spans), 3)


class OverlayContentTests(unittest.TestCase):
    def test_invoice_total_is_the_main_printed_amount_in_figures_and_words(self):
        page = joined(ops_for(invoice_row()))
        self.assertIn("مبلغ الفاتورة داخل : ⁦25,000⁩ جنيه", page)
        self.assertIn("خمسة و عشرون ألف جنيها", page)          # num2words(25000, 'ar') + ' جنيها'

    def test_a_sale_prints_the_total_but_no_settlement_detail(self):
        page = joined(ops_for(invoice_row()))
        self.assertNotIn("المستلم من العميل", page)                     # owner, 2026-10-05
        self.assertNotIn("نقدي", page)
        self.assertNotIn("21,800", page)
        self.assertIn("مبلغ الفاتورة داخل : ⁦25,000⁩ جنيه", page)

    def test_customer_account_is_never_printed_incoming(self):
        page = joined(ops_for(invoice_row()))
        for private in ("على العميل", "3,200", "3200", "ثلاثة آلاف و مئتان", "رصيد", "C000001"):
            self.assertNotIn(private, page)

    def test_customer_account_is_never_printed_outgoing(self):
        row = invoice_row(net_direction="SHOP_PAYS_CUSTOMER", balance_after=-DEFERRED,
                          payments=[{"payment_id": "1", "payment_method_code": "PHYSICAL_CASH",
                                     "payment_method_name": "نقدي", "direction": "OUT", "amount": RECEIVED}])
        ops = ops_for(row)
        page = joined(ops)
        self.assertIn("المدفوع للعميل : ⁦21,800⁩ جنيه", page)
        self.assertIn("مبلغ الفاتورة خارج : ⁦25,000⁩ جنيه", page)
        self.assertFalse(any(re.match(r"\s*للعميل", t) for t in texts(ops)))   # no bare للعميل line
        self.assertNotIn("3,200", page)

    def test_stored_account_data_is_left_unchanged_by_printing(self):
        service, state = make_service()
        before = dict(state["invoices"]["42"])
        service.render_overlay("42")
        self.assertEqual(state["invoices"]["42"]["balance_after"], DEFERRED)
        self.assertEqual(state["invoices"]["42"], before)

    def test_a_single_full_payment_keeps_the_prototype_one_line_money_box(self):
        row = invoice_row(balance_after=D("0.00"), settlement_status="PAID",
                          payments=[{"payment_id": "1", "payment_method_code": "PHYSICAL_CASH",
                                     "payment_method_name": "نقدي", "direction": "IN", "amount": TOTAL}])
        ops = ops_for(row)
        box = next(op for op in ops if op.kind == "box")
        self.assertAlmostEqual(box.h, BillCalibration().length(bill_overlay.PROTO_MONEY_H_ONE_LINE))
        self.assertNotIn("المستلم من العميل", joined(ops))

    def test_buy_invoice_total_box_has_smaller_vertical_padding_without_changing_the_layout(self):
        row = invoice_row(net_direction="SHOP_PAYS_CUSTOMER", balance_after=-DEFERRED, payments=[
            {"payment_id": "1", "payment_method_code": "PHYSICAL_CASH", "payment_method_name": "نقدي",
             "direction": "OUT", "amount": D("6800.00")},
            {"payment_id": "2", "payment_method_code": "INSTAPAY", "payment_method_name": "InstaPay",
             "direction": "OUT", "amount": D("15000.00")},
        ], payment_accounts=[{"payment_id": "2", "bank_account_name": "البنك الأهلي المصري - فرع القناطر"}])
        ops = ops_for(row)
        box = next(op for op in ops if op.kind == "box")
        old_h = BillCalibration().length(2 * bill_overlay.C_TYPOGRAPHY.money_line_h + 2 * 1.41)
        self.assertLess(box.h, old_h)
        self.assertAlmostEqual(box.w, BillCalibration().length(bill_overlay.PROTO_TABLE_W))
        self.assertAlmostEqual(box.x, BillCalibration().x(bill_overlay.PROTO_TABLE_X))
        self.assertAlmostEqual(BillCalibration().scale, (148.0 - 2 * 4.233) / 148.0, places=4)
        self.assertAlmostEqual(BillCalibration().offset_y_mm, -6.0)
        self.assertAlmostEqual(BillCalibration().offset_x_mm, 0.0)
        table_lines = [op for op in ops if op.region == "table" and op.kind == "line"]
        self.assertTrue(table_lines)
        self.assertGreater(box.y, max(op.y + op.h for op in table_lines))
        money_text = [op for op in ops if op.region == "money" and op.kind == "text"]
        self.assertTrue(money_text)
        self.assertTrue(all(box.x <= op.x <= box.x + box.w for op in money_text))
        self.assertTrue(all(box.y <= op.y <= box.y + box.h for op in money_text))
        self.assertEqual(len([op for op in ops if op.kind == "box"]), 1)

    def test_split_sale_payment_prints_no_method_and_no_amount(self):
        row = invoice_row(payments=[
            {"payment_id": "1", "payment_method_code": "PHYSICAL_CASH", "payment_method_name": "نقدي",
             "direction": "IN", "amount": D("6800.00")},
            {"payment_id": "2", "payment_method_code": "INSTAPAY", "payment_method_name": "InstaPay",
             "direction": "IN", "amount": D("15000.00")}],
            payment_accounts=[{"payment_id": "2", "bank_account_id": "7", "bank_account_name": "البنك الأهلي"}])
        page = joined(ops_for(row))
        self.assertNotIn("المستلم من العميل", page)
        for detail in ("نقدي", "InstaPay", "البنك الأهلي", "6,800", "15,000", "21,800"):
            self.assertNotIn(detail, page)

    def test_header_uses_the_finalized_snapshot_and_finalize_time(self):
        page = joined(ops_for(invoice_row()))
        self.assertIn("الاسم : سليا محمد", page)
        self.assertIn("العنوان: القناطر", page)
        self.assertIn("التاريخ : ⁦26-09-2026⁩", page)
        self.assertIn("الوقت : ⁦22:47⁩", page)                 # finalize time, not print time

    def test_sale_rows_use_the_prototype_columns_and_formats(self):
        row = invoice_row(lines=[sale_line(0, weight_grams=D("0.4"), karat_value=18, notes="مقاس 18")])
        page = texts(ops_for(row))
        for value in ("1", "خاتم", "لوكس", "0.400", "18", "مقاس 18", "ملاحظات\nNotes", "رقم\nSerial"):
            self.assertIn(value, page)

    def test_the_imported_from_old_program_note_is_never_printed(self):
        # Owner 2026-12-24: stock imported from the old program carries this note; the customer's paper must not show it.
        for note in ("مستورد من البرنامج القديم (رقم 123)", "مستورد من البرنامج القديم", "مستورد من البرنامج القديم (...)"):
            overlay = bill_overlay.build_overlay(invoice_row(lines=[sale_line(0, notes=note)]))
            self.assertEqual(overlay.rows[0].notes, "")
        mixed = bill_overlay.build_overlay(invoice_row(lines=[sale_line(0, notes="مقاس 18 — مستورد من البرنامج القديم (رقم 9)")]))
        self.assertEqual(mixed.rows[0].notes, "مقاس 18")                              # a real note beside it stays
        self.assertEqual(bill_overlay.build_overlay(invoice_row(lines=[sale_line(0, notes="مقاس 18")])).rows[0].notes, "مقاس 18")

    def test_old_gold_bought_from_the_customer_is_not_a_printed_row(self):
        row = invoice_row(lines=[sale_line(0), old_gold_line(0), old_gold_line(1)])
        overlay = bill_overlay.build_overlay(row)
        self.assertEqual(len(overlay.rows), 1)

    def test_barcode_is_code128_of_the_saved_invoice_number(self):
        ops = ops_for(invoice_row())
        bars = [op for op in ops if op.kind == "bar"]
        modules = code128_modules("26092699")
        self.assertEqual(len(bars), (len(modules) + 1) // 2)
        scale = BillCalibration().scale
        widths = [round(op.w / scale / bill_overlay.PROTO_BAR_MODULE_MM) for op in bars]
        self.assertEqual(widths, modules[0::2])
        self.assertIn("26092699", texts(ops))

    def test_code128_matches_the_prototype_bars(self):
        # The prototype's reportlab barcode for 26092603 (measured from its PDF): 22 bars, 79 modules.
        modules = code128_modules("26092603")
        self.assertEqual((sum(modules), len(modules[0::2])), (79, 22))
        self.assertTrue(all(sum(int(c) for c in p) == 11 for p in bill_overlay._CODE128))

    def test_only_black_overlay_primitives_are_drawn(self):
        ops = ops_for(invoice_row())
        self.assertEqual({op.kind for op in ops}, {"text", "line", "box", "bar"})   # no image, no logo
        page = joined(ops)
        for static in ("MAS GOLD", "مجوهرات", "masjewelery", "0108", "القناطر الخيرية", "لا ترد"):
            self.assertNotIn(static, page)

    def test_table_grid_and_money_box_are_drawn(self):
        ops = ops_for(invoice_row(lines=[sale_line(i) for i in range(3)]))
        lines = [op for op in ops if op.kind == "line"]
        horizontal = [op for op in lines if op.h == 0]
        vertical = [op for op in lines if op.w == 0]
        self.assertEqual((len(horizontal), len(vertical)), (2 + 3 + 2, 8 + 2))      # + the one-karat totals strip
        self.assertEqual(len([op for op in ops if op.kind == "box"]), 1)


class ArabicWordsTests(unittest.TestCase):
    # Expected strings are num2words 0.5.14 (lang='ar') output — the prototype's library.
    CASES = {0: "صفر", 1: "واحد", 12: "اثنا عشر", 21: "واحد و عشرون", 200: "مئتا", 250: "مئتان و خمسون",
             1001: "ألف و واحد", 2000: "ألفا", 2500: "ألفان و خمسمائة", 3000: "ثلاثة آلاف",
             8350: "ثمانية آلاف و ثلاثمائة و خمسون", 11000: "أحد عشر ألف", 23000: "ثلاثة و عشرون ألف",
             150750: "مائة و خمسون ألفاً و سبعمائة و خمسون", 2000000: "مليونا",
             3450000: "ثلاثة ملايين و أربعمائة و خمسون ألف"}

    def test_port_matches_num2words(self):
        for number, words in self.CASES.items():
            self.assertEqual(bill_overlay.arabic_cardinal(number), words, number)

    def test_money_wording_is_the_prototypes(self):
        self.assertEqual(bill_overlay.money_in_words(D("8350")), "ثمانية آلاف و ثلاثمائة و خمسون جنيها")
        self.assertEqual(bill_overlay.money_in_words(D("100.50")), "مائة جنيها و خمسون قرشا")


class LayoutTests(unittest.TestCase):
    def test_ten_sale_rows_fit_one_sheet_between_the_gold_lines(self):
        calibration = BillCalibration()
        row = invoice_row(lines=[sale_line(i) for i in range(10)] + [old_gold_line(0)])
        ops = ops_for(row, calibration)
        self.assertTrue(validate(ops, calibration))
        header = [op for op in ops if op.region == "header"]
        body = [op for op in ops if op.region in ("table", "money")]
        self.assertLessEqual(max(op.y + op.h for op in header), calibration.upper_gold_y_mm)
        self.assertGreaterEqual(min(op.y for op in body), calibration.upper_gold_y_mm)
        self.assertLessEqual(max(op.y + op.h for op in ops), calibration.lower_gold_y_mm)
        self.assertLessEqual(max(op.y + op.h for op in ops), bill_overlay.PAPER_HEIGHT_MM)   # one page only

    def test_eleven_sale_rows_are_refused_not_paginated(self):
        with self.assertRaises(ValueError):
            bill_overlay.build_overlay(invoice_row(lines=[sale_line(i) for i in range(11)]))

    def test_content_crossing_the_footer_line_is_refused(self):
        calibration = BillCalibration(lower_gold_y_mm=100.0)
        with self.assertRaises(LayoutError):
            validate(ops_for(invoice_row(lines=[sale_line(i) for i in range(10)]), calibration), calibration)

    def test_header_crossing_the_upper_gold_line_is_refused(self):
        calibration = BillCalibration(upper_gold_y_mm=15.0)
        with self.assertRaises(LayoutError):
            validate(ops_for(invoice_row(), calibration), calibration)

    def test_calibration_offsets_move_everything_by_exactly_that_much(self):
        base = ops_for(invoice_row(), BillCalibration(offset_y_mm=0.0))
        moved = ops_for(invoice_row(), BillCalibration(offset_x_mm=-2.0, offset_y_mm=1.5))
        for a, b in zip(base, moved):
            self.assertAlmostEqual(b.x - a.x, -2.0)
            self.assertAlmostEqual(b.y - a.y, 1.5)
            self.assertEqual((a.w, a.h, a.text), (b.w, b.h, b.text))

    def test_physical_mapping_reproduces_the_prototype_shrink(self):
        calibration = BillCalibration(offset_y_mm=0.0)              # the pure A5 + Sumatra model
        self.assertAlmostEqual(calibration.scale, (148 - 2 * 4.233) / 148, places=4)
        # The prototype's grid spans 27.53 .. 182.47 mm on its PDF page -> centred on the paper.
        self.assertAlmostEqual((calibration.x(27.53) + calibration.x(182.47)) / 2, 105.0, places=1)
        self.assertAlmostEqual(calibration.y(0), 4.233, places=2)


class FakePageLayout:
    pass


class RecordingPrinter:
    """A QPrinter stand-in recording the order of page-setup calls. `accept_a5=False` behaves
    like a driver that keeps its 76.2 x 50.8 mm custom default."""
    def __init__(self, accept_a5=True):
        from PySide6.QtCore import QMarginsF, QSizeF
        from PySide6.QtGui import QPageLayout, QPageSize
        self.calls, self.accept_a5, self._name = [], accept_a5, ""
        self._size = QPageSize(QSizeF(76.2, 50.8), QPageSize.Millimeter)
        self._orientation = QPageLayout.Portrait
        self._QPageLayout, self._QMarginsF = QPageLayout, QMarginsF

    def setPrinterName(self, name):
        from PySide6.QtCore import QSizeF
        from PySide6.QtGui import QPageSize
        self.calls.append("printer")
        self._name = name
        self._size = QPageSize(QSizeF(76.2, 50.8), QPageSize.Millimeter)       # the driver default resets

    def printerName(self):
        return self._name

    def setFullPage(self, value):
        self.calls.append("fullpage")

    def setPageSize(self, size):
        self.calls.append("A5")
        if self.accept_a5:
            self._size = size

    def setPageOrientation(self, orientation):
        self.calls.append("landscape")
        if self.accept_a5:
            self._orientation = orientation

    def pageLayout(self):
        self.calls.append("readback")
        layout = self._QPageLayout(self._size, self._orientation, self._QMarginsF(0, 0, 0, 0))
        layout.setMinimumMargins(self._QMarginsF(12, 12, 12, 12))
        return layout


class PrinterSetupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from PySide6.QtGui import QGuiApplication
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QGuiApplication.instance() or QGuiApplication([])

    def test_a5_landscape_is_applied_after_printer_selection_and_read_back(self):
        printer = RecordingPrinter()
        ok, message, printable = configure_bill_printer(printer, "Brother HL-L2360D series")
        self.assertTrue(ok, message)
        self.assertEqual(printer.calls, ["printer", "fullpage", "A5", "landscape", "readback"])
        self.assertAlmostEqual(printable[0], 4.233, places=2)                  # the driver's hardware margin

    def test_a_driver_that_keeps_its_76x51_default_is_refused(self):
        ok, message, printable = configure_bill_printer(RecordingPrinter(accept_a5=False), "Brother HL-L2360D series")
        self.assertFalse(ok)
        self.assertIsNone(printable)
        self.assertIn("A5", message)

    def test_real_virtual_pdf_driver_accepts_a5_landscape(self):
        from PySide6.QtPrintSupport import QPrinter, QPrinterInfo
        names = [p.printerName() for p in QPrinterInfo.availablePrinters()]
        if "Microsoft Print to PDF" not in names:
            self.skipTest("Microsoft Print to PDF is not installed")
        printer = QPrinter(QPrinter.HighResolution)                           # configured only; nothing printed
        ok, message, printable = configure_bill_printer(printer, "Microsoft Print to PDF")
        self.assertTrue(ok, message)
        rect = printer.pageLayout().fullRect(printer.pageLayout().Unit.Millimeter)
        self.assertEqual((round(rect.width()), round(rect.height())), (210, 148))

    def test_overlay_pdf_is_one_a5_landscape_page(self):
        service, _ = make_service(invoices={"42": invoice_row(lines=[sale_line(i) for i in range(10)])})
        path = service.render_to_pdf("42")
        self.addCleanup(lambda: os.path.exists(path) and os.remove(path))
        with open(path, "rb") as handle:
            data = handle.read()
        self.assertEqual(len(re.findall(rb"/Type\s*/Page\b", data)), 1)          # exactly one sheet
        box = [float(v) for v in re.search(rb"/MediaBox\s*\[([^\]]+)\]", data).group(1).split()]
        self.assertEqual((round((box[2] - box[0]) * 25.4 / 72), round((box[3] - box[1]) * 25.4 / 72)), (210, 148))

    def test_no_image_is_ever_painted_by_the_overlay(self):
        from PySide6.QtGui import QImage, QPainter

        class Guard(QPainter):
            def drawImage(self, *args):
                raise AssertionError("the overlay must not draw images")
            drawPixmap = drawImage
        image = QImage(400, 300, QImage.Format_RGB32)
        painter = Guard(image)
        try:
            bill_overlay.paint(painter, ops_for(invoice_row()), 400 / 210)
        finally:
            painter.end()


class LongCustomerNameTests(unittest.TestCase):
    """Owner 2026-11-13: the third name of a customer was printed cut ("فاطمه محمد عبدالت..") on the bill and on the PDF. A name now grows into the free space beside the barcode, steps down,
    and wraps onto a second line: nothing is ever cut with "..." (both styles)."""
    LONG = "فاطمه محمد عبدالتواب سليمان إبراهيم الشرقاوي"
    SHORT = "علي محمد"

    def drawn(self, style, name, dpi=2480 / 210.0):
        from PySide6.QtGui import QGuiApplication, QImage, QPainter
        QGuiApplication.instance() or QGuiApplication([])
        bill_overlay.ensure_fonts()
        ops = compose(bill_overlay.build_overlay(invoice_row(customer_name_snapshot=name)), BillCalibration(), style)
        image = QImage(2480, 1748, QImage.Format_RGB32)
        painter = QPainter(image)
        pieces, original = [], QPainter.drawText

        def record(self_, rect, text, *rest):
            pieces.append((text, rect.left() / dpi, rect.right() / dpi, rect.top() / dpi, rect.bottom() / dpi))
            return original(self_, rect, text, *rest)
        with patch.object(QPainter, "drawText", record):
            bill_overlay.paint(painter, ops, dpi)
        painter.end()
        return ops, pieces

    def name_pieces(self, pieces):
        """Everything painted in the name rows of the header (x from the barcode's right edge to the logo, y above the address row), right to left."""
        return [p for p in pieces if p[2] > 118.0 and p[3] < 14.0]               # the address row starts at 14.1 mm (physical)

    def test_a_long_name_is_never_cut_in_either_style_and_keeps_every_word(self):
        for style in (bill_overlay.STYLE_PROTOTYPE, bill_overlay.STYLE_VARIANT_C):
            with self.subTest(style):
                _, pieces = self.drawn(style, self.LONG)
                text = " ".join(p[0] for p in self.name_pieces(pieces))
                self.assertNotIn("…", text)
                self.assertNotIn("..", text)
                for word in self.LONG.split():
                    self.assertIn(word, text, word)

    def test_a_long_name_stays_between_the_barcode_and_the_logo_and_clear_of_the_address(self):
        for style in (bill_overlay.STYLE_PROTOTYPE, bill_overlay.STYLE_VARIANT_C):
            with self.subTest(style):
                _, pieces = self.drawn(style, self.LONG)
                c = BillCalibration()
                for text, left, right, top, bottom in self.name_pieces(pieces):
                    self.assertGreaterEqual(left, c.x(bill_overlay.C_NAME_CELL[0]) - 0.5, text)     # not into the barcode (which ends near 115 mm prototype)
                    self.assertLessEqual(right, c.x(bill_overlay.C_NAME_CELL[1]) + 0.5, text)       # not into the right logo
                    self.assertLess(bottom, c.y(bill_overlay.PROTO_HEADER_ROW2[0]), text)           # clear of the address row
                    self.assertGreaterEqual(top, 4.0, text)                                         # and of the paper's top edge

    def test_a_very_long_name_wraps_onto_a_second_line(self):
        very_long = "عبد الرحمن محمد عبد العزيز الشرقاوي أبو الخير شلبي"
        for style in (bill_overlay.STYLE_PROTOTYPE, bill_overlay.STYLE_VARIANT_C):
            with self.subTest(style):
                _, pieces = self.drawn(style, very_long)
                rows = {round(p[3], 1) for p in self.name_pieces(pieces)}
                self.assertEqual(len(rows), 2, rows)                                                # exactly two lines
                self.assertNotIn("…", " ".join(p[0] for p in self.name_pieces(pieces)))

    def test_a_short_name_prints_exactly_as_before_in_its_own_cell(self):
        _, pieces = self.drawn(bill_overlay.STYLE_PROTOTYPE, self.SHORT)
        mine = [p for p in self.name_pieces(pieces) if "الاسم" in p[0]]
        self.assertEqual([p[0] for p in mine], ["الاسم : علي محمد"])                                  # one piece, the label and the name together
        c = BillCalibration()
        self.assertAlmostEqual(mine[0][1], c.x(bill_overlay.PROTO_HEADER_CELLS["right"][0]), delta=0.2)  # the original cell, not the widened one
        self.assertAlmostEqual(mine[0][2], c.x(bill_overlay.PROTO_HEADER_CELLS["right"][1]), delta=0.2)

    def test_the_ops_are_unchanged_geometry_for_validation(self):
        """The widening happens only while painting: the ops (and so validate() against the gold lines) keep the cell the old bill used."""
        ops, _ = self.drawn(bill_overlay.STYLE_PROTOTYPE, self.LONG)
        name = next(o for o in ops if o.text.startswith("الاسم"))
        self.assertAlmostEqual(name.w, BillCalibration().length(bill_overlay.PROTO_HEADER_CELLS["right"][1] - bill_overlay.PROTO_HEADER_CELLS["right"][0]), places=2)
        self.assertTrue(bill_overlay.validate(ops, BillCalibration()))


class PrintServiceTests(unittest.TestCase):
    def test_printing_never_touches_the_database_for_writes(self):
        jobs = []
        service, state = make_service(print_document=lambda ops: (jobs.append(ops), (True, "ok", None))[1])
        before = dict(state["invoices"]["42"])
        outcome = service.print_invoice("42")
        self.assertTrue(outcome.printed)
        self.assertEqual(len(jobs), 1)                                          # one attempt, one job
        self.assertEqual(state["invoices"]["42"], before)

    def test_printed_data_is_loaded_from_the_saved_invoice(self):
        jobs = []
        service, state = make_service(print_document=lambda ops: (jobs.append(joined(ops)), (True, "ok", None))[1])
        service.print_invoice("42")
        self.assertEqual(state["reads"], 1)
        self.assertIn("26092699", jobs[0])

    def test_eleven_sale_rows_are_reported_and_nothing_is_sent(self):
        jobs = []
        service, _ = make_service(invoices={"42": invoice_row(lines=[sale_line(i) for i in range(11)])},
                                  print_document=lambda ops: (jobs.append(ops), (True, "ok", None))[1])
        outcome = service.print_invoice("42")
        self.assertEqual((outcome.printed, outcome.message, jobs), (False, "الحد الأقصى للفاتورة 10 أصناف بيع", []))

    def test_missing_invoice_is_refused(self):
        service, _ = make_service(invoices={})
        with self.assertRaises(PrintError):
            service.render_overlay("42")

    def test_printing_requires_a_billing_permission(self):
        service, _ = make_service(permissions=frozenset({"APP_LOGIN"}))
        with self.assertRaises(PermissionError):
            service.print_invoice("42")

    def test_printer_failure_never_raises_and_invoice_stays_finalized(self):
        service, state = make_service(print_document=lambda ops: (False, "الطابعة غير متصلة", None))
        outcome = service.print_invoice("42")
        self.assertEqual((outcome.printed, outcome.message), (False, "الطابعة غير متصلة"))
        self.assertEqual(state["invoices"]["42"]["invoice_status"], "FINALIZED")

    def test_printer_exception_is_reported_not_raised(self):
        def broken(ops):
            raise RuntimeError("driver crashed")
        service, _ = make_service(print_document=broken)
        outcome = service.print_invoice("42")
        self.assertFalse(outcome.printed)
        self.assertIn("تعذرت الطباعة", outcome.message)

    def test_reprint_is_idempotent(self):
        jobs = []
        service, state = make_service(print_document=lambda ops: (jobs.append(joined(ops)), (True, "ok", None))[1])
        service.print_invoice("42")
        service.print_invoice("42")
        self.assertEqual(len(jobs), 2)
        self.assertEqual(jobs[0], jobs[1])

    def test_no_printer_configured_is_reported_cleanly(self):
        service, _ = make_service(printer_name="")
        outcome = service.print_invoice("42")
        self.assertEqual((outcome.printed, outcome.message),
                         (False, "لم يتم تحديد طابعة الفواتير. اخترها من الإعدادات."))

    def test_configured_printer_that_is_not_connected_is_reported(self):
        service, state = make_service(printer_name="طابعة غير موجودة 12345")
        outcome = service.print_invoice("42")
        self.assertFalse(outcome.printed)
        self.assertIn("غير متاحة", outcome.message)
        self.assertEqual(state["invoices"]["42"]["invoice_status"], "FINALIZED")

    def test_calibration_sample_uses_the_same_pipeline_and_hides_its_internal_account(self):
        jobs = []
        service, _ = make_service(print_document=lambda ops: (jobs.append(ops), (True, "ok", None))[1])
        outcome = service.print_test_page()
        self.assertTrue(outcome.printed)
        ops = jobs[0]
        self.assertEqual(len(bill_overlay.build_overlay(service.sample_invoice()).rows), 10)
        page = joined(ops)
        self.assertIn("مبلغ الفاتورة", page)
        self.assertNotIn("3,000", page.replace("23,000", ""))                   # the sample's deferred amount
        self.assertNotIn("على العميل", page)



def mixed_row(**overrides):
    """26111105 as saved: a 69,282.23 sale with 28,082.23 of the customer's old gold, 41,200 cash."""
    row = invoice_row(invoice_type="MIXED", sell_total=D("69282.23"), buy_total=D("28082.23"), net_amount=D("41200.00"),
                      lines=[sale_line(item_name_snapshot="غويشة", line_total=D("69282.23")),
                             dict(old_gold_line(), line_total=D("28082.23"))],
                      payments=[{"payment_id": "1", "payment_method_code": "PHYSICAL_CASH", "payment_method_name": "نقدي",
                                 "direction": "IN", "amount": D("41200.00")}])
    row.update(overrides)
    return row


class SaleTotalPaperTests(unittest.TestCase):
    """Owner 2026-11-12: a sale with the customer's old gold may be printed at its FULL sale total when the customer asks."""

    def service(self, row=None, printed=True):
        jobs = []
        service, state = make_service(invoices={"42": row or mixed_row()},
                                      print_document=lambda ops: (jobs.append(joined(ops)), (printed, "ok", None))[1])
        return service, state, jobs

    def test_the_paper_shows_the_full_sale_total_rounded_to_five_and_no_payment_line(self):
        service, state, jobs = self.service()
        self.assertTrue(service.print_invoice("42").printed)                 # the ordinary paper: after the old gold
        self.assertTrue(service.print_invoice("42", sale_total=True).printed)
        normal, full = jobs
        self.assertIn("41,200", normal)
        self.assertIn("69,280", full)                                        # 69,282.23 rounded once to 5, as on the screen
        self.assertNotIn("41,200", full)
        self.assertNotIn("المستلم", full)
        self.assertNotIn("نقدي", full)
        self.assertIn("غويشة", full)
        self.assertEqual(state["invoices"]["42"]["net_amount"], D("41200.00"))  # the saved invoice is the same

    def test_each_full_total_paper_is_noted_in_the_invoice_history(self):
        service, state, _ = self.service()
        service.print_invoice("42")                                          # the ordinary paper writes nothing
        self.assertNotIn("events", state)
        service.print_invoice("42", sale_total=True)
        service.print_invoice("42", sale_total=True, reprint=True)
        self.assertEqual([(e["event_type"], e["details"], e["notes"], e["performed_by_user_id"]) for e in state["events"]],
                         [(kind, {"print_mode": "SALE_TOTAL", "printed_total": "69280.00"}, "طباعة بإجمالي البيع", 1)
                          for kind in ("PRINTED", "REPRINTED")])

    def test_a_failed_print_notes_nothing(self):
        service, state, _ = self.service(printed=False)
        self.assertFalse(service.print_invoice("42", sale_total=True).printed)
        self.assertNotIn("events", state)

    def test_only_a_sale_with_old_gold_can_be_printed_this_way(self):
        service, state, jobs = self.service(row=invoice_row())
        outcome = service.print_invoice("42", sale_total=True)
        self.assertEqual((outcome.printed, outcome.message), (False, "الطباعة بإجمالي البيع لفواتير البيع مع الكسر فقط."))
        self.assertEqual((jobs, state.get("events")), ([], None))

    def test_the_shop_paying_the_customer_still_prints_the_sale_only(self):
        service, _, jobs = self.service(row=mixed_row(
            sell_total=D("10789.72"), buy_total=D("15589.72"), net_amount=D("4800.00"), net_direction="SHOP_PAYS_CUSTOMER",
            payments=[{"payment_id": "1", "payment_method_code": "PHYSICAL_CASH", "payment_method_name": "نقدي",
                       "direction": "OUT", "amount": D("4800.00")}]))
        service.print_invoice("42", sale_total=True)
        self.assertIn("10,790", jobs[0])
        self.assertNotIn("المدفوع للعميل", jobs[0])
        self.assertNotIn("4,800", jobs[0])

    def test_a_legacy_header_without_the_sale_total_uses_its_sale_lines_or_is_refused(self):
        from services.invoice_print_service import sale_total_view
        legacy = mixed_row(sell_total=None)
        self.assertEqual(sale_total_view(legacy)["net_amount"], D("69280.00"))
        unknown = mixed_row(sell_total=None, lines=[sale_line(line_total=None), old_gold_line()])
        with self.assertRaises(PrintError):
            sale_total_view(unknown)

    def test_an_effective_exchange_difference_is_part_of_the_sale_total(self):
        from services.invoice_print_service import sale_total_view
        self.assertEqual(sale_total_view(mixed_row(exchange_delta=D("5000")))["net_amount"], D("74280.00"))


class InFlightGuardTests(unittest.TestCase):
    """One accepted request is one job: a second request for the same invoice while the first is being
    handed to the print system is refused without printing, from any screen or thread."""

    def test_concurrent_requests_for_one_invoice_submit_one_job(self):
        import threading
        started, release, jobs = threading.Event(), threading.Event(), []

        def slow(ops):
            jobs.append(ops)
            started.set()
            release.wait(10)
            return True, "ok", None
        first, _ = make_service(print_document=slow)
        second, _ = make_service(print_document=slow)               # another screen's own service instance
        result = {}
        worker = threading.Thread(target=lambda: result.update(first=first.print_invoice("42")))
        worker.start()
        self.assertTrue(started.wait(10))
        duplicate = second.print_invoice("42")                       # while the first is in flight
        self.assertFalse(duplicate.printed)
        self.assertEqual(duplicate.message, "جاري إرسال هذه الفاتورة للطابعة بالفعل.")
        self.assertEqual(len(jobs), 1)
        release.set()
        worker.join(10)
        self.assertTrue(result["first"].printed)
        self.assertEqual(len(jobs), 1)

    def test_the_guard_is_released_after_success_failure_and_exception(self):
        jobs = []
        outcomes = iter([(True, "ok", None), (False, "الطابعة غير متصلة", None), RuntimeError("boom"),
                         (True, "ok", None)])

        def printer(ops):
            jobs.append(ops)
            outcome = next(outcomes)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome
        service, _ = make_service(print_document=printer)
        self.assertTrue(service.print_invoice("42").printed)
        self.assertFalse(service.print_invoice("42").printed)
        self.assertFalse(service.print_invoice("42").printed)       # an unexpected printer error never locks it
        self.assertTrue(service.print_invoice("42").printed)        # a later, separate request is a new job
        self.assertEqual(len(jobs), 4)

    def test_different_invoices_do_not_block_each_other(self):
        import threading
        started, release, seen = threading.Event(), threading.Event(), []
        invoices = {"42": invoice_row(), "43": invoice_row()}

        def printer(ops):
            seen.append(1)
            started.set()
            release.wait(10)
            return True, "ok", None
        service, _ = make_service(invoices=invoices, print_document=printer)
        worker = threading.Thread(target=lambda: service.print_invoice("42"))
        worker.start()
        self.assertTrue(started.wait(10))
        other = make_service(invoices=invoices, print_document=lambda ops: (True, "ok", None))[0].print_invoice("43")
        self.assertTrue(other.printed)
        release.set()
        worker.join(10)

    def test_printing_writes_no_job_or_event_row(self):
        import copy
        service, state = make_service(print_document=lambda ops: (True, "ok", None))
        before = copy.deepcopy(state["invoices"])
        service.print_invoice("42")
        service.print_invoice("42")
        self.assertEqual(state["invoices"], before)
        self.assertEqual(set(state), {"invoices", "reads"})        # no print_jobs / invoice_events appeared


class MeasuredStationeryTests(unittest.TestCase):
    """The owner's ruler on the real stock: 210 x 145 mm, gold lines at 25.2 and 125.0 mm."""

    def test_defaults_are_the_measured_lines_and_the_old_bill_offset(self):
        c = BillCalibration()
        self.assertEqual((c.upper_gold_y_mm, c.lower_gold_y_mm), (25.2, 125.0))
        self.assertEqual(bill_overlay.MEASURED_SHEET_HEIGHT_MM, 145.0)
        self.assertEqual(c.offset_y_mm, -6.0)
        # With the offset, the grid starts where the old program's grid starts (~26.9 mm, just
        # under the upper gold line) and the header sits entirely above that line.
        ops = ops_for(invoice_row(), c)
        self.assertAlmostEqual(min(op.y for op in ops if op.region == "table"), 26.9, delta=0.1)
        self.assertLess(max(op.y + op.h for op in ops if op.region == "header"), 25.2)

    def test_ten_rows_keep_clearance_above_the_measured_footer_line(self):
        for style in bill_overlay.BILL_STYLES:
            ops = compose(bill_overlay.build_overlay(invoice_row(lines=[sale_line(i) for i in range(10)])),
                          BillCalibration(), style)
            bottom = max(op.y + op.h for op in ops)
            # with the karat totals strip (owner 2026-11-16): prototype ≈ 8.2 mm, Variant C ≈ 8.0 mm or more
            self.assertGreaterEqual(125.0 - bottom, 8.0, style)
            self.assertTrue(validate(ops, BillCalibration()))

    def test_everything_stays_inside_the_brother_printable_area(self):
        printable = (4.233, 4.233, 210 - 4.233, 148 - 4.233)
        for style in bill_overlay.BILL_STYLES:
            ops = compose(bill_overlay.build_overlay(invoice_row(lines=[sale_line(i) for i in range(10)])),
                          BillCalibration(), style)
            self.assertTrue(validate(ops, BillCalibration(), printable))


def cash_row(total, cash, **overrides):
    return invoice_row(net_amount=total, sell_total=total, lines=[sale_line(line_total=total)],
                       payments=[{"payment_id": "1", "payment_method_code": "PHYSICAL_CASH",
                                  "payment_method_name": "نقدي", "direction": "IN", "amount": cash}],
                       balance_after=total - cash, **overrides)


class ReceivedFromCustomerNotPrintedTests(unittest.TestCase):
    """BUG-PRINT-02: the physical invoice never prints "المستلم من العميل : amount"; the total stays."""

    CASES = {"fully paid in cash": cash_row(D("70000.00"), D("70000.00")),
             "partly on the customer account": cash_row(D("32000.00"), D("29000.00")),
             "split cash + InstaPay": invoice_row(
                 payments=[{"payment_id": "1", "payment_method_code": "PHYSICAL_CASH", "payment_method_name": "نقدي",
                            "direction": "IN", "amount": D("6800.00")},
                           {"payment_id": "2", "payment_method_code": "INSTAPAY", "payment_method_name": "InstaPay",
                            "direction": "IN", "amount": D("15000.00")}],
                 payment_accounts=[{"payment_id": "2", "bank_account_name": "البنك الأهلي"}])}

    def pages(self, invoice):
        overlay = bill_overlay.build_overlay(invoice)
        for style in bill_overlay.BILL_STYLES:                                   # the default AND the prototype
            yield style, joined(compose(overlay, BillCalibration(), style))

    def test_the_line_and_its_amount_are_absent_and_the_total_remains(self):
        for label, invoice in self.CASES.items():
            total = f"{invoice['net_amount']:,.0f}"
            for style, page in self.pages(invoice):
                with self.subTest(case=label, style=style):
                    self.assertNotIn("المستلم من العميل", page)
                    self.assertIn("مبلغ الفاتورة", page)
                    self.assertIn(total, page)

    def test_no_sale_prints_any_method_amount_or_account_detail(self):
        details = {"fully paid in cash": ("نقدي", "70,000 ج\n", "نقدي 70,000", "نقدي : 70,000"),
                   "partly on the customer account": ("نقدي", "29,000", "نقدي 29,000", "على العميل", "3,000",
                                                       "على العميل 3,000", "رصيد"),
                   "split cash + InstaPay": ("نقدي", "InstaPay", "البنك الأهلي", "6,800", "15,000", "21,800")}
        for label, invoice in self.CASES.items():
            for style, page in self.pages(invoice):
                for detail in details[label]:
                    with self.subTest(case=label, style=style, detail=detail):
                        self.assertNotIn(detail, page)

    def test_the_total_and_the_amount_in_words_are_still_printed(self):
        for label, invoice in self.CASES.items():
            words = bill_overlay.money_in_words(D(str(invoice["net_amount"])))
            for style, page in self.pages(invoice):
                with self.subTest(case=label, style=style):
                    self.assertIn("مبلغ الفاتورة", page)
                    self.assertIn(words, page)

    def test_the_sale_total_box_hugs_its_text_and_nothing_else_moves(self):
        """Owner-approved micro-fix: only the bottom total box's HEIGHT shrinks (14.3 -> 11.29 proto mm)."""
        cal, c = BillCalibration(), bill_overlay.C_TYPOGRAPHY
        for label in ("partly on the customer account", "split cash + InstaPay", "fully paid in cash"):
            invoice = self.CASES[label]
            ops = compose(bill_overlay.build_overlay(invoice), cal, bill_overlay.STYLE_VARIANT_C)
            box = next(op for op in ops if op.kind == "box")
            old_height = cal.length(2 * c.money_line_h + 2 * bill_overlay.PROTO_MONEY_PAD_Y_TWO_LINES)     # 14.3
            with self.subTest(case=label):
                self.assertAlmostEqual(box.h, cal.length(bill_overlay.PROTO_MONEY_H_ONE_LINE))             # 11.29
                self.assertLess(box.h, old_height)
                self.assertAlmostEqual(old_height - box.h, cal.length(14.3 - 11.29))
                # same left edge and width as the item table; same top relationship to it
                table = [op for op in ops if op.region == "table" and op.kind == "line"]
                table_left = min(op.x for op in table)
                table_bottom = max(op.y + op.h for op in table)
                self.assertAlmostEqual(box.x, table_left)
                self.assertAlmostEqual(box.w, cal.length(bill_overlay.PROTO_TABLE_W))
                self.assertAlmostEqual(box.y, table_bottom + cal.length(bill_overlay.KARAT_STRIP_GAP), places=6)      # under the karat totals strip
                # the total and the words stay inside the box, vertically centred, nothing touches the border
                texts_in_box = [op for op in ops if op.region == "money" and op.kind == "text"]
                self.assertEqual(len(texts_in_box), 2)                         # no settlement line, no second row
                for op in texts_in_box:
                    self.assertGreater(op.y, box.y + cal.length(1.0))
                    self.assertLess(op.y + op.h, box.y + box.h - cal.length(1.0))
                    self.assertGreaterEqual(op.x, box.x)
                    self.assertLessEqual(op.x + op.w, box.x + box.w)
                top_gap = texts_in_box[0].y - box.y
                bottom_gap = (box.y + box.h) - (texts_in_box[0].y + texts_in_box[0].h)
                self.assertAlmostEqual(top_gap, bottom_gap, places=6)
                self.assertEqual(len([op for op in ops if op.kind == "box"]), 1)

    def test_the_table_scale_and_calibration_are_unchanged(self):
        cal = BillCalibration()
        self.assertEqual((cal.offset_x_mm, cal.offset_y_mm), (0.0, -6.0))
        self.assertAlmostEqual(cal.scale, 0.9428, places=3)
        self.assertEqual((bill_overlay.PROTO_TABLE_TOP, bill_overlay.PROTO_TABLE_HEADER_H,
                          bill_overlay.PROTO_TABLE_ROW_H, bill_overlay.PROTO_TABLE_X, bill_overlay.PROTO_MONEY_GAP),
                         (30.42, 14.11, 6.35, 27.53, 2.54))
        self.assertEqual(bill_overlay.MAX_SALE_ITEMS, 10)
        self.assertEqual((bill_overlay.PAPER_WIDTH_MM, bill_overlay.PAPER_HEIGHT_MM), (210.0, 148.0))
        # a BUY invoice keeps its two-line box
        row = invoice_row(net_direction="SHOP_PAYS_CUSTOMER", balance_after=-DEFERRED,
                          payments=[{"payment_id": "1", "payment_method_code": "PHYSICAL_CASH",
                                     "payment_method_name": "نقدي", "direction": "OUT", "amount": RECEIVED}])
        box = next(op for op in compose(bill_overlay.build_overlay(row), cal, bill_overlay.STYLE_VARIANT_C)
                   if op.kind == "box")
        self.assertAlmostEqual(box.h, cal.length(14.3))

    def test_a_shop_paid_buy_invoice_still_prints_its_paid_to_customer_line(self):
        row = invoice_row(net_direction="SHOP_PAYS_CUSTOMER", balance_after=-DEFERRED,
                          payments=[{"payment_id": "1", "payment_method_code": "PHYSICAL_CASH",
                                     "payment_method_name": "نقدي", "direction": "OUT", "amount": RECEIVED}])
        for style, page in self.pages(row):
            with self.subTest(style=style):
                self.assertIn("المدفوع للعميل", page)
                self.assertNotIn("المستلم من العميل", page)


class VariantCTests(unittest.TestCase):
    """The approved direction: same geometry as the prototype, clearer hierarchy."""

    def c_ops(self, invoice):
        return compose(bill_overlay.build_overlay(invoice), BillCalibration(), bill_overlay.STYLE_VARIANT_C)

    def test_default_style_is_variant_c_and_the_prototype_stays_available(self):
        self.assertEqual(bill_overlay.DEFAULT_BILL_STYLE, "variant_c")
        self.assertIn("prototype", bill_overlay.BILL_STYLES)
        service, _ = make_service()
        self.assertIn(service.style(), bill_overlay.BILL_STYLES)

    def test_same_boxes_rows_and_heights_as_the_prototype(self):
        invoice = invoice_row(lines=[sale_line(i) for i in range(10)])
        proto = compose(bill_overlay.build_overlay(invoice), BillCalibration(), "prototype")
        variant = self.c_ops(invoice)
        geometry = lambda ops, kind: sorted((round(o.x, 3), round(o.y, 3), round(o.w, 3), round(o.h, 3))
                                            for o in ops if o.kind == kind)
        for kind in ("line", "bar"):                                     # identical grid, rows and barcode
            self.assertEqual(geometry(proto, kind), geometry(variant, kind), kind)
        # The money box keeps its position and width; only its lines are taller (ink-checked 14.5 pt
        # total), and never by more than 2 x (6.0 - 4.66) prototype mm.
        (px, py, pw, ph), = geometry(proto, "box")
        (vx, vy, vw, vh), = geometry(variant, "box")
        self.assertEqual((px, py, pw), (vx, vy, vw))
        self.assertLessEqual(vh - ph, BillCalibration().length(2 * (6.0 - bill_overlay.PROTO_MONEY_LINE_H)) + 0.001)

    def test_total_amount_is_the_strongest_money_element(self):
        ops = self.c_ops(invoice_row())
        total = next(o for o in ops if o.spans and o.spans[0][0].startswith("مبلغ الفاتورة"))
        label, colon, amount = total.spans                                  # word, standalone colon, amount
        self.assertFalse(amount[2] or label[2])                           # owner: both regular; size carries it
        self.assertGreater(amount[1], label[1])
        others = [o for o in ops if o.region == "money" and o is not total]
        self.assertTrue(all(max((s[1] for s in o.spans), default=o.size_pt) < amount[1] for o in others))
        self.assertIn("\u206625,000\u2069 ج", amount[0])

    def test_payment_is_secondary_and_methods_tertiary(self):
        """BUY invoices keep their payment line and methods; a SALE prints neither (BUG-PRINT-03)."""
        ops = self.c_ops(invoice_row(net_direction="SHOP_PAYS_CUSTOMER", balance_after=-DEFERRED, payments=[
            {"payment_id": "1", "payment_method_code": "PHYSICAL_CASH", "payment_method_name": "نقدي",
             "direction": "OUT", "amount": D("6800.00")},
            {"payment_id": "2", "payment_method_code": "INSTAPAY", "payment_method_name": "InstaPay",
             "direction": "OUT", "amount": D("15000.00")},
            {"payment_id": "3", "payment_method_code": "MOBILE_WALLET", "payment_method_name": "محفظة",
             "direction": "OUT", "amount": D("0.00")}],
            payment_accounts=[{"payment_id": "2", "bank_account_id": "7", "bank_account_name": "البنك الأهلي"}]))
        page = joined(ops)
        self.assertIn("المدفوع للعميل", page)                              # a BUY invoice keeps its payment line
        self.assertNotIn("المستلم من العميل", page)
        self.assertIn("InstaPay - الأهلي \u206615,000\u2069", page)
        self.assertNotIn("محفظة", page)                                   # a zero-value method is not printed
        methods = next(o for o in ops if "InstaPay" in o.text)
        self.assertLess(methods.size_pt, BillCalibration().pt(bill_overlay.C_TYPOGRAPHY.total))
        self.assertGreater(methods.gray, 0)

    def test_customer_account_never_printed_in_variant_c(self):
        for direction, sign in (("CUSTOMER_PAYS_SHOP", 1), ("SHOP_PAYS_CUSTOMER", -1)):
            ops = self.c_ops(invoice_row(net_direction=direction, balance_after=sign * DEFERRED,
                                         payments=[{"payment_id": "1", "payment_method_code": "PHYSICAL_CASH",
                                                    "payment_method_name": "نقدي",
                                                    "direction": "IN" if sign > 0 else "OUT", "amount": RECEIVED}]))
            page = joined(ops)
            for private in ("على العميل", "3,200", "3200", "رصيد", "PARTIAL", "C000001"):
                self.assertNotIn(private, page)
            self.assertFalse(any(re.match(r"\s*للعميل", t) for t in texts(ops)))

    def test_arabic_headings_dominate_english(self):
        ops = self.c_ops(invoice_row())
        arabic = next(o for o in ops if o.text == "الصنف")
        english = next(o for o in ops if o.text == "Category")
        self.assertTrue(arabic.bold and not english.bold)
        self.assertGreater(arabic.size_pt, english.size_pt)
        self.assertGreater(english.gray, 0)
        self.assertLessEqual(english.y + english.h, arabic.y + BillCalibration().length(bill_overlay.PROTO_TABLE_HEADER_H))

    def test_subtle_grey_grid_and_only_real_rows(self):
        ops = self.c_ops(invoice_row(lines=[sale_line(i) for i in range(4)]))
        grid = [o for o in ops if o.kind in ("line", "box")]
        self.assertTrue(all(o.gray == 100 and abs(o.width_pt - BillCalibration().pt(0.8)) < 1e-9 for o in grid))
        horizontal = [o for o in ops if o.kind == "line" and o.h == 0]
        self.assertEqual(len(horizontal), 2 + 4 + 2)                      # no forced empty rows (+ the two lines of the karat totals strip)

    def test_missing_brand_is_a_dash_and_long_notes_never_grow_the_row(self):
        row = invoice_row(lines=[sale_line(0, factory_snapshot=None,
                                           notes="فص زركون أزرق مع نقش الاسم على الوجه الداخلي للخاتم")])
        ops = self.c_ops(row)
        self.assertIn("—", texts(ops))
        self.assertNotIn("NA", texts(ops))
        note = next(o for o in ops if o.text.startswith("فص زركون"))
        self.assertAlmostEqual(note.h, BillCalibration().length(bill_overlay.PROTO_TABLE_ROW_H))
        self.assertGreater(note.min_pt, 0)                                # one step smaller, then "…"

    def test_old_gold_is_never_a_row_in_variant_c(self):
        ops = self.c_ops(invoice_row(lines=[sale_line(0), old_gold_line(0), old_gold_line(1)]))
        serials = [o.text for o in ops if o.region == "table" and o.text.isdigit() and len(o.text) <= 2]
        self.assertNotIn("2", serials)

    def test_variant_c_paints_without_images(self):
        from PySide6.QtGui import QGuiApplication, QImage, QPainter
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        QGuiApplication.instance() or QGuiApplication([])
        image = QImage(840, 592, QImage.Format_RGB32)
        painter = QPainter(image)
        try:
            bill_overlay.paint(painter, self.c_ops(invoice_row(lines=[sale_line(i) for i in range(10)])), 4.0)
        finally:
            painter.end()



class EnlargedTypographyTests(unittest.TestCase):
    """The owner's review of the first physical sheet: same geometry, larger text, still 10 rows."""

    def ops(self, invoice, typography=None):
        return compose(bill_overlay.build_overlay(invoice), BillCalibration(), bill_overlay.STYLE_VARIANT_C,
                       typography)

    def test_enlarged_is_the_production_typography_and_v1_is_preserved(self):
        t, v1 = bill_overlay.C_TYPOGRAPHY, bill_overlay.C_TYPE_PRINTED_V1
        self.assertIs(t, bill_overlay.C_TYPE_ENLARGED)
        self.assertEqual((v1.name, v1.body, v1.total, v1.heading_ar), (10.5, 10.0, 12.5, 11.0))   # the printed sheet
        self.assertEqual((t.name, t.address, t.date_time, t.number), (13.0, 12.0, 12.0, 12.5))
        self.assertEqual((t.heading_ar, t.heading_en, t.body, t.notes_min), (12.0, 9.0, 11.0, 9.0))
        self.assertEqual((t.total, t.paid, t.methods, t.words), (14.5, 13.0, 10.5, 11.0))

    def test_hierarchy_total_over_paid_over_methods_and_name_over_label(self):
        t = bill_overlay.C_TYPOGRAPHY
        self.assertGreater(t.total, t.paid)
        self.assertGreater(t.paid, t.methods)
        self.assertGreater(t.name, t.label)
        self.assertGreater(t.total, t.total_label)
        self.assertGreater(t.heading_ar, t.heading_en)

    def test_geometry_of_rows_and_table_is_unchanged(self):
        invoice = invoice_row(lines=[sale_line(i) for i in range(10)])
        v1 = self.ops(invoice, bill_overlay.C_TYPE_PRINTED_V1)
        big = self.ops(invoice)
        table = lambda ops: sorted((round(o.x, 3), round(o.y, 3), round(o.w, 3), round(o.h, 3))
                                   for o in ops if o.kind == "line")
        self.assertEqual(table(v1), table(big))                                 # same grid, same 6.35 mm rows
        self.assertEqual(len(bill_overlay.build_overlay(invoice).rows), 10)

    def test_ten_rows_and_the_money_box_still_clear_the_footer_line(self):
        ops = self.ops(invoice_row(lines=[sale_line(i) for i in range(10)]))
        bottom = max(o.y + o.h for o in ops)
        self.assertGreaterEqual(125.0 - bottom, 8.0)                            # ≈ 8.55 mm measured
        self.assertTrue(validate(ops, BillCalibration(), (4.233, 4.233, 205.767, 143.767)))

    def test_long_names_step_down_before_any_ellipsis(self):
        ops = self.ops(invoice_row(customer_name_snapshot="عبد الرحمن محمد عبد العزيز الشرقاوي"))
        name = next(o for o in ops if o.spans and o.spans[0][0].startswith("الاسم"))
        self.assertGreater(name.min_pt, 0)
        self.assertEqual(name.min_pt, BillCalibration().pt(bill_overlay.C_TYPOGRAPHY.name_min))

    def test_payment_line_keeps_the_amount_and_shortens_the_bank(self):
        self.assertEqual(bill_overlay.short_account_name("البنك الأهلي المصري - فرع القناطر"), "الأهلي المصري")
        self.assertEqual(bill_overlay.short_account_name("CIB"), "CIB")
        row = invoice_row(net_direction="SHOP_PAYS_CUSTOMER", balance_after=-DEFERRED, payments=[
            {"payment_id": "1", "payment_method_code": "PHYSICAL_CASH", "payment_method_name": "نقدي",
             "direction": "OUT", "amount": D("6800.00")},
            {"payment_id": "2", "payment_method_code": "INSTAPAY", "payment_method_name": "InstaPay",
             "direction": "OUT", "amount": D("15000.00")}],
            payment_accounts=[{"payment_id": "2", "bank_account_name": "البنك الأهلي المصري - فرع القناطر"}])
        page = joined(self.ops(row))
        self.assertIn("InstaPay - الأهلي المصري ⁦15,000⁩", page)
        self.assertNotIn("فرع القناطر", page)



class FinalWeightTests(unittest.TestCase):
    """The owner's notes on the enlarged physical sheet: bold labels, words and methods — same sizes."""

    def test_header_labels_words_and_methods_are_bold_without_growing(self):
        t = bill_overlay.C_TYPOGRAPHY
        ops = compose(bill_overlay.build_overlay(invoice_row(net_direction="SHOP_PAYS_CUSTOMER", balance_after=-DEFERRED, payments=[
            {"payment_id": "1", "payment_method_code": "PHYSICAL_CASH", "payment_method_name": "نقدي",
             "direction": "OUT", "amount": D("6800.00")},
            {"payment_id": "2", "payment_method_code": "INSTAPAY", "payment_method_name": "InstaPay",
             "direction": "OUT", "amount": D("15000.00")}])), BillCalibration(), bill_overlay.STYLE_VARIANT_C)
        pt = BillCalibration().pt
        for label in ("الاسم", "العنوان", "التاريخ", "الوقت"):
            span = next(o.spans[0] for o in ops if o.spans and o.spans[0][0].startswith(label))
            self.assertTrue(span[2], label)
            self.assertAlmostEqual(span[1], pt(t.label))
        words = next(o for o in ops if o.text.endswith("جنيها"))
        methods = next(o for o in ops if "InstaPay" in o.text and not o.spans)
        self.assertTrue(words.bold and methods.bold)
        self.assertEqual((words.size_pt, methods.size_pt), (pt(t.words), pt(t.methods)))
        total = next(o for o in ops if o.spans and o.spans[0][0].startswith("مبلغ الفاتورة")).spans[2]
        self.assertGreater(total[1], max(words.size_pt, methods.size_pt))   # the total stays the strongest



class HeaderSeparatorTests(unittest.TestCase):
    """Owner (2026-10-02): "Label : Value" is drawn as three independent runs — Arabic word, a standalone
    colon run, the value — so bidi can never move the colon. Only the runs changed (no geometry)."""
    COLON = " : "

    def ops(self, **overrides):
        return compose(bill_overlay.build_overlay(invoice_row(**overrides)), BillCalibration(),
                       bill_overlay.STYLE_VARIANT_C)

    def header(self, **overrides):
        return {o.spans[0][0]: [p[0] for p in o.spans] for o in self.ops(**overrides) if o.spans and o.region == "header"}

    def test_the_four_header_fields_are_label_colon_value_runs(self):
        header = self.header()
        self.assertEqual(header["الاسم"], ["الاسم", self.COLON, "سليا محمد"])
        self.assertEqual(header["العنوان"], ["العنوان", self.COLON, "القناطر"])
        self.assertEqual(header["التاريخ"], ["التاريخ", self.COLON, "⁦26-09-2026⁩"])     # one LTR unit
        self.assertEqual(header["الوقت"], ["الوقت", self.COLON, "⁦22:47⁩"])
        for runs in header.values():
            self.assertNotIn(":", runs[0])                         # never a colon inside the Arabic run

    def test_long_and_empty_customer_fields(self):
        long_name = "عبد الرحمن محمد عبد العزيز الشرقاوي"
        header = self.header(customer_name_snapshot=long_name, place_snapshot="")
        self.assertEqual(header["الاسم"][2], long_name)
        self.assertEqual(header["العنوان"][2], "—")

    def test_no_leader_or_old_separator_anywhere(self):
        for o in self.ops():
            text = "".join(p[0] for p in o.spans) if o.spans else (o.text or "")
            self.assertNotIn(":-", text)
            self.assertNotIn("..", text)
            self.assertNotIn("…", text)
        number = next(o for o in self.ops() if o.region == "header" and o.text == "26092699")
        self.assertFalse(number.spans)

    def test_total_line_is_label_colon_amount_runs(self):
        for amount, printed in (("950", "950"), ("23175", "23,175"), ("1234567", "1,234,567"),
                                ("23175.50", "23,175.50")):
            with self.subTest(amount):
                ops = self.ops(net_amount=Decimal(amount))
                total = next(o for o in ops if o.spans and o.spans[0][0] == "مبلغ الفاتورة داخل")
                self.assertEqual([p[0] for p in total.spans], ["مبلغ الفاتورة داخل", self.COLON, "⁦" + printed + "⁩ ج"])
                self.assertEqual(total.align, "right")

    def test_runs_paint_right_to_left_in_order(self):
        """Offscreen paint: the label is rightmost, the colon next, the value leftmost; nothing overlaps."""
        from PySide6.QtGui import QGuiApplication, QImage, QPainter
        QGuiApplication.instance() or QGuiApplication([])
        bill_overlay.ensure_fonts()
        ops = [o for o in self.ops(customer_name_snapshot="عبد الرحمن محمد عبد العزيز الشرقاوي")
               if o.spans and o.spans[0][0] in ("الاسم", "مبلغ الفاتورة داخل")]
        image = QImage(2480, 1748, QImage.Format_RGB32)
        painter = QPainter(image)
        drawn, original = [], QPainter.drawText

        def record(self_, rect, text, *rest):
            drawn.append((text, rect.left(), rect.right()))
            return original(self_, rect, text, *rest)
        with patch.object(QPainter, "drawText", record):
            bill_overlay.paint(painter, ops, 2480 / 210.0)
        painter.end()
        total_at = next(i for i, d in enumerate(drawn) if d[0] == "مبلغ الفاتورة داخل")      # the long name may take a fourth piece (its second line), so find the total's group
        for start in (0, total_at):
            (label, l0, r0), (colon, l1, r1), (value, l2, r2) = drawn[start:start + 3]
            self.assertEqual(colon, self.COLON)
            self.assertGreaterEqual(l0 + 0.01, r1)                  # colon wholly left of the label
            self.assertGreaterEqual(l1 + 0.01, r2)                  # value wholly left of the colon

    def test_label_weight_size_and_geometry_are_unchanged(self):
        t = bill_overlay.C_TYPOGRAPHY
        ops = self.ops(lines=[sale_line(i) for i in range(10)], customer_name_snapshot="عبد الرحمن محمد عبد العزيز الشرقاوي")
        for o in ops:
            if o.spans and o.region == "header":
                self.assertTrue(o.spans[0][2])                                   # still bold
                self.assertAlmostEqual(o.spans[0][1], BillCalibration().pt(t.label))
        name = next(o for o in ops if o.spans and o.spans[0][0].startswith("الاسم"))
        self.assertGreater(name.min_pt, 0)                                      # long names still step down / elide
        bottom = max(o.y + o.h for o in ops)
        self.assertLess(bottom, 117.5)                                          # still inside the same sheet (with the karat totals strip)
        # The bottom total box of a SALE now hugs its text (one-line box, 11.29 proto mm instead of 14.3):
        # 10 rows end at 113.12 mm physical, about 2.8 mm higher than before. Owner-approved, 2026-10-05.
        self.assertAlmostEqual(bottom, 116.76, delta=0.05)                    # 113.12 + the 3.64 mm of the karat totals strip


class CorrectedInvoiceReprintTests(unittest.TestCase):
    """Owner 2026-11-17: a settlement-corrected invoice (FC) is reprinted at its LATEST settlement (invoice 26111713: 34,385 corrected to 34,350)."""
    class FakeCorrections:
        chain = []
        def __init__(self, connection):
            pass
        def invoice_settlement_chain(self, invoice_id):
            return self.chain
        def bank_account_names(self, ids):
            return {"7": "البنك الأهلي"}

    @staticmethod
    def corrected(after_legs, settled):
        import json
        return {"correction_id": 1, "chain_sequence": 1, "money_direction": "IN", "settled_total": Decimal(settled),
                "before_json": json.dumps({"legs": [{"method_code": "PHYSICAL_CASH", "amount": "34385"}], "account": "0", "direction": "IN"}),
                "after_json": json.dumps({"legs": after_legs, "account": "0", "direction": "IN"})}

    def reprint_ops(self, chain):
        invoice = invoice_row(net_amount=Decimal("34385.00"), net_direction="CUSTOMER_PAYS_SHOP", payments=[
            {"payment_id": "1", "payment_method_code": "PHYSICAL_CASH", "payment_method_name": "نقدي", "direction": "IN", "amount": Decimal("34385.00")}])
        invoice["record_origin"] = "NATIVE"
        self.FakeCorrections.chain = chain
        repo = type("R", (), {"connection": object()})()
        with patch("repositories.correction_repository.CorrectionRepository", self.FakeCorrections):
            fixed = InvoicePrintService._after_corrections(repo, 1, invoice)
        return invoice, fixed, ops_for(fixed)

    def test_the_total_and_the_single_payment_follow_the_latest_settlement(self):
        invoice, fixed, ops = self.reprint_ops([self.corrected([{"method_code": "PHYSICAL_CASH", "bank_account_id": None, "amount": "34350"}], "34350")])
        page = joined(ops)
        self.assertIn("34,350", page)
        self.assertNotIn("34,385", page)
        self.assertEqual(invoice["net_amount"], Decimal("34385.00"))                      # the stored invoice dict is untouched
        self.assertEqual(fixed["net_amount"], Decimal("34350.00"))

    def test_a_split_correction_prints_its_own_legs_with_the_bank_account(self):
        _, fixed, ops = self.reprint_ops([self.corrected([{"method_code": "PHYSICAL_CASH", "bank_account_id": None, "amount": "20000"},
                                                          {"method_code": "INSTAPAY", "bank_account_id": 7, "amount": "14350"}], "34350")])
        self.assertEqual([(p["payment_method_code"], p["amount"]) for p in fixed["payments"]], [("PHYSICAL_CASH", Decimal("20000")), ("INSTAPAY", Decimal("14350"))])
        self.assertEqual(fixed["payment_accounts"], [{"payment_id": "fc1", "bank_account_name": "البنك الأهلي"}])

    def test_an_invoice_without_corrections_or_a_failing_read_prints_as_stored(self):
        invoice, fixed, _ = self.reprint_ops([])
        self.assertIs(fixed, invoice)
        with patch("repositories.correction_repository.CorrectionRepository", side_effect=RuntimeError("db down")):
            self.assertIs(InvoicePrintService._after_corrections(type("R", (), {"connection": object()})(), 1, invoice), invoice)


class SharePdfTests(unittest.TestCase):
    """The invoice as a PDF on the shop's letterhead, to send to the customer on WhatsApp (owner 2026-11-13)."""

    def test_the_pdf_is_written_on_the_letterhead_and_nothing_is_printed_or_saved(self):
        import tempfile
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.instance() or QGuiApplication([])
        jobs = []
        service, state = make_service(invoices={"42": mixed_row()}, print_document=lambda ops: (jobs.append(ops), (True, "ok", None))[1])
        with tempfile.TemporaryDirectory() as folder:
            path, number, problem = service.share_pdf("42", folder=folder)
            self.assertEqual(problem, "")
            self.assertTrue(path.endswith(".pdf") and os.path.getsize(path) > 50_000)   # the letterhead picture is inside
            with open(path, "rb") as handle:
                self.assertTrue(handle.read(5).startswith(b"%PDF"))
            plain = os.path.getsize(path)
            service.share_pdf("42", sale_total=True, folder=folder)
            self.assertEqual(len(os.listdir(folder)), 2)                                 # the full-total paper is a separate file
        self.assertEqual(jobs, [])                                                       # nothing went to a printer
        self.assertNotIn("events", state)                                                # nothing written to the database
        self.assertGreater(plain, 0)

    def test_the_pdf_is_always_in_the_old_programs_look_whatever_the_workstation_prints_with(self):
        """Owner 2026-11-13: what the customer receives uses the old look; the printed paper still follows Settings > الطباعة."""
        import tempfile
        from unittest.mock import patch
        from PySide6.QtGui import QGuiApplication
        QGuiApplication.instance() or QGuiApplication([])
        seen = []
        real = bill_overlay.compose
        service, _ = make_service(invoices={"42": mixed_row()}, style=bill_overlay.STYLE_VARIANT_C)
        with patch.object(bill_overlay, "compose", lambda overlay, calibration=None, style=bill_overlay.STYLE_PROTOTYPE, typography=None: (seen.append(style), real(overlay, calibration, style, typography))[1]):
            with tempfile.TemporaryDirectory() as folder:
                self.assertEqual(service.share_pdf("42", folder=folder)[2], "")
            service.compose(service._invoice_data("42"))                                  # the paper keeps the workstation's choice
        self.assertEqual(seen, [bill_overlay.STYLE_PROTOTYPE, bill_overlay.STYLE_VARIANT_C])

    def test_the_letterhead_picture_is_opaque_a4_a5_landscape(self):
        """A picture with an alpha channel turned black inside the PDF: the asset must be flattened onto white."""
        from PySide6.QtGui import QGuiApplication, QImage
        QGuiApplication.instance() or QGuiApplication([])
        from services.invoice_print_service import PAPER_IMAGE
        picture = QImage(PAPER_IMAGE)
        self.assertFalse(picture.isNull())
        self.assertFalse(picture.hasAlphaChannel())
        self.assertAlmostEqual(picture.width() / picture.height(), 210 / 148, places=2)

    def test_a_save_only_old_gold_invoice_has_no_pdf(self):
        from tests.test_invoice_print_service import invoice_row as row
        service, _ = make_service(invoices={"7": row(lines=[{"line_type": "BUY_OLD_GOLD", "item_name_snapshot": "كسر",
                                                            "weight_grams": Decimal("5"), "karat_value": 21, "quantity": 1}])})
        path, _, problem = service.share_pdf("7", folder=os.getcwd())
        self.assertIsNone(path)
        self.assertTrue(problem)


class ShopStampTests(unittest.TestCase):
    """The stamp (and the seller's name beside it) always sits on the amount-in-words box, in its empty middle after the Arabic words, whatever the number of rows (owner 2026-11-16)."""

    def test_a_short_table_hangs_the_stamp_from_the_amount_box_under_the_qty_column(self):
        for count in (1, 3, 6):
            ops = ops_for(invoice_row(lines=[sale_line(i) for i in range(count)]))
            stamped = bill_overlay.with_stamp(ops)
            stamp = stamped[-1]
            words = min((op for op in ops if op.region == "money" and op.kind == "text"), key=lambda op: op.x)
            box = next(op for op in ops if op.region == "money" and op.kind == "box")
            self.assertEqual(stamp.kind, "stamp", count)
            self.assertGreaterEqual(stamp.y, max(op.y + op.h for op in ops if op.region == "table"), count)   # never over a printed row
            self.assertAlmostEqual(stamp.y, box.y + box.h - bill_overlay.STAMP_TOUCH_MM, delta=0.05, msg=count)  # hangs from the amount box's bottom line, the words stay clear
            qty_centre = BillCalibration().x(bill_overlay.PROTO_TABLE_X + bill_overlay.PROTO_COLUMNS[0][3] + bill_overlay.PROTO_COLUMNS[1][3] / 2)
            self.assertAlmostEqual(stamp.x + stamp.w / 2, qty_centre, delta=0.05, msg=count)                 # centred under the «العدد» column
            self.assertLessEqual(stamp.y + stamp.h, BillCalibration().lower_gold_y_mm, count)
            self.assertEqual(stamped[:len(ops)], list(ops))                   # nothing printed is moved

    def test_a_full_sheet_puts_the_stamp_on_the_amount_words_box_after_the_words_and_below_the_last_row(self):
        for style in (bill_overlay.STYLE_PROTOTYPE, bill_overlay.STYLE_VARIANT_C):
            ops = compose(bill_overlay.build_overlay(invoice_row(lines=[sale_line(i) for i in range(10)])), BillCalibration(), style)
            stamp = next(op for op in bill_overlay.with_stamp(ops) if op.kind == "stamp")
            table_bottom = max(op.y + op.h for op in ops if op.region == "table")
            words = min((op for op in ops if op.region == "money" and op.kind == "text"), key=lambda op: op.x)
            self.assertGreaterEqual(stamp.y, table_bottom, style)               # never over a printed row
            self.assertGreater(stamp.x, words.x + 17, style)                    # after the Arabic words, never over them
            self.assertLessEqual(stamp.y + stamp.h, BillCalibration().lower_gold_y_mm, style)
            self.assertGreaterEqual(stamp.h, bill_overlay.STAMP_PREFERRED_H_MM - 0.01, style)

    def test_the_pdf_contains_the_stamp_image(self):
        ops = ops_for(invoice_row())
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            plain = write_pdf(ops, os.path.join(folder, "a.pdf"))
            size_with = os.path.getsize(plain)
            self.assertGreater(size_with, 20_000)                              # the stamp picture is embedded


class WhatsappNumberTests(unittest.TestCase):
    def test_egyptian_numbers_become_international(self):
        from app.viewmodels.invoice_history_viewmodel import whatsapp_number
        for raw in ("01012345678", "+20 101 234 5678", "0020 10-1234-5678", "201012345678"):
            self.assertEqual(whatsapp_number(raw), "201012345678", raw)
        for raw in ("", None, "123", "0212345678", "05012345678"):
            self.assertEqual(whatsapp_number(raw), "", raw)


if __name__ == "__main__":
    unittest.main()


class ReprintAfterExchangeTests(unittest.TestCase):
    """The reprint shows the pieces CURRENT after an effective exchange, with the exchange difference in the total; the stored invoice is untouched."""

    class Repo:
        def __init__(self, connection):
            pass

        def exchange_notes(self, ids):
            return {"42": [{"occurred_at": None, "signed_amount": D("15005.00"), "returned": ["7"],
                            "replacements": [{"item_id": "9", "karat": 21, "weight": D("15.000"), "name": "أسورة"}]}]}

    class Invoices:
        connection = object()

    def invoice(self):
        old = sale_line(0, line_id="1", inventory_item_id="7", item_name_snapshot="أسورة", weight_grams=D("12.760"))
        keep = sale_line(1, line_id="2", inventory_item_id="8", item_name_snapshot="خاتم")
        return invoice_row(lines=[old, keep], net_amount=D("127000.00"))

    def test_returned_piece_is_replaced_and_the_total_includes_the_difference(self):
        with patch("repositories.invoice_lifecycle_repository.InvoiceLifecycleRepository", self.Repo):
            result = InvoicePrintService._after_exchanges(self.Invoices(), "42", self.invoice())
        self.assertEqual([(l["item_name_snapshot"], l["weight_grams"]) for l in result["lines"]], [("خاتم", D("3.600")), ("أسورة", D("15.000"))])
        self.assertEqual(result["net_amount"], D("142005.00"))
        self.assertEqual(bill_overlay.build_overlay(result).rows[1].weight, "15.000")

    def test_without_an_exchange_or_with_a_failure_the_invoice_is_unchanged(self):
        class Boom(self.Repo):
            def exchange_notes(self, ids):
                raise RuntimeError("x")
        original = self.invoice()
        with patch("repositories.invoice_lifecycle_repository.InvoiceLifecycleRepository", Boom):
            self.assertIs(InvoicePrintService._after_exchanges(self.Invoices(), "42", original), original)
        self.assertIs(InvoicePrintService._after_exchanges(object(), "42", original), original)


class KaratTotalsStripTests(unittest.TestCase):
    """The per-karat totals strip above the amount box (owner 2026-11-16): one cell per karat present, 21 then 18 then 24, the summed weights."""

    def build(self, lines, style=bill_overlay.STYLE_PROTOTYPE):
        overlay = bill_overlay.build_overlay(invoice_row(lines=lines))
        return overlay, compose(overlay, BillCalibration(), style)

    def test_the_totals_are_summed_per_karat_in_the_owners_order(self):
        lines = [sale_line(0, karat_value=18, weight_grams=D("2.000")), sale_line(1, karat_value=24, weight_grams=D("1.250")),
                 sale_line(2, karat_value=21, weight_grams=D("3.600")), sale_line(3, karat_value=21, weight_grams=D("4.000"))]
        overlay, _ = self.build(lines)
        self.assertEqual(overlay.extra["karat_totals"], (("21", "7.600"), ("18", "2.000"), ("24", "1.250")))
        self.assertEqual(bill_overlay.karat_totals_cells(overlay),
                         [("إجمالي عيار 21", "⁦" + "7.600" + "⁩ جرام"), ("إجمالي عيار 18", "⁦" + "2.000" + "⁩ جرام"), ("إجمالي عيار 24", "⁦" + "1.250" + "⁩ جرام")])

    def test_the_strip_is_printed_between_the_table_and_the_box_in_both_styles(self):
        for style in bill_overlay.BILL_STYLES:
            lines = [sale_line(0, karat_value=18), sale_line(1, karat_value=21)]
            overlay, ops = self.build(lines, style)
            page = joined(ops)
            self.assertIn("إجمالي عيار 21", page, style)
            self.assertIn("إجمالي عيار 18", page, style)
            self.assertNotIn("إجمالي عيار 24", page, style)                    # only the karats present
            box = next(op for op in ops if op.kind == "box")
            strip_texts = [op for op in ops if op.kind == "text" and "إجمالي عيار" in op.text]
            self.assertEqual(len(strip_texts), 2, style)
            self.assertLess(max(op.y + op.h for op in strip_texts), box.y, style)
            body_bottom = max(op.y + op.h for op in ops if op.region == "table" and "إجمالي عيار" not in op.text and op.kind == "text")
            self.assertGreater(min(op.y for op in strip_texts), body_bottom - 0.01, style)
            self.assertTrue(validate(ops, BillCalibration()), style)

    def test_an_overlay_without_sale_rows_has_no_strip(self):
        overlay = bill_overlay.build_overlay(invoice_row(lines=[old_gold_line(0)]))
        self.assertEqual(overlay.extra["karat_totals"], ())
        self.assertEqual(bill_overlay.karat_totals_cells(overlay), [])
