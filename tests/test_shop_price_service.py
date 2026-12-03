"""Shop price entry (owner 2026-12-03): GoldPriceService.set_shop_price / shop_price_preview / the `reference` of the snapshot. Isolated in-memory state, no live writes."""
from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

from app.session import AppSession
from services.authentication_service import AuthenticationResult, _VERIFIED
from services.authorization_service import AuthorizationService
from services.gold_price_service import GoldPriceService
from tests.test_gold_price_service import NOW, MemoryRepository, Provider, Store

SET = frozenset({"APP_LOGIN", "GOLD_PRICE_SET"})
MANAGER_ONLY = frozenset({"APP_LOGIN", "SETTINGS_MANAGE"})                  # the manager's dialog right is not the right to enter the shop price
FIRST_CHANGE = "إدخال سعر من الشريط الجانبي"


class ShopPriceTests(unittest.TestCase):
    def setUp(self):
        self.store = Store()
        self.session = AppSession()
        self.now = NOW
        self.permissions = SET
        self.login()
        self.auth_repo = MagicMock()
        self.auth_repo.get_identity.side_effect = lambda *a, **kw: dict(id=44, employee_id=55, display_name="كاشير", is_active=True, must_change_password=False, employee_active=True)
        self.auth_repo.effective_permissions.side_effect = lambda *a, **kw: frozenset(self.permissions)
        self.authorization = AuthorizationService(self.session, lambda connection: self.auth_repo)
        self.primary = Provider("PRIMARY", self.store)
        self.service = GoldPriceService(self.session, transaction_factory=self.store.transaction, repository_factory=lambda connection: MemoryRepository(self.store),
                                        providers={"PRIMARY": self.primary}, authorization=self.authorization, clock=lambda: self.now)

    def login(self, permissions=SET):
        self.permissions = permissions
        self.session._establish(AuthenticationResult(44, None, "كاشير", permissions, _VERIFIED), int(self.session.generation))

    def seed_reference(self, seen=None, auto=None):
        """The automatic quotes the refresh worker recorded in MANUAL mode (21K 5740 / 5800, 18K 4920 / 4971, 24K 6560 / 6628 unless given)."""
        auto = auto or {21: ("5740", "5800"), 18: ("4920", "4971"), 24: ("6560", "6628")}
        self.store.settings["mode"] = "MANUAL"
        for karat, (buy, sell) in auto.items():
            self.store.reference.append(dict(source_id=10, karat_value=karat, karat_id=self.store.karats[karat], shop_buy_price_per_gram=D(buy), shop_sell_price_per_gram=D(sell),
                                             provider_timestamp=NOW, last_seen_at=seen or NOW))

    def active(self, karat):
        return next(r for r in self.store.active if r["karat_value"] == karat)

    def review(self):
        (review,) = self.store.reviews
        return review

    def assert_nothing_written(self):
        self.assertEqual((self.store.publications, self.store.reviews, self.store.settings["mode"]), (0, [], self.store.settings["mode"]))

    # ---- the saved price
    def test_the_entered_21k_price_is_published_with_the_other_karats_from_the_automatic_offset_and_one_review_is_written(self):
        self.store.karats[22] = 4                                                                   # the master row of 22K is active: it is derived from the 24K row
        self.seed_reference()
        result = self.service.set_shop_price("5760", "5810")
        self.assertEqual((result["mode"], result["source"]), ("MANUAL", "MANUAL"))
        self.assertEqual((self.active(21)["shop_buy_price_per_gram"], self.active(21)["shop_sell_price_per_gram"]), (D("5760.0000"), D("5810.0000")))
        self.assertEqual((self.active(18)["shop_buy_price_per_gram"], self.active(18)["shop_sell_price_per_gram"]), (D("4940.0000"), D("4981.0000")))      # +20 buy, +10 sell
        self.assertEqual((self.active(24)["shop_buy_price_per_gram"], self.active(24)["shop_sell_price_per_gram"]), (D("6580.0000"), D("6638.0000")))
        self.assertEqual(self.active(22)["shop_buy_price_per_gram"], (D("6580.0000") * 22 / 24).quantize(D("0.0001")))                            # 22K stays derived from the stored 24K
        self.assertEqual({r["activation_type"] for r in self.store.active}, {"MANUAL"})
        self.assertEqual(self.store.publications, 1)
        review = self.review()
        self.assertEqual(review["user_id"], 44)                                                    # the actor of the session, never a parameter
        self.assertNotIn("تنبيه عاجل", review["summary"])
        details = review["details"]
        self.assertEqual((details["diff_buy"], details["diff_sell"], details["out_of_range"], details["auto_available"]), (D("20.00"), D("10.00"), False, True))
        self.assertEqual(details["methods"], {18: "OFFSET", 24: "OFFSET"})
        self.assertIsNone(details["previous"])

    def test_the_price_is_saved_beyond_thirty_and_the_review_is_urgent(self):
        self.seed_reference()
        self.service.set_shop_price("5800", "5850")                                                 # +60 and +50
        self.assertEqual(self.active(21)["shop_buy_price_per_gram"], D("5800.0000"))             # not blocked
        review = self.review()
        self.assertTrue(review["summary"].startswith("تنبيه عاجل — "))
        self.assertTrue(review["details"]["out_of_range"])

    def test_exactly_thirty_is_not_urgent(self):
        self.seed_reference()
        self.service.set_shop_price("5770", "5830")
        self.assertFalse(self.review()["details"]["out_of_range"])

    def test_without_a_recent_automatic_price_the_price_is_saved_and_the_review_says_so(self):
        self.store.settings["mode"] = "MANUAL"
        self.service.set_shop_price("5760", "5810")
        details = self.review()["details"]
        self.assertFalse(details["auto_available"])
        self.assertIn("بدون مقارنة", self.review()["summary"])
        self.assertNotIn("تنبيه عاجل", self.review()["summary"])
        self.assertEqual(details["methods"], {18: "RATIO", 24: "RATIO"})
        self.assertEqual(self.active(18)["shop_buy_price_per_gram"], (D("5760") * 18 / 21).quantize(D("0.0001")))

    def test_an_automatic_price_older_than_fifteen_minutes_is_not_a_comparison(self):
        self.seed_reference(seen=NOW - timedelta(minutes=20))
        self.service.set_shop_price("5760", "5810")
        self.assertFalse(self.review()["details"]["auto_available"])

    def test_a_karat_without_an_automatic_price_uses_the_ratio_and_the_review_says_which(self):
        self.seed_reference(auto={21: ("5740", "5800"), 18: ("4920", "4971")})
        self.service.set_shop_price("5760", "5810")
        self.assertEqual(self.review()["details"]["methods"], {18: "OFFSET", 24: "RATIO"})
        self.assertEqual(self.active(24)["shop_buy_price_per_gram"], (D("5760") * 24 / 21).quantize(D("0.0001")))

    def test_in_automatic_mode_the_price_in_force_is_the_automatic_reference(self):
        self.service.refresh()                                                                      # the PRIMARY provider publishes 21K 6000 / 6100 as the active price
        self.assertEqual(self.store.settings["mode"], "AUTO")
        self.service.set_shop_price("6010", "6100")
        details = self.review()["details"]
        self.assertEqual((details["diff_buy"], details["diff_sell"], details["auto_available"]), (D("10.00"), D("0.00"), True))
        self.assertEqual(details["previous"], {"buy": D("6000.0000"), "sell": D("6100.0000")})
        self.assertEqual(self.store.settings["mode"], "MANUAL")                                     # from the first entry on, the invoices use the entered price

    def test_a_narrow_spread_that_would_invert_a_derived_karat_is_still_saved_with_the_ratio_for_it(self):
        self.seed_reference(auto={21: ("6207", "6232"), 18: ("5320", "5341"), 24: ("7093", "7122")})
        self.service.set_shop_price("6230", "6231")                                                 # review 2026-12-03: used to be refused with «خارج المجال المسموح»
        self.assertEqual(self.review()["details"]["methods"], {18: "RATIO", 24: "OFFSET"})
        self.assertEqual((self.active(18)["shop_buy_price_per_gram"], self.active(18)["shop_sell_price_per_gram"]), (D("5340.0000"), D("5340.8571")))
        self.assertEqual(self.active(21)["shop_buy_price_per_gram"], D("6230.0000"))

    def test_an_entered_price_stays_valid_until_it_is_changed(self):
        """Owner 2026-12-03: the employee's price is valid until it changes: it never turns «قديم» and invoices never ask for the stale acknowledgement because of its age."""
        self.seed_reference()
        self.service.set_shop_price("5760", "5810")
        self.now = NOW + timedelta(days=1)
        snapshot = self.service.snapshot()
        self.assertEqual(snapshot["status"], "FRESH")
        self.assertGreater(snapshot["age_seconds"], 86000)                                           # the age is still told truthfully
        billing = self.service.get_billing_price_set([1])
        self.assertFalse(billing.requires_acknowledgement)
        self.assertEqual(billing.status, "FRESH")

    def test_an_automatic_price_still_goes_stale(self):
        self.service.refresh()                                                                      # PRIMARY publishes the automatic price at NOW
        self.now = NOW + timedelta(seconds=400)
        self.assertEqual(self.service.snapshot()["status"], "STALE_ALLOWED")
        self.assertTrue(self.service.get_billing_price_set([1]).requires_acknowledgement)

    def test_a_price_far_from_the_automatic_price_is_refused_and_nothing_is_written(self):
        self.seed_reference()
        for buy, sell in (("581", "586"), ("57600", "58100"), ("6400", "6450")):
            with self.subTest(buy=buy), self.assertRaises(ValueError) as caught:
                self.service.set_shop_price(buy, sell)
            self.assertIn("التلقائي", str(caught.exception))
            self.assertIn("10 بالمئة", str(caught.exception))
        self.assertEqual((self.store.publications, self.store.reviews), (0, []))
        self.service.set_shop_price("6314", "6350")                                                  # 10 percent away is still saved (urgent review: far beyond 30)
        self.assertTrue(self.review()["details"]["out_of_range"])

    def test_without_an_automatic_price_the_price_in_force_is_the_yardstick(self):
        self.store.settings["mode"] = "MANUAL"
        self.service.set_shop_price("581", "586")                                                    # the very first price has nothing to be compared with
        self.service.set_shop_price("600", "610")                                                    # 581 + 58.1 = 639.1 is the edge
        with self.assertRaises(ValueError) as caught:
            self.service.set_shop_price("5810", "5860")
        self.assertIn("الحالي", str(caught.exception))
        self.assertEqual(len(self.store.reviews), 2)

    def test_the_second_change_remembers_the_previous_price(self):
        self.seed_reference()
        self.service.set_shop_price("5760", "5810")
        self.service.set_shop_price("5770", "5820")
        self.assertEqual(self.store.reviews[1]["details"]["previous"], {"buy": D("5760.0000"), "sell": D("5810.0000")})
        self.assertEqual(len(self.store.reviews), 2)

    def test_the_reason_is_optional_and_kept_when_given(self):
        self.seed_reference()
        self.service.set_shop_price("5760", "5810")
        self.assertEqual((self.store.audit[0]["reason"], self.review()["details"]["reason"]), (FIRST_CHANGE, ""))
        self.service.set_shop_price("5761", "5811", "السوق اتحرك")
        self.assertEqual((self.store.audit[2]["reason"], self.store.reviews[1]["details"]["reason"]), ("السوق اتحرك", "السوق اتحرك"))

    # ---- refusals: nothing is written
    def test_bad_input_is_refused_in_arabic_and_nothing_is_written(self):
        self.seed_reference()
        for buy, sell in (("5810", "5760"), ("abc", "5810"), ("5760", ""), ("0", "5810"), ("-5", "5810"), ("NaN", "5810"), ("5760", "Infinity"), (5760.5, "5810")):
            with self.subTest(buy=buy, sell=sell), self.assertRaises(ValueError) as caught:
                self.service.set_shop_price(buy, sell)
            self.assertTrue(any("؀" <= char <= "ۿ" for char in str(caught.exception)))
        self.assertEqual((self.store.publications, self.store.reviews, self.store.settings["mode"]), (0, [], "MANUAL"))

    def test_without_the_gold_price_set_right_nothing_is_written_even_for_a_manager(self):
        self.seed_reference()
        self.login(MANAGER_ONLY)
        with self.assertRaises(PermissionError):
            self.service.set_shop_price("5760", "5810")
        self.assertEqual((self.store.publications, self.store.reviews), (0, []))

    def test_a_right_revoked_after_login_is_refused_by_the_service(self):
        self.seed_reference()
        self.permissions = frozenset({"APP_LOGIN"})                                                 # the database grants changed, the session still carries the old ones
        with self.assertRaises(PermissionError):
            self.service.set_shop_price("5760", "5810")
        self.assertEqual((self.store.publications, self.store.reviews), (0, []))

    def test_a_stale_session_is_refused(self):
        self.seed_reference()
        old_actor = self.session.current_actor()
        self.login()
        with self.assertRaises(PermissionError):
            self.service.set_shop_price("5760", "5810", _expected_actor=old_actor)
        self.assertEqual((self.store.publications, self.store.reviews), (0, []))

    def test_a_failing_review_insert_rolls_the_publication_and_the_mode_back(self):
        self.seed_reference()
        self.store.settings["mode"] = "AUTO"
        with patch.object(MemoryRepository, "insert_price_change_review", side_effect=RuntimeError("boom")), self.assertRaises(RuntimeError):
            self.service.set_shop_price("5760", "5810")
        self.assertEqual((self.store.publications, self.store.reviews, self.store.settings["mode"], self.store.active), (0, [], "AUTO", []))

    # ---- what the card shows
    def test_the_snapshot_carries_the_newest_automatic_21k_quote_for_information(self):
        self.seed_reference()
        reference = self.service.snapshot()["reference"]
        self.assertEqual((reference["buy21"], reference["sell21"], reference["range_egp"]), ("5740.0000", "5800.0000", "30"))
        self.assertEqual(reference["at"], NOW.isoformat())
        self.store.reference.clear()
        self.assertEqual(self.service.snapshot()["reference"], {"buy21": None, "sell21": None, "at": None, "range_egp": "30"})

    def test_the_live_difference_writes_nothing_and_says_it_in_words(self):
        self.seed_reference()
        preview = self.service.shop_price_preview("5760", "5810")
        self.assertEqual((preview["diff_buy"], preview["diff_sell"], preview["out_of_range"]), ("20.00", "10.00", False))
        self.assertIn("أعلى بـ 20.00 ج", preview["text"])
        far = self.service.shop_price_preview("5900", "5950")
        self.assertTrue(far["out_of_range"])
        with self.assertRaises(ValueError):
            self.service.shop_price_preview("5810", "5760")
        self.assertEqual((self.store.publications, self.store.reviews), (0, []))

    def test_the_live_difference_without_an_automatic_price_is_unavailable_not_zero(self):
        preview = self.service.shop_price_preview("5760", "5810")
        self.assertEqual((preview["diff_buy"], preview["diff_sell"], preview["out_of_range"]), (None, None, False))
        self.assertIn("بدون مقارنة", preview["text"])


if __name__ == "__main__":
    unittest.main()
