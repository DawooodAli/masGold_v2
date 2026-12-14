"""Owner 2026-12-14: «إقرار بيع مشغولات ذهبية» on white A5 portrait, filled from the invoice's scrap lines."""
import os
import tempfile
import unittest
from datetime import datetime
from decimal import Decimal as D

from services import scrap_declaration as sd


def preview_line(price, gross, discount, total, **extra):
    return {"gold_price_per_gram": price, "gross_total": gross, "discount_amount": discount, "line_total": total, **extra}


class DeclarationDataTests(unittest.TestCase):
    def build(self, olds, preview, name="  محمد علي  "):
        return sd.declaration_data(name, datetime(2026, 12, 14, 13, 5), olds, preview)

    def test_rows_come_from_the_scrap_lines_with_the_discount_as_a_percent(self):
        data = self.build([{"karat": 21, "weight": "10.00", "scrap_kind": ""}],
                          [preview_line("6200.00", "62000.00", "930.00", "61070.00")])
        self.assertEqual(data.customer_name, "محمد علي")
        self.assertEqual(data.date_text, "14-12-2026")
        row = data.rows[0]
        self.assertEqual((row.item, row.weight, row.price, row.discount, row.amount),
                         ("كسر عيار 21", "10.00", "6,200", "1.5%", "61,070"))
        self.assertEqual(data.total, "61,070")

    def test_pounds_and_bars_name_their_kind_and_show_no_percent(self):
        data = self.build([{"karat": 21, "weight": "8", "scrap_kind": "POUND"},
                           {"karat": 24, "weight": "5.5", "scrap_kind": "BAR"}],
                          [preview_line("6200", "49600", "0", "49800"), preview_line("7100", "39050", "0", "39200")])
        self.assertEqual([(r.item, r.discount) for r in data.rows], [("جنيهات عيار 21", "—"), ("سبائك عيار 24", "—")])
        self.assertEqual(data.total, "89,000")

    def test_without_a_calculated_preview_there_is_nothing_to_print(self):
        with self.assertRaises(ValueError):
            self.build([{"karat": 21, "weight": "10", "scrap_kind": ""}], [])
        with self.assertRaises(ValueError):
            self.build([], [])

    def test_the_total_is_exact_decimal_arithmetic(self):
        data = self.build([{"karat": 18, "weight": "1.10", "scrap_kind": ""}] * 3,
                          [preview_line("5320.10", "5852.11", "87.78", "5764.33")] * 3)
        self.assertEqual(data.total, "17,295")                 # 17,292.99 shown whole (multiples of 5), like the invoice
        self.assertEqual(data.total_exact, D("17292.99"))


    def test_a_typed_total_replaces_the_calculated_one_exactly_as_typed(self):
        # Owner 2026-12-14: the printed total is what the cashier typed, not the program's figure.
        olds = [{"karat": 21, "weight": "10.00", "scrap_kind": ""}]
        preview = [preview_line("6200.00", "62000.00", "930.00", "61070.00")]
        data = sd.declaration_data("محمد", datetime(2026, 12, 14), olds, preview, typed_total=D("61142"))
        self.assertEqual((data.total, data.total_exact), ("61,142", D("61142")))
        self.assertEqual(data.rows[0].amount, "61,070")          # the rows stay the calculated lines
        cents = sd.declaration_data("محمد", datetime(2026, 12, 14), olds, preview, typed_total=D("61142.50"))
        self.assertEqual(cents.total, "61,142.50")
        zero = sd.declaration_data("محمد", datetime(2026, 12, 14), olds, preview, typed_total=D("0"))
        self.assertEqual(zero.total, "61,070")                   # nothing typed yet: the calculated total


class DeclarationDrawingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtWidgets import QApplication
        cls.app = QApplication.instance() or QApplication([])

    def test_the_pdf_is_one_a5_portrait_page(self):
        data = sd.declaration_data("محمد", datetime(2026, 12, 14), [{"karat": 21, "weight": "3", "scrap_kind": ""}],
                                   [preview_line("6200", "18600", "279", "18321")])
        path = os.path.join(tempfile.mkdtemp(), "d.pdf")
        sd.write_pdf(data, path)
        with open(path, "rb") as f:
            body = f.read()
        self.assertTrue(body.startswith(b"%PDF"))
        self.assertEqual(body.count(b"/Type /Page\n") + body.count(b"/Type /Page "), 1)
        self.assertIn(b"/MediaBox [0 0 420", body)            # 148 x 210 mm = 420 x 595 pt: portrait

    def test_many_lines_still_fit_on_one_page(self):
        olds = [{"karat": 21, "weight": "1", "scrap_kind": ""}] * 12
        data = sd.declaration_data("محمد", datetime(2026, 12, 14), olds, [preview_line("6200", "6200", "93", "6107")] * 12)
        sd.write_pdf(data, os.path.join(tempfile.mkdtemp(), "d.pdf"))   # no error: rows shrink to fit


if __name__ == "__main__":
    unittest.main()
