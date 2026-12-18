"""Exchange chaining (owner 2026-12-18, migration 115): a replacement piece can itself be exchanged again, at most
3 exchanges per original piece (original → EX1 → EX2 → EX3). The exchanges stay linked to the ORIGINAL invoice.

A chain piece is offered in the exchange screen next to the invoice lines under the id "x<lifecycle line id>". Its
making refund is the making stored when it was given to the customer (derived at that exchange), refundable only
within 72 hours of THAT exchange; the invoice lines keep the invoice's own window.

Owner-scenario store (tests.test_exchange_review_fixes): 24K SHOP_SELL 7,003 / SHOP_BUY 6,979. Invoice line "9" is a
21K 5.000 g ring (making 1,100). Replacements: 402 (24K 10 g), 401 (21K 5 g), 403 (18K 4.5 g)."""
from datetime import timedelta
from decimal import Decimal as D
import unittest

from services.exchange_service import ExchangeDraft, ExchangeError, ReplacementInput
from tests import test_exchange_service as fx
from tests.test_exchange_review_fixes import OWNER_PRICES, owner_store


def entered(returned, replacement, pay=None, direction=None):
    replacements = replacement if isinstance(replacement, (list, tuple)) else (replacement,)
    payments = () if pay is None else (fx.cash(pay),)
    return ExchangeDraft("500", tuple(returned), tuple(ReplacementInput(r) for r in replacements), payments, None,
                         total_mode=True, final_direction=direction)


class ChainTestCase(fx.ExchangeTestCase):
    def setUp(self):
        super().setUp()
        owner_store(self.store)
        for extra in (fx.item("404", 1, "6.000", name="دبلة"), fx.item("405", 1, "7.000", name="دبلة"),
                      fx.item("406", 1, "8.000", name="دبلة")):
            self.store.items[extra["inventory_item_id"]] = extra
        self.service = self.make_service(fx.Prices(prices=OWNER_PRICES))

    def chain_ids(self):
        return [r["line_id"] for r in self.service.context("500")["lines"] if str(r["line_id"]).startswith("x")]

    def first_exchange(self):
        """EX1: the 21K ring (invoice line 9) for the 24K piece 402; the customer pays 41,290 (derived making 2,998.12)."""
        self.finalize(entered(("9",), "402", "41290.00"))


class ChainExchangeTests(ChainTestCase):
    def test_a_replacement_piece_is_offered_for_exchange_next_to_the_invoice_lines(self):
        self.assertEqual(self.chain_ids(), [])
        self.first_exchange()
        rows = [r for r in self.service.context("500")["lines"] if str(r["line_id"]).startswith("x")]
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual((row["inventory_item_id"], row["karat"], row["weight_grams"], row["exchangeable"],
                          row["exchange_depth"], row["barcode"]), ("402", 24, "10.000", True, 1, "B402"))
        self.assertEqual(row["exchange_code"], "EX000001")
        self.assertEqual(row["reason"], "")

    def test_the_second_exchange_surrenders_the_replacement_and_records_the_chain(self):
        self.first_exchange()
        (key,) = self.chain_ids()
        self.finalize(entered((key,), "401", "100.00", "SHOP_OWES"))
        returned = [l for l in self.store.lifecycle_lines if l["lifecycle_id"] == "2" and l["role"] == "RETURNED"]
        replacement = [l for l in self.store.lifecycle_lines if l["lifecycle_id"] == "2" and l["role"] == "REPLACEMENT"]
        self.assertEqual([(l["source_invoice_line_id"], l["source_lifecycle_line_id"], l["exchange_depth"],
                           l["inventory_item_id"]) for l in returned], [(None, "2", 1, "402")])
        self.assertEqual([(l["exchange_depth"], l["inventory_item_id"]) for l in replacement], [(2, "401")])
        self.assertEqual(self.store.items["402"]["inventory_status"], "CONVERTED_TO_OLD_GOLD")      # the piece goes to Scrap (held)
        self.assertEqual(self.store.items["401"]["inventory_status"], "SOLD")
        self.assertEqual(len(self.store.inspections), 2)
        self.assertEqual(len(self.store.holds), 2)
        self.assertEqual(self.store.lifecycle[1]["source_invoice_id"], "500")                      # still the ORIGINAL invoice

    def test_a_surrendered_chain_piece_is_not_offered_again_and_the_new_replacement_is(self):
        self.first_exchange()
        (key,) = self.chain_ids()
        self.finalize(entered((key,), "401", "100.00", "SHOP_OWES"))
        rows = [r for r in self.service.context("500")["lines"] if str(r["line_id"]).startswith("x")]
        self.assertEqual([(r["inventory_item_id"], r["exchange_depth"]) for r in rows], [("401", 2)])
        self.assertRefused("LINE_NOT_IN_INVOICE", entered((key,), "404", "100.00"))

    def test_a_chain_piece_and_an_invoice_line_can_be_exchanged_together_and_the_depth_follows_the_deepest(self):
        self.first_exchange()
        (key,) = self.chain_ids()
        self.finalize(entered((key, "2"), "404", "100.00", "SHOP_OWES"))
        replacement = [l for l in self.store.lifecycle_lines if l["lifecycle_id"] == "2" and l["role"] == "REPLACEMENT"]
        self.assertEqual([l["exchange_depth"] for l in replacement], [2])
        returned = {l["inventory_item_id"]: (l["source_invoice_line_id"], l["source_lifecycle_line_id"], l["exchange_depth"])
                    for l in self.store.lifecycle_lines if l["lifecycle_id"] == "2" and l["role"] == "RETURNED"}
        self.assertEqual(returned, {"402": (None, "2", 1), "201": ("2", None, 0)})

    def test_the_first_exchange_replacements_are_depth_one(self):
        self.first_exchange()
        (line,) = [l for l in self.store.lifecycle_lines if l["role"] == "REPLACEMENT"]
        self.assertEqual(line["exchange_depth"], 1)
        (line,) = [l for l in self.store.lifecycle_lines if l["role"] == "RETURNED"]
        self.assertEqual((line["exchange_depth"], line["source_lifecycle_line_id"]), (0, None))


class ChainLimitTests(ChainTestCase):
    def three_exchanges(self):
        self.first_exchange()
        (key,) = self.chain_ids()
        self.finalize(entered((key,), "404", "100.00", "SHOP_OWES"))
        (key,) = self.chain_ids()
        self.finalize(entered((key,), "405", "100.00", "SHOP_OWES"))

    def test_three_exchanges_are_allowed_and_the_third_replacement_is_the_last(self):
        self.three_exchanges()
        (row,) = [r for r in self.service.context("500")["lines"] if str(r["line_id"]).startswith("x")]
        self.assertEqual((row["inventory_item_id"], row["exchange_depth"], row["exchangeable"]), ("405", 3, False))
        self.assertIn("3", row["reason"])
        self.assertIn("الحد الأقصى", row["reason"])

    def test_a_fourth_exchange_of_the_same_lineage_is_refused(self):
        self.three_exchanges()
        (key,) = self.chain_ids()
        self.assertRefused("EXCHANGE_LIMIT_REACHED", entered((key,), "406", "100.00", "SHOP_OWES"))
        self.assertEqual(len(self.store.lifecycle), 3)

    def test_the_limit_is_per_original_piece_not_per_invoice(self):
        self.three_exchanges()
        self.finalize(entered(("2",), "406", "27610.00"))                 # another piece of the same invoice: its own count
        self.assertEqual(len(self.store.lifecycle), 4)


class ChainRefundWindowTests(ChainTestCase):
    def test_the_chain_piece_refunds_its_stored_making_within_72_hours_of_the_previous_exchange(self):
        self.first_exchange()
        (key,) = self.chain_ids()
        p = self.service.preview(entered((key,), "401"))
        self.assertEqual(p["making_refund"], "2998.12")                              # the making derived at EX1
        self.assertTrue(p["making_refund_applies"])

    def test_the_window_is_counted_from_the_previous_exchange_not_from_the_invoice(self):
        # The invoice is far older than 72 h, so its own line gets no refund; the chain piece (given 1 day ago) does.
        self.first_exchange()
        self.store.invoices["500"]["finalized_at"] = fx.NOW - timedelta(days=30)
        (key,) = self.chain_ids()
        self.assertEqual(self.service.preview(entered((key,), "401"))["making_refund"], "2998.12")
        self.assertEqual(self.service.preview(entered(("2",), "401"))["making_refund"], "0.00")

    def test_after_72_hours_the_chain_piece_gets_no_making_refund(self):
        self.first_exchange()
        self.store.lifecycle[0]["occurred_at"] = fx.NOW - timedelta(hours=73)
        (key,) = self.chain_ids()
        p = self.service.preview(entered((key,), "401"))
        self.assertEqual((p["making_refund"], p["making_refund_applies"]), ("0.00", False))



from tests.test_exchange_review_fixes import ExchangePageTests as _PageBase


class ChainPageTests(_PageBase):
    """The real ExchangeWorkspace.qml: a replacement piece of an earlier exchange is listed with where it came from,
    can be chosen with a real click and goes through the same settlement bar."""

    def test_a_chain_piece_is_listed_chosen_by_a_real_click_and_exchanged_again(self):
        import os
        from PySide6.QtCore import QPointF, Qt
        from PySide6.QtTest import QTest
        self.finalize(entered(("9",), "402", "41290.00"))                              # EX1: 402 is now with the customer
        self.vm.open("500")
        self.wait_until(lambda: any(l["lineId"].startswith("x") for l in self.vm.lines))
        index = next(i for i, l in enumerate(self.vm.lines) if l["lineId"].startswith("x"))
        row = self.vm.lines[index]
        self.assertEqual((row["exchangeable"], row["item"]), (True, "دبلة"))
        self.assertEqual(row["origin"], "بديل من الاستبدال EX000001 — الاستبدال القادم رقم 2 من 3")
        self.assertEqual(self.text(f"exchangeLineOrigin_{index}"), row["origin"])
        shots = os.environ.get("MASGOLD_UI_REVIEW_DIR")
        for width, height in ((1440, 900), (1280, 800), (1080, 680)):
            with self.subTest(size=(width, height)):
                self.root.setWidth(width)
                self.root.setHeight(height)
                QTest.qWait(150)
                item = self.find(f"exchangeLine_{index}")
                self.assertIsNotNone(item)
                top = item.mapToScene(QPointF(0, 0))
                bottom = item.mapToScene(QPointF(item.width(), item.height()))
                self.assertTrue(top.x() >= 0 and bottom.x() <= width, (top, bottom))
                if shots:
                    self.root.grabWindow().save(os.path.join(shots, f"exchange_chain_{width}x{height}.png"))
        self.vm._selected = []
        self.vm._economics_changed()
        item = self.find(f"exchangeLine_{index}")
        center = item.mapToScene(QPointF(item.width() / 2, item.height() / 2)).toPoint()
        QTest.mouseClick(self.root, Qt.LeftButton, Qt.NoModifier, center)
        self.wait_until(lambda: self.vm._selected == [row["lineId"]])
        self.assertTrue(self.vm.lines[index]["selected"])
        self.scan("B401")
        self.wait_until(lambda: self.vm.summary.get("complete") is not None)
        self.assertEqual(self.warnings, [])


for _name in dir(_PageBase):
    if _name.startswith("test_"):
        setattr(ChainPageTests, _name, None)                  # only the chain test runs here; the base tests run in their own module
del _PageBase                                                 # so the loader does not collect the base class from this module


class RepositorySqlTests(unittest.TestCase):
    """The real repository statements (a recording cursor, no database): what the chain query offers and what the
    insert writes."""

    class Cursor:
        def __init__(self, log, rows):
            self.log, self.rows = log, rows
            self.lastrowid, self.rowcount = 77, 1

        def execute(self, query, params=()):
            self.log.append((" ".join(query.split()), params))

        def fetchall(self):
            return self.rows

        def close(self):
            pass

    class Connection:
        def __init__(self, rows=()):
            self.log, self.rows = [], list(rows)

        def cursor(self, dictionary=False):
            return RepositorySqlTests.Cursor(self.log, self.rows)

    def repo(self, rows=()):
        from repositories.invoice_lifecycle_repository import InvoiceLifecycleRepository
        connection = self.Connection(rows)
        return InvoiceLifecycleRepository(connection), connection

    def test_chain_pieces_offer_only_active_unconsumed_unreturned_identified_replacements(self):
        repo, connection = self.repo()
        self.assertEqual(repo.chain_pieces("500"), [])
        query, params = connection.log[0]
        for needle in ("t.transaction_type = 'EXCHANGE'", "t.transaction_status = 'FINALIZED'", "l.line_role = 'REPLACEMENT'",
                       "l.inventory_item_id IS NOT NULL", "l.reversed_by_correction_id IS NULL",
                       "c.source_lifecycle_line_id = l.id AND c.reversed_by_correction_id IS NULL",
                       "rl.source_lifecycle_line_id = l.id AND rl.reversed_by_correction_id IS NULL"):
            self.assertIn(needle, query)
        self.assertEqual(params, (500,))

    def test_chain_rows_are_keyed_x_plus_the_lifecycle_line_id_with_string_ids(self):
        from datetime import datetime
        row = {"lifecycle_line_id": 41, "lifecycle_id": 9, "occurred_at": datetime(2026, 12, 18), "exchange_depth": 2,
               "inventory_item_id": 402, "karat_id": 3, "karat_value": 24, "weight_grams": D("10.000"),
               "item_name_snapshot": "x", "barcode_snapshot": "B", "making_per_gram": None, "making_total": D("5.00"),
               "item_status": "SOLD"}
        repo, _ = self.repo([row])
        (piece,) = repo.chain_pieces("500")
        self.assertEqual((piece["line_id"], piece["lifecycle_line_id"], piece["lifecycle_id"], piece["inventory_item_id"],
                          piece["chain"], piece["line_type"]), ("x41", "41", "9", "402", True, "SELL_INVENTORY"))

    def test_the_insert_writes_the_chain_source_and_the_depth_for_identified_and_described_lines(self):
        from services.exchange_service import _Piece
        piece = _Piece(inventory_item_id="402", karat_id=3, karat=24, weight=D("10.000"), pure=D("10.000000"),
                       item_name="x", barcode="B", source_lifecycle_line_id="41", exchange_depth=1)
        repo, connection = self.repo()
        repo.insert_line(lifecycle_id="2", line_role="RETURNED", line_number=1, line=piece, exchange_depth=1)
        query, params = connection.log[0]
        self.assertIn("source_lifecycle_line_id, exchange_depth", query)
        self.assertEqual(params[3:6], (None, 41, 1))
        described = _Piece(inventory_item_id=None, karat_id=1, karat=21, weight=D("5.000"), pure=D("4.375000"),
                           item_name="x", barcode=None, identified_by="MANUAL", reason_code="OTHER")
        repo.insert_line(lifecycle_id="2", line_role="REPLACEMENT", line_number=2, line=described, exchange_depth=2)
        query, params = connection.log[1]
        self.assertIn("exchange_depth", query)
        self.assertEqual(params[-1], 2)


if __name__ == "__main__":
    unittest.main()
