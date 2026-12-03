"""Coherent, auditable gold prices. Network work precedes publication locks.

All I/O methods are synchronous for use by a worker, never by the GUI thread.
Database DATETIME values written by this engine are UTC, including audit times.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from hashlib import sha256
import json
from threading import Lock
import logging
from types import MappingProxyType
from typing import Mapping

from repositories.gold_price_repository import GoldPriceRepository, gold_price_transaction
from services import shop_price_rules
from services.authorization_service import AuthorizationService
from services.gold_price_provider import (
    NormalizedQuote, ProviderError, QuoteValidationError, configured_providers,
    validate_quotes, GOLDTIMO_MAX_SKEW_SECONDS,
)


UTC = timezone.utc
PRICE = Decimal("0.0001")
KARATS = (18, 21, 24)                    # the PROVIDER karats: fetched, validated, deviation- and history-checked
DERIVED_KARAT = 22                       # published beside them, derived from the approved 24K quote of the SAME group
DERIVATION_22K = {
    "method": "KARAT_RATIO_FROM_24K", "base_karat": 24, "formula": "price(22K) = price(24K) * 22 / 24",
    "rounding": "ROUND_HALF_UP", "decimal_places": 4,
}
DERIVATION = {
    "method": "BASE_21_K_DIV_21", "base_karat": 21,
    "formula": "price(K) = price(21K) * K / 21",
    "rounding": "ROUND_HALF_UP", "decimal_places": 4,
}
SHOP_PRICE_PERMISSION = "GOLD_PRICE_SET"
SHOP_PRICE_REASON = "إدخال سعر من الشريط الجانبي"
SHOP_DERIVATION = {
    "method": "SHOP_21K_ENTERED", "base_karat": 21,
    "formula": "21K = entered; 18K / 24K = automatic price(K) + (entered 21K - automatic 21K), else entered * K / 21",
    "rounding": "ROUND_HALF_UP", "decimal_places": 4,
}


class PriceUnavailable(ValueError):
    pass


def derive_22k(quote24):
    """The 22K quote of one approved 24K quote: each side = stored 24K price * 22 / 24, 4 decimals, ROUND_HALF_UP (the engine's
    one price rule). Same source, same provider and fetch timestamps; never read-time and never from another karat."""
    if quote24.karat != 24:
        raise ValueError("22K is derived from the 24K quote only.")
    buy, sell = (
        (value * Decimal(22) / Decimal(24)).quantize(PRICE, ROUND_HALF_UP)
        for value in (quote24.shop_buy_price_per_gram, quote24.shop_sell_price_per_gram))
    if not Decimal("0") < buy <= sell:
        raise ValueError("المشتق عيار 22 خارج المجال المسموح؛ راجع سعر عيار 24.")
    return NormalizedQuote(
        source_code=quote24.source_code, karat=DERIVED_KARAT, shop_buy_price_per_gram=buy, shop_sell_price_per_gram=sell,
        currency=quote24.currency, unit=quote24.unit, provider_timestamp=quote24.provider_timestamp,
        fetched_at=quote24.fetched_at, refresh_attempt_id=quote24.refresh_attempt_id)


def usable_rows(rows):
    """The active rows a reader may use. A 22K row counts only when it is exactly the derivation of the 24K row of its OWN group
    (method DERIVED, same group, provenance = that 24K quote, prices equal to the rule); otherwise it is dropped, so 22K is simply
    unavailable (PRICE_MISSING) while 18/21/24 stay untouched. Nothing is ever derived here."""
    rows = list(rows)
    extra = [r for r in rows if int(r["karat_value"]) == DERIVED_KARAT]
    if not extra:
        return rows
    base = [r for r in rows if int(r["karat_value"]) != DERIVED_KARAT]
    row24 = next((r for r in base if int(r["karat_value"]) == 24), None)
    if row24 is None or len(extra) != 1:
        return base
    row22 = extra[0]
    try:
        expected = [(row24[key] * Decimal(22) / Decimal(24)).quantize(PRICE, ROUND_HALF_UP)
                    for key in ("shop_buy_price_per_gram", "shop_sell_price_per_gram")]
        consistent = (row22["quote_group_id"] == row24["quote_group_id"] and row22["quote_method"] == "DERIVED"
                      and row22.get("derived_from_quote_id") == row24["quote_id"]
                      and [row22["shop_buy_price_per_gram"], row22["shop_sell_price_per_gram"]] == expected)
    except (TypeError, InvalidOperation, KeyError):
        consistent = False
    return base + [row22] if consistent else base


class PriceChanged(ValueError):
    pass


@dataclass(frozen=True)
class BillingKaratPrice:
    karat_id: int
    karat: int
    shop_buy_price_per_gram: Decimal
    shop_sell_price_per_gram: Decimal
    quote_id: int
    activation_id: int
    provider_timestamp: datetime  # this karat's own provider time (UTC)


@dataclass(frozen=True)
class BillingPriceSet:
    price_token: str
    mode: str
    status: str
    warnings: tuple[str, ...]
    requires_acknowledgement: bool
    prices: Mapping[int, BillingKaratPrice]
    provenance: Mapping


def utc_now():
    return datetime.now(UTC)


def as_utc(value):
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def stamp(value):
    return as_utc(value).isoformat() if value is not None else ""


class GoldPriceService:
    def __init__(self, session, *, transaction_factory=gold_price_transaction,
                 repository_factory=GoldPriceRepository, providers=None,
                 authorization=None, clock=utc_now):
        self._session = session
        self._transaction = transaction_factory
        self._repository = repository_factory
        self._configuration_error = ""
        self._dynamic_providers = providers is None
        try:
            self._providers = configured_providers() if providers is None else dict(providers)
        except ValueError:
            self._providers = {}
            self._configuration_error = "إعدادات موفر الأسعار غير صحيحة؛ راجع ملف الإعدادات."
        self._authorization = authorization or AuthorizationService(session)
        self._clock = clock
        self._refresh_lock = Lock()
        self._last_error = ""
        self._failed_group = None
        self._last_warnings = ()

    @staticmethod
    def _settings_key(settings):
        return tuple(settings.get(key) for key in (
            "mode", "primary_source_id", "fallback_source_id", "reference_source_id",
            "refresh_seconds", "stale_after_seconds", "max_deviation_percent", "updated_at"))

    @staticmethod
    def _check_settings(settings):
        if not settings or settings.get("mode") not in ("AUTO", "MANUAL"):
            raise PriceUnavailable("إعدادات محرك أسعار الذهب غير متاحة.")
        if (int(settings["refresh_seconds"]) < 10
                or int(settings["stale_after_seconds"]) < int(settings["refresh_seconds"])
                or not Decimal("0") < Decimal(settings["max_deviation_percent"]) <= Decimal("100")):
            raise PriceUnavailable("إعدادات تحديث أسعار الذهب غير صحيحة.")

    def _read(self):
        with self._transaction() as connection:
            repo = self._repository(connection)
            settings = repo.get_settings(lock=True)
            self._check_settings(settings)
            return settings, repo.get_sources(), repo.get_karats(), usable_rows(repo.get_active())

    @staticmethod
    def _coherent(rows):
        rows = usable_rows(rows)
        if sorted(int(r["karat_value"]) for r in rows) not in (sorted(KARATS), sorted(KARATS + (DERIVED_KARAT,))):
            return False
        for field in ("quote_group_id", "source_code", "fetched_at",
                      "activation_type", "activated_at"):
            if len({r[field] for r in rows}) != 1:
                return False
        try:
            timestamps = [as_utc(r["provider_timestamp"]) for r in rows]
            skew = (max(timestamps) - min(timestamps)).total_seconds()
            if skew > (GOLDTIMO_MAX_SKEW_SECONDS if rows[0]["source_code"] == "GOLDTIMO" else 0):
                return False
            return all(
                isinstance(r["shop_buy_price_per_gram"], Decimal)
                and isinstance(r["shop_sell_price_per_gram"], Decimal)
                and r["shop_buy_price_per_gram"].is_finite()
                and r["shop_sell_price_per_gram"].is_finite()
                and Decimal("0") < r["shop_buy_price_per_gram"] <= r["shop_sell_price_per_gram"]
                and r["provider_timestamp"] is not None
                and r["validation_status"] == "ACCEPTED"
                for r in rows)
        except (TypeError, InvalidOperation):
            return False

    @staticmethod
    def _token(settings, rows):
        # Freshness/age/download errors intentionally do not change price identity.
        data = {"mode": settings["mode"], "prices": [
            {key: str(row[key]) for key in (
                "karat_id", "quote_id", "activation_id", "quote_group_id", "source_code",
                "shop_buy_price_per_gram", "shop_sell_price_per_gram", "provider_timestamp")}
            for row in sorted(rows, key=lambda r: int(r["karat_value"]))]}
        return sha256(json.dumps(data, sort_keys=True).encode("utf-8")).hexdigest()

    def _snapshot(self, settings, rows):
        now = as_utc(self._clock())
        coherent = self._coherent(rows)
        active_group = rows[0]["quote_group_id"] if coherent else None
        error = (self._last_error if settings["mode"] == "AUTO"
                 and active_group == self._failed_group else "")
        result = dict(mode=settings["mode"], status="UNAVAILABLE", source="",
                      provider_timestamp="", fetched_at="", activated_at="", age_seconds=None,
                      warnings=[], prices=[], refresh_seconds=int(settings["refresh_seconds"]),
                      price_token="")
        if not coherent:
            result["warnings"] = ["لا تتوفر مجموعة أسعار متكاملة لعيارات 18 و21 و24."]
            if self._configuration_error:
                result["warnings"].append(self._configuration_error)
            if error:
                result.update(status="ERROR", warnings=result["warnings"] + [error])
            return result
        first = rows[0]
        timestamps = [as_utc(r["provider_timestamp"]) for r in rows]
        earliest, latest = min(timestamps), max(timestamps)
        age = max(0, int((now - earliest).total_seconds()))
        manual = first["source_code"] == "MANUAL" or first["activation_type"] == "MANUAL"
        stale = age > int(settings["stale_after_seconds"]) and not manual     # owner 2026-12-03: an entered (manual) price stays valid until it is changed; only automatic prices go stale
        warnings = list(self._last_warnings) if settings["mode"] == "AUTO" else []
        if self._configuration_error:
            warnings.append(self._configuration_error)
        if stale:
            warnings.append("الأسعار قديمة؛ يلزم الإقرار بها قبل استخدامها في الفاتورة.")
        if settings["mode"] == "MANUAL":
            warnings.append("التسعير يدوي؛ التحديث التلقائي متوقف.")
        if first["activation_type"] == "FALLBACK":
            warnings.append("الأسعار من المصدر البديل.")
        if error:
            warnings.append(error)
        status = "ERROR" if error else ("STALE_ALLOWED" if stale else "FRESH")
        if (latest - now).total_seconds() > 120:
            status = "ERROR"
            warnings.append("توقيت الأسعار في المستقبل؛ راجع الساعة والمصدر.")
        result.update(
            status=status, source=first["source_code"],
            provider_timestamp=stamp(latest), timestamp_skew_seconds=(latest - earliest).total_seconds(),
            fetched_at=stamp(first["fetched_at"]), activated_at=stamp(first["activated_at"]),
            age_seconds=age, warnings=list(dict.fromkeys(warnings)),
            price_token=self._token(settings, rows),
            prices=[dict(karat=str(r["karat_value"]), karat_id=str(r["karat_id"]),
                         shop_buy_price_per_gram=format(r["shop_buy_price_per_gram"], ".4f"),
                         shop_sell_price_per_gram=format(r["shop_sell_price_per_gram"], ".4f"),
                         provider_timestamp=stamp(r["provider_timestamp"]),
                         derived=int(r["karat_value"]) == DERIVED_KARAT,
                         derived_note="مشتق من عيار 24" if int(r["karat_value"]) == DERIVED_KARAT else "")
                    for r in sorted(rows, key=lambda r: int(r["karat_value"]))],
        )
        return result

    def snapshot(self):
        settings, _, _, rows = self._read()
        result = self._snapshot(settings, rows)
        result["reference"] = self._reference_view(self._read_reference(settings, rows))
        return result

    # ------------------------------------------------------------------ shop price entry (owner 2026-12-03): the employee types the 21K buy / sell price, the automatic price is information only
    def _automatic_reference(self, repo, settings, karats, active):
        """{karat: {buy, sell, at}} of the AUTOMATIC price: the price in force while the engine is still AUTOMATIC, otherwise the quotes the refresh worker recorded as a reference during the last 15 minutes.
        Empty when there is none (never a guess)."""
        now = as_utc(self._clock())
        limit = timedelta(seconds=shop_price_rules.REFERENCE_MAX_AGE_SECONDS)
        by_id = {int(v): int(k) for k, v in karats.items()}
        found = {}
        recent = repo.recent_reference_quotes([karats[k] for k in KARATS if k in karats], now - limit, now + timedelta(seconds=120))
        for karat_id, row in recent.items():
            if int(karat_id) in by_id:
                found[by_id[int(karat_id)]] = {"buy": row["shop_buy_price_per_gram"], "sell": row["shop_sell_price_per_gram"], "at": row["provider_timestamp"]}
        rows = usable_rows(active)
        if settings["mode"] == "AUTO" and rows and self._coherent(rows) and rows[0]["source_code"] != "MANUAL":
            if all(now - as_utc(r["provider_timestamp"]) <= limit for r in rows):
                for row in rows:
                    found[int(row["karat_value"])] = {"buy": row["shop_buy_price_per_gram"], "sell": row["shop_sell_price_per_gram"], "at": row["provider_timestamp"]}
        return {k: v for k, v in found.items() if k in KARATS}

    def _read_reference(self, settings, active):
        """The automatic reference for display; any read problem (an older schema, a connection) leaves it empty instead of breaking the price card."""
        try:
            with self._transaction() as connection:
                repo = self._repository(connection)
                return self._automatic_reference(repo, settings, repo.get_karats(), active)
        except Exception as exc:
            logging.getLogger(__name__).warning("gold price reference not read: %s", type(exc).__name__)
            return {}

    @staticmethod
    def _reference_view(auto):
        auto21 = auto.get(21) or {}
        return {"buy21": None if not auto21 else format(Decimal(auto21["buy"]), ".4f"), "sell21": None if not auto21 else format(Decimal(auto21["sell"]), ".4f"),
                "at": None if not auto21 else as_utc(auto21["at"]).isoformat(), "range_egp": str(shop_price_rules.PRICE_RANGE_EGP)}

    def shop_price_preview(self, buy21, sell21):
        """The live line under the two fields: the difference from the automatic price in words. A pure read, nothing is saved."""
        buy, sell = self._shop_values(buy21, sell21)
        settings, _, _, rows = self._read()
        auto21 = self._read_reference(settings, rows).get(21)
        result = shop_price_rules.differences(buy, sell, auto21)
        text = shop_price_rules.summary(result, {"buy": buy, "sell": sell}, auto21, urgent=result["out_of_range"])
        return {"diff_buy": None if result["diff_buy"] is None else str(result["diff_buy"]), "diff_sell": None if result["diff_sell"] is None else str(result["diff_sell"]),
                "out_of_range": result["out_of_range"], "text": text}

    def _shop_values(self, buy21, sell21):
        buy, sell = self._manual_value(buy21), self._manual_value(sell21)
        if sell < buy:
            raise ValueError("سعر بيع المحل يجب ألا يقل عن سعر شراء المحل.")
        return buy.quantize(PRICE, ROUND_HALF_UP), sell.quantize(PRICE, ROUND_HALF_UP)

    def set_shop_price(self, buy21, sell21, reason="", *, _expected_actor=None):
        """The employee's price (GOLD_PRICE_SET): published as a MANUAL activation, the mode becomes MANUAL and ONE PRICE_CHANGE review for the manager is written in the SAME transaction. Beyond
        `PRICE_RANGE_EGP` from the automatic price the price is still saved and the review is urgent; without a recent automatic price it is saved and the review says so."""
        original = self._actor(_expected_actor)
        given = self._reason(reason, required=False)
        buy, sell = self._shop_values(buy21, sell21)
        with self._transaction() as connection:
            repo = self._repository(connection)
            settings = repo.get_settings(lock=True)
            self._check_settings(settings)
            actor = self._authorization.require_permission(connection, original, SHOP_PRICE_PERMISSION)
            sources, karats = repo.get_sources(), repo.get_karats()
            source = sources.get("MANUAL")
            if not source or not source["is_enabled"] or source["source_type"] != "MANUAL":
                raise PriceUnavailable("مصدر التسعير اليدوي غير متاح.")
            self._check_karats(karats)
            active = repo.get_active(lock=True)
            auto = self._automatic_reference(repo, settings, karats, active)
            now = as_utc(self._clock()).replace(microsecond=0)
            previous = next(({"buy": r["shop_buy_price_per_gram"], "sell": r["shop_sell_price_per_gram"]} for r in usable_rows(active) if int(r["karat_value"]) == 21), None)
            auto21 = auto.get(21)
            guard = shop_price_rules.typo_guard(buy, sell, auto21, previous)
            if guard["blocked"]:                                                    # a missing zero or an extra digit: nothing is written
                raise ValueError(shop_price_rules.guard_text(guard["basis"]))
            compared = shop_price_rules.differences(buy, sell, auto21)
            derived = shop_price_rules.derive_karat_quotes(buy, sell, auto)
            quotes = tuple(NormalizedQuote(source_code="MANUAL", karat=karat, shop_buy_price_per_gram=derived[karat]["buy"], shop_sell_price_per_gram=derived[karat]["sell"],
                                           currency="EGP", unit="GRAM", provider_timestamp=now, fetched_at=now) for karat in KARATS)
            try:
                quotes = validate_quotes(quotes, "MANUAL", now)
            except QuoteValidationError as exc:
                raise ValueError("تعذر اشتقاق أسعار العيارات الأخرى من هذا السعر؛ راجع سعر الشراء وسعر البيع.") from exc
            quotes = self._with_derived(quotes, karats)
            group_id = repo.append_publication(
                quotes, karat_ids=karats, source_id=source["id"], activation_type="MANUAL", actor=actor, reason=given or SHOP_PRICE_REASON, activated_at=now, derivation=SHOP_DERIVATION)
            repo.set_mode("MANUAL", actor, given or SHOP_PRICE_REASON, now)
            entered = {"buy": buy, "sell": sell}
            auto_prices = None if not auto21 else {"buy": Decimal(auto21["buy"]), "sell": Decimal(auto21["sell"])}
            methods = {karat: derived[karat]["method"] for karat in (18, 24)}
            urgent = compared["out_of_range"]
            repo.insert_price_change_review(
                shop_price_rules.summary(compared, entered, auto_prices, urgent),
                shop_price_rules.review_details(compared, entered, auto_prices, previous, methods, given, now, auto_at=None if not auto21 else as_utc(auto21["at"])), actor.user_id)
            saved_settings, saved_rows = repo.get_settings(), usable_rows(repo.get_active())
            if (saved_settings["mode"] != "MANUAL" or not self._coherent(saved_rows)
                    or any(row["quote_group_id"] != group_id or row["source_code"] != "MANUAL" for row in saved_rows)):
                raise PriceUnavailable("تعذر التحقق من حفظ السعر؛ لم يتم اعتماد التغيير.")
            saved_snapshot = self._snapshot(saved_settings, saved_rows)
            saved_snapshot["reference"] = self._reference_view(auto)
            if not self._session.is_current(original):
                raise PermissionError("انتهت جلسة الدخول.")
        self._last_error, self._last_warnings = "", ()
        return saved_snapshot

    @staticmethod
    def _manual_value(value):
        if not isinstance(value, (str, Decimal)):
            raise ValueError("أدخل السعر كرقم عشري صحيح.")
        try:
            number = Decimal(value.strip() if isinstance(value, str) else value)
            if not number.is_finite() or not Decimal("0") < number < Decimal("10000000000"):
                raise ValueError("يجب أن يكون السعر موجباً ومحدوداً.")
            rounded = number.quantize(PRICE, rounding=ROUND_HALF_UP)
            if rounded <= 0 or rounded >= Decimal("10000000000"):
                raise ValueError("السعر خارج المجال المسموح.")
            return number
        except InvalidOperation as exc:
            raise ValueError("أدخل سعراً عشرياً صحيحاً.") from exc

    def _manual_quotes(self, buy21, sell21):
        buy, sell = self._manual_value(buy21), self._manual_value(sell21)
        if sell < buy:
            raise ValueError("سعر بيع المحل يجب ألا يقل عن سعر شراء المحل.")
        # Compare the original Decimal values before rounding can hide a
        # reversed spread. Derivation still uses the approved four-place base.
        buy, sell = (value.quantize(PRICE, ROUND_HALF_UP) for value in (buy, sell))
        now = as_utc(self._clock()).replace(microsecond=0)
        quotes = tuple(NormalizedQuote(
            source_code="MANUAL", karat=karat,
            shop_buy_price_per_gram=(buy * Decimal(karat) / Decimal(21)).quantize(PRICE, ROUND_HALF_UP),
            shop_sell_price_per_gram=(sell * Decimal(karat) / Decimal(21)).quantize(PRICE, ROUND_HALF_UP),
            currency="EGP", unit="GRAM", provider_timestamp=now, fetched_at=now,
        ) for karat in KARATS)
        try:
            return validate_quotes(quotes, "MANUAL", now)
        except QuoteValidationError as exc:
            raise ValueError("الأسعار المشتقة خارج المجال المسموح؛ راجع أسعار عيار 21.") from exc

    def preview_manual(self, buy21, sell21):
        """The provider-contract karats only (18/21/24). 22K is derived from the 24K row at activation and shown, labelled, in the
        published prices; a preview stays a pure calculation with no database access."""
        return [dict(karat=str(q.karat),
                     shop_buy_price_per_gram=format(q.shop_buy_price_per_gram, ".4f"),
                     shop_sell_price_per_gram=format(q.shop_sell_price_per_gram, ".4f"))
                for q in self._manual_quotes(buy21, sell21)]

    @staticmethod
    def _reason(reason, *, required=True):
        if not isinstance(reason, str) or (required and not reason.strip()):
            raise ValueError("سبب تغيير السعر مطلوب.")
        if len(reason.strip()) > 500:
            raise ValueError("السبب يجب ألا يتجاوز 500 حرف.")
        return reason.strip()

    def _actor(self, expected):
        original = expected if expected is not None else self._session.require_authenticated()
        if not self._session.is_current(original):
            raise PermissionError("انتهت جلسة الدخول.")
        return original

    def activate_manual(self, buy21, sell21, reason, *, _expected_actor=None):
        original = self._actor(_expected_actor)
        reason = self._reason(reason)
        quotes = self._manual_quotes(buy21, sell21)
        with self._transaction() as connection:
            repo = self._repository(connection)
            settings = repo.get_settings(lock=True)
            self._check_settings(settings)
            actor = self._authorization.require_permission(connection, original, "SETTINGS_MANAGE")
            sources, karats = repo.get_sources(), repo.get_karats()
            source = sources.get("MANUAL")
            if not source or not source["is_enabled"] or source["source_type"] != "MANUAL":
                raise PriceUnavailable("مصدر التسعير اليدوي غير متاح.")
            self._check_karats(karats)
            quotes = self._with_derived(quotes, karats)       # 22K from the stored (rounded) 24K, when its master row is active
            group_id = repo.append_publication(
                quotes, karat_ids=karats, source_id=source["id"], activation_type="MANUAL",
                actor=actor, reason=reason, activated_at=as_utc(self._clock()), derivation=DERIVATION)
            repo.set_mode("MANUAL", actor, reason, as_utc(self._clock()))
            # Read our own publication while the settings lock is still held.
            # A second connection after COMMIT could fail and misreport a saved
            # price as unsuccessful, leaving the dialog/top bar on old values.
            saved_settings, saved_rows = repo.get_settings(), usable_rows(repo.get_active())
            if (saved_settings["mode"] != "MANUAL" or not self._coherent(saved_rows)
                    or any(row["quote_group_id"] != group_id or row["source_code"] != "MANUAL"
                           for row in saved_rows)):
                raise PriceUnavailable("تعذر التحقق من تفعيل الأسعار اليدوية؛ لم يتم اعتماد التغيير.")
            saved_snapshot = self._snapshot(saved_settings, saved_rows)
            if not self._session.is_current(original):
                raise PermissionError("انتهت جلسة الدخول.")
        self._last_error, self._last_warnings = "", ()
        # Publish to the ViewModel only after the transaction successfully commits.
        return saved_snapshot

    @staticmethod
    def _check_karats(karats):
        if not set(KARATS) <= set(karats):                 # 22K is optional here: without its master row it is just unpublished
            raise PriceUnavailable("يلزم تفعيل عيارات 18 و21 و24 في البيانات الأساسية.")

    @staticmethod
    def _with_derived(quotes, karat_ids):
        """The provider / manual quotes plus the derived 22K quote (after ALL provider validation), when 22K is an active karat."""
        quotes = tuple(quotes)
        if DERIVED_KARAT not in karat_ids:
            return quotes
        quote24 = next((q for q in quotes if q.karat == 24), None)
        if quote24 is None:                                 # never substitute another karat
            raise PriceUnavailable("تعذر اشتقاق عيار 22: لا يوجد سعر معتمد لعيار 24.")
        return quotes + (derive_22k(quote24),)

    @staticmethod
    def _source_by_id(sources, source_id):
        return next((source for source in sources.values() if source["id"] == source_id), None)

    def _fetch(self, source, settings):
        if not source or not source["is_enabled"] or source["source_type"] not in (
                "LOCAL_MARKET", "GLOBAL_REFERENCE"):
            raise ProviderError("مصدر الأسعار التلقائي غير مهيأ أو غير مفعل.")
        provider = self._providers.get(source["code"])
        if self._dynamic_providers and source["code"] == "GOLDTIMO":
            from config.gold_price_config import GoldTimoConfig
            from services.gold_price_provider import GoldTimoProvider
            with self._transaction() as connection:
                options = self._repository(connection).get_provider_options()
            provider = GoldTimoProvider(GoldTimoConfig.from_env(options=options))
        if provider is None:
            raise ProviderError("موفر الأسعار غير مهيأ في إعدادات الاتصال.")
        quotes = validate_quotes(provider.fetch(), source["code"], as_utc(self._clock()))
        age = (as_utc(self._clock()) - min(q.provider_timestamp for q in quotes)).total_seconds()
        if age > int(settings["stale_after_seconds"]):
            raise QuoteValidationError("المصدر أعاد أسعاراً قديمة.")
        return quotes

    @staticmethod
    def _check_deviation(quotes, baseline, maximum):
        maximum = Decimal(maximum)
        for q in quotes:
            previous = baseline.get(q.karat)
            if previous is None:
                continue
            for field in ("shop_buy_price_per_gram", "shop_sell_price_per_gram"):
                prior = previous[field] if isinstance(previous, dict) else getattr(previous, field)
                current = getattr(q, field)
                if abs(current - prior) * Decimal(100) / prior > maximum:
                    raise QuoteValidationError("انحراف السعر يتجاوز الحد المسموح؛ يلزم مراجعة المصدر.")

    def _record_rejection(self, code, error):
        # Only stable error categories, never HTTP bodies/URLs/API keys.
        detail = type(error).__name__
        if isinstance(error, QuoteValidationError):
            # These messages are generated by our validation boundary, without
            # interpolating the untrusted response, request URL or credentials.
            detail += ": " + str(error)
        with self._transaction() as connection:
            self._repository(connection).append_rejection(
                code, detail, as_utc(self._clock()))

    def _candidate(self, settings, sources, active):
        baseline = {int(r["karat_value"]): r for r in active} if self._coherent(active) else {}
        reference_id = settings["reference_source_id"]
        reference = None
        if reference_id is not None:
            source = self._source_by_id(sources, reference_id)
            try:
                reference = self._fetch(source, settings)
            except (ProviderError, ValueError, TimeoutError, OSError) as exc:
                self._record_rejection(source["code"] if source else "REFERENCE", exc)
                raise PriceUnavailable("تعذر التحقق من المصدر المرجعي؛ تم الاحتفاظ بآخر أسعار.") from exc
        failures = []
        candidates = list(dict.fromkeys((settings["primary_source_id"], settings["fallback_source_id"])))
        for index, source_id in enumerate(candidates):
            if source_id is None:
                continue
            source = self._source_by_id(sources, source_id)
            try:
                quotes = (reference if source_id == reference_id else self._fetch(source, settings))
                self._check_deviation(quotes, baseline, settings["max_deviation_percent"])
                if reference:
                    self._check_deviation(quotes, {q.karat: q for q in reference},
                                          settings["max_deviation_percent"])
                # No network is in this transaction. Check before choosing the
                # candidate so stale/revised primary history can use fallback.
                with self._transaction() as connection:
                    latest = self._repository(connection).latest_source_quotes(source["id"])
                self._check_history(quotes, latest)
                return source, quotes, ("FALLBACK" if index or failures else "AUTO"), failures
            except (ProviderError, ValueError, TimeoutError, OSError) as exc:
                self._record_rejection(source["code"] if source else "UNCONFIGURED", exc)
                failures.append("تعذر اعتماد المصدر الأساسي؛ تمت محاولة المصدر البديل.")
        raise PriceUnavailable("تعذر جلب مجموعة أسعار صالحة؛ راجع تهيئة المصادر والاتصال.")

    @staticmethod
    def _same_quotes(quotes, rows):
        existing = {int(r["karat_value"]): r for r in rows}
        if not set(KARATS) <= set(existing):
            return False
        return all(as_utc(existing[q.karat]["provider_timestamp"]) == q.provider_timestamp
                   and existing[q.karat]["shop_buy_price_per_gram"] == q.shop_buy_price_per_gram
                   and existing[q.karat]["shop_sell_price_per_gram"] == q.shop_sell_price_per_gram
                   for q in quotes)

    @classmethod
    def _check_history(cls, quotes, latest):
        if not latest:
            return
        if quotes[0].source_code == "GOLDTIMO":
            previous = {int(row["karat_value"]): row for row in latest}
            for quote in quotes:
                row = previous.get(quote.karat)
                if row is None:
                    raise QuoteValidationError("Previous GoldTimo publication is incomplete.")
                stamp = as_utc(row["provider_timestamp"])
                if quote.provider_timestamp < stamp:
                    raise QuoteValidationError("GoldTimo returned an older karat timestamp.")
                if quote.provider_timestamp == stamp and any(
                        getattr(quote, field) != row[field] for field in
                        ("shop_buy_price_per_gram", "shop_sell_price_per_gram")):
                    raise QuoteValidationError("GoldTimo changed a karat price without a newer timestamp.")
            return
        newest = max(as_utc(r["provider_timestamp"]) for r in latest)
        if quotes[0].provider_timestamp < newest:
            raise QuoteValidationError("المصدر أعاد توقيتاً أقدم من آخر سعر محفوظ.")
        if quotes[0].provider_timestamp == newest and not cls._same_quotes(quotes, latest):
            raise QuoteValidationError("المصدر غيّر الأسعار دون تغيير توقيت السعر.")

    def _publish_auto(self, original, initial, source, quotes, activation_type,
                      *, returning=False, reason=""):
        with self._transaction() as connection:
            repo = self._repository(connection)
            settings = repo.get_settings(lock=True)
            self._check_settings(settings)
            if not self._session.is_current(original):
                raise PermissionError("انتهت جلسة الدخول.")
            if self._settings_key(settings) != self._settings_key(initial):
                raise PriceChanged("تغير وضع التسعير أو إعداداته أثناء التحديث؛ أعد المحاولة.")
            if not returning and settings["mode"] != "AUTO":
                return
            actor = (self._authorization.require_permission(connection, original, "SETTINGS_MANAGE")
                     if returning else None)
            sources = repo.get_sources()
            current_source = sources.get(source["code"])
            if (not current_source or not current_source["is_enabled"]
                    or current_source["id"] != source["id"]
                    or current_source["source_type"] not in ("LOCAL_MARKET", "GLOBAL_REFERENCE")):
                raise PriceChanged("تغير المصدر أثناء التحديث؛ أعد المحاولة.")
            karats = repo.get_karats()
            self._check_karats(karats)
            now = as_utc(self._clock())
            if (now - min(q.provider_timestamp for q in quotes)).total_seconds() > int(settings["stale_after_seconds"]):
                raise PriceUnavailable("أصبحت أسعار المصدر قديمة قبل اعتمادها.")
            active = usable_rows(repo.get_active(lock=True))
            if self._coherent(active):
                self._check_deviation(quotes, {int(r["karat_value"]): r for r in active},
                                      settings["max_deviation_percent"])
            latest = repo.latest_source_quotes(source["id"])
            self._check_history(quotes, latest)
            if not returning and self._coherent(active) and active[0]["source_code"] == source["code"]:
                # Unchanged provider prices are not republished -- unless the current set still lacks the 22K row it should have.
                if self._same_quotes(quotes, active) and (
                        DERIVED_KARAT not in karats or any(int(r["karat_value"]) == DERIVED_KARAT for r in active)):
                    return  # Preserve quote/token/fetched/activated timestamps.
            quotes = self._with_derived(quotes, karats)
            repo.append_publication(
                quotes, karat_ids=karats, source_id=source["id"], activation_type=activation_type,
                actor=actor, reason=reason or "Automatic provider refresh", activated_at=now)
            if returning:
                repo.set_mode("AUTO", actor, reason or "Explicit return to AUTO", now)
            if not self._session.is_current(original):
                raise PermissionError("انتهت جلسة الدخول.")

    def _record_reference(self, settings, sources):
        """Owner 2026-11-29: while the engine is in MANUAL mode the automatic provider is still asked (the same fetch and validation as a refresh) and its quotes are stored as a REFERENCE only: they are
        never activated and never an invoice price. A manual-price invoice compares itself with them (`reference_prices`). Every failure is only logged: a manual price must keep working."""
        try:
            source = self._source_by_id(sources, settings["primary_source_id"])
            if source is None or source["source_type"] == "MANUAL":
                return
            quotes = self._fetch(source, settings)                    # no transaction is open during the network call
            with self._transaction() as connection:
                repo = self._repository(connection)
                karats = repo.get_karats()
                quotes = self._with_derived(quotes, karats)
                repo.append_reference_quotes(source["id"], quotes, karats, as_utc(self._clock()))
        except Exception as exc:                                       # never raised into the refresh worker
            logging.getLogger(__name__).warning("gold price reference quote not recorded: %s", type(exc).__name__)

    def reference_prices(self, connection, karat_ids, *, max_age_seconds=900):
        """Use INSIDE Billing's transaction (no provider I/O, no lock): the automatic reference quote of each karat that the worker saw during the last `max_age_seconds`; {} when none (the engine was
        not in MANUAL mode for that long, the provider failed, or the schema predates migration 113). Returns {karat_id: {buy, sell, provider_timestamp, last_seen_at}}."""
        now = as_utc(self._clock())
        try:
            rows = self._repository(connection).recent_reference_quotes(karat_ids, now - timedelta(seconds=int(max_age_seconds)), now + timedelta(seconds=120))
        except Exception as exc:                                       # an older schema or a read problem must not stop an invoice
            logging.getLogger(__name__).warning("gold price reference read failed: %s", type(exc).__name__)
            return {}
        return {int(k): {"buy": r["shop_buy_price_per_gram"], "sell": r["shop_sell_price_per_gram"], "provider_timestamp": r["provider_timestamp"], "last_seen_at": r["last_seen_at"]}
                for k, r in rows.items()}

    def refresh(self, *, _expected_actor=None):
        original = self._actor(_expected_actor)
        if not self._refresh_lock.acquire(blocking=False):
            return self.snapshot()
        try:
            settings, sources, _, active = self._read()
            if settings["mode"] == "MANUAL":
                self._last_error, self._last_warnings = "", ()
                self._record_reference(settings, sources)
                return self.snapshot()
            try:
                source, quotes, kind, warnings = self._candidate(settings, sources, active)
                self._publish_auto(original, settings, source, quotes, kind)
                self._last_error, self._last_warnings = "", tuple(warnings)
            except PriceChanged:
                # Another process/user may have deliberately entered MANUAL.
                self._last_error, self._last_warnings = "", ()
            except PermissionError:
                raise
            except QuoteValidationError as exc:
                logging.getLogger(__name__).error("gold price refresh rejected: %s code=%s", type(exc).__name__, getattr(exc, "code", ""))
                self._record_rejection(source["code"], exc)
                self._last_error = "رفض تحديث الأسعار بعد التحقق؛ تم الاحتفاظ بآخر مجموعة سليمة."
                self._failed_group = active[0]["quote_group_id"] if self._coherent(active) else None
            except Exception as exc:
                logging.getLogger(__name__).error("gold price refresh failed: %s code=%s %s", type(exc).__name__, getattr(exc, "code", ""), str(exc)[:200])
                self._last_error = "فشل التحديث التلقائي؛ تم الاحتفاظ بآخر مجموعة أسعار سليمة."
                self._failed_group = active[0]["quote_group_id"] if self._coherent(active) else None
            return self.snapshot()
        finally:
            self._refresh_lock.release()

    def return_to_auto(self, reason="", *, _expected_actor=None):
        original = self._actor(_expected_actor)
        reason = self._reason(reason, required=False)
        if not self._refresh_lock.acquire(blocking=False):
            raise ValueError("يوجد تحديث جارٍ؛ انتظر اكتماله.")
        try:
            # Revalidate before accessing the provider, then again under publication lock.
            with self._transaction() as connection:
                repo = self._repository(connection)
                settings = repo.get_settings(lock=True)
                self._check_settings(settings)
                self._authorization.require_permission(connection, original, "SETTINGS_MANAGE")
                sources, active = repo.get_sources(), usable_rows(repo.get_active())
            source, quotes, kind, warnings = self._candidate(settings, sources, active)
            self._publish_auto(original, settings, source, quotes, kind,
                               returning=True, reason=reason)
            self._last_error, self._last_warnings = "", tuple(warnings)
            return self.snapshot()
        finally:
            self._refresh_lock.release()

    def _billing_set(self, settings, rows, required_karat_ids):
        try:
            requested = tuple(required_karat_ids)
        except TypeError as exc:
            raise ValueError("عيارات الفاتورة غير صحيحة.") from exc
        if not requested or any(type(value) is not int for value in requested):
            raise ValueError("يلزم تحديد معرفات عيارات الفاتورة كأعداد صحيحة.")
        snapshot = self._snapshot(settings, rows)
        if not snapshot["price_token"]:
            raise PriceUnavailable("لا تتوفر مجموعة أسعار مكتملة للفاتورة.")
        by_id = {int(r["karat_id"]): r for r in rows}
        if not set(requested).issubset(by_id):
            raise PriceUnavailable("أحد عيارات الفاتورة لا يملك سعراً معتمداً.")
        first = rows[0]
        # GoldTimo karats carry separate provider times; the set-level time is
        # the newest one, never a fabricated common value (see CLAUDE.md §13).
        timestamps = [as_utc(r["provider_timestamp"]) for r in rows]
        earliest, latest = min(timestamps), max(timestamps)
        if (latest - as_utc(self._clock())).total_seconds() > 120:
            raise PriceUnavailable("توقيت الأسعار في المستقبل؛ لا يمكن اعتمادها للفاتورة.")
        provenance = MappingProxyType(dict(
            source_code=first["source_code"], quote_group_id=first["quote_group_id"],
            currency="EGP", unit="GRAM", provider_timestamp=latest,
            timestamp_skew_seconds=(latest - earliest).total_seconds(),
            fetched_at=as_utc(first["fetched_at"]), activated_at=as_utc(first["activated_at"]),
            activation_type=first["activation_type"],
            activated_by_user_id=first.get("activated_by_user_id"),
            reason=first.get("reason"), quote_notes=first.get("notes"),
        ))
        prices = MappingProxyType({key: BillingKaratPrice(
            karat_id=key, karat=int(by_id[key]["karat_value"]),
            shop_buy_price_per_gram=by_id[key]["shop_buy_price_per_gram"],
            shop_sell_price_per_gram=by_id[key]["shop_sell_price_per_gram"],
            quote_id=int(by_id[key]["quote_id"]), activation_id=int(by_id[key]["activation_id"]),
            provider_timestamp=as_utc(by_id[key]["provider_timestamp"]),
        ) for key in sorted(set(requested))})
        return BillingPriceSet(snapshot["price_token"], snapshot["mode"], snapshot["status"],
                               tuple(snapshot["warnings"]), snapshot["status"] != "FRESH",
                               prices, provenance)

    def get_billing_price_set(self, required_karat_ids):
        settings, _, _, rows = self._read()
        return self._billing_set(settings, rows, required_karat_ids)

    def lock_and_validate_for_finalization(self, connection, price_token, required_karat_ids,
                                         *, acknowledged=False):
        """Use INSIDE Billing's existing transaction, before its ledger locks.

        Never opens/commits/rolls back a transaction or performs provider I/O.
        Locks remain held by the caller until its existing transaction completes.
        Billing must compare the returned exact prices with employee-confirmed
        line snapshots and persist provenance in its existing snapshot tables.
        """
        if not connection.in_transaction:
            raise RuntimeError("Price finalization validation requires the caller's active transaction.")
        repo = self._repository(connection)
        settings = repo.get_settings(lock=True)
        self._check_settings(settings)
        result = self._billing_set(settings, usable_rows(repo.get_active(lock=True)), required_karat_ids)
        if result.price_token != price_token:
            raise PriceChanged("تغيرت أسعار الذهب؛ راجع الأسعار وأكدها من جديد.")
        if result.requires_acknowledgement and acknowledged is not True:
            raise PriceUnavailable("يلزم الإقرار بتحذير الأسعار قبل إتمام الفاتورة.")
        return result
