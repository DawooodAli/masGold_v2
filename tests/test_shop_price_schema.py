"""Migration 114 (shop price entry, owner 2026-12-03): the GOLD_PRICE_SET permission for the four operational roles and the PRICE_CHANGE management review type. The static contract of the forward
file, its rollback and the chain. No database server and no data."""
import re
import unittest

from tests import migration_sql as sql
from tests import schema_model
from tools.schema_rehearsal.chain import load_chain

FORWARD_NAME = "114_gold_price_set_permission.sql"
ROLLBACK_NAME = "114_gold_price_set_permission_rollback.sql"
OLD_TYPES = ("MAKING_PRICE", "CASH_SETTLEMENT", "OLD_GOLD_DISCOUNT", "RETURNED_ITEM_INSPECTION", "RETURN_APPROVAL", "MANUAL_PRICE")


class MigrationContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = schema_model.build()
        cls.forward = sql.read(FORWARD_NAME)
        cls.rollback = sql.read(ROLLBACK_NAME, sql.ROLLBACK_DIR)

    def test_the_chain_replays_and_114_requires_113(self):
        self.assertEqual(self.model.problems, [])
        self.assertIn("MIGRATION_114_REFUSED_missing_113", self.forward)
        self.assertRegex(self.forward, r"INSERT INTO schema_migrations\(version,name\) VALUES \(114,")
        self.assertLessEqual(len(re.search(r"VALUES \(114,'([^']*)'", self.forward).group(1)), 150)
        self.assertEqual(len({f.name: f for f in load_chain(require_committed=False)}), 114)

    def test_the_permission_is_granted_to_the_four_operational_roles_only_and_never_twice(self):
        stripped = sql.strip_comments(self.forward)
        self.assertIn("'GOLD_PRICE_SET'", stripped)
        self.assertIn("ON DUPLICATE KEY UPDATE", stripped)
        self.assertIn("NOT EXISTS (SELECT 1 FROM role_permissions rp", stripped)
        roles = re.search(r"r\.code IN \(([^)]*)\)", stripped).group(1)
        self.assertEqual(set(re.findall(r"'([A-Z_]+)'", roles)), {"OWNER", "MANAGER", "CASHIER", "SALESPERSON"})       # roles by CODE, never by numeric id

    def test_the_review_type_list_gains_price_change_and_keeps_the_others(self):
        self.assertIn("chk_management_review_type", self.model.tables["management_reviews"]["checks"])
        add = re.search(r"ADD CONSTRAINT chk_management_review_type CHECK \((.*?)\)\s*\"", self.forward, re.S).group(1)
        for kind in (*OLD_TYPES, "PRICE_CHANGE"):
            self.assertIn(f"'{kind}'", add)
        self.assertIn("NOT LIKE '%PRICE_CHANGE%'", self.forward)                                      # replaced only while it lacks the new type: re-run safe
        self.assertLess(self.forward.index("DROP CHECK chk_management_review_type"), self.forward.index("ADD CONSTRAINT chk_management_review_type"))

    def test_the_forward_file_touches_no_price_quote_activation_or_review_row(self):
        stripped = sql.strip_comments(self.forward)
        self.assertNotRegex(stripped, r"(?i)\bUPDATE\s+\w+\s+SET\b|\bDELETE\b|\bTRUNCATE\b|INSERT INTO (gold_price_\w+|management_reviews|active_gold_prices)")

    def test_the_rollback_refuses_with_history_then_restores_the_old_list_and_removes_the_permission(self):
        for needle in ("ROLLBACK_114_REFUSED_later_migration_exists", "version > 114", "ROLLBACK_114_REFUSED_price_change_reviews_exist", "review_type = 'PRICE_CHANGE'",
                       "DELETE FROM role_permissions WHERE permission_id IN (SELECT id FROM permissions WHERE code = 'GOLD_PRICE_SET')",
                       "DELETE FROM permissions WHERE code = 'GOLD_PRICE_SET'", "DELETE FROM schema_migrations WHERE version = 114"):
            self.assertIn(needle, self.rollback)
        restored = re.search(r"ADD CONSTRAINT chk_management_review_type CHECK \((.*?)\)\s*\"", self.rollback, re.S).group(1)
        self.assertNotIn("PRICE_CHANGE", restored)
        for kind in OLD_TYPES:
            self.assertIn(f"'{kind}'", restored)
        self.assertLess(self.rollback.index("ROLLBACK_114_REFUSED_price_change_reviews_exist"), self.rollback.index("DROP CHECK chk_management_review_type"))
        self.assertLess(self.rollback.index("DROP CHECK chk_management_review_type"), self.rollback.index("ADD CONSTRAINT chk_management_review_type"))


if __name__ == "__main__":
    unittest.main()
