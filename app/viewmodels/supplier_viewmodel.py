"""الموردون: supplier list, one supplier's net positions and the two supplier ledgers (read side + master writes).

Formats what SupplierService returns; nothing here decides authorization or computes accounting (the service
re-checks the permission in the transaction on every call). A supplier id is an immutable decimal string.

Positions are never shown as an ambiguous signed number: the Arabic wording carries the direction
(علينا للمورد = the shop owes the supplier, لنا عند المورد = the supplier owes the shop) and gold and making
(مصنعيات) are always separate lines. Weights use the project unit جرام.
"""
import re
from decimal import ROUND_HALF_UP, Decimal, localcontext
from uuid import uuid4

from PySide6.QtCore import QObject, Property, Signal, Slot

from app.formatting import date_text, datetime_text, grams3 as grams, ltr, money, number
from services import supplier_rules as rules
from services.intermediary_holding_rules import (CONFIRMATION_TEXT, DECLARATION_TEXT, HOLDING_NOTE, LOGO_NOTE, LOT_TEXT, POOL_LOGO, POOL_LOT, RECEIPT_NOTE,
                                                 SETTLE_CONFIRMATION_TEXT, holding_preview)

SHOP_OWES_TEXT, SUPPLIER_OWES_TEXT, SETTLED_TEXT = "علينا للمورد", "لنا عند المورد", "الحساب متوازن"
# A zero supplier account says WHICH account is empty, so it cannot be read against the (separate) gold the shop holds at the party as an intermediary.
GOLD_SETTLED_TEXT, MAKING_SETTLED_TEXT = "حساب المورد: لا توجد مستحقات ذهب", "لا توجد مستحقات مصنعية"
HELD_GOLD_LABEL = "ذهب المحل لديه بصفته مسوقجي"
ACCOUNT_TYPE_TEXT = {"BANK": "حساب بنكي", "MOBILE_WALLET": "محفظة"}
PAYMENT_METHOD_TEXT = {"CASH": "نقدًا من", "BANK": "تحويل من", "CUSTODY": "من عهدة السوق", "MARKETER": "من نقدية المسوقجي"}
TONES = {rules.SHOP_OWES: "shopOwes", rules.SUPPLIER_OWES: "supplierOwes", rules.SETTLED: "settled"}


def whole_money(value):
    """Owner 2026-10-30: the making position is shown in whole pounds (no piasters); the stored ledger is untouched."""
    return money(Decimal(str(value)).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


def cash_trade_row(r):
    """One cash gold trade through market custody, as display texts (read only: no supplier account movement)."""
    buy = r["kind"] == "BUY"
    parts = []
    for line in r["lines"]:
        what = (f"عيار {line['karat']}" if line.get("karat") else
                f"سبيكة بعيار فعلي {number(line['fineness'], 1)} بالألف" if line.get("fineness") is not None else "ذهب")
        parts.append(f"{what}: {grams(line['weight'])} جرام")
    return {"id": r["entry_id"], "kind": r["kind"], "kindText": "شراء ذهب من المورد" if buy else "بيع ذهب للمورد",
            "date": date_text(r["trade_date"]), "code": r["code"], "reference": r["reference"],
            "detail": "  •  ".join(parts), "weight": f"{grams(r['weight'])} جرام", "total": f"{money(r['total_price'])} ج",
            "reversed": r["reversed"],
            "state": "معكوسة بعملية عكس" if r["reversed"] else ""}


def gold_position_text(direction, amount, karat=None):
    """'علينا للمورد 40.050 جرام' / 'لنا عند المورد 9.950 جرام عيار 21' (the magnitude only; the words give the sign)."""
    if direction == rules.SETTLED:
        return GOLD_SETTLED_TEXT
    lead = SHOP_OWES_TEXT if direction == rules.SHOP_OWES else SUPPLIER_OWES_TEXT
    suffix = f" عيار {karat}" if karat else ""
    return f"{lead} {grams(abs(Decimal(str(amount))))} جرام{suffix}"


def making_position_text(direction, amount):
    """'علينا للمورد 6,500.00 ج مصنعيات' / 'لنا عند المورد 1,500.00 ج مصنعيات'."""
    if direction == rules.SETTLED:
        return MAKING_SETTLED_TEXT
    lead = SHOP_OWES_TEXT if direction == rules.SHOP_OWES else SUPPLIER_OWES_TEXT
    return f"{lead} {whole_money(abs(Decimal(str(amount))))} مصنعيات"


def position_parts(direction, amount, kind, karat=None):
    """The same sentence as gold_position_text / making_position_text, split so the view can emphasise the figure:
    {lead: direction words, number: the magnitude (money keeps its 'ج'), tail: unit / basis}. Joined with spaces the
    parts equal the full text exactly; a settled position is only a lead."""
    if direction == rules.SETTLED:
        return {"lead": MAKING_SETTLED_TEXT if kind == "making" else GOLD_SETTLED_TEXT, "number": "", "tail": ""}
    lead = SHOP_OWES_TEXT if direction == rules.SHOP_OWES else SUPPLIER_OWES_TEXT
    value = abs(Decimal(str(amount)))
    if kind == "making":
        return {"lead": lead, "number": whole_money(value), "tail": "مصنعيات"}
    return {"lead": lead, "number": grams(value), "tail": f"جرام عيار {karat}" if karat else "جرام"}


def karat_note(supplier):
    """Why a supplier's gold account is not a single balance (an unresolved karat), or ''."""
    if supplier["karat_id"] is not None:
        return ""
    values = supplier["history_karats"]
    if len(values) > 1:
        return (f"عيار هذا المورد غير محدد وتاريخه يحتوي أعيرة مختلفة ({'، '.join(str(v) for v in values)}). "
                "تُعرض أرصدته لكل عيار على حدة دون جمعها، ولا يمكن إنشاء فواتير جديدة له.")
    if len(values) == 1:
        return f"عيار هذا المورد غير محدد. يمكن تحديده (عيار {values[0]}) من تعديل المورد قبل إنشاء فواتير جديدة."
    return "عيار هذا المورد غير محدد. حدّده من تعديل المورد قبل إنشاء فواتير جديدة."


GOLD_SOURCE_TEXT = {"LOGO": "لوجو", "MELT": "للسبك"}      # the custody designation of a custody-sourced gold settlement (046)


def movement_side_text(delta):
    delta = Decimal(str(delta))
    return SHOP_OWES_TEXT if delta > 0 else SUPPLIER_OWES_TEXT


def making_row(r):
    """One making-ledger row for the view. A payment row names its method and account and, once reversed, the RV that
    reversed it; a reversal row names the payment it restores. The original payment row is never altered or hidden."""
    is_payment = r.get("movement_code") in ("PAYMENT", "RECEIPT") and bool(r.get("payment_id"))
    reversed_by = r.get("reversed_by") if is_payment else None
    detail = f"{PAYMENT_METHOD_TEXT[r['payment_method']]} {r['payment_account'] or ''}".strip() if is_payment else ""
    if is_payment and reversed_by:
        state = f"معكوسة بالعملية {reversed_by}"
    elif r.get("movement_code") in ("PAYMENT_REVERSAL", "RECEIPT_REVERSAL") and r.get("reverses_reference"):
        state = f"عكس {'الاستلام' if r.get('movement_code') == 'RECEIPT_REVERSAL' else 'الدفعة'} {r['reverses_reference']}"
    elif r.get("invoice_reversed_by"):                                  # a purchase-invoice row once the invoice was reversed (052)
        state = f"معكوسة بالعملية {r['invoice_reversed_by']}"
    elif r.get("reverses_invoice"):                                     # the exact opposite entry a reversal posted
        state = f"عكس الفاتورة {r['reverses_invoice']}"
    else:
        state = "أجر معكوس" if r.get("bar_fee_reversed") else r.get("adjustment_state", "")
    return {"id": r["id"], "time": datetime_text(r["occurred_at"]), "movement": r["movement"],
            "adjustmentId": r.get("adjustment_id") or "",
            "canReverseAdjustment": bool(r.get("adjustment_id")) and not r.get("adjustment_reversed") and not r.get("adjustment_reverses"),
            "barFeeEntryId": r.get("bar_fee_entry_id") or "",
            "canReverseBarFee": bool(r.get("bar_fee_entry_id")) and not r.get("bar_fee_reversed"),
            "side": movement_side_text(r["amount_delta"]), "amount": money(abs(r["amount_delta"])),
            "balance": making_position_text(rules.direction(r["balance_after"]), r["balance_after"]),
            "reference": r["reference"], "sourceId": r["source_id"], "actor": r["actor"],
            "tone": TONES[rules.direction(r["amount_delta"])],
            "paymentId": r.get("payment_id") or "", "detail": detail, "state": state,
            "reversed": bool(reversed_by or r.get("invoice_reversed_by") or r.get("adjustment_reversed") or r.get("bar_fee_reversed")),
            "canReverse": is_payment and not reversed_by}


_SG_REF = re.compile(r"\s*\((SG\d{6})\)")


def plain_guidance(text):
    """Display only: a service message as plain Arabic with its SG references moved out (they are shown under Details); the service text itself is unchanged."""
    text = str(text or "")
    return _SG_REF.sub("", text), _SG_REF.findall(text)


def held_gold_21k_equivalent(pools, logo_pools, marketer_gold=0):
    """Return a complete 21K equivalent for current holding balances, or None if a held source lacks its basis.
    `marketer_gold` is the 21K physical grams of the marketer account (055): 21K grams are their own 21K equivalent, counted once beside the LOT / LOGO pools."""
    with localcontext() as context:
        context.prec = 50
        total = Decimal("0")
        marketer = Decimal(str(marketer_gold or 0))
        if marketer > 0:
            total += marketer
        for pool in pools:
            balance = Decimal(str(pool["balance"]))
            if balance <= 0:
                continue
            fineness = pool.get("fineness")
            if fineness is None:
                return None
            total += balance * Decimal(str(fineness)) / Decimal("875")
        for pool in logo_pools:
            balance = Decimal(str(pool["balance"]))
            if balance <= 0:
                continue
            karat = pool.get("karat_value")
            if karat is None:
                return None
            total += balance * Decimal(str(karat)) / Decimal("21")
        return total


class SupplierViewModel(QObject):
    changed = Signal()
    supplierSaved = Signal(str)
    selectionChanged = Signal(str)       # the selected supplier id: whoever selects (click, save), dependents follow
    paymentPosted = Signal(str)          # a making payment was posted (its code): the payment dialog can close
    reversalDone = Signal(str)           # a making payment was reversed (the RV code): the reversal dialog can close
    settlementPosted = Signal(str)       # a gold settlement was posted (its SG code): the dialog can close and the Scrap views reload
    supplierGoldSettlementPosted = Signal(str)  # supplier-page custody / intermediary settlement completed
    custodySettlementPosted = Signal(str)        # a custody balance changed; the custody page reloads
    transferReversed = Signal(str)       # a supplier-to-supplier gold transfer was reversed (its GT code): the dialog can close
    settlementReversed = Signal(str)     # a gold settlement was reversed (the RV code): the dialog can close and the Scrap views reload
    holdingReturned = Signal(str)        # a whole lot came back from the intermediary (its IH code): the dialog can close
    holdingChanged = Signal()            # custody entries changed by a holding return (after commit): the custody views reload
    holdingSettled = Signal(str)         # a supplier was settled from a holding (its SG code): the dialog can close
    receiptReversed = Signal(str)        # a physical receipt was reversed (the RV code): the dialog can close

    def __init__(self, session, service=None, parent=None, payments=None, holdings=None, holding_settlements=None):
        super().__init__(parent)
        self._session, self._service, self._payments, self._holdings = session, service, payments, holdings
        self._holding_settlements, self._hs_context = holding_settlements, {}
        self._holding_receipts = None
        self._pay_context = {}
        self._settlements, self._set_context = None, {}
        self._transfers = None                       # 108: supplier-to-supplier gold transfers
        self._market_trip_settlements = None
        self._gold_sources, self._gold_source_context = [], {}
        self._gold_sources_supplier_id = self._gold_source_context_supplier_id = ""
        self._workers, self._request, self._latest, self._busy = set(), 0, {}, set()
        self._shutdown = False
        self._suppliers, self._detail = [], {}
        self._selected, self._search, self._active_only = "", "", False
        self._role = ""                                  # the list filter: "" (all) / SUPPLIER / INTERMEDIARY
        from app.viewmodels.marketer_custody_viewmodel import MarketerCustodyViewModel
        self._marketer = MarketerCustodyViewModel(session, parent=self)         # 055: the marketer's cash / 21K gold in trust, apart from the supplier account
        self._marketer.changed.connect(self.changed)
        self._marketer.partyChanged.connect(self._reload_selected)               # this party's summary (the detail read includes the marketer gold)
        self._marketer.supplierChanged.connect(self._reload_after_settlement)    # a settlement / reversal: the list balances and the detail
        self._error, self._message, self._done_text = "", "", ""

    # ------------------------------------------------------------ plumbing
    def _service_instance(self):
        if self._service is None:
            from services.supplier_service import SupplierService
            self._service = SupplierService(self._session)
        return self._service

    def _payment_service(self):
        if self._payments is None:
            from services.supplier_payment_service import SupplierPaymentService
            self._payments = SupplierPaymentService(self._session)
        return self._payments

    def _holding_service(self):
        if self._holdings is None:
            from services.intermediary_holding_service import IntermediaryHoldingService
            self._holdings = IntermediaryHoldingService(self._session)
        return self._holdings

    def _holding_receipt_service(self):
        if self._holding_receipts is None:
            from services.holding_receipt_service import HoldingReceiptService
            self._holding_receipts = HoldingReceiptService(self._session)
        return self._holding_receipts

    def _holding_settlement_service(self):
        if self._holding_settlements is None:
            from services.holding_settlement_service import HoldingSettlementService
            self._holding_settlements = HoldingSettlementService(self._session)
        return self._holding_settlements

    def _settlement_service(self):
        if self._settlements is None:
            from services.supplier_gold_settlement_service import SupplierGoldSettlementService
            self._settlements = SupplierGoldSettlementService(self._session)
        return self._settlements

    def _transfer_service(self):
        if self._transfers is None:
            from services.supplier_gold_transfer_service import SupplierGoldTransferService
            self._transfers = SupplierGoldTransferService(self._session)
        return self._transfers

    def _market_trip_settlement_service(self):
        if self._market_trip_settlements is None:
            from services.market_trip_service import MarketTripService
            self._market_trip_settlements = MarketTripService(self._session)
        return self._market_trip_settlements

    def _start(self, operation, call):
        from app.workers.invoice_worker import InvoiceWorker
        actor = self._session.current_actor()
        if self._shutdown or actor is None:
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

    def _reload_selected(self):
        if self._selected:
            self._load_detail()

    def _reload_after_settlement(self):
        self.refresh()
        self._reload_selected()

    @Property(QObject, constant=True)
    def marketer(self):
        return self._marketer

    @Slot()
    def shutdown(self):
        self._shutdown = True
        self._marketer.shutdown()
        for worker in list(self._workers):
            worker.wait(5000)

    # ------------------------------------------------------------ reads
    @Slot()
    def refresh(self):
        if not self.canView:
            return
        service, search, active, role = self._service_instance(), self._search, self._active_only, self._role
        extra = {"role": role} if role else {}           # the role filter is passed only when chosen
        self._start("list", lambda _expected_actor: service.list_suppliers(search, active, _expected_actor=_expected_actor, **extra))

    def _on_list(self, result, error):
        if error:
            self._error = error
            return
        self._suppliers, self._error = result, ""
        if self._selected and not any(s["id"] == self._selected for s in result):
            self._selected, self._detail = "", {}
        if self._selected:
            self._load_detail()

    @Slot(str)
    def search(self, text):
        self._search = str(text or "").strip()
        self.refresh()

    @Slot(bool)
    def setActiveOnly(self, value):
        self._active_only = bool(value)
        self.refresh()

    @Slot(str)
    def setRoleFilter(self, role):
        """All parties, suppliers (alone or also intermediaries) or market intermediaries (idem)."""
        role = str(role or "").strip().upper()
        self._role = role if role in ("SUPPLIER", "INTERMEDIARY") else ""
        self.refresh()

    @Slot(str)
    def selectSupplier(self, supplier_id):
        self._selected = str(supplier_id or "")
        self._detail = {}
        self._gold_sources, self._gold_source_context = [], {}
        self._gold_sources_supplier_id = self._gold_source_context_supplier_id = ""
        self._marketer.clear()
        self.changed.emit()
        if self._selected:
            self._load_detail()
        self.selectionChanged.emit(self._selected)

    def _load_detail(self):
        service, supplier_id = self._service_instance(), self._selected
        self._start("detail", lambda _expected_actor: service.supplier_detail(supplier_id,
                                                                            _expected_actor=_expected_actor))

    def _on_detail(self, result, error):
        if error:
            self._error = error
            return
        if result["supplier"]["id"] == self._selected:
            self._detail, self._error = result, ""
            self._marketer.consider(result["supplier"])

    @Slot()
    def clearMessage(self):
        if self._message or self._error:
            self._message = self._error = ""
            self.changed.emit()

    # ------------------------------------------------------------ master writes (each re-checked by the service)
    def _write(self, text, call):
        if "write" in self._busy:
            return
        self._message = self._error = ""
        self._done_text = text
        service = self._service_instance()
        self._start("write", lambda _expected_actor: call(service, _expected_actor))
        self.changed.emit()

    def _on_write(self, result, error):
        if error:
            self._error = error
            return
        self._message = self._done_text
        saved = str(result) if isinstance(result, str) else self._selected
        self.refresh()
        self.supplierSaved.emit(saved)

    @Slot(str, str, str, int)
    def createSupplier(self, name, phone, notes, karat_id):
        self._write("تم إضافة المورد.", lambda s, a: s.create_supplier(name, phone, notes, karat_id, _expected_actor=a))

    @Slot(str, str, str, str, int)
    def updateSupplier(self, supplier_id, name, phone, notes, karat_id):
        self._write("تم حفظ بيانات المورد.",
                    lambda s, a: s.update_supplier(supplier_id, name, phone, notes, karat_id, _expected_actor=a) or supplier_id)

    @Slot(str, str, str, int, bool, bool)
    def createParty(self, name, phone, notes, karat_id, is_supplier, is_intermediary):
        """Create a party with its roles (a supplier needs its karat; an intermediary-only party has none)."""
        self._write("تم إضافة الطرف.", lambda s, a: s.create_supplier(name, phone, notes, karat_id, is_supplier=is_supplier,
                                                                      is_intermediary=is_intermediary, _expected_actor=a))

    @Slot(str, str, str, str, int, bool, bool)
    def updateParty(self, supplier_id, name, phone, notes, karat_id, is_supplier, is_intermediary):
        self._write("تم حفظ بيانات الطرف.",
                    lambda s, a: s.update_supplier(supplier_id, name, phone, notes, karat_id, is_supplier=is_supplier,
                                                   is_intermediary=is_intermediary, _expected_actor=a) or supplier_id)

    @Slot(str, bool)
    def setSupplierActive(self, supplier_id, active):
        self._write("تم تفعيل المورد." if active else "تم إيقاف المورد.",
                    lambda s, a: s.set_active(supplier_id, active, _expected_actor=a) or supplier_id)

    @Slot(str)
    def deleteSupplier(self, supplier_id):
        def call(service, expected):
            service.delete_unused_supplier(supplier_id, _expected_actor=expected)
            return ""
        self._selected = "" if self._selected == supplier_id else self._selected
        self._write("تم حذف المورد.", call)

    # ------------------------------------------------------------ making payment (دفع مصنعيات) and its reversal
    @Slot(result=str)
    def newRequestKey(self):
        """One key per opened payment dialog: a double click re-sends the SAME key, so it stays idempotent."""
        return str(uuid4())

    @Slot(str)
    def loadPaymentContext(self, supplier_id):
        """The CURRENT making position and the active bank, custody-cash and marketer-cash sources."""
        self._pay_context = {}
        self._error = self._message = ""
        service = self._payment_service()
        self._start("paycontext", lambda _expected_actor: service.payment_context(supplier_id,
                                                                                _expected_actor=_expected_actor))

    def _on_paycontext(self, result, error):
        if error:
            self._error = error
            return
        self._pay_context = result

    @Slot(str, result="QVariantMap")
    def previewPayment(self, amount):
        """The making position after paying `amount` (exact; may cross zero into supplier credit). Uses the position the
        dialog loaded; the figures come from supplier_rules, never from QML arithmetic."""
        context = self._pay_context
        text = str(amount or "").strip()
        empty = {"valid": False, "error": "", "afterText": "", "afterParts": {}, "afterTone": "settled", "note": ""}
        if not context or not text:
            return empty
        try:
            value = rules.parse_amount(text)
        except rules.SupplierRuleError as exc:
            return {**empty, "error": str(exc)}
        after = rules.making_after_payment(context["making"], value)
        direction = rules.direction(after)
        return {"valid": True, "error": "", "afterText": making_position_text(direction, after),
                "afterParts": position_parts(direction, after, "making"), "afterTone": TONES[direction],
                "note": ("المبلغ أكبر من المستحق: يصبح رصيد المصنعيات «لنا عند المورد» (رصيد دائن للمحل)."
                         if after < 0 else "")}

    @Slot(str, str, str, bool, str, str, str, str, str)
    def payMaking(self, supplier_id, method, source_id, confirm_same_party, amount, payment_date, reference, notes, request_key):
        if "pay" in self._busy:
            return                                                     # a double click never submits twice
        self._message = self._error = ""
        service = self._payment_service()
        self._start("pay", lambda _expected_actor: service.pay(
            supplier_id, method, source_id, amount, payment_date, reference, notes, request_key,
            confirm_same_party=confirm_same_party,
            _expected_actor=_expected_actor))
        self.changed.emit()

    def _on_pay(self, result, error):
        if error:
            self._error = error                                        # the dialog stays open with every field kept
            return
        self._message = (f"دفعة المصنعيات {result['code']} مسجلة من قبل (لم تُسجل مرة ثانية)." if result.get("duplicate")
                         else f"تم تسجيل دفعة المصنعيات {result['code']}.")
        if result.get("method") == "CUSTODY":
            self.custodySettlementPosted.emit(result.get("custody_code") or "")
        if result.get("method") == "MARKETER" and result.get("marketer_party_id"):
            self._marketer.refresh_if_party(result["marketer_party_id"])
        self.refresh()
        self.paymentPosted.emit(result["code"])

    @Slot(str, result="QVariantMap")
    def previewReceipt(self, amount):
        """The making position after RECEIVING `amount` from the supplier (exact; the figures come from supplier_rules)."""
        context = self._pay_context
        text = str(amount or "").strip()
        empty = {"valid": False, "error": "", "afterText": "", "afterParts": {}, "afterTone": "settled", "note": ""}
        if not context or not text:
            return empty
        try:
            value = rules.parse_amount(text)
        except rules.SupplierRuleError as exc:
            return {**empty, "error": str(exc)}
        after = rules.making_after_receipt(context["making"], value)
        direction = rules.direction(after)
        return {"valid": True, "error": "", "afterText": making_position_text(direction, after),
                "afterParts": position_parts(direction, after, "making"), "afterTone": TONES[direction],
                "note": ("المبلغ أكبر مما على المورد: يصبح رصيد المصنعيات «علينا للمورد»."
                         if after > 0 and Decimal(str(context["making"])) <= 0 and Decimal(str(context["making"])) + value > 0 else "")}

    @Slot(str, str, str, str, str, str, str, str)
    def receiveMaking(self, supplier_id, method, account_id, amount, receipt_date, reference, notes, request_key):
        if "receive" in self._busy:
            return                                                     # a double click never submits twice
        self._message = self._error = ""
        service = self._payment_service()
        self._start("receive", lambda _expected_actor: service.receive(
            supplier_id, method, account_id, amount, receipt_date, reference, notes, request_key,
            _expected_actor=_expected_actor))
        self.changed.emit()

    def _on_receive(self, result, error):
        if error:
            self._error = error                                        # the dialog stays open with every field kept
            return
        self._message = (f"استلام المصنعيات {result['code']} مسجل من قبل (لم يُسجل مرة ثانية)." if result.get("duplicate")
                         else f"تم تسجيل استلام المصنعيات {result['code']}.")
        self.refresh()
        self.paymentPosted.emit(result["code"])

    @Property(bool, notify=changed)
    def receiving(self):
        return "receive" in self._busy

    @Slot(str, str)
    def reversePayment(self, payment_id, reason):
        if "reverse" in self._busy:
            return
        self._message = self._error = ""
        service = self._payment_service()
        self._start("reverse", lambda _expected_actor: service.reverse(payment_id, reason, _expected_actor=_expected_actor))
        self.changed.emit()

    def _on_reverse(self, result, error):
        if error:
            self._error = error
            return
        self._message = f"تم عكس دفعة المصنعيات {result['source_reference']} ({result['code']})."
        self.refresh()
        self.reversalDone.emit(result["code"])
        self.holdingChanged.emit()                                          # a payment made from market custody is reversed through its custody entry: the custody views reload

    @Slot(str, str)
    def reverseBarFee(self, entry_id, reason):
        """Reverse a bar fee from the supplier ledger (through its custody entry; CorrectionService rechecks every right and rule)."""
        if "barfeerev" in self._busy:
            return
        self._message = self._error = ""
        service = self._payment_service()
        self._start("barfeerev", lambda _expected_actor: service.reverse_bar_fee(entry_id, reason, _expected_actor=_expected_actor))
        self.changed.emit()

    def _on_barfeerev(self, result, error):
        if error:
            self._error = error
            return
        self._message = f"تم عكس أجر السبيكة ({result['code']}): خرج من نقدية العهدة."
        self.refresh()
        self.reversalDone.emit(result["code"])
        self.holdingChanged.emit()

    # ------------------------------------------------------------ supplier gold source selection
    @Slot(str)
    def loadSupplierGoldSources(self, supplier_id):
        if str(supplier_id or "") != self._selected:
            return
        self._gold_sources, self._gold_source_context = [], {}
        self._gold_sources_supplier_id = str(supplier_id)
        self._gold_source_context_supplier_id = ""
        self._error = self._message = ""
        self._start("goldsources", lambda _expected_actor: (
            str(supplier_id), self._read_supplier_gold_sources(_expected_actor, str(supplier_id))))

    def _read_supplier_gold_sources(self, expected_actor, supplier_id=None):
        permissions = set(expected_actor.permissions)
        rows = []
        if {"MARKET_TRIP_MANAGE", "SUPPLIER_GOLD_SETTLE"} <= permissions:
            rows.extend(self._market_trip_settlement_service().supplier_settlement_sources(_expected_actor=expected_actor))
        if {"INTERMEDIARY_HOLDING_MANAGE", "SUPPLIER_GOLD_SETTLE"} <= permissions:
            rows.extend(self._holding_settlement_service().settlement_sources(_expected_actor=expected_actor))
        if "SUPPLIER_GOLD_SETTLE" in permissions:                                   # 108: the gold another supplier holds for the shop
            rows.extend(self._transfer_service().sources(supplier_id, _expected_actor=expected_actor))
        return sorted(rows, key=lambda row: (row["source_type"], row["text"]))

    def _on_goldsources(self, result, error):
        if self._gold_sources_supplier_id != self._selected:
            return
        if error:
            self._gold_sources = []
            self._error = error
            return
        supplier_id, rows = result
        if supplier_id != self._selected:
            return
        self._gold_sources = list(rows or [])
        if not self._gold_sources:
            self._message = "لا يوجد ذهب متاح حاليًا في عهدة مفتوحة أو لدى المسوقجي."

    @Slot(str)
    def loadSupplierGoldSource(self, source_key):
        source = next((row for row in self._gold_sources if row["key"] == str(source_key)), None)
        if source is None:
            self._gold_source_context = {}
            self._error = "مصدر الذهب لم يعد ضمن القائمة. حدّث المصادر وحاول مرة أخرى."
            self.changed.emit()
            return
        self._gold_source_context = {}
        self._gold_source_context_supplier_id = self._selected
        self._error = self._message = ""
        supplier_id = self._selected
        self._start("goldsourcecontext", lambda _expected_actor: self._read_supplier_gold_source(source, supplier_id, _expected_actor))

    def _read_supplier_gold_source(self, source, supplier_id, expected_actor):
        if source["source_type"] == "SUPPLIER":                                    # 108: read the source supplier's balance again, now
            held = self._transfer_service().context(source["supplier_id"], supplier_id, _expected_actor=expected_actor)
            return {"source": source, "available": held["available"], "karat_value": held["karat_value"], "fineness": None, "supplier_id": supplier_id}
        if source["source_type"] == "HOLDING":
            holding = self._holding_settlement_service().context(source["pool_kind"], source["pool_id"],
                                                                  _expected_actor=expected_actor)
            return {"source": source, "holding": holding, "supplier_id": supplier_id}
        trip = self._market_trip_settlement_service().trip_detail(source["trip_id"], _expected_actor=expected_actor)
        if trip["trip"]["status"] != "OPEN":
            raise ValueError("العهدة لم تعد مفتوحة أو لا تدعم التسوية الفعلية.")
        custody = trip["custody"]
        kind = source["source_type"]
        if kind == "CUSTODY_GOLD":
            line = next((row for row in custody["gold"] if str(row["karat_id"]) == source["karat_id"]
                         and row["designation"] == source["designation"]), None)
            if line is None or line["outstanding"] <= 0:
                raise ValueError("لم يعد في هذا المصدر ذهب متاح.")
            available, karat_value, fineness = line["outstanding"], int(line["karat_value"]), None
        elif kind == "TRIP_BAR":
            available, karat_value, fineness = custody["bar"], 21, None
            if available <= 0:
                raise ValueError("لم يعد في هذه العهدة رصيد سبيكة متاح.")
        else:
            line = next((row for row in custody["lots"] if row["lot_id"] == source["lot_id"]), None)
            if line is None or line["fineness"] is None or line["outstanding"] != line["weight"]:
                raise ValueError("لم تعد السبكة كاملة ومتاحة في هذه العهدة.")
            available, karat_value, fineness = line["weight"], None, line["fineness"]
        return {"source": source, "available": available, "karat_value": karat_value, "fineness": fineness,
                "supplier_id": supplier_id}

    def _on_goldsourcecontext(self, result, error):
        if self._gold_source_context_supplier_id != self._selected:
            return
        if error:
            self._gold_source_context = {}
            self._error = error
            return
        if result.get("supplier_id") != self._selected:
            return
        self._gold_source_context = result

    @Slot(str, str, str, bool, result="QVariantMap")
    def previewSupplierGoldSettlement(self, supplier_id, quantity, declaration, self_confirmed):
        empty = {"valid": False, "short": False, "error": "", "deliveredText": "", "creditedText": "",
                 "analyticalText": "", "differenceText": "", "formulaText": "", "availableText": "",
                 "shortageText": "", "canIncreaseCustody": False, "options": [], "isSelf": False}
        context = self._gold_source_context
        if (not context or context.get("supplier_id") != self._selected
                or str(supplier_id or "") != self._selected):
            return empty
        source = context["source"]
        if source["source_type"] == "HOLDING":
            holding = context["holding"]
            raw = holding_preview(holding, supplier_id, quantity)
            out = {**empty, "valid": raw["valid"], "error": raw["error"], "short": raw["short"],
                   "isSelf": raw["self"], "options": raw["options"]}
            if raw.get("delivered") is not None:
                facts = holding["facts"]
                lot = holding["pool_kind"] == POOL_LOT
                basis = (f"عيار فعلي {number(facts['fineness'], 1)} بالألف" if lot
                         else f"عيار {facts['karat_value']}")
                out.update({"availableText": f"{grams(holding['balance'])} جرام",
                            "deliveredText": f"{grams(raw['delivered'])} جرام ({basis})",
                            "formulaText": (f"{grams(raw['delivered'])} × {number(facts['fineness'], 1)} ÷ 1000 × 24 ÷ {raw['supplier_karat']}"
                                            if lot else f"{grams(raw['delivered'])} × {facts['karat_value']} ÷ {raw['supplier_karat']}"),
                            "creditedText": f"{grams(raw['credited'])} جرام عيار {raw['supplier_karat']}",
                            "analyticalText": number(raw["analytical"], 6),
                            "differenceText": number(raw["rounding_difference"], 6, signed=True)})
            return out

        supplier = (self._detail or {}).get("supplier", {})
        if supplier.get("karat_value") is None:
            return {**empty, "error": "عيار هذا المورد غير محدد: حدّده من تعديل المورد أولًا."}
        try:
            delivered = rules.parse_delivered_weight(quantity)
            available = Decimal(str(context["available"]))
            if source["source_type"] == "CUSTODY_LOT":
                if delivered != available:
                    return {**empty, "short": True, "availableText": f"{grams(available)} جرام",
                            "error": "تُسلَّم السبكة كاملة فقط؛ الوزن يجب أن يساوي كامل رصيدها."}
                credited, analytical, difference = rules.lot_settlement_credit(delivered, context["fineness"],
                                                                                supplier["karat_value"])
                formula = f"{grams(delivered)} × {number(context['fineness'], 1)} ÷ 1000 × 24 ÷ {supplier['karat_value']}"
            else:
                credited, analytical, difference = rules.settlement_credit(delivered, context["karat_value"],
                                                                            supplier["karat_value"])
                formula = f"{grams(delivered)} × {context['karat_value']} ÷ {supplier['karat_value']}"
        except (rules.SupplierRuleError, ValueError) as exc:
            return {**empty, "error": str(exc)}
        short = delivered > available
        source_basis = (f"عيار فعلي {number(context['fineness'], 1)} بالألف"
                        if source["source_type"] == "CUSTODY_LOT"
                        else f"عيار {context['karat_value']}")
        can_increase = (short and source["source_type"] == "CUSTODY_GOLD"
                        and source.get("designation") == "UNCLASSIFIED")
        return {"valid": not short, "short": short, "error": "", "canIncreaseCustody": can_increase,
                "shortageText": f"{grams(delivered - available)} جرام" if can_increase else "",
                "availableText": f"{grams(available)} جرام",
                "deliveredText": f"{grams(delivered)} جرام ({source_basis})",
                "creditedText": f"{grams(credited)} جرام عيار {supplier['karat_value']}",
                "analyticalText": number(analytical, 6), "differenceText": number(difference, 6, signed=True),
                "formulaText": formula, "options": [], "isSelf": False}

    @Slot(str, str, str, bool, str, str, str, str)
    def postSupplierGoldSettlement(self, source_key, quantity, declaration, self_confirmed, settlement_date, reference, notes, request_key):
        if "suppliergoldsettle" in self._busy:
            return
        source = next((row for row in self._gold_sources if row["key"] == str(source_key)), None)
        context = self._gold_source_context
        if (source is None or not context or context.get("supplier_id") != self._selected
                or context["source"]["key"] != str(source_key)):
            self._error = "اختر مصدر الذهب وأعد تحميل بياناته قبل التسجيل."
            self.changed.emit()
            return
        supplier_id = self._selected
        self._message = self._error = ""

        def post(_expected_actor):
            if source["source_type"] == "HOLDING":
                return self._holding_settlement_service().settle(
                    source["pool_kind"], source["pool_id"], supplier_id, quantity, declaration, self_confirmed,
                    settlement_date, reference, notes, request_key, _expected_actor=_expected_actor)
            if source["source_type"] == "SUPPLIER":
                return self._transfer_service().transfer(source["supplier_id"], supplier_id, quantity, settlement_date, reference, notes, request_key,
                                                         _expected_actor=_expected_actor)
            service = self._market_trip_settlement_service()
            kind = source["source_type"]
            if kind == "TRIP_BAR":
                return service.settle_supplier_bar(source["trip_id"], supplier_id, quantity, settlement_date,
                                                   reference, notes, request_key, _expected_actor=_expected_actor)
            if kind == "CUSTODY_LOT":
                return service.settle_supplier_lot(source["trip_id"], supplier_id, source["lot_id"], settlement_date,
                                                   reference, notes, request_key, weight=quantity, _expected_actor=_expected_actor)
            return service.settle_supplier_gold(source["trip_id"], supplier_id, source["karat_id"], source["designation"],
                                                quantity, settlement_date, reference, notes, request_key, _expected_actor=_expected_actor)

        self._start("suppliergoldsettle", post)

    @Slot(str, str, str, str, str, str)
    def increaseSupplierCustodyWeight(self, source_key, target_weight, source_kind, reason, entry_date, request_key):
        if "suppliercustodyadjust" in self._busy or "suppliergoldsettle" in self._busy:
            return
        source = next((row for row in self._gold_sources if row["key"] == str(source_key)), None)
        context = self._gold_source_context
        if (source is None or source.get("source_type") != "CUSTODY_GOLD"
                or source.get("designation") != "UNCLASSIFIED" or not context
                or context.get("supplier_id") != self._selected
                or context["source"]["key"] != str(source_key)):
            self._error = "لا يمكن زيادة هذا المصدر: أعد تحميل رصيد الذهب بدون وجهة من عهدة مفتوحة."
            self.changed.emit()
            return
        if not str(request_key or "").strip():
            self._error = "تعذر بدء تصحيح الوزن؛ أغلق النافذة وافتحها ثم أعد المحاولة."
            self.changed.emit()
            return
        self._message = self._error = ""
        supplier_id = self._selected
        service = self._market_trip_settlement_service()

        def post(_expected_actor):
            result = service.correct_issue_weight(
                source["trip_id"], source["karat_id"], "INCREASE", None, reason, entry_date, request_key,
                source_kind=source_kind, target_weight=target_weight, _expected_actor=_expected_actor)
            return {**result, "source_key": source_key, "supplier_id": supplier_id}

        self._start("suppliercustodyadjust", post)

    def _on_suppliercustodyadjust(self, result, error):
        if error:
            self._error = error
            return
        source_key = result["source_key"]
        source_kind = result.get("source_kind", "SHOP_SCRAP")
        source_text = "من كسر المحل" if source_kind == "SHOP_SCRAP" else "تسجيل فعلي دون حركة كسر"
        self.loadSupplierGoldSource(source_key)
        self._message = f"تم تسجيل فرق الوزن {result['code']} ({grams(Decimal(result['weight']))} جرام {source_text})."

    def _on_suppliergoldsettle(self, result, error):
        if error:
            self._error = error
            return
        source = self._gold_source_context.get("source", {})
        code = result.get("settlement_code") or result.get("code", "")
        if source.get("source_type") == "HOLDING":
            self._message = (f"تم تسجيل تسوية الذهب {code} من رصيد المسوقجي: سُلِّم "
                             f"{grams(Decimal(result['delivered_weight']))} جرام واحتُسب للمورد "
                             f"{grams(Decimal(result['credited_weight']))} جرام عيار {result['target_karat']}.")
            self.holdingChanged.emit()
        elif source.get("source_type") == "SUPPLIER":
            self._message = (f"تم تسجيل تسوية الذهب {code} من حساب المورد: سُحب {grams(Decimal(result['transferred_weight']))} جرام عيار {result['from_karat']} "
                             f"واحتُسب للمورد {grams(Decimal(result['credited_weight']))} جرام عيار {result['to_karat']}.")
        elif source.get("source_type") == "CUSTODY_LOT":
            self._message = f"تم تسجيل تسوية السبكة {code} من عهدة السوق {result.get('code', '')}."
            self.custodySettlementPosted.emit(code)
        else:
            self._message = (f"تم تسجيل تسوية الذهب {code} من عهدة السوق: سُلِّم "
                             f"{grams(Decimal(result['delivered_weight']))} جرام واحتُسب للمورد "
                             f"{grams(Decimal(result['credited_weight']))} جرام عيار {result['target_karat']}.")
            self.custodySettlementPosted.emit(code)
        self.refresh()
        self.supplierGoldSettlementPosted.emit(code)

    # ------------------------------------------------------------ reversal of a supplier-to-supplier gold transfer (108)
    @Slot(str, str)
    def reverseSupplierGoldTransfer(self, transfer_id, reason):
        """«عكس تسوية ذهب من حساب مورد»: the owner-only reversal of ONE stored transfer; the service rechecks the right, the reason and that it is not reversed yet."""
        if "transferrev" in self._busy:
            return
        self._message = self._error = ""
        service = self._transfer_service()
        request_key = str(uuid4())
        self._start("transferrev", lambda _expected_actor: service.reverse(transfer_id, reason, request_key, _expected_actor=_expected_actor))
        self.changed.emit()

    def _on_transferrev(self, result, error):
        if error:
            self._error = error
            return
        self._message = f"تم عكس التسوية بين الموردين: رجع الذهب لحساب المورد المصدر ورجع رصيد المورد ({result['code']})."
        self.refresh()
        self.transferReversed.emit(result["code"])

    @Property(bool, notify=changed)
    def transferReversing(self):
        return "transferrev" in self._busy

    # ------------------------------------------------------------ gold settlement (تسوية ذهب) and its reversal (045)
    @Slot(str)
    def loadSettlementContext(self, supplier_id):
        """The recipient and the SHOP Scrap available per karat for the settlement dialog."""
        self._set_context = {}
        self._error = self._message = ""
        service = self._settlement_service()
        self._start("setctx", lambda _expected_actor: service.settlement_context(supplier_id, _expected_actor=_expected_actor))

    def _on_setctx(self, result, error):
        if error:
            self._error = error
            return
        self._set_context = result

    @Slot(str, str, result="QVariantMap")
    def previewSettlement(self, karat_id, weight):
        """What the settlement would credit, before submitting: the figures come from supplier_rules (the same function the service uses), never
        from QML arithmetic. The service recomputes and re-checks the available Scrap when it posts."""
        context = self._set_context
        empty = {"valid": False, "error": "", "deliveredText": "", "creditedText": "", "analyticalText": "", "differenceText": "",
                 "formulaText": "", "availableText": "", "short": False}
        if not context or not str(weight or "").strip() or not str(karat_id or "").strip():
            return empty
        supplier = context["supplier"]
        if supplier["karat_value"] is None:
            return {**empty, "error": "عيار هذا المورد غير محدد: حدّده من تعديل المورد أولًا."}
        try:
            grams_in = rules.parse_delivered_weight(weight)
            row = next(k for k in context["scrap"] if str(k["karat_id"]) == str(karat_id))
            credited, analytical, difference = rules.settlement_credit(grams_in, row["karat_value"], supplier["karat_value"])
        except StopIteration:
            return {**empty, "error": "اختر عيار الذهب المُسلَّم."}
        except rules.SupplierRuleError as exc:
            return {**empty, "error": str(exc)}
        short = grams_in > row["available"]
        return {"valid": not short, "error": "", "short": short,
                "deliveredText": f"{grams(grams_in)} جرام عيار {row['karat_value']}",
                "creditedText": f"{grams(credited)} جرام عيار {supplier['karat_value']}",
                "analyticalText": number(analytical, 6), "differenceText": number(difference, 6, signed=True),
                "formulaText": f"{grams(grams_in)} × {row['karat_value']} ÷ {supplier['karat_value']}",
                "availableText": f"{grams(row['available'])} جرام عيار {row['karat_value']}"}

    @Slot(str, str, str, str, str, str, str)
    def postSettlement(self, supplier_id, karat_id, weight, settlement_date, reference, notes, request_key):
        if "settle" in self._busy:
            return                                                     # a double click never submits twice
        self._message = self._error = ""
        service = self._settlement_service()
        self._start("settle", lambda _expected_actor: service.settle(
            supplier_id, karat_id, weight, settlement_date, reference, notes, request_key, _expected_actor=_expected_actor))
        self.changed.emit()

    def _on_settle(self, result, error):
        if error:
            self._error = error                                        # the dialog stays open with every field kept
            return
        self._message = (f"تسوية الذهب {result['code']} مسجلة من قبل (لم تُسجل مرة ثانية)." if result.get("duplicate")
                         else f"تم تسجيل تسوية الذهب {result['code']}: سُلِّم {grams(Decimal(result['delivered_weight']))} جرام عيار "
                              f"{result['delivered_karat']} واحتُسب للمورد {grams(Decimal(result['credited_weight']))} جرام عيار {result['target_karat']}.")
        self.refresh()
        self.settlementPosted.emit(result["code"])

    @Slot(str, str)
    def reverseSettlement(self, settlement_id, reason):
        if "setrev" in self._busy:
            return
        self._message = self._error = ""
        service = self._settlement_service()
        self._start("setrev", lambda _expected_actor: service.reverse(settlement_id, reason, _expected_actor=_expected_actor))
        self.changed.emit()

    def _on_setrev(self, result, error):
        if error:
            self._error = error
            return
        if (result.get("effects") or {}).get("holding_settlements"):          # 050: the grams go back to the intermediary's holding, never to Scrap
            self._message = (f"تم عكس تسوية الذهب {result['source_reference']} ({result['code']}): عاد الذهب المُسلَّم إلى رصيد المسوقجي "
                             "(كرصيد جرامات فقط، دون إثبات سلامة السبكة الفعلية) وعاد رصيد المورد.")
            self.refresh()
            self.settlementReversed.emit(result["code"])
            self.holdingChanged.emit()
            return
        self._message = f"تم عكس تسوية الذهب {result['source_reference']} ({result['code']}): عاد الذهب المُسلَّم فعليًا إلى كسر المحل وعاد رصيد المورد."
        self.refresh()
        self.settlementReversed.emit(result["code"])
        self.holdingChanged.emit()                                          # a custody-sourced settlement is reversed through its custody entry: the custody views reload

    # ------------------------------------------------------------ whole-lot holdings (048): the normal intact return
    @Slot(str, bool, str, bool, str, str, str, str)
    def returnHolding(self, pool_id, intact_confirmed, review_token, physical_events_confirmed, return_date, reference, notes, request_key):
        """Return one whole source only after the owner confirms the reviewed event snapshot and the service rechecks all facts under lock."""
        if "holdret" in self._busy:
            return                                                     # a double click never submits twice
        self._message = self._error = ""
        service = self._holding_service()
        self._start("holdret", lambda _expected_actor: service.return_holding(
            pool_id, intact_confirmed, review_token, physical_events_confirmed,
            return_date, reference, notes, request_key, _expected_actor=_expected_actor))
        self.changed.emit()

    def _on_holdret(self, result, error):
        if error:
            self._error = error                                        # the dialog stays open with every field kept
            return
        self._message = (f"رجوع السبكة {result['document_code']} مسجل من قبل (لم يُسجل مرة ثانية)." if result.get("duplicate")
                         else f"تم تسجيل رجوع السبكة {result['document_code']} إلى العهدة {result['trip_code']}.")
        self.refresh()
        self.holdingReturned.emit(result["document_code"])
        self.holdingChanged.emit()

    @Slot(str, str, str, str, str, str)
    def returnLogo(self, pool_id, grams_text, return_date, reference, notes, request_key):
        """Take back some or all of ONE master-karat LOGO source into its ORIGINAL custody (049). No intact confirmation: pooled grams."""
        if "logoret" in self._busy:
            return                                                     # a double click never submits twice
        self._message = self._error = ""
        service = self._holding_service()
        self._start("logoret", lambda _expected_actor: service.return_logo(
            pool_id, grams_text, return_date, reference, notes, request_key, _expected_actor=_expected_actor))
        self.changed.emit()

    def _on_logoret(self, result, error):
        if error:
            self._error = error                                        # the dialog stays open with every field kept
            return
        self._message = (f"رجوع اللوجو {result['document_code']} مسجل من قبل (لم يُسجل مرة ثانية)." if result.get("duplicate")
                         else f"تم تسجيل رجوع اللوجو {result['document_code']} ({grams(Decimal(result['weight']))} جرام) إلى العهدة {result['trip_code']}.")
        self.refresh()
        self.holdingReturned.emit(result["document_code"])
        self.holdingChanged.emit()

    # ------------------------------------------------------------ supplier gold settlement from a holding (050)
    @Slot(str, str)
    def loadHoldingSettlement(self, pool_kind, pool_id):
        """The source, its available grams, the recipients and the settlement history for the dialog."""
        self._hs_context = {}
        self._error = self._message = ""
        service = self._holding_settlement_service()
        self._start("hsctx", lambda _expected_actor: service.context(pool_kind, pool_id, _expected_actor=_expected_actor))
        self.changed.emit()

    def _on_hsctx(self, result, error):
        if error:
            self._error = error
            return
        self._hs_context = result

    @Slot()
    def clearHoldingSettlement(self):
        self._hs_context = {}
        self.changed.emit()

    @Slot(str, str, result="QVariantMap")
    def previewHoldingSettlement(self, supplier_id, quantity):
        """The credit a quantity would post, before submitting: computed by the SAME rule functions the service uses (never QML arithmetic).
        The service recomputes everything under its locks when it posts."""
        context = self._hs_context
        empty = {"valid": False, "error": "", "short": False, "isSelf": False, "options": [], "deliveredText": "", "creditedText": "",
                 "analyticalText": "", "differenceText": "", "formulaText": "", "remainingText": ""}
        if not context:
            return empty
        raw = holding_preview(context, supplier_id, quantity)
        out = {**empty, "valid": raw["valid"], "error": raw["error"], "short": raw["short"], "isSelf": raw["self"], "options": raw["options"]}
        if raw.get("delivered") is not None:
            facts = context["facts"]
            source = (f"عيار فعلي {number(facts['fineness'], 1)} بالألف" if context["pool_kind"] == POOL_LOT else f"عيار {facts['karat_value']}")
            out["deliveredText"] = f"{grams(raw['delivered'])} جرام ({source})"
            out["remainingText"] = f"{grams(raw['remaining'])} جرام"
            out["formulaText"] = (f"{grams(raw['delivered'])} × {number(facts['fineness'], 1)} ÷ 1000 × 24 ÷ {raw['supplier_karat']}" if context["pool_kind"] == POOL_LOT
                                  else f"{grams(raw['delivered'])} × {facts['karat_value']} ÷ {raw['supplier_karat']}")
        if raw.get("credited") is not None:
            out["creditedText"] = f"{grams(raw['credited'])} جرام عيار {raw['supplier_karat']}"
            out["analyticalText"] = number(raw["analytical"], 6)
            out["differenceText"] = number(raw["rounding_difference"], 6, signed=True)
        return out

    @Slot(str, str, str, str, str, bool, str, str, str, str)
    def postHoldingSettlement(self, pool_kind, pool_id, supplier_id, quantity, declaration, self_confirmed, settlement_date, reference, notes, request_key):
        if "hsettle" in self._busy:
            return                                                     # a double click never submits twice
        self._message = self._error = ""
        service = self._holding_settlement_service()
        self._start("hsettle", lambda _expected_actor: service.settle(
            pool_kind, pool_id, supplier_id, quantity, declaration, self_confirmed, settlement_date, reference, notes, request_key,
            _expected_actor=_expected_actor))
        self.changed.emit()

    def _on_hsettle(self, result, error):
        if error:
            self._error = error                                        # the dialog stays open with every field kept
            return
        self._message = (f"تسوية الذهب {result['code']} مسجلة من قبل (لم تُسجل مرة ثانية)." if result.get("duplicate")
                         else f"تم تسجيل تسوية الذهب {result['code']} من رصيد المسوقجي: سُلِّم {grams(Decimal(result['delivered_weight']))} جرام "
                              f"واحتُسب للمورد {grams(Decimal(result['credited_weight']))} جرام عيار {result['target_karat']} "
                              f"(المتبقي لدى المسوقجي {grams(Decimal(result['remaining']))} جرام).")
        self.refresh()
        self.holdingSettled.emit(result["code"])
        self.holdingChanged.emit()

    # ------------------------------------------------------------ legacy receipt corrections (051)
    @Slot(str, str)
    def reverseReceipt(self, receipt_id, reason):
        if "hrrev" in self._busy:
            return
        self._message = self._error = ""
        service = self._holding_receipt_service()
        self._start("hrrev", lambda _expected_actor: service.reverse(receipt_id, reason, _expected_actor=_expected_actor))
        self.changed.emit()

    def _on_hrrev(self, result, error):
        if error:
            self._error = error
            return
        self._message = (f"تم عكس الاستلام {result['source_reference']} ({result['code']}): خرجت القطعة المستلمة من مخزون الاستلام "
                         "وعادت الجرامات المخزَّنة إلى رصيد المسوقجي (دون إثبات سلامة السبكة الأصلية).")
        self.refresh()
        self.receiptReversed.emit(result["code"])

    # ------------------------------------------------------------ properties
    @Property(bool, notify=changed)
    def canReceiveFromHolding(self):
        return False

    @Property(bool, notify=changed)
    def receiptReversing(self):
        return "hrrev" in self._busy

    @Property(bool, notify=changed)
    def canSettleFromHolding(self):
        actor = self._session.current_actor()
        return bool(actor and {"INTERMEDIARY_HOLDING_MANAGE", "SUPPLIER_GOLD_SETTLE"} <= set(actor.permissions))

    @Property(bool, notify=changed)
    def settlingFromHolding(self):
        return "hsettle" in self._busy

    @Property(str, constant=True)
    def holdingSettleConfirmationText(self):
        return SETTLE_CONFIRMATION_TEXT

    @Property("QVariantMap", notify=changed)
    def holdingSettlementContext(self):
        """The holding settlement dialog's data (empty while it loads)."""
        context = self._hs_context
        if not context:
            return {}
        lot = context["pool_kind"] == POOL_LOT
        facts = context["facts"]
        return {"poolKind": context["pool_kind"], "poolId": context["pool_id"], "holderId": context["holder"]["id"], "holderName": context["holder"]["name"],
                "holderActive": context["holder"]["active"], "isLot": lot,
                "sourceText": (f"سبكة • العيار الفعلي {number(facts['fineness'], 1)} بالألف • الوزن الأصلي {grams(facts['weight'])} جرام" if lot
                               else f"لوجو عيار {facts['karat_value']} • سُلِّم {grams(facts['weight'])} جرام"),
                "availableText": f"{grams(context['balance'])} جرام",
                "allocated": bool(context["allocated"]),
                "wholeText": SETTLE_CONFIRMATION_TEXT,
                "declarationText": {k: v for k, v in DECLARATION_TEXT.items()},
                "recipients": [{"id": r["id"], "text": f"{r['code']} • {r['name']} • عيار {r['karat_value']}" + ("" if r["active"] else " • موقوف")
                                + (" • هو نفسه المسوقجي" if r["self"] else ""), "isSelf": r["self"]} for r in context["recipients"]]}

    @Property(bool, notify=changed)
    def canViewHoldings(self):
        actor = self._session.current_actor()
        return bool(actor and "INTERMEDIARY_HOLDING_VIEW" in actor.permissions)

    @Property(bool, notify=changed)
    def canManageHoldings(self):
        actor = self._session.current_actor()
        return bool(actor and {"INTERMEDIARY_HOLDING_MANAGE", "MARKET_TRIP_MANAGE"} <= set(actor.permissions))

    @Property(bool, notify=changed)
    def returningHolding(self):
        return "holdret" in self._busy or "logoret" in self._busy

    @Property(str, constant=True)
    def holdingConfirmationText(self):
        return CONFIRMATION_TEXT

    @Property("QVariantMap", notify=changed)
    def holdingsPanel(self):
        """The party's holdings, as the simplified page shows them: shop-owned gold physically at this intermediary (grouped by SOURCE KIND and karat / fineness, never
        merged across distinct sources and never labelled unknown because received pieces are), the received shop pieces apart, and the details (codes, pure grams,
        formulas, rounding, whole history) for the Details section. Independent of the supplier account of a dual-role party. Display only."""
        data = (self._detail or {}).get("holdings")
        supplier = (self._detail or {}).get("supplier", {})
        if not data or not (supplier.get("is_intermediary") or data["history"] or data.get("logo_history") or data.get("receipts")):
            return {"visible": False}
        pools = [{"poolId": p["pool_id"], "source": p["source"], "kindText": LOT_TEXT[p["kind"]], "title": f"{LOT_TEXT[p['kind']]} • شحنة {p['lot_no']}", "weight": grams(p["balance"]), "original": grams(p["weight"]),
                  "fineness": f"{ltr(number(p['fineness'], 1))} في الألف", "finenessValue": number(p["fineness"], 1),
                  "pure": "غير معلومة" if p["pure"] is None else number(p["pure"], 6), "document": ltr(p["document"]),
                  "custodyEntry": ltr(p["custody_entry"]), "tripCode": ltr(p["trip_code"]), "date": date_text(p["date"]),
                  "returnable": bool(data["can_manage"] and p["returnable"] and p.get("return_review_token")),
                  "reason": plain_guidance(p["reason"])[0],
                  "detailsNote": " • ".join(plain_guidance(note)[0] for note in
                                            (p.get("reason", ""), p.get("history_note", "")) if note),
                  "settleable": bool(data.get("can_settle") and p["settleable"]), "historyNote": plain_guidance(p.get("history_note", ""))[0],
                  "allocationRefs": " ".join(plain_guidance(p["reason"])[1] or plain_guidance(p.get("history_note", ""))[1]),
                  "returnReviewToken": p.get("return_review_token", ""),
                  "returnReviewText": "\n".join(p.get("return_review_events", [])),
                  "returnReviewRequiresPhysicalDeclaration": bool(p.get("return_review_requires_physical_declaration", False))} for p in data["pools"]]
        history = [{"id": h["document_id"], "code": ltr(h["code"]),
                    "kindText": "تسليم" if h["kind"] == "HANDOVER" else "رجوع",
                    "text": f"{h['source']} • {grams(h['weight'])} جرام • {ltr(h['custody_entry'])} • {date_text(h['date'])}"
                            + (f" • تأكيد المالك: {CONFIRMATION_TEXT}" if h["intact"] else ""),
                    "reversed": h["reversed"], "state": f"معكوس بالعملية {h['reversed_by']}" if h["reversed"] else ""} for h in data["history"]]
        logo_pools = [{"poolId": p["pool_id"], "karat": f"عيار {p['karat_value']}", "outstanding": grams(p["balance"]), "initial": grams(p["weight"]),
                       "document": ltr(p["document"]), "custodyEntry": ltr(p["custody_entry"]), "tripCode": ltr(p["trip_code"]), "date": date_text(p["date"]),
                       "returnable": bool(data["can_manage"] and p["returnable"]),
                       "reason": "" if p["returnable"] else "العهدة الأصلية مغلقة؛ أعد فتحها صراحةً قبل تسجيل الرجوع.",
                       "detailsNote": p["reason"],
                       "settleable": bool(data.get("can_settle") and p["settleable"])} for p in data.get("logo_pools", [])]
        settlements = [{"id": s["id"], "code": ltr(s["code"]), "poolKind": s["pool_kind"],
                        "text": (f"{s['supplier_name']} • سُلِّم {grams(s['delivered'])} جرام"
                                 + (f" من سبكة وزنها الأصلي {grams(s['lot_weight'])} جرام • العيار الفعلي {number(s['fineness'], 1)} بالألف"
                                    if s["pool_kind"] == POOL_LOT else f" لوجو عيار {s['delivered_karat']}")
                                 + f" ← احتُسب {grams(s['credited'])} جرام عيار {s['target_karat']}"
                                 + f" • القيمة التحليلية {number(s['analytical'], 6)} • فرق التقريب {number(s['rounding_difference'], 6, signed=True)}"
                                 + (f" • {s['declaration_text']}" if s["declaration_text"] else "")
                                 + (" • المورد هو نفسه المسوقجي (حسابان منفصلان)" if s["self"] else "")),
                        # the exact balances a correction restores / removes (shown in the confirmation: a correction DOES change balances)
                        "effectText": (f"يعود {grams(s['delivered'])} جرام إلى رصيد المسوقجي، ويُخصم من حساب المورد {s['supplier_name']} الذهب الذي احتُسب له "
                                       f"({grams(s['credited'])} جرام عيار {s['target_karat']}) فيعود رصيده كما كان قبل التسوية."),
                        "reversed": s["reversed"], "state": f"معكوسة بالعملية {s['reversed_by']}" if s["reversed"] else "",
                        "canReverse": bool(data.get("can_reverse")) and not s["reversed"]} for s in data.get("settlements", [])]
        logo_history = [{"id": h["document_id"], "code": ltr(h["code"]), "kindText": "تسليم" if h["kind"] == "HANDOVER" else "رجوع",
                         "text": f"لوجو عيار {h['karat_value']} • {grams(h['weight'])} جرام • {ltr(h['custody_entry'])} • {date_text(h['date'])}",
                         "reversed": h["reversed"], "state": f"معكوس بالعملية {h['reversed_by']}" if h["reversed"] else ""} for h in data.get("logo_history", [])]
        receipts = [{"id": r["receipt_id"], "code": ltr(r["code"]), "piece": ltr(r["piece_code"]), "kindText": r["kind_text"],
                     "text": (f"{grams(r['grams'])} جرام مقاسة فعليًا • {r['source']} • عيار القطعة غير معلوم • {date_text(r['date'])}"
                              + (f" • مرجع: {r['reference']}" if r["reference"] else "")),
                     "essential": f"{grams(r['grams'])} جرام • {r['kind_text']} • عيار القطعة غير معلوم • {date_text(r['date'])}",
                     "stockText": f"المخزون {grams(r['stock'])} جرام", "inStock": r["in_stock"], "reversed": r["reversed"],
                     "state": f"معكوس بالعملية {r['reversed_by']}" if r["reversed"] else "",
                     "effectText": (f"تخرج القطعة المستلمة ({grams(r['grams'])} جرام) من مخزون الاستلام، وتعود {grams(r['grams'])} جرام إلى رصيد المسوقجي "
                                    "كما كانت قبل الاستلام."),
                     "canReverse": bool(data.get("can_reverse_receipt")) and not r["reversed"] and r["in_stock"]} for r in data.get("receipts", [])]
        pieces = [r for r in receipts if r["inStock"] and not r["reversed"]]
        # summaries: one row per SOURCE KIND and karat / fineness; a bar's assay is its own (known), LOGO is a master karat (known), received pieces are UNKNOWN
        bar_groups, logo_groups = {}, {}
        for p in data["pools"]:
            key = number(p["fineness"], 1)
            bar_groups[key] = bar_groups.get(key, Decimal("0")) + p["balance"]
        for p in data.get("logo_pools", []):
            logo_groups[p["karat_value"]] = logo_groups.get(p["karat_value"], Decimal("0")) + p["balance"]
        hold_groups = ([{"text": f"سبائك • العيار الفعلي {k} بالألف: {grams(v)} جرام", "assayText": f"عيار فعلي {k} بالألف (معروف)", "known": True}
                        for k, v in sorted(bar_groups.items(), reverse=True)]
                       + [{"text": f"لوجو عيار {k}: {grams(v)} جرام", "assayText": f"عيار {k} (معروف)", "known": True}
                          for k, v in sorted(logo_groups.items(), reverse=True)])
        piece_total = sum((Decimal(str(r["grams"])) for r in data.get("receipts", []) if r["in_stock"] and not r["reversed"]), Decimal("0"))
        by_karat = {}
        for p in data.get("logo_pools", []):
            by_karat[p["karat_value"]] = by_karat.get(p["karat_value"], Decimal("0")) + p["balance"]
        logo_summary = (" • ".join(f"لوجو عيار {k}: {grams(v)} جرام" for k, v in sorted(by_karat.items(), reverse=True)) if by_karat else "")
        marketer_gold = Decimal(str(data.get("marketer_gold") or 0))
        if marketer_gold > 0:                                       # the marketer account is a source of its own (055), listed beside the pools
            hold_groups.append({"text": f"عهدة المسوقجي (عيار 21): {grams(marketer_gold)} جرام", "assayText": "عيار 21 (معروف)", "known": True})
        held_gold = bool(data["pools"] or data.get("logo_pools", []) or marketer_gold > 0)
        equivalent = held_gold_21k_equivalent(data["pools"], data.get("logo_pools", []), marketer_gold) if held_gold else None
        gold_position_text = ""
        if held_gold:
            gold_position_text = (
                f"{HELD_GOLD_LABEL}: ما يعادل {grams(equivalent)} جرام عيار 21"
                if equivalent is not None
                else f"{HELD_GOLD_LABEL}: مكافئ عيار 21 غير مكتمل؛ بيانات عيار إحدى السبائك غير متاحة"
            )
        return {"visible": True, "note": HOLDING_NOTE, "logoPools": logo_pools, "logoHistory": logo_history, "logoSummary": logo_summary,
                "logoNote": LOGO_NOTE, "settlements": settlements, "receipts": receipts, "receiptNote": RECEIPT_NOTE,
                "pieces": pieces, "holdGroups": hold_groups,
                "goldPositionVisible": held_gold, "goldPositionText": gold_position_text,
                "receivedGroup": ({"text": f"ذهب مستلم بالمحل: {grams(piece_total)} جرام", "assayText": "العيار غير معلوم",
                                   "restriction": "غير متاحة للبيع أو التسوية أو الإصدار أو السبك"} if pieces else {}),
                "summary": " • ".join(g["text"] for g in hold_groups) if hold_groups else "لا يوجد ذهب للمحل عند هذا المسوقجي الآن.",
                "empty": not hold_groups,
                "pools": pools, "history": history, "canManage": bool(data["can_manage"])}

    @Property(bool, notify=changed)
    def canSettleGold(self):
        actor = self._session.current_actor()
        if actor is None or "SUPPLIER_GOLD_SETTLE" not in actor.permissions:
            return False
        return bool({"MARKET_TRIP_MANAGE", "INTERMEDIARY_HOLDING_MANAGE"} & set(actor.permissions))

    @Property(bool, notify=changed)
    def settlingSupplierGold(self):
        return "suppliergoldsettle" in self._busy

    @Property(bool, notify=changed)
    def adjustingSupplierCustody(self):
        return "suppliercustodyadjust" in self._busy

    @Property("QVariantList", notify=changed)
    def supplierGoldSources(self):
        return list(self._gold_sources)

    @Property(bool, notify=changed)
    def supplierGoldSourcesLoading(self):
        return "goldsources" in self._busy

    @Property(bool, notify=changed)
    def supplierGoldSourceLoading(self):
        return "goldsourcecontext" in self._busy

    @Property("QVariantMap", notify=changed)
    def supplierGoldSourceContext(self):
        context = self._gold_source_context
        if not context:
            return {}
        source = context["source"]
        if source["source_type"] == "HOLDING":
            holding = context["holding"]
            lot = holding["pool_kind"] == POOL_LOT
            facts = holding["facts"]
            source_text = (f"سبكة • العيار الفعلي {number(facts['fineness'], 1)} بالألف"
                           if lot else f"لوجو عيار {facts['karat_value']}")
            source_text += f" • المسوقجي: {holding['holder']['name']}"
            return {"key": source["key"], "type": "HOLDING", "sourceText": source_text,
                    "availableText": f"{grams(holding['balance'])} جرام", "isLot": lot,
                    "poolKind": holding["pool_kind"], "poolId": holding["pool_id"]}
        source_text = source["text"]
        available = Decimal(str(context["available"]))
        if source["source_type"] == "SUPPLIER":                                    # 108: the gold another supplier holds for the shop (no trip, lot or designation)
            return {"key": source["key"], "type": "SUPPLIER", "sourceText": source_text, "availableText": f"{grams(available)} جرام", "available": str(available),
                    "tripId": "", "karatId": str(source.get("karat_id", "")), "designation": "", "lotId": "", "isLot": False}
        if source["source_type"] == "CUSTODY_LOT":
            source_text += f" • العهدة {source['trip_code']}"
        return {"key": source["key"], "type": source["source_type"], "sourceText": source_text,
                "availableText": f"{grams(available)} جرام", "available": str(available),
                "tripId": source["trip_id"], "karatId": source.get("karat_id", ""),
                "designation": source.get("designation", ""), "lotId": source.get("lot_id", ""),
                "isLot": source["source_type"] == "CUSTODY_LOT"}

    @Property(bool, notify=changed)
    def canReverseSettlement(self):
        actor = self._session.current_actor()
        return bool(actor and "SUPPLIER_GOLD_SETTLE_REVERSE" in actor.permissions)

    @Property(bool, notify=changed)
    def settling(self):
        return "settle" in self._busy

    @Property(bool, notify=changed)
    def settlementReversing(self):
        return "setrev" in self._busy

    @Property("QVariantMap", notify=changed)
    def settlementContext(self):
        """The settlement dialog's data (empty while it loads): recipient, its karat and the available Scrap per karat."""
        context = self._set_context
        if not context:
            return {}
        supplier = context["supplier"]
        return {"supplierId": supplier["id"], "supplierName": supplier["name"], "supplierCode": supplier["code"], "supplierActive": supplier["is_active"],
                "isSupplier": supplier["is_supplier"], "karatResolved": supplier["karat_value"] is not None,
                "karatText": f"عيار {supplier['karat_value']}" if supplier["karat_value"] else "العيار غير محدد",
                "scrap": [{"karatId": str(k["karat_id"]), "text": f"عيار {k['karat_value']} — المتاح {grams(k['available'])} جرام"
                           + (f" • محجوز لمراجعة المدير {grams(k['held'])}" if k["held"] > 0 else "")} for k in context["scrap"]]}

    @Property(bool, notify=changed)
    def canPayMaking(self):
        actor = self._session.current_actor()
        return bool(actor and "SUPPLIER_MAKING_PAY" in actor.permissions)

    @Property(bool, notify=changed)
    def canReversePayment(self):
        actor = self._session.current_actor()
        return bool(actor and "SUPPLIER_MAKING_PAY_REVERSE" in actor.permissions)

    @Property(bool, notify=changed)
    def paying(self):
        return "pay" in self._busy

    @Property(bool, notify=changed)
    def reversing(self):
        return "reverse" in self._busy

    @Property("QVariantMap", notify=changed)
    def payContext(self):
        """The payment dialog's data (empty while it loads): supplier position and authorized payment-source balances."""
        context = self._pay_context
        if not context:
            return {}
        direction = context["making_direction"]
        return {"supplierId": context["supplier"]["id"], "supplierName": context["supplier"]["name"],
                "supplierCode": context["supplier"]["code"], "supplierActive": context["supplier"]["active"],
                "currentParts": position_parts(direction, context["making"], "making"),
                "currentText": making_position_text(direction, context["making"]),
                "currentTone": TONES[direction],
                "mainSafe": context.get("main_safe"),
                "custodies": [{"id": t["id"], "text": f"{t['code']} — متاح {money(t['cash'])} ج"} for t in context["custodies"]],
                "marketers": [{"id": m["id"], "text": f"{m['name']}{' (موقوف)' if not m['active'] else ''} — متاح {money(m['cash'])} ج",
                               "self": m["self"]} for m in context["marketers"]],
                "banks": [{"id": b["id"],
                           "text": f"{b['name']} — {ACCOUNT_TYPE_TEXT.get(b['account_type'], b['account_type'])}"
                                   + (f" ({b['label']})" if b["label"] else "")} for b in context["banks"]]}

    @Property(bool, notify=changed)
    def canView(self):
        actor = self._session.current_actor()
        return bool(actor and "SUPPLIER_VIEW" in actor.permissions)

    @Property(bool, notify=changed)
    def canManage(self):
        actor = self._session.current_actor()
        return bool(actor and "SUPPLIER_MANAGE" in actor.permissions)

    @Property(bool, notify=changed)
    def busy(self):
        return bool(self._busy)

    @Property(str, notify=changed)
    def errorMessage(self):
        return self._error

    @Property(str, notify=changed)
    def message(self):
        return self._message

    @Property(str, notify=changed)
    def selectedSupplierId(self):
        return self._selected

    @Property("QVariantList", notify=changed)
    def suppliers(self):
        return [{"id": s["id"], "code": s["code"], "name": s["name"], "phone": s["phone"], "notes": s["notes"],
                 "active": s["is_active"], "stateText": "نشط" if s["is_active"] else "موقوف",
                 "isSupplier": s.get("is_supplier", True), "isIntermediary": s.get("is_intermediary", False),
                 "roleText": s.get("role_text", "مورد"),
                 "karatId": s["karat_id"] or 0, "karatText": f"عيار {s['karat_value']}" if s["karat_value"] else "العيار غير محدد",
                 "goldText": ("" if s["gold_status"] == "NOT_APPLICABLE"
                              else gold_position_text(s["gold_direction"], s["gold_balance"], s["karat_value"])
                              if s["gold_status"] == "RESOLVED" else "العيار غير محدد"),
                 "goldTone": TONES.get(s["gold_direction"], "settled"),
                 "makingText": "" if s["gold_status"] == "NOT_APPLICABLE" else making_position_text(s["making_direction"], s["making"]),
                 "makingTone": TONES[s["making_direction"]],
                 "invoiceCount": s["posted_invoice_count"], "selected": s["id"] == self._selected}
                for s in self._suppliers]

    @Property("QVariantMap", notify=changed)
    def detail(self):
        """The selected supplier: identity, the two independent positions and both ledgers (display texts)."""
        if not self._detail:
            return {}
        supplier, balances = self._detail["supplier"], self._detail["balances"]
        resolved = balances["gold_status"] == "RESOLVED"
        karat = balances["gold_karat_value"]
        applicable = balances["gold_status"] != "NOT_APPLICABLE"         # an intermediary-only party has no supplier account
        gold_lines = [{"karat": k["karat_value"],
                       "text": gold_position_text(k["direction"], k["weight_balance"], k["karat_value"]),
                       "tone": TONES[k["direction"]]} for k in balances["gold_by_karat"]]
        direction = balances["gold_direction"]
        return {
            "id": supplier["id"], "code": supplier["code"], "name": supplier["name"], "phone": supplier["phone"],
            "notes": supplier["notes"], "active": supplier["is_active"],
            "isSupplier": supplier.get("is_supplier", True), "isIntermediary": supplier.get("is_intermediary", False),
            "roleText": supplier.get("role_text", "مورد"),
            # the supplier's dedicated karat (invoices inherit it) and whether it can still be changed
            "karatId": supplier["karat_id"] or 0, "karatValue": supplier["karat_value"] or 0,
            "karatText": f"عيار {supplier['karat_value']}" if supplier["karat_value"] else "العيار غير محدد",
            "karatResolved": supplier["karat_id"] is not None, "karatLocked": supplier["karat_locked"],
            "hasAccount": applicable,
            "goldResolved": resolved, "goldNote": karat_note(supplier) if applicable else "",
            "goldText": gold_position_text(direction, balances["gold_balance"], karat) if resolved else "العيار غير محدد",
            "goldTone": TONES.get(direction, "settled"),
            "goldParts": (position_parts(direction, balances["gold_balance"], "gold", karat) if resolved
                          else {"lead": "العيار غير محدد", "number": "", "tail": ""}),
            "makingParts": position_parts(balances["making_direction"], balances["making"], "making"),
            "goldLines": gold_lines,
            # read-only per-karat history, only for a supplier whose karat is unresolved (never added into one balance)
            "goldBreakdown": [] if resolved else gold_lines,
            "makingText": making_position_text(balances["making_direction"], balances["making"]),
            "makingTone": TONES[balances["making_direction"]],
            "goldLedger": [{
                "id": r["id"], "time": datetime_text(r["occurred_at"]), "movement": r["movement"],
                "karat": r["karat_value"], "side": movement_side_text(r["weight_delta"]),
                "weight": grams(abs(r["weight_delta"])),
                "balance": gold_position_text(rules.direction(r["weight_balance_after"].quantize(rules.WEIGHT_STEP)),
                                              r["weight_balance_after"].quantize(rules.WEIGHT_STEP), r["karat_value"]),
                "reference": r["reference"], "sourceId": r["source_id"], "actor": r["actor"],
                "tone": TONES[rules.direction(r["weight_delta"])],
                # a gold settlement shows what was delivered beside what was credited; a reversal row names the settlement it restores
                # (046) a settlement delivered from market custody names its LOGO source and its custody entry, where its reversal belongs
                "detail": (((f"سُلِّم {grams(r['delivered_weight'])} جرام • {'رواسب' if r.get('lot_kind') == 'RESIDUE' else 'الناتج الرئيسي'} • {r.get('lot_origin')} • شحنة {r.get('lot_no')} • العيار الفعلي {r.get('lot_fineness')} بالألف" if r.get("lot_id") else f"سُلِّم {grams(r['delivered_weight'])} جرام عيار {r['delivered_karat']}")
                            + (f" ({GOLD_SOURCE_TEXT[r['custody_designation']]})" if r.get("custody_designation") in GOLD_SOURCE_TEXT else "")
                            + f" ← احتُسب {grams(abs(r['weight_delta']))} جرام عيار {r['karat_value']}"
                            + (f" • من عهدة السوق {r['custody_reference']}" if r.get("custody_reference") else "")
                            + (f" • من رصيد المسوقجي {r['holding_party']}" + (f" (الوزن الأصلي {grams(r['lot_weight'])} جرام)" if r.get("lot_weight") is not None else "")
                               + (f" • {DECLARATION_TEXT[r['declaration']]}" if r.get("declaration") in DECLARATION_TEXT else "")
                               if r.get("holding_party") else ""))
                           if r.get("settlement_id") else ""),
                "custodyReference": r.get("custody_reference") or "", "fromHolding": bool(r.get("holding_party")),
                "state": (f"معكوسة بالعملية {r['reversed_by']}" if r.get("reversed_by")
                          else f"معكوسة بالعملية {r['invoice_reversed_by']}" if r.get("invoice_reversed_by")
                          else f"عكس الفاتورة {r['reverses_invoice']}" if r.get("reverses_invoice")
                          else f"عكس التسوية {r['reverses_reference']}" if r.get("reverses_reference") else r.get("transfer_state") or r.get("adjustment_state", "")),
                "adjustmentId": r.get("adjustment_id") or "",
                "canReverseAdjustment": bool(r.get("adjustment_id")) and not r.get("adjustment_reversed") and not r.get("adjustment_reverses"),
                "transferId": r.get("transfer_id") or "",
                "canReverseTransfer": bool(r.get("transfer_id")) and not r.get("transfer_reversed") and not r.get("transfer_reverses"),
                "settlementId": r.get("settlement_id") or "", "reversed": bool(r.get("reversed_by") or r.get("invoice_reversed_by") or r.get("adjustment_reversed") or r.get("transfer_reversed")),
                "canReverse": bool(r.get("settlement_id")) and not r.get("reversed_by")}
                           for r in self._detail["gold_ledger"]],
            "makingLedger": [making_row(r) for r in self._detail["making_ledger"]],
            "cashTrades": [cash_trade_row(r) for r in self._detail.get("cash_trades", [])],
            "cashTradeCount": len(self._detail.get("cash_trades", [])),
        }
