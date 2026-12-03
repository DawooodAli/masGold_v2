"""Session-scoped presentation with controller-owned worker lifetime."""
from datetime import datetime, timezone
import re
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot

from app.workers.gold_price_worker import GoldPriceWorker
from services import shop_price_rules


class GoldPriceViewModel(QObject):
    changed = Signal()

    def __init__(self, session, service=None, parent=None):
        super().__init__(parent)
        if service is None:
            from services.gold_price_service import GoldPriceService
            service = GoldPriceService(session)
        self._session, self._service = session, service
        self._workers = set()
        self._request = 0
        self._shutdown = False
        self._reload_pending = False
        self._refresh_pending = False
        self._data = {}
        self._error = ""
        self._success = ""
        self._queued_shop = None                      # a shop price pressed while a provider refresh was running: sent right after it
        self._shop_active = False
        self._epoch = 0                               # changes with every session: the card forgets what a previous user typed
        self._shop_message, self._shop_error = "", False
        self._shop_timer = QTimer(self)
        self._shop_timer.setSingleShot(True)
        self._shop_timer.timeout.connect(self._clear_shop_message)
        self._preview = []
        self._preview_inputs = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.refresh)
        session.changed.connect(self._session_changed)
        if session.authenticated:
            QTimer.singleShot(0, self._session_changed)

    @Property(bool, notify=changed)
    def busy(self):
        return bool(self._workers) and self._session.authenticated

    @Property(bool, notify=changed)
    def canManage(self):
        return self._session.hasPermission("SETTINGS_MANAGE")

    @Property(bool, notify=changed)
    def canSetPrice(self):
        """Owner 2026-12-03: every employee with GOLD_PRICE_SET types the 21K shop price in the sidebar card (the service rechecks the right inside the transaction)."""
        return self._session.hasPermission("GOLD_PRICE_SET")

    def _reference(self):
        return self._data.get("reference") or {}

    @Property(str, notify=changed)
    def autoBuy21(self):
        """The AUTOMATIC 21K buy price, for information only (never an invoice price)."""
        value = self._reference().get("buy21")
        return self._compact_price(value) if value else "—"

    @Property(str, notify=changed)
    def autoSell21(self):
        value = self._reference().get("sell21")
        return self._compact_price(value) if value else "—"

    @Property(str, notify=changed)
    def rangeEgp(self):
        return str(self._reference().get("range_egp") or shop_price_rules.PRICE_RANGE_EGP)

    @Property(str, notify=changed)
    def autoAgeText(self):
        stamp = self._reference().get("at")
        if not stamp:
            return "—"
        try:
            moment = datetime.fromisoformat(str(stamp))
        except ValueError:
            return "—"
        moment = moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)
        return self._age_words(int((datetime.now(timezone.utc) - moment).total_seconds()))

    @staticmethod
    def _plain(value):
        """What the employee typed without spaces and with a plain decimal point. A comma is removed ONLY as a real thousands separator («5,810» is 5810); «5810,5» is left as typed so that it is
        refused and never becomes 58105 (review 2026-12-03). The Arabic thousands mark and decimal separator are understood."""
        text = str(value).strip().replace("\u066c", "").replace("\u066b", ".")
        if "," in text and re.fullmatch(r"\d{1,3}(,\d{3})+(\.\d+)?", text):
            text = text.replace(",", "")
        return text

    @classmethod
    def _entered(cls, value):
        """A positive finite Decimal below 10^10 (the service bound) of what the employee typed, or None (nothing is shown while a field is empty or still being typed)."""
        try:
            number = Decimal(cls._plain(value))
        except InvalidOperation:
            return None
        return number if number.is_finite() and Decimal("0") < number < Decimal("10000000000") else None

    def _entry_value(self, field):
        row = next((price for price in self.prices if str(price["karat"]) == "21"), None)
        if row is None:
            return ""
        text = format(Decimal(row[field]), "f")
        return text.rstrip("0").rstrip(".") if "." in text else text

    @Property(str, notify=changed)
    def entryBuy(self):
        """The current 21K shop buy price as the plain number the sidebar field starts from."""
        return self._entry_value("shop_buy_price_per_gram")

    @Property(str, notify=changed)
    def entrySell(self):
        return self._entry_value("shop_sell_price_per_gram")

    def _guard(self, buy, sell):
        """The service's typo guard, from what the card already holds: the automatic price, else the price in force."""
        reference = self._reference()
        auto = {"buy": Decimal(reference["buy21"]), "sell": Decimal(reference["sell21"])} if reference.get("buy21") and reference.get("sell21") else None
        entry_buy, entry_sell = self.entryBuy, self.entrySell
        previous = {"buy": Decimal(entry_buy), "sell": Decimal(entry_sell)} if entry_buy and entry_sell else None
        return shop_price_rules.typo_guard(buy, sell, auto, previous)

    @Slot(str, str, result=bool)
    def shopPriceBlocked(self, buy, sell):
        """True when the service would refuse this price as too far from the yardstick (the card disables its button and says why). Never raises into QML."""
        buy_value, sell_value = self._entered(buy), self._entered(sell)
        if buy_value is None or sell_value is None or sell_value < buy_value:
            return False
        try:
            return bool(self._guard(buy_value, sell_value)["blocked"])
        except (InvalidOperation, ArithmeticError):
            return False

    def _comparison(self, buy, sell):
        reference = self._reference()
        auto = None if not reference.get("buy21") else {"buy": Decimal(reference["buy21"]), "sell": Decimal(reference["sell21"])}
        return shop_price_rules.differences(buy, sell, auto)

    @Slot(str, str, result=str)
    def shopPriceDifference(self, buy, sell):
        """The live line under the two fields: the difference from the automatic price in words (computed here from the snapshot, no database). Never raises into QML."""
        buy_value, sell_value = self._entered(buy), self._entered(sell)
        if buy_value is None or sell_value is None:
            return ""
        if sell_value < buy_value:
            return "سعر البيع يجب ألا يقل عن سعر الشراء."
        guard = self._guard(buy_value, sell_value)
        if guard["blocked"]:
            return shop_price_rules.guard_text(guard["basis"])
        try:
            result = self._comparison(buy_value, sell_value)
        except (InvalidOperation, ArithmeticError):
            return ""
        if not result["available"]:
            return "السعر التلقائي غير متاح للمقارنة"
        text = (f"الفرق عن التلقائي: شراء {shop_price_rules.difference_text(result['diff_buy'])} • "
                f"بيع {shop_price_rules.difference_text(result['diff_sell'])}")
        return text + (f" • أبعد من {self.rangeEgp} ج" if result["out_of_range"] else "")

    @Slot(str, str, result=bool)
    def shopPriceOutOfRange(self, buy, sell):
        buy_value, sell_value = self._entered(buy), self._entered(sell)
        if buy_value is None or sell_value is None or sell_value < buy_value:
            return False
        try:
            return bool(self._guard(buy_value, sell_value)["blocked"] or self._comparison(buy_value, sell_value)["out_of_range"])
        except (InvalidOperation, ArithmeticError):
            return False

    @Property(int, notify=changed)
    def entryEpoch(self):
        """Changes with every session: the sidebar card drops what a previous user typed."""
        return self._epoch

    @Property(str, notify=changed)
    def shopMessage(self):
        """The answer to the shop price save only (a provider refresh error never replaces it)."""
        return self._shop_message

    @Property(bool, notify=changed)
    def shopMessageIsError(self):
        return self._shop_error

    @Property(bool, notify=changed)
    def shopBusy(self):
        """A shop price is being saved or waits for the running provider refresh."""
        return self._queued_shop is not None or self._shop_active

    def _set_shop_message(self, text, error=False):
        self._shop_message, self._shop_error = text, error
        self._shop_timer.start(7000)

    @Slot()
    def _clear_shop_message(self):
        if self.shopBusy:
            self._shop_timer.start(7000)
            return
        self._shop_message, self._shop_error = "", False
        self.changed.emit()

    @Slot(str, str, result=bool)
    def setShopPrice(self, buy, sell):
        """The employee's price: the session user's right is rechecked by the service, the actor is never taken from QML. Pressed while a provider refresh runs, it waits for it (never a dead button)."""
        refused = None
        if not self._session.authenticated:
            refused = "يلزم تسجيل الدخول لاعتماد السعر."
        elif not self.canSetPrice:
            refused = "لا توجد صلاحية لإدخال سعر الذهب."
        elif self.shopBusy:
            return False                                                       # one save at a time: a second press changes nothing
        elif not self._plain(buy) or not self._plain(sell):
            refused = "أدخل سعر الشراء وسعر البيع."
        elif self._entered(buy) is None or self._entered(sell) is None:
            refused = "أدخل سعر الشراء وسعر البيع كأرقام صحيحة (مثال 5810 أو 5810.5)."
        elif self.shopPriceBlocked(buy, sell):
            refused = shop_price_rules.guard_text(self._guard(self._entered(buy), self._entered(sell))["basis"])
        if refused is None:
            payload = (self._plain(buy), self._plain(sell), "")
            if self._workers:
                self._queued_shop = payload
                self._set_shop_message("سيُعتمد السعر بعد انتهاء التحديث الجاري.")
                self.changed.emit()
                return True
            if self._start("shop", payload):
                self._set_shop_message("جارٍ اعتماد السعر…")
                self.changed.emit()
                return True
            refused = "تعذر بدء اعتماد السعر؛ أعد المحاولة."
        self._error = refused
        self._success = ""
        self._set_shop_message(refused, True)
        self.changed.emit()
        return False

    @Property(str, notify=changed)
    def mode(self):
        return self._data.get("mode", "AUTO")

    @Property(str, notify=changed)
    def status(self):
        return self._data.get("status", "UNAVAILABLE")

    @Property(str, notify=changed)
    def statusText(self):
        return {"FRESH": "محدّث", "STALE_ALLOWED": "قديم — يلزم الانتباه",
                "UNAVAILABLE": "السعر غير متاح", "ERROR": "تعذر التحديث"}.get(
                    self.status, "السعر غير متاح")

    @Property(str, notify=changed)
    def modeText(self):
        return "يدوي" if self.mode == "MANUAL" else "تلقائي"

    @Property(str, notify=changed)
    def source(self):
        source = self._data.get("source")
        return "يدوي" if source == "MANUAL" else str(source or "—")

    @Property(str, notify=changed)
    def priceToken(self):
        """Identity of the active price set; changes when a new set is published."""
        return str(self._data.get("price_token") or "")

    @Property(str, notify=changed)
    def providerTimestamp(self):
        return str(self._data.get("provider_timestamp") or "—")

    @Property(str, notify=changed)
    def fetchedAt(self):
        return str(self._data.get("fetched_at") or "—")

    @Property(str, notify=changed)
    def activatedAt(self):
        return str(self._data.get("activated_at") or "—")

    @Property(str, notify=changed)
    def ageText(self):
        age = self._data.get("age_seconds")
        return "—" if age is None else self._age_words(age)

    @classmethod
    def _age_words(cls, age):
        seconds = max(0, int(age))
        if seconds < 60:
            return cls._arabic_count(seconds, "ثانية", "ثانيتين", "ثوانٍ")
        if seconds < 3600:
            return cls._arabic_count(seconds // 60, "دقيقة", "دقيقتين", "دقائق")
        return cls._arabic_count(seconds // 3600, "ساعة", "ساعتين", "ساعات")

    @staticmethod
    def _arabic_count(count, singular, dual, plural):
        # Arabic counted nouns: 1 singular, 2 dual, 3-10 plural, 11+ singular.
        if count == 1:
            return singular
        if count == 2:
            return dual
        return f"{count} {plural if 3 <= count % 100 <= 10 else singular}"

    @Property("QVariantList", notify=changed)
    def prices(self):
        return self._data.get("prices", [])

    @Property("QStringList", notify=changed)
    def warnings(self):
        # The panel has its own single compact empty state. Keep real provider
        # warnings visible, only omit the duplicate absence-of-prices message.
        return [warning for warning in self._data.get("warnings", [])
                if self.prices or warning != "لا تتوفر مجموعة أسعار متكاملة لعيارات 18 و21 و24."]

    @Property(str, notify=changed)
    def errorMessage(self):
        return self._error

    @Property(str, notify=changed)
    def successMessage(self):
        return self._success

    @Property("QVariantList", notify=changed)
    def previewPrices(self):
        return self._preview

    @Property(bool, notify=changed)
    def previewReady(self):
        return self._preview_inputs is not None and bool(self._preview)

    @Property(str, notify=changed)
    def headline(self):
        row = next((price for price in self.prices if str(price["karat"]) == "21"), None)
        if row is None:
            return "عيار 21 | السعر غير متاح"
        return (f"عيار 21 | شراء {self._compact_price(row['shop_buy_price_per_gram'])} | "
                f"بيع {self._compact_price(row['shop_sell_price_per_gram'])}")

    def _headline_value(self, field):
        row = next((price for price in self.prices if str(price["karat"]) == "21"), None)
        return self._compact_price(row[field]) if row else "—"

    @Property(str, notify=changed)
    def headlineBuy(self):
        return self._headline_value("shop_buy_price_per_gram")

    @Property(str, notify=changed)
    def headlineSell(self):
        return self._headline_value("shop_sell_price_per_gram")

    @Property(str, notify=changed)
    def simpleStatus(self):
        """The employee-facing status: mode and freshness only (no provider / source names).
        compactStatus keeps the technical detail for Settings."""
        if self.status == "FRESH":
            return self.modeText + " • محدث"
        if self.status == "STALE_ALLOWED":
            return self.modeText + " • قديم"
        return self.statusText if self.status != "UNAVAILABLE" else "السعر غير متاح"

    @Property(str, notify=changed)
    def compactStatus(self):
        source = "GoldTimo" if self._data.get("source") == "GOLDTIMO" else self.source
        prefix = self.modeText if self.mode == "MANUAL" else self.modeText + " • " + source
        if self.status == "STALE_ALLOWED":
            return prefix + " • السعر قديم"
        if self.status != "FRESH":
            return prefix + " • " + self.statusText
        age = self._data.get("age_seconds")
        return prefix + " • " + ("محدث الآن" if age is not None and int(age) < 10 else "منذ " + self.ageText)

    @staticmethod
    def _compact_price(value):
        text = format(Decimal(value), ",f")
        return text.rstrip("0").rstrip(".") if "." in text else text

    @Slot()
    def _session_changed(self):
        self._request += 1
        self._timer.stop()
        self._epoch += 1                                                       # the card forgets what the previous user typed, and a price queued by them is never sent
        self._queued_shop = None
        self._shop_message, self._shop_error = "", False
        self._data, self._error = {}, ""
        self._success = ""
        self._preview, self._preview_inputs = [], None
        self._reload_pending = self._session.authenticated and not self._shutdown
        self._refresh_pending = False
        self.changed.emit()
        if self._reload_pending and not self._workers:
            self._reload_pending = False
            self._refresh_pending = True
            self._start("snapshot")

    def _start(self, operation, payload=()):
        if self._shutdown or self._workers or not self._session.authenticated:
            return False
        self._timer.stop()
        self._request += 1
        self._error = ""
        if operation in ("manual", "auto", "shop"):
            self._success = ""
        if operation == "shop":
            self._shop_active = True
        worker = GoldPriceWorker(self._service, self._session, self._session.current_actor(),
                                 self._request, operation, payload, self)
        self._workers.add(worker)
        worker.completed.connect(self._completed)
        worker.finished.connect(self._finished)
        self.changed.emit()
        worker.start()
        return True

    @Slot()
    def refresh(self):
        self._start("refresh")                        # also in MANUAL mode: the service then records the automatic quotes as a reference (it never publishes them)

    @Slot(str, str, str, result=bool)
    def previewManual(self, buy21, sell21, reason):
        self.invalidatePreview()
        self._success = ""
        if not self._session.authenticated:
            self._error = "يلزم تسجيل الدخول لاعتماد الأسعار."
        elif self.busy:
            self._error = "يوجد تحديث جارٍ؛ انتظر اكتماله ثم أعد المحاولة."
        elif not self.canManage:
            self._error = "يلزم امتلاك صلاحية إدارة الإعدادات."
        elif not reason.strip():
            self._error = "أدخل سبب تغيير السعر اليدوي."
        elif len(reason.strip()) > 500:
            self._error = "سبب التغيير يجب ألا يتجاوز 500 حرف."
        else:
            try:
                self._preview = self._service.preview_manual(buy21, sell21)
                self._preview_inputs = (buy21, sell21, reason.strip())
                self._error = ""
            except (ValueError, PermissionError) as exc:
                self._error = str(exc)
        self.changed.emit()
        return self.previewReady

    @Slot()
    def invalidatePreview(self):
        self._preview, self._preview_inputs = [], None
        self.changed.emit()

    @Slot(result=bool)
    def confirmManual(self):
        if not self._session.authenticated:
            self._error = "يلزم تسجيل الدخول لاعتماد الأسعار."
        elif not self.canManage:
            self._error = "لا توجد صلاحية لإدارة أسعار الذهب."
        elif self.busy:
            self._error = "يوجد تحديث جارٍ؛ انتظر اكتماله ثم أكد الاعتماد."
        elif not self.previewReady:
            self._error = "اعرض الأسعار المشتقة وراجعها قبل الاعتماد."
        elif self._start("manual", self._preview_inputs):
            return True
        else:
            self._error = "تعذر بدء اعتماد الأسعار؛ أعد فتح النافذة وحاول مرة أخرى."
        self.changed.emit()
        return False

    @Slot(str)
    def returnToAuto(self, reason):
        if self.canManage and self.mode == "MANUAL":
            self._start("auto", (reason,))

    @Slot(int, str, str, object, str)
    def _completed(self, request, generation, operation, result, error):
        if self._shutdown or request != self._request or generation != self._session.generation:
            return
        self._error = error
        if result is not None and not error:
            if "reference" not in result and "reference" in self._data:
                result = {**result, "reference": self._data["reference"]}            # a manager activation does not carry the automatic reference: keep the last one
            self._data = result
            if operation == "shop":
                self._success = "تم اعتماد السعر وإرسال التغيير للمدير"
                self._set_shop_message(self._success)
            elif operation in ("manual", "auto"):
                self._preview, self._preview_inputs = [], None
                self._success = ("تم اعتماد السعر اليدوي وحفظ أسعار العيارات الثلاثة."
                                 if operation == "manual" else "تم اعتماد الوضع التلقائي.")
            if operation == "auto":
                self._refresh_pending = True
        elif operation in ("refresh", "snapshot"):
            self._data = {**self._data, "status": "ERROR"}
        if operation == "shop" and error:
            self._set_shop_message(error, True)
        self.changed.emit()

    @Slot()
    def _finished(self):
        worker = self.sender()
        self._workers.discard(worker)
        if getattr(worker, "_operation", "") == "shop":
            self._shop_active = False
        worker.deleteLater()
        self.changed.emit()
        if self._shutdown or not self._session.authenticated:
            return
        if self._queued_shop is not None:                                      # the price pressed during the refresh goes first
            payload, self._queued_shop = self._queued_shop, None
            if self._start("shop", payload):
                self._set_shop_message("جارٍ اعتماد السعر…")
                self.changed.emit()
                return
        if self._reload_pending:
            self._reload_pending = False
            self._refresh_pending = True
            self._start("snapshot")
        elif self._refresh_pending:
            self._refresh_pending = False
            self._start("refresh")
        else:
            self._schedule()

    def _schedule(self):
        seconds = int(self._data.get("refresh_seconds", 60))
        self._timer.start(max(1, min(seconds, 86400)) * 1000)

    def shutdown(self):
        self._shutdown = True
        self._request += 1
        self._timer.stop()
        # Requests have bounded service/provider timeouts. Never terminate a DB write.
        for worker in list(self._workers):
            worker.wait()
