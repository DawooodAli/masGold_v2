"""Migration 115 (exchange chaining, owner 2026-12-18): a replacement piece can be exchanged again, at most 3 exchanges per original piece. The static contract of the forward file, its
rollback and the chain. No database server and no data."""
import re
import unittest

from tests import migration_sql as sql
from tests import schema_model
from tools.schema_rehearsal.chain import load_chain

FORWARD_NAME = "115_exchange_chain.sql"
ROLLBACK_NAME = "115_exchange_chain_rollback.sql"


class MigrationContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = schema_model.build()
        cls.forward = sql.read(FORWARD_NAME)
        cls.rollback = sql.read(ROLLBACK_NAME, sql.ROLLBACK_DIR)

    def test_the_chain_replays_and_115_requires_114(self):
        self.assertEqual(self.model.problems, [])
        self.assertIn("MIGRATION_115_REFUSED_missing_114", self.forward)
        self.assertRegex(self.forward, r"INSERT INTO schema_migrations\(version,name\) VALUES \(115,")
        self.assertLessEqual(len(re.search(r"VALUES \(115,'([^']*)'", self.forward).group(1)), 150)
        self.assertEqual(len({f.name: f for f in load_chain(require_committed=False)}), 116)

    def test_the_chain_columns_and_the_one_use_key_are_added_guarded(self):
        for needle in ("source_lifecycle_line_id BIGINT UNSIGNED NULL", "exchange_depth TINYINT UNSIGNED NOT NULL DEFAULT 0",
                       "fk_lifecycle_line_source_lifecycle", "FOREIGN KEY (source_lifecycle_line_id) REFERENCES invoice_lifecycle_lines(id)",
                       "active_source_lifecycle_line_id BIGINT UNSIGNED", "CASE WHEN reversed_by_correction_id IS NULL THEN source_lifecycle_line_id ELSE NULL END",
                       "UNIQUE KEY uq_lifecycle_active_source_lifecycle_line (active_source_lifecycle_line_id)"):
            self.assertIn(needle, self.forward)
        self.assertGreaterEqual(self.forward.count("information_schema"), 7)                # every step checks before it changes: re-run safe

    def test_the_source_rule_is_replaced_and_the_depth_is_limited_to_three(self):
        self.assertIn("NOT LIKE '%source_lifecycle_line_id%'", self.forward)
        self.assertLess(self.forward.index("DROP CHECK chk_lifecycle_line_source"), self.forward.index("ADD CONSTRAINT chk_lifecycle_line_source CHECK"))
        source = re.search(r"ADD CONSTRAINT chk_lifecycle_line_source CHECK \((.*?)\n    \)\"", self.forward, re.S).group(1)
        self.assertIn("(source_invoice_line_id IS NULL) <> (source_lifecycle_line_id IS NULL)", source)
        depth = re.search(r"ADD CONSTRAINT chk_lifecycle_line_depth CHECK \((.*?)\n    \)\"", self.forward, re.S).group(1)
        self.assertIn("exchange_depth <= 2", depth)                                          # a piece that is surrendered has depth at most 2 ...
        self.assertIn("exchange_depth BETWEEN 1 AND 3", depth)                              # ... so a replacement has depth at most 3: three exchanges per original piece

    def test_the_forward_file_only_marks_existing_replacements_as_first_generation(self):
        stripped = sql.strip_comments(self.forward)
        updates = re.findall(r"(?i)\bUPDATE\s+(\w+)\s+SET\s+(.*?);", stripped, re.S)
        self.assertEqual(updates, [("invoice_lifecycle_lines", "exchange_depth = 1 WHERE line_role = 'REPLACEMENT' AND exchange_depth = 0")])
        self.assertNotRegex(stripped, r"(?i)\bDELETE\b|\bTRUNCATE\b|INSERT INTO (?!schema_migrations)")

    def test_the_rollback_refuses_with_chained_history_then_drops_only_what_115_added(self):
        for needle in ("ROLLBACK_115_REFUSED_later_migration_exists", "version > 115", "ROLLBACK_115_REFUSED_chained_exchanges_exist",
                       "source_lifecycle_line_id IS NOT NULL", "DELETE FROM schema_migrations WHERE version = 115"):
            self.assertIn(needle, self.rollback)
        restored = re.search(r"ADD CONSTRAINT chk_lifecycle_line_source CHECK \((.*?)\)\s*\"", self.rollback, re.S).group(1)
        self.assertIn("(line_role = 'RETURNED') = (source_invoice_line_id IS NOT NULL)", restored)
        self.assertLess(self.rollback.index("ROLLBACK_115_REFUSED_chained_exchanges_exist"), self.rollback.index("DROP CHECK"))
        self.assertLess(self.rollback.index("DROP CHECK chk_lifecycle_line_source"), self.rollback.index("DROP COLUMN source_lifecycle_line_id"))
        self.assertLess(self.rollback.index("DROP FOREIGN KEY fk_lifecycle_line_source_lifecycle"), self.rollback.index("DROP COLUMN source_lifecycle_line_id"))


if __name__ == "__main__":
    unittest.main()
