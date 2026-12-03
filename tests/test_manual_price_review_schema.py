"""Migration 113 (manual gold price review: the reference quotes recorded while the engine is in MANUAL mode, and the MANUAL_PRICE management review): the static contract of the forward file,
its rollback and the chain. No database server and no data."""
import re
import unittest

from tests import migration_sql as sql
from tests import schema_model
from tools.schema_rehearsal.chain import load_chain

FORWARD_NAME = "113_manual_price_review.sql"


class MigrationContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = schema_model.build()
        cls.forward = sql.read(FORWARD_NAME)
        cls.rollback = sql.read("113_manual_price_review_rollback.sql", sql.ROLLBACK_DIR)

    def test_the_chain_replays_and_113_requires_112(self):
        self.assertEqual(self.model.problems, [])
        self.assertIn("MIGRATION_113_REFUSED_missing_112", self.forward)
        self.assertRegex(self.forward, r"INSERT INTO schema_migrations\(version,name\) VALUES \(113,")
        self.assertLessEqual(len(re.search(r"VALUES \(113,'([^']*)'", self.forward).group(1)), 150)
        self.assertEqual(len({f.name: f for f in load_chain(require_committed=False)}), 114)

    def test_the_reference_table_is_insert_only_with_one_row_per_karat_and_provider_time(self):
        table = self.model.tables["gold_price_reference_quotes"]
        columns = table["columns"]
        self.assertEqual((columns["karat_id"]["type"], columns["karat_id"]["nullable"]), ("tinyint unsigned", False))
        self.assertEqual((columns["source_id"]["type"], columns["source_id"]["nullable"]), ("smallint unsigned", False))
        self.assertEqual((columns["provider_timestamp"]["nullable"], columns["fetched_at"]["nullable"]), (False, False))
        self.assertEqual(columns["shop_sell_price_per_gram"]["type"], "decimal(14,4)")
        self.assertEqual((columns["last_seen_at"]["type"], columns["last_seen_at"]["nullable"]), ("datetime", False))        # the one column that moves while the same quote keeps being returned
        self.assertEqual(table["indexes"]["idx_gold_reference_recent"]["cols"], ["karat_id", "last_seen_at"])
        self.assertEqual(table["indexes"]["uq_gold_reference_quote"], {"cols": ["source_id", "karat_id", "provider_timestamp"], "unique": True})
        self.assertEqual(table["fks"]["fk_gold_reference_karat"], {"cols": ["karat_id"], "ref": "karats", "refcols": ["id"]})
        self.assertEqual(table["fks"]["fk_gold_reference_source"], {"cols": ["source_id"], "ref": "gold_price_sources", "refcols": ["id"]})
        self.assertIn("chk_gold_reference_prices", table["checks"])
        stripped = sql.strip_comments(self.forward)
        self.assertNotRegex(stripped, r"(?i)\bUPDATE\s+\w+\s+SET\b|\bDELETE\b|\bTRUNCATE\b|INSERT INTO gold_price_(quotes|activations)")      # no data statement at all: no price, quote or activation is touched

    def test_the_review_type_list_gains_manual_price_and_keeps_the_others(self):
        self.assertIn("chk_management_review_type", self.model.tables["management_reviews"]["checks"])
        add = re.search(r"ADD CONSTRAINT chk_management_review_type CHECK \((.*?)\)\s*\"", self.forward, re.S).group(1)
        for kind in ("MAKING_PRICE", "CASH_SETTLEMENT", "OLD_GOLD_DISCOUNT", "RETURNED_ITEM_INSPECTION", "RETURN_APPROVAL", "MANUAL_PRICE"):
            self.assertIn(f"'{kind}'", add)
        self.assertIn("NOT LIKE '%MANUAL_PRICE%'", self.forward)                                       # replaced only while it lacks the new type: re-run safe
        self.assertLess(self.forward.index("DROP CHECK chk_management_review_type"), self.forward.index("ADD CONSTRAINT chk_management_review_type"))

    def test_the_rollback_refuses_with_history_then_restores_the_old_list_and_drops_the_table(self):
        for needle in ("ROLLBACK_113_REFUSED_later_migration_exists", "version > 113", "ROLLBACK_113_REFUSED_manual_price_reviews_exist", "review_type = 'MANUAL_PRICE'",
                       "ROLLBACK_113_REFUSED_reference_quotes_recorded", "DROP TABLE IF EXISTS gold_price_reference_quotes", "DELETE FROM schema_migrations WHERE version = 113"):
            self.assertIn(needle, self.rollback)
        restored = re.search(r"ADD CONSTRAINT chk_management_review_type CHECK \((.*?)\)\s*\"", self.rollback, re.S).group(1)
        self.assertNotIn("MANUAL_PRICE", restored)
        self.assertLess(self.rollback.index("ROLLBACK_113_REFUSED_reference_quotes_recorded"), self.rollback.index("DROP TABLE IF EXISTS"))
        self.assertLess(self.rollback.index("DROP CHECK chk_management_review_type"), self.rollback.index("ADD CONSTRAINT chk_management_review_type"))


if __name__ == "__main__":
    unittest.main()
