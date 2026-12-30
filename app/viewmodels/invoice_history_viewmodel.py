"""سجل الفواتير (read-only): search, filters, paging, invoice detail and reprint.

All text is formatted here (app.formatting: one money format, bidi-safe dates / signed values);
QML only displays it. Nothing in this ViewModel can change an invoice."""
from datetime import date, datetime
from decimal import Decimal

from PySide6.QtCore import QObject, Property, QTimer, Signal, Slot

from app.formatting import datetime_text, grams, ltr, money, number, rate, whole
from app.workers.invoice_worker import InvoiceWorker
from services.invoice_print_service import PRINT_BUSY_TEXT, PRINT_FAILED_TEXT, PRINT_SENT_TEXT

UNAVAILABLE = "غير متاح"
RECEIVED_TEXT, PAID_TEXT, NO_MONEY_TEXT = "المستلم من العميل", "المدفوع للعميل", "لا يوجد دفع فعلي"
TYPE_TEXT = {"SELL": "بيع", "BUY": "شراء كسر", "MIXED": "بيع مع كسر"}
SOURCE_TEXT = {"SCAN": "بالباركود", "SEARCH": "بالبحث", "MANUAL": "إدخال يدوي", "OLD_GOLD_STOCK": "من الكسر"}
KIND_TYPE_TEXT = {"SALE": "بيع", "OLD_GOLD_PURCHASE": "شراء كسر", "MIXED": "بيع مع كسر"}
SETTLEMENT_TEXT = {"SETTLED": "مسددة", "PARTIAL": "مسددة جزئياً", "UNSETTLED": "غير مسددة", "OVERPAID": "مدفوعة بزيادة"}
STATUS_TEXT = {"FINALIZED": "نهائية", "VOIDED": "ملغاة"}
DIRECTION_TEXT = {"CUSTOMER_PAYS_SHOP": "يدفع العميل", "SHOP_PAYS_CUSTOMER": "يدفع المحل", "SETTLED": "متعادلة"}
KIND_TEXT = {"INVENTORY": "من المخزون", "MANUAL": "بيع يدوي (غير محدد في المخزون)", "OLD_GOLD_STOCK": "من رصيد الكسر",
             "CLASP_STOCK": "من رصيد الرفايع"}
IDENTIFIED_TEXT = {"SCAN": "بالباركود", "SEARCH": "بالبحث"}
EVENT_TEXT = {"CREATED": "تم إنشاء الفاتورة", "FINALIZED": "تم حفظ الفاتورة نهائياً", "PRINTED": "طباعة",
              "REPRINTED": "إعادة طباعة", "PAYMENT_ADDED": "إضافة دفعة", "PAYMENT_CORRECTED": "تصحيح دفعة",
              "VOIDED": "إلغاء", "MIGRATED": "ترحيل من النظام القديم", "EXCHANGED": "تم إجراء استبدال",
              "RETURNED": "تم إجراء مرتجع", "REVERSED": "تم عكس عملية",
              "SETTLEMENT_CORRECTED": "تم تصحيح التسوية"}
METHOD_TEXT = {"PHYSICAL_CASH": "نقدي", "MOBILE_WALLET": "محفظة", "INSTAPAY": "InstaPay", "BANK_TRANSFER": "تحويل بنكي"}
DISCOUNT_TEXT = {"PERCENT": "%", "AMOUNT": "ج"}
MAKING_STATUS_TEXT = {"WITHIN_RANGE": "داخل النطاق", "OUT_OF_RANGE": "خارج النطاق", "NOT_CONFIGURED": "النطاق غير محدد"}
TYPE_FILTERS = {"ALL": None, "SELL": "SELL", "BUY": "BUY", "MIXED": "MIXED"}
STATUS_FILTERS = {"ALL": None, "SETTLED": "SETTLED", "PARTIAL": "PARTIAL", "UNSETTLED": "UNSETTLED"}


def whatsapp_number(mobile):
    """Egyptian mobile (01xxxxxxxxx, +20..., 0020...) as the international digits WhatsApp wants, or "" when it is not one."""
    digits = "".join(ch for ch in str(mobile or "") if ch.isdigit())
    if digits.startswith("00"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("01"):
        digits = "20" + digits[1:]
    return digits if len(digits) == 12 and digits.startswith("201") else ""


def hand_over_to_whatsapp(path, mobile):
    """Copy the PDF file to the clipboard (the employee pastes it with Ctrl+V) and open WhatsApp on the customer's chat. Returns the message."""
    from PySide6.QtCore import QMimeData, QUrl
    from PySide6.QtGui import QDesktopServices, QGuiApplication
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(path)])
    clipboard = QGuiApplication.clipboard()
    if clipboard is not None:
        clipboard.setMimeData(mime)
    number = whatsapp_number(mobile)
    opened = QDesktopServices.openUrl(QUrl(f"whatsapp://send?phone={number}" if number else "whatsapp://"))
    if not opened:
        opened = QDesktopServices.openUrl(QUrl(f"https://wa.me/{number}" if number else "https://web.whatsapp.com/"))
    where = f"محادثة العميل ({number})" if number else "واتساب (رقم العميل غير مسجل أو غير صحيح، اختر المحادثة بنفسك)"
    return (f"تم حفظ الملف في {path} ونسخه. {('افتح ' + where) if opened else 'افتح واتساب'} واضغط Ctrl+V ثم Enter "
            "للإرسال.")


def known_money(value):
    return UNAVAILABLE if value is None else money(value)


def known_rate(value):
    return UNAVAILABLE if value is None else rate(value)


# Owner 2026-12-29: where the sold piece came from, shown beside its name in the list (nothing is guessed: unknown stays blank).
LINE_SOURCE_TEXT = {"SELL_INVENTORY": "مخزون", "SELL_OLD_GOLD": "كسر", "SELL_UNIDENTIFIED": "يدوي", "SELL_RAFAYEA": "رفايع"}


def list_line(line):
    """One display line of the history list (old-style layout): the item's name, karat, weight, factory
    and making exactly as saved on that line. Unknown values stay blank (a legacy line) or "—", never
    invented."""
    return {"name": (line.get("name") or "").strip() or "—",
            "karat": str(line["karat"]) if line.get("karat") is not None else "—",
            "weight": grams(line["weight"]) if line.get("weight") else "",
            "making": money(line["making"]) if line.get("making") is not None else "",
            # The REAL factory of the line (the piece's own snapshot), never a money figure.
            "factory": (line.get("factory") or "").strip() or "—",
            # The colour of the row: the customer's old gold (شراء) apart from shop sales (بيع).
            "buy": line.get("line_type") == "BUY_OLD_GOLD",
            "source": LINE_SOURCE_TEXT.get(line.get("line_type"), ""),
            # The piece an exchange put in place of the sold one (shown in red in the list).
            "exchanged": bool(line.get("exchanged"))}


class InvoiceHistoryViewModel(QObject):
    changed = Signal()
    optionsChanged = Signal()

    def __init__(self, session, service=None, parent=None, debounce_ms=300, clock=datetime.now):
        super().__init__(parent)
        self._session, self._service, self._clock = session, service, clock
        self._workers, self._request, self._latest = set(), 0, {}
        self._busy, self._shutdown, self._activated = set(), False, False
        self._text, self._date_from, self._date_to = "", None, None
        self._explicit_range = False
        self._type, self._status = "ALL", "ALL"
        # الصنف / العيار (owner 2026-11-12): "" = every type / karat; the choices are read once from the database.
        self._item_type, self._karat = "", ""
        self._type_choices, self._karat_choices = [], []
        self._results, self._page, self._has_more, self._loaded = [], 1, False, False
        self._detail, self._error, self._detail_error = {}, "", ""
        self._detail_id = None
        self._reprint, self._reprint_sale_total = {}, False
        self._share_mobile = None
        self._sellers, self._seller_service, self._seller_message, self._seller_ok = [], None, "", False
        self._piece_service, self._piece_message, self._piece_ok = None, "", False
        self._customer_service, self._customer_message, self._customer_ok, self._customer_preview = None, "", False, {}
        self._lookup_message = ""
        self._seal_service, self._seal_message, self._seal_state = None, "", ""
        # Typing in the search box: one query after a short pause, never one per keystroke.
        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(debounce_ms)
        self._debounce.timeout.connect(lambda: self._run_search(1))

    # ------------------------------------------------------------ plumbing
    def _service_instance(self):
        if self._service is None:
            from services.invoice_history_service import InvoiceHistoryService
            self._service = InvoiceHistoryService(self._session)
        return self._service

    def _start(self, operation, call):
        if self._shutdown:
            return
        actor = self._session.current_actor()
        if actor is None:
            return
        self._request += 1
        self._latest[operation] = self._request
        self._busy.add(operation)
        worker = InvoiceWorker(call, self._session, actor, self._request, operation, self)
        worker.completed.connect(self._completed)
        worker.finished.connect(lambda w=worker: self._workers.discard(w))
        self._workers.add(worker)
        self.changed.emit()
        worker.start()

    @Slot(int, str, str, object, str, str, str)
    def _completed(self, request, generation, operation, result, error, code, kind):
        actor = self._session.current_actor()
        if self._shutdown or actor is None or str(actor.generation) != generation:
            return
        if self._latest.get(operation) != request:
            return
        self._busy.discard(operation)
        getattr(self, f"_on_{operation}")(result, error)
        self.changed.emit()

    @Slot()
    def shutdown(self):
        self._shutdown = True
        self._debounce.stop()
        for worker in list(self._workers):
            worker.wait(5000)

    @Slot()
    def activate(self):
        """Read fresh data on entry; initialize today's scope only on the first entry."""
        if not self._activated:
            self._activated = True
            today = self._clock().date()
            self._date_from = self._date_to = today
            self._explicit_range = False
        if not self._type_choices:
            self._load_options()
        self.refresh()

    def _load_options(self):
        service = self._service_instance()
        if not hasattr(service, "filter_options"):
            return
        self._start("options", lambda _expected_actor: service.filter_options(_expected_actor=_expected_actor))

    def _on_options(self, result, error):
        if error or not result:                      # the filters simply offer "all" until the next entry
            return
        self._type_choices = [str(name) for name in result.get("types") or []]
        self._karat_choices = [str(value) for value in result.get("karats") or []]
        self.optionsChanged.emit()

    @Slot()
    def refresh(self):
        if self._activated:
            self._run_search(self._page)
        invoice_id = self._detail_id or self._detail.get("invoice_id")
        if invoice_id:
            service = self._service_instance()
            self._start("detail", lambda _expected_actor: service.detail(invoice_id, _expected_actor=_expected_actor))

    # ------------------------------------------------------------ search / filters / paging
    @Slot(str)
    def setSearchText(self, text):
        text = (text or "").strip()
        if text != self._text:
            self._text = text
            self._debounce.start()

    @Slot()
    def searchNow(self):
        self._debounce.stop()
        self._run_search(1)

    @Slot(str)
    def submitSearch(self, text):
        """Enter in the History search box (typed or scanned). An exact invoice number — e.g. the
        printed invoice barcode — opens that invoice directly; anything else (partial number, name,
        phone) stays an ordinary search. Only an exact number ever auto-opens."""
        from app.barcode_input import canonical_barcode
        self._debounce.stop()
        self._text = (text or "").strip()
        number, _ = canonical_barcode(self._text)          # same normalization as every barcode field
        if not number:
            self._run_search(1)
            return
        self._text = number
        service = self._service_instance()
        self._error = ""
        self._start("exact", lambda _expected_actor: (number, service.find_by_number(
            number, _expected_actor=_expected_actor)))

    def _on_exact(self, result, error):
        if error:
            self._error = error
            return
        number, invoice_id = result
        if invoice_id:
            self.openInvoice(invoice_id)
            return
        self._run_search(1)                                 # not an exact number: the normal search
        if number.isdigit() and len(number) == 8:            # an invoice number's length (phones are 11)
            self._error = "لم يتم العثور على الفاتورة"

    # ------------------------------------------------------------ exact invoice-number lookup (رقم الفاتورة)
    @Slot(str)
    def openByNumber(self, text):
        """Open ONE invoice by its exact number, wherever it is in the history: the date range, the list,
        the filters and the search box are never touched (this is not a search). Arabic / Persian digits
        are the same digits. Found → the existing detail opens; not found → a clear, non-destructive message."""
        from services.number_text import normalize_digits
        import re as _re
        scanned = _re.fullmatch(r"\s*MG1\.([0-9]{1,20})\.[0-9A-Za-z\-]+\s*", text or "")      # the seal QR printed on the bill: MG1.number.code
        if scanned:
            text = scanned.group(1)
        number = normalize_digits((text or "")).strip().replace(" ", "")
        self._lookup_message = ""
        if not number:
            self._lookup_message = "اكتب رقم الفاتورة."
            self.changed.emit()
            return
        import re
        if not re.fullmatch(r"[0-9]{1,20}|(?i:RV|FC)[0-9]{6}", number):
            self._lookup_message = "رقم الفاتورة أرقام فقط."
            self.changed.emit()
            return
        service = self._service_instance()
        self._start("number_lookup", lambda _expected_actor: (number, service.find_by_number(
            number, _expected_actor=_expected_actor)))

    def _on_number_lookup(self, result, error):
        if error:
            self._lookup_message = error
            return
        number, invoice_id = result
        if invoice_id:
            self._lookup_message = ""
            self.openInvoice(str(invoice_id))
        else:
            self._lookup_message = f"لم يتم العثور على فاتورة برقم {number}."

    @Slot()
    def clearLookupMessage(self):
        if self._lookup_message:
            self._lookup_message = ""
            self.changed.emit()

    @Property(str, notify=changed)
    def lookupMessage(self):
        return self._lookup_message

    @Property(bool, notify=changed)
    def lookupBusy(self):
        return "number_lookup" in self._busy

    @Slot()
    def setToday(self):
        today = self._clock().date()
        self._date_from = self._date_to = today
        self._explicit_range = False                     # back to the default browsing scope
        self._run_search(1)

    @Slot(str, str)
    def setDateRange(self, date_from, date_to):
        try:
            self._date_from, self._date_to = self._parse_date(date_from), self._parse_date(date_to)
            self._explicit_range = True                  # the user chose this range: always respected
        except ValueError as exc:
            self._error = str(exc)
            self.changed.emit()
            return
        self._run_search(1)

    @Slot(str)
    def setTypeFilter(self, code):
        self._type = code if code in TYPE_FILTERS else "ALL"
        self._run_search(1)

    @Slot(str)
    def setStatusFilter(self, code):
        self._status = code if code in STATUS_FILTERS else "ALL"
        self._run_search(1)

    @Slot(str)
    def setItemTypeFilter(self, name):
        name = (name or "").strip()
        self._item_type = name if name in self._type_choices else ""
        self._run_search(1)

    @Slot(str)
    def setKaratFilter(self, value):
        value = (value or "").strip()
        self._karat = value if value in self._karat_choices else ""
        self._run_search(1)

    @Slot()
    def clearFilters(self):
        """Back to the default view: today, every type and status (never "all history")."""
        today = self._clock().date()
        self._text, self._date_from, self._date_to, self._type, self._status = "", today, today, "ALL", "ALL"
        self._item_type, self._karat = "", ""
        self._explicit_range = False
        self._run_search(1)

    @Property(bool, notify=changed)
    def todayActive(self):
        """اليوم is the active range (the default on open and after مسح)."""
        today = self._clock().date()
        return self._date_from == today and self._date_to == today

    @Property(str, notify=changed)
    def rangeText(self):
        """What the list shows, for the user (e.g. فواتير اليوم / من … إلى …)."""
        if self.searchesAllHistory:
            return "بحث العميل في كل الفواتير"
        if self.todayActive:
            return "فواتير اليوم"
        if self._date_from and self._date_to:
            return f"من {ltr(self._date_from.isoformat())} إلى {ltr(self._date_to.isoformat())}"
        if self._date_from:
            return f"من {ltr(self._date_from.isoformat())}"
        if self._date_to:
            return f"حتى {ltr(self._date_to.isoformat())}"
        return "كل الفترات"

    @staticmethod
    def _parse_date(text):
        text = (text or "").strip()
        if not text:
            return None
        try:
            return datetime.strptime(text, "%Y-%m-%d").date()
        except ValueError:
            raise ValueError(f"اكتب التاريخ بالشكل 2026-09-27 (القيمة: {text}).") from None

    @Slot()
    def nextPage(self):
        if self._has_more:
            self._run_search(self._page + 1)

    @Slot()
    def previousPage(self):
        if self._page > 1:
            self._run_search(self._page - 1)

    @staticmethod
    def _is_customer_search(text):
        """A customer name or phone (letters, or digits starting with 0 like 010…) — not a partial invoice
        number (digits not starting with 0, e.g. 2609…), which keeps its usual in-range behaviour."""
        text = (text or "").strip()
        return bool(text) and not (text.isascii() and text.isdigit() and not text.startswith("0"))

    def _search_dates(self):
        """Default اليوم is only the opening scope: a customer name / phone searches all history (still one
        bounded page per query). An explicit From / To range is the user's intent and is always respected."""
        if not self._explicit_range and self._is_customer_search(self._text):
            return None, None
        return self._date_from, self._date_to

    @Property(bool, notify=changed)
    def searchesAllHistory(self):
        return self._search_dates() == (None, None)

    def _run_search(self, page):
        service = self._service_instance()
        date_from, date_to = self._search_dates()
        filters = {"text": self._text, "date_from": date_from, "date_to": date_to,
                   "invoice_type": TYPE_FILTERS[self._type], "settlement_status": STATUS_FILTERS[self._status]}
        if self._item_type:
            filters["item_type"] = self._item_type
        if self._karat:
            filters["karat"] = int(self._karat)
        self._error = ""
        self._start("search", lambda _expected_actor: service.search(page=page, _expected_actor=_expected_actor,
                                                                     **filters))

    def _on_search(self, result, error):
        if error:
            self._error = error
            return
        if not result["items"] and result["page"] > 1:
            self._run_search(result["page"] - 1)
            return
        self._results = [self._row(item) for item in result["items"]]
        self._page, self._has_more, self._loaded = result["page"], result["has_more"], True

    @staticmethod
    def _row(item):
        when = item.get("finalized_at")
        return {"invoiceId": item["invoice_id"], "number": item["invoice_number"],
                "date": ltr(when.strftime("%Y-%m-%d")) if when else "", "time": when.strftime("%H:%M") if when else "",
                "customer": item.get("customer_name") or "بدون عميل", "salesperson": item.get("salesperson") or "—",
                "typeText": KIND_TYPE_TEXT.get(item.get("transaction_kind"),
                                               TYPE_TEXT.get(item["invoice_type"], item["invoice_type"])),
                "total": known_money(item.get("invoice_total")),
                # The saved lines for the old-style grouped rows; an invoice without them stays one row.
                "lines": [list_line(line) for line in item.get("lines") or []],
                # The plain amount: the direction is carried by the colour alone (red = money out,
                # green = money in), so no "مدفوع" / "مستلم" words are needed.
                "moved": money(item["money_moved"]),
                # Direction of that money for the colour: out of the shop vs into it.
                "out": item["net_direction"] == "SHOP_PAYS_CUSTOMER",
                "statusText": SETTLEMENT_TEXT.get(item["settlement_status"], item["settlement_status"] or ""),
                "isLegacy": bool(item.get("is_legacy")),
                "exchangeText": InvoiceHistoryViewModel._exchange_text(item)}

    @staticmethod
    def _exchange_text(item):
        """«استبدال 2026-10-28 • 154,000 + 14,000»: the date and the saved total with the exchange difference."""
        exchanges = item.get("exchanges") or []
        total = item.get("invoice_total")
        if not exchanges or total is None:
            return ""
        parts = []
        for x in exchanges:
            delta = x["signed_amount"]
            when = x["occurred_at"]
            pieces = " + ".join(f"{r['name'] or '—'} عيار {r['karat']} {grams(r['weight'])} جرام"
                                for r in x.get("replacements", []))
            parts.append(f"{when.strftime('%Y-%m-%d')}  بديل: {pieces}  •  "
                         f"{money(total)} {'+' if delta >= 0 else '-'} {money(abs(delta))}" if pieces else
                         f"{when.strftime('%Y-%m-%d')}  {money(total)} {'+' if delta >= 0 else '-'} {money(abs(delta))}")
        return "استبدال " + "  |  ".join(parts)

    # ------------------------------------------------------------ detail
    @Slot(str)
    def openInvoice(self, invoice_id):
        if not invoice_id:
            return
        service = self._service_instance()
        self._detail_id = invoice_id
        self._detail, self._detail_error, self._reprint = {}, "", {}
        self._start("detail", lambda _expected_actor: service.detail(invoice_id, _expected_actor=_expected_actor))

    @Slot()
    def closeDetail(self):
        self._detail_id = None
        self._latest.pop("detail", None)
        self._detail, self._detail_error, self._reprint = {}, "", {}
        self._busy.discard("detail")
        self.changed.emit()

    def _on_detail(self, result, error):
        if error:
            self._detail_error = error or "تعذر تحميل الفاتورة."
            return
        self._detail = result

    # ------------------------------------------------------------ change the seller (a manager's correction of a wrong name)
    def _seller_instance(self):
        if self._seller_service is None:
            from services.invoice_seller_service import InvoiceSellerService
            self._seller_service = InvoiceSellerService(self._session)
        return self._seller_service

    @Slot()
    def loadSellers(self):
        self._seller_message, self._seller_ok = "", False
        service = self._seller_instance()
        self._start("sellers", lambda _expected_actor: service.employees(_expected_actor=_expected_actor))

    def _on_sellers(self, result, error):
        self._sellers = [] if error else list(result)
        if error:
            self._seller_message = str(error)

    @Slot(str, str)
    def changeSeller(self, employee_id, reason):
        if not self._detail or not self._detail.get("can_change_seller") or "seller" in self._busy:
            return
        service, invoice_id = self._seller_instance(), self._detail["invoice_id"]
        self._seller_message, self._seller_ok = "", False
        self._start("seller", lambda _expected_actor: service.change(invoice_id, employee_id, reason, _expected_actor=_expected_actor))

    def _on_seller(self, result, error):
        if error:
            self._seller_message, self._seller_ok = str(error), False
            return
        self._seller_message, self._seller_ok = "تم تغيير البائع.", True
        if self._detail_id:
            self.openInvoice(self._detail_id)
        self._run_search(self._page)

    # ------------------------------------------------------------ change the customer of an invoice (a manager's correction of a wrong customer; owner 2026-11-25)
    def _customer_instance(self):
        if self._customer_service is None:
            from services.invoice_customer_service import InvoiceCustomerService
            self._customer_service = InvoiceCustomerService(self._session)
        return self._customer_service

    @Slot()
    def resetCustomerChange(self):
        self._customer_message, self._customer_ok, self._customer_preview = "", False, {}
        self._latest["customerpreview"] = -1                                                 # a late answer for the previous choice is dropped
        self.changed.emit()

    @Slot(str)
    def previewCustomerChange(self, customer_id):
        """The two customers and the balances before / after; written nowhere. The service refuses what the change itself would refuse."""
        self._customer_message, self._customer_ok, self._customer_preview = "", False, {}
        if not self._detail or not self._detail.get("can_change_customer") or not customer_id:
            self.changed.emit()
            return
        service, invoice_id = self._customer_instance(), self._detail["invoice_id"]
        self._start("customerpreview", lambda _expected_actor: service.preview(invoice_id, customer_id, _expected_actor=_expected_actor))

    def _on_customerpreview(self, result, error):
        if error:
            self._customer_message, self._customer_preview = str(error), {}
            return
        self._customer_preview = self._customer_view(result)

    @staticmethod
    def _customer_view(facts):
        """The preview as short lines, never a story: who it is now, who it becomes, and what happens to the two accounts (only when the invoice wrote an account entry)."""
        if facts.get("name_only"):
            # An Exchange / Return / correction exists: only the printed name changes, nothing in any account moves.
            return {"ok": True, "movesAccount": False, "nameOnly": True, "lines": [
                {"label": "الاسم الحالي", "value": facts.get("printed_name") or facts["old"]["name"] or "بدون عميل"},
                {"label": "الاسم الجديد", "value": f"{facts['new']['name']} ({facts['new']['code']})"},
                {"label": "ملحوظة", "value": "على الفاتورة " + " و".join(facts["dependents"]) + ": يتغير الاسم المطبوع عليها فقط، وحسابات العملاء ما بتتحركش."}]}
        effect = Decimal(facts["account_effect"])
        lines = [{"label": "العميل الحالي", "value": facts["old"]["name"] or "بدون عميل"},
                 {"label": "العميل الجديد", "value": f"{facts['new']['name']} ({facts['new']['code']})"}]
        if effect:
            def owed(value):
                value = Decimal(value)
                return "الحساب متوازن" if value == 0 else f"{money(abs(value))} {'على العميل' if value > 0 else 'للعميل'}"
            word = "على العميل" if effect > 0 else "للعميل"
            lines.append({"label": "حساب هذه الفاتورة", "value": f"{money(abs(effect))} {word} — ينتقل مع الفاتورة"})
            if facts["old_balance"] is not None:
                lines.append({"label": "حساب العميل الحالي", "value": f"الآن {owed(facts['old_balance'])} • بعد {owed(facts['old_balance_after'])}"})
            lines.append({"label": "حساب العميل الجديد", "value": f"الآن {owed(facts['new_balance'])} • بعد {owed(facts['new_balance_after'])}"})
        return {"ok": True, "lines": lines, "movesAccount": bool(effect)}

    @Slot(str, str, bool)
    def changeCustomer(self, customer_id, reason, confirmed):
        if not self._detail or not self._detail.get("can_change_customer") or "customer" in self._busy:
            return
        service, invoice_id = self._customer_instance(), self._detail["invoice_id"]
        self._customer_message, self._customer_ok = "", False
        self._start("customer", lambda _expected_actor: service.change(invoice_id, customer_id, reason, bool(confirmed), _expected_actor=_expected_actor))

    def _on_customer(self, result, error):
        if error:
            self._customer_message, self._customer_ok = str(error), False
            return
        self._customer_message, self._customer_ok, self._customer_preview = ("تم تغيير الاسم على الفاتورة." if (result or {}).get("name_only") else "تم تغيير العميل."), True, {}
        if self._detail_id:
            self.openInvoice(self._detail_id)
        self._run_search(self._page)

    @Property(str, notify=changed)
    def customerChangeMessage(self):
        return self._customer_message

    @Property(bool, notify=changed)
    def customerChanged(self):
        return self._customer_ok

    @Property("QVariantMap", notify=changed)
    def customerChangePreview(self):
        return self._customer_preview

    @Property(bool, notify=changed)
    def customerChangeBusy(self):
        return "customer" in self._busy or "customerpreview" in self._busy

    # ------------------------------------------------------------ verify an invoice's seal code (owner 2026-11-16, anti-forgery)
    def _seal_instance(self):
        if self._seal_service is None:
            from services.invoice_seal_service import InvoiceSealService
            self._seal_service = InvoiceSealService(self._session)
        return self._seal_service

    @Slot(str, str)
    def verifySeal(self, number, code):
        if "seal" in self._busy:
            return
        service = self._seal_instance()
        self._seal_message, self._seal_state = "", ""
        self._start("seal", lambda _expected_actor: service.verify(number, code, _expected_actor=_expected_actor))

    @Slot()
    def clearSeal(self):
        self._seal_message, self._seal_state = "", ""
        self.changed.emit()

    def _on_seal(self, result, error):
        if error:
            self._seal_message, self._seal_state = str(error), "ERROR"
            return
        self._seal_state, text = result["state"], result["message"]
        info = result.get("invoice")
        if info:
            text += f" — فاتورة {info['number']} • {info['total']} ج {('(' + info['direction'] + ')') if info['direction'] else ''} • {info['date']}"
            if info.get("reversed_by"):
                text += f" — لكنها معكوسة ({info['reversed_by']})"
        self._seal_message = text

    @Property(str, notify=changed)
    def sealMessage(self):
        return self._seal_message

    @Property(str, notify=changed)
    def sealState(self):
        return self._seal_state

    @Property(bool, notify=changed)
    def sealBusy(self):
        return "seal" in self._busy

    @Property("QVariantList", notify=changed)
    def sellerChoices(self):
        return self._sellers

    @Property(str, notify=changed)
    def sellerMessage(self):
        return self._seller_message

    @Property(bool, notify=changed)
    def sellerChanged(self):
        return self._seller_ok

    # ------------------------------------------------------------ correct the barcode of a sold piece (a manager's correction; the service rechecks TRANSACTION_CORRECT)
    def _piece_instance(self):
        if self._piece_service is None:
            from services.invoice_piece_correction_service import InvoicePieceCorrectionService
            self._piece_service = InvoicePieceCorrectionService(self._session)
        return self._piece_service

    @Slot()
    def resetPieceCorrection(self):
        self._piece_message, self._piece_ok = "", False
        self.changed.emit()

    @Slot(str, str, str, bool)
    def correctPiece(self, line_id, barcode, reason, confirmed):
        if not self._detail or not self._detail.get("can_correct") or "piece" in self._busy:
            return
        service, number = self._piece_instance(), self._detail["invoice_number"]
        self._piece_message, self._piece_ok = "", False
        self._start("piece", lambda _expected_actor: service.correct(number, line_id, barcode, reason, bool(confirmed), _expected_actor=_expected_actor))

    def _on_piece(self, result, error):
        if error:
            self._piece_message, self._piece_ok = str(error), False
            return
        self._piece_message, self._piece_ok = f"تم تصحيح الباركود: {result['old_barcode'] or '—'} ← {result['new_barcode']}", True
        if self._detail_id:
            self.openInvoice(self._detail_id)
        self._run_search(self._page)

    @Property(str, notify=changed)
    def pieceMessage(self):
        return self._piece_message

    @Property(bool, notify=changed)
    def pieceCorrected(self):
        return self._piece_ok

    # ------------------------------------------------------------ reprint (read-only)
    @Slot()
    def reprint(self):
        """The original invoice through the frozen print service; never saves anything."""
        if not self._detail or not self._detail.get("can_reprint") or "reprint" in self._busy:
            return
        service, invoice_id = self._service_instance(), self._detail["invoice_id"]
        self._reprint, self._reprint_sale_total = {}, False
        self._start("reprint", lambda _expected_actor: service.reprint(invoice_id, _expected_actor=_expected_actor))

    @Slot()
    def reprintSaleTotal(self):
        """«طباعة بإجمالي البيع»: a MIXED invoice printed at its full sale total, the old gold not deducted (owner 2026-11-12)."""
        if (not self._detail or not self._detail.get("can_reprint") or self._kind(self._detail) != "MIXED"
                or "reprint" in self._busy):
            return
        service, invoice_id = self._service_instance(), self._detail["invoice_id"]
        self._reprint, self._reprint_sale_total = {}, True
        self._start("reprint", lambda _expected_actor: service.reprint(invoice_id, sale_total=True,
                                                                       _expected_actor=_expected_actor))

    @Slot()
    def sharePdf(self):
        self._share(False)

    @Slot()
    def sharePdfSaleTotal(self):
        self._share(True)

    def _share(self, sale_total):
        """«إرسال واتساب»: the invoice as a PDF on the shop's letterhead, copied so the employee pastes it into the customer's WhatsApp chat."""
        if (not self._detail or not self._detail.get("can_reprint") or "share" in self._busy
                or (sale_total and self._kind(self._detail) != "MIXED")):
            return
        service, invoice_id = self._service_instance(), self._detail["invoice_id"]
        self._share_mobile = (self._detail.get("customer") or {}).get("mobile")
        self._reprint = {}
        self._start("share", lambda _expected_actor: service.share_pdf(invoice_id, sale_total=sale_total,
                                                                      _expected_actor=_expected_actor))

    def _on_share(self, result, error):
        if error:
            self._reprint = {"printed": False, "message": f"تعذر تجهيز ملف الفاتورة. {error}"}
            return
        path, _number, problem = result
        if not path:
            self._reprint = {"printed": False, "message": problem}
            return
        self._reprint = {"printed": True, "message": hand_over_to_whatsapp(path, self._share_mobile)}

    def _on_reprint(self, result, error):
        sale_total, self._reprint_sale_total = self._reprint_sale_total, False
        if error:
            self._reprint = {"printed": False, "message": f"{PRINT_FAILED_TEXT} {error}"}
        elif result.printed:
            self._reprint = {"printed": True, "message": PRINT_SENT_TEXT}
            invoice_id = self._detail.get("invoice_id") if self._detail else None
            if sale_total and invoice_id:                         # the detail now shows the new full-sale-total paper
                service = self._service_instance()
                self._start("detail", lambda _expected_actor: service.detail(invoice_id, _expected_actor=_expected_actor))
        else:
            self._reprint = {"printed": False, "message": f"{PRINT_FAILED_TEXT} {result.message}".strip()}

    # ------------------------------------------------------------ list properties
    @Property(bool, notify=changed)
    def busy(self):
        return "search" in self._busy

    @Property(str, notify=changed)
    def errorMessage(self):
        return self._error

    @Property("QVariantList", notify=changed)
    def results(self):
        return self._results

    @Property(str, notify=changed)
    def searchText(self):
        return self._text

    @Property(str, notify=changed)
    def typeFilter(self):
        return self._type

    @Property(str, notify=changed)
    def statusFilter(self):
        return self._status

    @Property(str, notify=changed)
    def itemTypeFilter(self):
        return self._item_type

    @Property(str, notify=changed)
    def karatFilter(self):
        return self._karat

    # Their own signal: a ComboBox model rebuilt on every `changed` would jump back to «كل …» after each search.
    @Property("QVariantList", notify=optionsChanged)
    def itemTypeChoices(self):
        return [{"code": "", "text": "كل الأصناف"}] + [{"code": name, "text": name} for name in self._type_choices]

    @Property("QVariantList", notify=optionsChanged)
    def karatChoices(self):
        return [{"code": "", "text": "كل العيارات"}] + [{"code": value, "text": f"عيار {value}"} for value in self._karat_choices]

    @Property(str, notify=changed)
    def dateFrom(self):
        return "" if self._date_from is None else self._date_from.isoformat()

    @Property(str, notify=changed)
    def dateTo(self):
        return "" if self._date_to is None else self._date_to.isoformat()

    @Property(bool, notify=changed)
    def filtered(self):
        """Anything beyond the default view (today, every type and status)."""
        dates = (self._date_from or self._date_to) and not self.todayActive
        return bool(self._text or dates or self._type != "ALL" or self._status != "ALL" or self._item_type or self._karat)

    @Property(str, notify=changed)
    def emptyText(self):
        if self.busy and not self._loaded:
            return "جاري التحميل..."
        if self._results:
            return ""
        if self.filtered:
            return "لا توجد نتائج مطابقة"
        return "لا توجد فواتير اليوم" if self.todayActive else "لا توجد فواتير"

    @Property(int, notify=changed)
    def page(self):
        return self._page

    @Property(bool, notify=changed)
    def hasMore(self):
        return self._has_more

    @Property(bool, notify=changed)
    def hasPrevious(self):
        return self._page > 1

    @Property(str, notify=changed)
    def pageText(self):
        return f"صفحة {self._page}"

    # ------------------------------------------------------------ detail properties
    @Property(bool, notify=changed)
    def detailOpen(self):
        return bool(self._detail) or "detail" in self._busy or bool(self._detail_error)

    @Property(bool, notify=changed)
    def detailBusy(self):
        return "detail" in self._busy

    @Property(str, notify=changed)
    def detailError(self):
        return self._detail_error

    @Property("QVariantMap", notify=changed)
    def detail(self):
        d = self._detail
        if not d:
            return {}
        e, customer = d["economics"], d["customer"]
        moved_label, moved_amount = self.money_direction(d)
        account = d["account_signed"]
        account_text = ("لا يوجد" if not account else
                        f"{'على العميل' if account > 0 else 'للعميل'}: {money(abs(account))}")
        incomplete = not d["is_legacy"] and (e["gold_value"] is None and d["sale_lines"])
        return {
            "invoiceId": d["invoice_id"], "number": d["invoice_number"],
            "finalizedAt": datetime_text(d["finalized_at"]),
            # From the invoice CONTENT (sold lines / customer old gold), never from the money direction.
            "typeText": KIND_TYPE_TEXT[self._kind(d)],
            "transactionKind": self._kind(d),
            "statusText": STATUS_TEXT.get(d["invoice_status"], d["invoice_status"]),
            "settlementText": SETTLEMENT_TEXT.get(d["settlement_status"], d["settlement_status"] or ""),
            "salesperson": d.get("salesperson") or "—", "finalizedBy": d.get("finalized_by") or "—",
            "isLegacy": d["is_legacy"], "legacyLabel": d["legacy_label"],
            "incompleteText": "بيانات الفاتورة غير مكتملة (فاتورة قديمة)" if incomplete else "",
            "customerName": customer.get("name") or "بدون عميل", "customerCode": customer.get("code") or "",
            "customerId": str(customer.get("customer_id") or ""),
            "customerMobile": customer.get("mobile") or "", "customerPlace": customer.get("place") or "",
            "invoiceTotal": known_money(self._current_total(d)),
            # After a settlement correction the total above is the corrected one; the stored amount stays visible as an archive note.
            "invoiceTotalNote": f"بعد تصحيح التسوية — الأصلي {known_money(d['stored_total'])}" if d.get("settlement_corrected") and d.get("stored_total") is not None else "",
            "directionText": DIRECTION_TEXT.get(d["net_direction"], ""),
            # Direction-aware title of the real money (also the payments card title); never "الدفع الفعلي".
            "movedLabel": moved_label,
            "movedAmount": moved_amount,
            # Compact secondary line under the money figure (the amount is never repeated).
            "paymentMethods": " • ".join(self._method_label(p) for p in d["payments"]),
            # Pure شراء كسر: the customer sold gold to the shop; nothing was sold from the shop.
            "isOldGoldOnly": self._kind(d) == "OLD_GOLD_PURCHASE",
            "accountText": account_text,
            "accountDirection": "" if not account else ("CUSTOMER_OWES" if account > 0 else "SHOP_OWES"),
            "goldValue": known_money(e["gold_value"]),
            "averageMaking": UNAVAILABLE if e["average_making"] is None else rate(e["average_making"]),
            "makingTotal": "" if not d["can_see_manager_details"] else known_money(e["making_total"]),
            "makingStatus": MAKING_STATUS_TEXT.get(e.get("making_status") or "", ""),
            "oldGoldTotal": known_money(d.get("buy_total")) if d["old_gold_lines"] else "",
            "notes": d.get("notes") or "",
            "canReprint": bool(d.get("can_reprint")),
            # A sale with the customer's old gold may also be printed at its full sale total (only when the customer asks).
            "canReprintSaleTotal": bool(d.get("can_reprint")) and self._kind(d) == "MIXED",
            **self._sale_total_print_text(d.get("sale_total_prints") or []),
            "canExchange": bool(d.get("can_exchange")),
            "canReturn": bool(d.get("can_return")),
            "canCorrect": bool(d.get("can_correct")),
            "canChangeSeller": bool(d.get("can_change_seller")),
            "canChangeCustomer": bool(d.get("can_change_customer")),
            "reversedText": f"تم عكس الفاتورة — {d['reversed_by']}" if d.get("reversed_by") else "",
            "showManager": bool(d["can_see_manager_details"]),
        }

    @Property("QVariantList", notify=changed)
    def saleLines(self):
        rows = []
        for i, line in enumerate(self._current_lines() if self._detail else []):
            kind = KIND_TEXT[line["kind"]]
            if line["kind"] == "INVENTORY" and line.get("identification_method") in IDENTIFIED_TEXT:
                kind += " — " + IDENTIFIED_TEXT[line["identification_method"]]
            rows.append({"serial": str(i + 1), "item": line.get("item_name") or line.get("category") or "—",
                         "category": line.get("category") or "", "factory": line.get("factory") or "—",
                         "karat": str(line["karat"]), "weight": grams(line["weight"]), "qty": str(line["quantity"]),
                         "size": line.get("size") or "—", "notes": line.get("notes") or "",
                         "barcode": line.get("barcode") or "", "kindText": kind,
                         "lineId": str(line.get("line_id") or ""),
                         "identified": line["kind"] == "INVENTORY" and bool(line.get("inventory_item_id")) and not str(line.get("notes") or "").startswith("بديل"),
                         "manual": line["kind"] == "MANUAL", "fromOldGold": line["kind"] == "OLD_GOLD_STOCK"})
        return rows

    # ---- after an exchange the page shows the CURRENT invoice; the original stays in its own card (display only,
    # nothing stored is rewritten)
    def _effective_exchanges(self, d=None):
        d = d or self._detail or {}
        return [x for x in d.get("exchanges", []) if not x.get("reversed")]

    def _current_lines(self):
        d = self._detail
        lines = list(d.get("sale_lines", []))
        effective = self._effective_exchanges(d)
        if not effective:
            return lines
        gone = {str(p["inventory_item_id"]) for x in effective for p in x["returned"]}
        lines = [l for l in lines if str(l.get("inventory_item_id")) not in gone]
        kinds = {"MANUAL": "MANUAL", "OLD_GOLD_STOCK": "OLD_GOLD_STOCK"}
        for x in effective:
            for p in x["replacements"]:
                lines.append({"kind": kinds.get(p.get("source"), "INVENTORY"), "identification_method": p.get("source"),
                              "inventory_item_id": p.get("inventory_item_id"), "barcode": p.get("barcode"),
                              "item_name": p.get("item_name"), "category": None, "factory": None,
                              "karat": p["karat"], "weight": Decimal(str(p["weight_grams"])), "quantity": 1,
                              "size": None, "notes": f"بديل — استبدال {x['code']}"})
        return lines

    def _current_total(self, d):
        total = d["invoice_total"]
        effective = self._effective_exchanges(d)
        if effective and total is not None and d.get("net_direction") in ("CUSTOMER_PAYS_SHOP", "SETTLED"):
            return Decimal(str(total)) + sum((Decimal(str(x["signed_amount"])) for x in effective), Decimal("0"))
        return total

    @Property(bool, notify=changed)
    def exchangedInvoice(self):
        return bool(self._detail) and bool(self._effective_exchanges())

    @Property("QVariantMap", notify=changed)
    def beforeExchange(self):
        """The invoice as it was saved, shown apart once an exchange replaced pieces of it."""
        d = self._detail
        if not d or not self._effective_exchanges():
            return {}
        rows = []
        for i, line in enumerate(d.get("sale_lines", [])):
            rows.append({"serial": str(i + 1), "item": line.get("item_name") or line.get("category") or "—",
                         "karat": str(line["karat"]), "weight": grams(line["weight"]), "barcode": line.get("barcode") or "",
                         "value": known_money(line.get("line_total"))})
        effective = self._effective_exchanges()
        delta = sum((Decimal(str(x["signed_amount"])) for x in effective), Decimal("0"))
        return {"rows": rows, "total": known_money(d["invoice_total"]),
                "deltaText": ("فرق الاستبدال " + ("على العميل " if delta > 0 else "للعميل " if delta < 0 else "")
                              + money(abs(delta))),
                "currentTotal": known_money(self._current_total(d))}

    @Property("QVariantList", notify=changed)
    def returnTracking(self):
        rows = []
        for line in self._detail.get("sale_lines", []) if self._detail else []:
            t = line.get("return_tracking")
            if not t:
                continue
            identified = line["kind"] == "INVENTORY"
            original = f"الأصلي: {grams(line['weight'])} جرام — {known_money(line['line_total'])}"
            returned = f"المرتجع: {grams(t['returned_weight'])} جرام — {known_money(t['refund'])}"
            remaining = f"المتبقي: {grams(t['remaining_weight'])} جرام — {known_money(t['remaining_value'])}"
            if identified:
                original = "الحالة الأصلية: مباعة — " + known_money(line["line_total"])
                returned = ("المرتجع: تم رد القطعة — " + known_money(t["refund"]) if t["returned_weight"]
                            else "المرتجع: لم تُرد القطعة")
                remaining = ("المتبقي: لا يوجد" if not t["remaining_weight"] else
                             "المتبقي: القطعة — " + known_money(t["remaining_value"]))
            if t["exchanged"]:
                remaining = "المتبقي: لا يوجد — تم استبدال القطعة؛ البديل في قسم الاستبدال"
            elif t["invoice_reversed"]:
                remaining = "المتبقي: لا يوجد — الفاتورة معكوسة"
            rows.append({"item": line.get("item_name") or "من الكسر", "barcode": line.get("barcode") or "",
                         "original": original, "returned": returned, "remaining": remaining})
        return rows

    @staticmethod
    def _sale_total_print_text(prints):
        """The latest paper printed at the full sale total: its amount, and «2026-11-12 14:03 • admin • مرتين» under it."""
        if not prints:
            return {"saleTotalPrintValue": "", "saleTotalPrintNote": ""}
        last = prints[0]
        note = [datetime_text(last["occurred_at"])] + ([last["actor"]] if last.get("actor") else [])
        if len(prints) > 1:
            note.append("مرتين" if len(prints) == 2 else f"{len(prints)} مرات")
        return {"saleTotalPrintValue": money(last["total"]) if last.get("total") is not None else "—",
                "saleTotalPrintNote": " • ".join(note)}

    @staticmethod
    def _kind(d):
        """SALE / OLD_GOLD_PURCHASE / MIXED from the saved lines (services.invoice_history_service.transaction_kind)."""
        if d.get("transaction_kind"):
            return d["transaction_kind"]
        from services.invoice_history_service import transaction_kind
        return transaction_kind(d.get("sale_lines"), d.get("old_gold_lines"))

    @staticmethod
    def money_direction(d):
        """(title, amount) of the real money, from the SAVED payments' own direction (IN: received from the
        customer, OUT: paid to the customer); the finalized net direction only when no payment was saved.
        One invoice has one money direction (Billing never mixes IN and OUT legs)."""
        received, paid = d["money_received"], d["money_paid"]
        if received > 0 and not paid:
            return RECEIVED_TEXT, money(received)
        if paid > 0 and not received:
            return PAID_TEXT, money(paid)
        if received > 0 and paid > 0:                     # legacy data only: show the net, by its sign
            net = received - paid
            return (RECEIVED_TEXT if net >= 0 else PAID_TEXT), money(abs(net))
        return NO_MONEY_TEXT, ""

    @staticmethod
    def _weights(lines):
        """Presentation totals of the saved line weights: pieces, grams, and grams per karat."""
        by_karat = {}
        for line in lines:
            by_karat[line["karat"]] = by_karat.get(line["karat"], Decimal("0.000")) + line["weight"]
        total = sum(by_karat.values(), Decimal("0.000"))
        return {"count": str(len(lines)), "total": grams(total),
                "karats": [{"karat": str(k), "weight": grams(v)} for k, v in sorted(by_karat.items(), reverse=True)]}

    @Property("QVariantMap", notify=changed)
    def soldSummary(self):
        """Shop-sold pieces only (sold stock, manual and from old-gold stock); never the customer's old gold."""
        return self._weights(self._current_lines()) if self._detail else {}

    @Property("QVariantMap", notify=changed)
    def oldGoldSummary(self):
        """The customer's old gold (كسر) bought by the shop: its own totals."""
        lines = self._detail.get("old_gold_lines", []) if self._detail else []
        if not lines:
            return {}
        summary = self._weights(lines)
        values = [line["line_total"] for line in lines]
        summary["value"] = UNAVAILABLE if any(v is None for v in values) else money(sum(values, Decimal("0.00")))
        return summary

    @Property("QVariantList", notify=changed)
    def exchanges(self):
        """This invoice's exchanges, inline (exchange-specific facts only; the invoice is not repeated)."""
        rows = []
        for x in self._detail.get("exchanges", []) if self._detail else []:
            def pieces(items):
                return [{"item": p.get("item_name") or "—", "karat": str(p["karat"]), "weight": grams(p["weight_grams"]),
                         "source": SOURCE_TEXT.get(p.get("source") or "", "")} for p in items]
            same = x["valuation_basis"] == "SAME_KARAT"
            making = ""
            if x["making_refund_applies"]:
                making = f"استرداد مصنعية {money(x['making_refund'])}"
            elif Decimal(x["making_charge"]) > 0:
                making = f"مصنعية الذهب الزائد {money(x['making_charge'])}"
            legs = [f"{METHOD_TEXT.get(p['method_code'], p['method_code'])}"
                    + (f" — {p['account_name']}" if p.get("account_name") else "")
                    + f": {money(p['amount'])}" for p in x["payments"]]
            # Real money title from the exchange's SAVED money (received / paid); the account part stays apart.
            moved_title, _ = self.money_direction({"money_received": Decimal(x["money_received"]),
                                                   "money_paid": Decimal(x["money_paid"])})
            account = Decimal(x["account_signed"])
            account_text = ("" if not account else
                            f"حساب العميل: {'على العميل' if account > 0 else 'للعميل'} {money(abs(account))}")
            waived = Decimal(x.get("waived_amount") or "0")          # migration 111: the part of the difference nobody settled
            account_text = "  •  ".join(t for t in (account_text, f"متنازَل عنه {money(waived)}" if waived else "") if t)
            delta = Decimal(x["valued_delta_grams"])
            rows.append({
                "code": x["code"], "time": datetime_text(datetime.fromisoformat(x["occurred_at"])),
                "actor": x["actor"] or "—", "returned": pieces(x["returned"]), "replacements": pieces(x["replacements"]),
                "deltaText": ("فرق الوزن " if same else "فرق الذهب الصافي ")
                             + number(delta, max(3, len(x['valued_delta_grams'].split('.')[-1])), True),
                "priceText": "" if not x["price_basis"] else
                f"{'سعر بيع المحل' if x['price_basis'] == 'SHOP_SELL' else 'سعر شراء المحل'} عيار {x['price_karat']}"
                f" {rate(x['price_per_gram'])}",
                "goldText": "" if delta == 0 else f"قيمة فرق الذهب {money(x['gold_amount'])}",
                "makingText": making, "direction": x["direction"], "directionText": x["direction_text"],
                "amount": "" if x["direction"] == "NONE" else money(x["amount"]),
                "moneyTitle": moved_title, "money": " • ".join(legs), "accountText": account_text,
                "pendingText": self._dispositions(x)})
        return rows

    @Property("QVariantList", notify=changed)
    def returns(self):
        """This invoice's finalized Returns, inline beneath it (the invoice itself is never recomputed)."""
        rows = []
        for r in self._detail.get("returns", []) if self._detail else []:
            historical = r.get("valuation_mode") == "HISTORICAL"
            if historical:
                headline = "استرداد بالقيمة التاريخية"
            elif r["making_window_open"]:
                headline = "مرتجع — تم رد الذهب والمصنعية"
            else:
                headline = "مرتجع — تم رد قيمة الذهب فقط"
                if r.get("approval_status") == "APPROVED":
                    days = r.get("age_days")
                    headline = (f"مرتجع بعد {days} {'أيام' if days and 3 <= days <= 10 else 'يوماً'}"
                                f" — تمت موافقة المدير" + (f" ({r['approval_by']})" if r.get("approval_by") else ""))
            pieces, dispositions = [], []
            for p in r["lines"]:
                pieces.append({"item": p.get("item_name") or ("من الكسر" if p["line_type"] == "SELL_OLD_GOLD" else "—"),
                               "karat": str(p["karat"]), "weight": grams(p["weight_grams"]),
                               "partial": p["line_type"] == "SELL_OLD_GOLD" and p["weight_grams"] != p["source_weight_grams"],
                               "sold": grams(p["source_weight_grams"]),
                               "barcode": p.get("barcode") or "", "itemId": p.get("inventory_item_id") or "",
                               "historical": historical,
                               "valuation": f"القيمة التاريخية المرتجعة: {known_money(p.get('historical_value'))}" if historical else "",
                               "price": "" if historical else f"سعر شراء المحل عيار {p['karat']} {known_rate(p['shop_buy_price_per_gram'])}",
                               "gold": money(p["gold_amount"]), "making": money(p["making_refund"])})
                dispositions.append(self._disposition_text(p["disposition"]))
            legs = [f"{METHOD_TEXT.get(p['method_code'], p['method_code'])}"
                    + (f" — {p['account_name']}" if p.get("account_name") else "") + f": {money(p['amount'])}"
                    for p in r["payments"]]
            account = Decimal(r["account_amount"])
            adjustment = Decimal(r.get("rounding_adjustment") or "0")
            valuation = (f"القيمة التاريخية المرتجعة: {money(r.get('refund_basis') or r['total_amount'])}" if historical
                         else "استرداد بسعر شراء المحل")
            if adjustment:
                valuation = (f"القيمة قبل التقريب: {money(r['refund_basis'])}  •  فرق التقريب: {number(adjustment, 2, signed=True)}"
                             f"  •  المبلغ النهائي للعميل: {money(r['total_amount'])}")
            rows.append({"code": r["code"], "time": datetime_text(datetime.fromisoformat(r["occurred_at"])),
                         "actor": r["actor"] or "—", "status": ("معكوس عبر " + r["reversed_by"] if r.get("reversed_by") else r["status_text"]),
                         "headline": headline, "valuation": valuation,
                         "pieces": pieces, "gold": money(r["gold_amount"]), "making": money(r["making_refund"]),
                         "total": money(r["total_amount"]),
                         "money": (PAID_TEXT + ": " + " • ".join(legs)) if legs else "",
                         "accountText": "  •  ".join(t for t in (f"للعميل على حسابه {money(account)}" if account else "",
                                                                  f"متنازَل عنه {money(Decimal(r.get('waived_amount') or '0'))}"
                                                                  if Decimal(r.get("waived_amount") or "0") else "") if t),
                         "dispositionText": "  •  ".join(t for t in dispositions if t),
                         "notes": r.get("notes") or ""})
        return rows

    @Property("QVariantList", notify=changed)
    def corrections(self):
        """Corrections beneath the original (never rewriting it): RV reversals and FC settlement corrections."""
        rows = []
        for c in self._detail.get("corrections", []) if self._detail else []:
            lines, lines_title = [], ""
            if c["correction_type"] == "FULL_REVERSAL":
                title = f"تم عكس العملية — {c['code']}"
            else:
                # owner 2026-11-25: a settlement correction shows ONLY the new split, one line per part (no before / after, no narrative of the postings)
                title = f"تصحيح التسوية {c['code']}"
                after = c["after"]
                lines = [self._route(l).replace("InstaPay", "إنستاباي") for l in (after.get("legs") or [])]                   # Latin text inside an Arabic line flips the amount
                account = Decimal(str(after.get("account") or "0"))
                direction = after.get("direction")
                if account:
                    lines.append(f"{'للعميل' if direction == 'OUT' or c['source_type'] == 'RETURN' else 'على العميل'} {money(account)}")
                lines_title = {"IN": RECEIVED_TEXT, "OUT": PAID_TEXT}.get(direction, "التسوية بعد التصحيح")
            rows.append({"code": c["code"], "title": title, "lines": lines, "linesTitle": lines_title,
                         "reason": f"السبب: {c['reason']}", "by": f"بواسطة: {c['actor'] or '—'}",
                         "time": datetime_text(c["occurred_at"]),
                         "isReversal": c["correction_type"] == "FULL_REVERSAL"})
        return rows

    @Property("QVariantMap", notify=changed)
    def postInvoice(self):
        """REQ-BILL-12: the original state stays; later customer-ledger movements and today's state."""
        post = (self._detail or {}).get("post_invoice")
        if not post:
            return {"visible": False}
        original = Decimal(str(post["original_account"]))
        balance = Decimal(str(post["current_balance"]))
        owes = original > 0
        rows = []
        for m in post["movements"]:
            legs = " + ".join(f"{METHOD_TEXT.get(l['method_code'], l['method_code'])} {money(l['amount'])}"
                              for l in m["legs"])
            rows.append({"time": datetime_text(m["occurred_at"]), "type": m["type_name"] or m["type_code"] or "",
                         "amount": whole(m["amount"], signed=True), "methods": legs,
                         "reference": m["reference"], "actor": m["actor"] or "—"})
        # The invoice's own state at issue stays exactly as issued; later CS movements belong to the
        # customer's overall balance and are never presented as payments of this invoice.
        original_text = (f"الحالة عند الإصدار: مسددة جزئيًا — {money(abs(original))} على العميل" if owes
                         else f"الحالة عند الإصدار: {money(abs(original))} للعميل")
        current = "رصيد العميل الحالي: " + ("الحساب متوازن" if balance == 0 else
                                             f"{money(abs(balance))} {'على العميل' if balance > 0 else 'للعميل'}")
        return {"visible": True, "originalText": original_text, "currentText": current,
                "settled": balance == 0, "rows": rows}

    @staticmethod
    def _route(leg):
        return f"{METHOD_TEXT.get(leg.get('method_code'), leg.get('method_code'))} {money(leg.get('amount') or '0')}"

    @staticmethod
    def _disposition_text(d):
        if not d:
            return ""
        text = d["text"]
        if d.get("code") == "PENDING" and d.get("barcode"):
            text += f" — الباركود المسجل: {d['barcode']}"
        elif d.get("code") not in ("PENDING", "OLD_GOLD"):
            if d.get("code") == "RETURN_TO_STOCK" and d.get("barcode"):
                text += f" ({d['barcode']})"
            who = " • ".join(v for v in (d.get("by") or "",
                                          datetime_text(datetime.fromisoformat(d["at"])) if d.get("at") else "") if v)
            text += f" — {who}" if who else ""
        return text

    @staticmethod
    def _dispositions(exchange):
        """What happened to each returned piece: waiting for the manager / back in stock / to old gold."""
        texts = []
        for piece in exchange["returned"]:
            d = piece.get("disposition")
            if not d:
                continue
            text = d["text"]
            if d.get("code") == "PENDING" and d.get("barcode"):
                text += f" — الباركود المسجل: {d['barcode']}"
            elif d.get("code") != "PENDING":
                if d.get("code") == "RETURN_TO_STOCK" and d.get("barcode"):
                    text += f" ({d['barcode']})"
                who = " • ".join(v for v in (d.get("by") or "",
                                              datetime_text(datetime.fromisoformat(d["at"])) if d.get("at") else "") if v)
                text += f" — {who}" if who else ""
            texts.append(text)
        return "  •  ".join(texts) if texts else exchange["returned_pending_text"]

    @Property("QVariantList", notify=changed)
    def oldGoldLines(self):
        rows = []
        for line in self._detail.get("old_gold_lines", []) if self._detail else []:
            discount = ""
            if line.get("discount_type") in DISCOUNT_TEXT and line.get("discount_value") is not None:
                discount = ltr(f"{line['discount_value']:,.2f}{DISCOUNT_TEXT[line['discount_type']]}")
            rows.append({"karat": str(line["karat"]), "weight": grams(line["weight"]),
                         "price": UNAVAILABLE if line["gold_price"] is None else f"{line['gold_price']:,.2f}",
                         "gross": known_money(line["gross"]), "discount": discount or "—",
                         "value": known_money(line["line_total"])})
        return rows

    @Property("QVariantList", notify=changed)
    def payments(self):
        rows = []
        for p in self._detail.get("payments", []) if self._detail else []:
            rows.append({"method": self._method_label(p), "direction": p["direction"], "amount": money(p["amount"])})
        return rows

    @staticmethod
    def _method_label(p):
        label = METHOD_TEXT.get(p["method_code"], p.get("method_name") or "")
        return label + (" — " + p["account_name"] if p.get("account_name") else "")

    @Property(str, notify=changed)
    def priceSnapshotTime(self):
        """When the prices below were in force: the invoice's own finalization time (the stored value) — never
        today's time, never a later price update and never the provider timestamp."""
        if not self._detail or not self._detail.get("finalized_at"):
            return ""
        return datetime_text(self._detail["finalized_at"])

    @Property("QVariantList", notify=changed)
    def priceSnapshots(self):
        """The historical quotes of the karats USED on this invoice only (its sold pieces and its customer
        old gold), not every karat that happened to be snapshotted."""
        if not self._detail:
            return []
        used = {int(line["karat"]) for line in self._detail.get("sale_lines", []) + self._detail.get("old_gold_lines", [])}
        return [{"karat": str(p["karat"]),
                 "sell": UNAVAILABLE if p["sell"] is None else f"{p['sell']:,.2f} ج",
                 "buy": UNAVAILABLE if p["buy"] is None else f"{p['buy']:,.2f} ج",
                 "source": p.get("source") or ""}
                for p in self._detail.get("price_snapshots", []) if int(p["karat"]) in used]

    @staticmethod
    def _event_amount(event):
        if event.amount is None:
            return ""
        if event.event_type == "EXCHANGED":
            # The exchange's signed difference: + على العميل, − للعميل, 0 لا يوجد فرق.
            if event.amount == 0:
                return "لا يوجد فرق"
            return f"{'على العميل' if event.amount > 0 else 'للعميل'} {money(abs(event.amount))}"
        if event.event_type == "RETURNED":
            return f"للعميل {money(abs(event.amount))}"
        return money(event.amount)

    @Property("QVariantList", notify=changed)
    def timeline(self):
        return [{"eventType": e.event_type, "text": EVENT_TEXT.get(e.event_type, e.event_type),
                 "time": datetime_text(e.occurred_at), "actor": e.actor or "—",
                 "amount": self._event_amount(e), "linked": e.linked_record_id or "",
                 "isExchange": e.event_type == "EXCHANGED" and bool(e.linked_record_id),
                 "code": (f"EX{int(e.linked_record_id):06d}" if e.event_type == "EXCHANGED"
                          else f"RT{int(e.linked_record_id):06d}" if e.event_type == "RETURNED"
                          else f"RV{int(e.linked_record_id):06d}" if e.event_type == "REVERSED"
                          else f"FC{int(e.linked_record_id):06d}" if e.event_type == "SETTLEMENT_CORRECTED" else "")
                 if str(e.linked_record_id or "").isdigit() else ""}
                for e in (self._detail.get("timeline", []) if self._detail else [])]

    @Slot(str)
    def refreshInvoice(self, invoice_id):
        """Successful invoice/lifecycle operation: refresh the loaded list and open detail."""
        self.refresh()

    # ------------------------------------------------------------ reprint properties
    @Property(bool, notify=changed)
    def reprintBusy(self):
        return "reprint" in self._busy or "share" in self._busy

    @Property(str, notify=changed)
    def reprintMessage(self):
        """While the job is being handed over: the in-progress text; afterwards the result."""
        if "share" in self._busy:
            return "جاري تجهيز ملف الفاتورة..."
        if "reprint" in self._busy:
            return PRINT_BUSY_TEXT
        return self._reprint.get("message", "")

    @Property(bool, notify=changed)
    def reprintFailed(self):
        return bool(self._reprint) and not self._reprint.get("printed", True)
