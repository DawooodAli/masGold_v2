"""Owner 2026-11-28: the cash gold trades made through market custody with a supplier (054 purchases, 053 sales) are shown on his page. Read only: no supplier
account movement exists for them, so his gold / making positions stay exactly as they are. Services over the in-memory fakes (no window, no database)."""
from datetime import date, datetime
from decimal import Decimal as D
import unittest

from app.viewmodels.supplier_viewmodel import cash_trade_row
from tests.supplier_fakes import build


class CashTradesTests(unittest.TestCase):
    def setUp(self):
        self.db, _, _, self.suppliers, _ = build()
        self.sid = int(self.suppliers.create_supplier("المتحدة", karat_id=1))
        self.other = int(self.suppliers.create_supplier("مورد آخر", karat_id=1))
        db = self.db
        db.cash_buys += [
            {"entry_id": 11, "trip_id": 11, "entry_no": 2, "trade_date": date(2026, 11, 27), "created_at": datetime(2026, 11, 27, 18, 0), "total_price": D("602500.00"),
             "reference": "", "vendor_party_id": self.sid},
            {"entry_id": 12, "trip_id": 11, "entry_no": 3, "trade_date": date(2026, 11, 20), "created_at": datetime(2026, 11, 20, 12, 0), "total_price": D("100.00"),
             "reference": "R-1", "vendor_party_id": self.other}]
        db.cash_buy_lines += [
            {"entry_id": 11, "line_no": 1, "karat_value": 21, "weight_grams": D("60.000"), "line_price": D("372000.00")},
            {"entry_id": 11, "line_no": 2, "karat_value": 18, "weight_grams": D("40.500"), "line_price": D("230500.00")},
            {"entry_id": 12, "line_no": 1, "karat_value": 21, "weight_grams": D("1.000"), "line_price": D("100.00")}]
        db.cash_sales += [
            {"entry_id": 15, "trip_id": 11, "entry_no": 6, "trade_date": date(2026, 11, 28), "created_at": datetime(2026, 11, 28, 9, 0), "source_kind": "CUSTODY_LOT",
             "karat_value": None, "fineness_permille": D("905.0"), "weight_grams": D("25.250"), "total_price": D("160000.00"), "reference": "S-9", "buyer_party_id": self.sid}]

    def detail(self, sid=None):
        return self.suppliers.supplier_detail(str(sid or self.sid))

    def test_the_supplier_sees_only_his_own_purchases_and_sales_newest_first(self):
        rows = self.detail()["cash_trades"]
        self.assertEqual([(r["kind"], r["entry_id"], r["code"]) for r in rows], [("SELL", "15", "MT000011-6"), ("BUY", "11", "MT000011-2")])
        self.assertEqual([r["entry_id"] for r in self.detail(self.other)["cash_trades"]], ["12"])

    def test_a_purchase_adds_its_lines_and_a_sale_of_a_bar_names_its_fineness(self):
        sell, buy = self.detail()["cash_trades"]
        self.assertEqual(buy["weight"], D("100.500"))
        self.assertEqual(buy["total_price"], D("602500.00"))
        self.assertEqual([(l["karat"], l["weight"]) for l in buy["lines"]], [(21, D("60.000")), (18, D("40.500"))])
        self.assertEqual((sell["lines"][0]["karat"], sell["lines"][0]["fineness"], sell["reference"]), (None, D("905.0"), "S-9"))

    def test_a_reversed_trade_is_marked_and_the_account_positions_are_untouched(self):
        self.db.corrections.append({"source_type": "MARKET_TRIP_ENTRY", "source_id": "11", "correction_type": "FULL_REVERSAL", "correction_id": "1"})
        sell, buy = self.detail()["cash_trades"]
        self.assertTrue(buy["reversed"])
        self.assertFalse(sell["reversed"])
        balances = self.detail()["balances"]
        self.assertEqual((balances["gold_balance"], balances["making"]), (D("0"), D("0")))              # no supplier account movement was posted for any trade
        self.assertEqual(self.db.gold, [])
        self.assertEqual(self.db.making, [])

    def test_the_display_rows_are_worded_for_the_owner(self):
        sell, buy = self.detail()["cash_trades"]
        row = cash_trade_row(buy)
        self.assertEqual((row["kindText"], row["code"], row["weight"]), ("شراء ذهب من المورد", "MT000011-2", "100.500 جرام"))
        self.assertIn("عيار 21: 60.000 جرام", row["detail"])
        self.assertIn("عيار 18: 40.500 جرام", row["detail"])
        self.assertIn("602,500", row["total"])
        sale = cash_trade_row(sell)
        self.assertEqual(sale["kindText"], "بيع ذهب للمورد")
        self.assertIn("سبيكة بعيار فعلي 905.0 بالألف", sale["detail"])
        reversed_row = cash_trade_row({**buy, "reversed": True})
        self.assertEqual(reversed_row["state"], "معكوسة بعملية عكس")
        self.assertEqual(row["state"], "")

    def test_a_supplier_without_trades_has_an_empty_list(self):
        third = int(self.suppliers.create_supplier("ثالث", karat_id=1))
        self.assertEqual(self.detail(third)["cash_trades"], [])


if __name__ == "__main__":
    unittest.main()
