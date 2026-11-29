"""Morning brief: the three read-only queries of DashboardRepository (SQL text and shapes through a fake connection, no database)."""
import unittest

from repositories.dashboard_repository import DashboardRepository


class Recorder:
    def __init__(self, rows=None, one=None):
        self.seen, self.rows, self.one = [], rows or [], one

    def connection(self):
        recorder = self

        class Cursor:
            def execute(self, query, params=None): recorder.seen.append((" ".join(query.split()), params))
            def fetchone(self): return recorder.one
            def fetchall(self): return recorder.rows
            def close(self): pass

        class Connection:
            def cursor(self, **kwargs): return Cursor()

        return Connection()


class MorningBriefQueryTests(unittest.TestCase):
    def test_sold_grams_by_karat_counts_finalized_sale_lines_of_the_window_and_skips_reversed_invoices(self):
        rec = Recorder(rows=[{"karat_value": 21, "grams": "900.000"}])
        rows = DashboardRepository(rec.connection()).sold_grams_by_karat(30)
        sql, params = rec.seen[0]
        self.assertIn("i.invoice_status = 'FINALIZED'", sql)
        self.assertIn("l.line_type = 'SELL_INVENTORY'", sql)                 # only what leaves the INVENTORY: scrap sales (F7), unidentified (F5) and clasps are not part of the stock it is compared with
        for other in ("SELL_OLD_GOLD", "SELL_UNIDENTIFIED", "SELL_RAFAYEA"):
            self.assertNotIn(other, sql)
        self.assertIn("ii.inventory_status = 'SOLD'", sql)                   # a piece that came back (Return, Exchange) is no longer a sale of the stock
        self.assertIn("transaction_corrections", sql)
        self.assertIn("FULL_REVERSAL", sql)
        self.assertIn("GROUP BY k.karat_value", sql)
        self.assertEqual(params, (29,))                                      # a bound parameter, today included: never formatted into the text
        self.assertEqual(rows, [{"karat_value": 21, "grams": "900.000"}])

    def test_last_old_gold_out_days_reads_only_counted_outgoing_movements(self):
        rec = Recorder(rows=[{"karat_value": 21, "days": None}, {"karat_value": 18, "days": 20}])
        rows = DashboardRepository(rec.connection()).last_old_gold_out_days()
        sql, _params = rec.seen[0]
        self.assertIn("balance_effect = 'COUNTED'", sql)
        self.assertIn("weight_delta_grams < 0", sql)
        self.assertIn("DATEDIFF(CURDATE(), MAX(", sql)
        self.assertIn("LEFT JOIN", sql)                                      # a karat that never had an OUT is still listed (days NULL)
        self.assertIn("old_gold_movement_types", sql)                        # types by CODE, never by numeric id
        for real in ("MANUFACTURE_OUT", "MARKET_SALE_OUT", "INVOICE_SALE_OUT", "EXCHANGE_REPLACEMENT_OUT", "TRIP_CUSTODY_OUT", "SUPPLIER_GOLD_SETTLEMENT_OUT"):
            self.assertIn(f"'{real}'", sql)
        for not_a_move in ("REVERSAL", "CUSTOMER_BUY_IN_REVERSAL", "ADJUSTMENT_OUT", "RETURN_TO_STOCK_OUT", "KARAT_CONVERSION_OUT", "LEGACY_OUT"):
            self.assertNotIn(not_a_move, sql)                                # a reversal, an adjustment or a return to stock is not the scrap moving
        self.assertEqual(rows, [{"karat_value": 21, "days": None}, {"karat_value": 18, "days": 20}])

    def test_sales_history_days_is_the_age_of_the_first_finalized_invoice_or_none(self):
        rec = Recorder(one={"days": 41})
        self.assertEqual(DashboardRepository(rec.connection()).sales_history_days(), 41)
        self.assertIn("i.invoice_status = 'FINALIZED'", rec.seen[0][0])
        self.assertIn("MIN(", rec.seen[0][0])
        self.assertIn("DATEDIFF(CURDATE(), MIN(i.invoice_date)) + 1", rec.seen[0][0])   # calendar days INCLUDING today: the same days the sold-grams window counts
        self.assertIsNone(DashboardRepository(Recorder(one={"days": None}).connection()).sales_history_days())
        self.assertIsNone(DashboardRepository(Recorder(one=None).connection()).sales_history_days())


if __name__ == "__main__":
    unittest.main()
