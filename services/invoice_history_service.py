"""سجل الفواتير V1: read-only search, detail and reprint of finalized invoices.

Nothing here writes. Every read runs in a transaction that is always rolled back. History
shows the invoice AS FINALIZED:
- the customer, item, factory, karat, weight and prices come from the invoice's own snapshots;
- إجمالي الفاتورة is the stored header total (invoices.net_amount + net_direction);
- the real money is the stored invoice_payments only (cash / wallet / InstaPay / bank);
- the customer-account part is the ledger entry THIS invoice wrote (never the running balance);
- gold value, making and average making are the values saved in the FINALIZED event at finalize
  time — never recalculated from payments, today's price or today's making settings.
Legacy (imported) invoices are partial historical data: an unknown value stays unknown (None).
Reprint goes through the existing (frozen) InvoicePrintService; it never writes either.
"""
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
import json

from repositories.invoice_repository import InvoiceRepository
from services.invoice_service import invoice_transaction

PAGE_SIZE = 50
INVOICE_TYPES = ("SELL", "BUY", "MIXED")
SETTLEMENT_STATUSES = ("SETTLED", "PARTIAL", "UNSETTLED", "OVERPAID")
SALE_LINE_TYPES = ("SELL_INVENTORY", "SELL_UNIDENTIFIED", "SELL_OLD_GOLD", "SELL_RAFAYEA")
LEGACY_LABEL = "فاتورة قديمة — بيانات تاريخية جزئية"
VIEW_PERMISSION, REPRINT_PERMISSION, MANAGER_PERMISSION = "INVOICE_VIEW", "INVOICE_REPRINT", "MANAGEMENT_REVIEW"
# Exchange V1: a separate permission; viewing history never grants it.
EXCHANGE_PERMISSION, EXCHANGED_EVENT = "INVOICE_EXCHANGE", "EXCHANGED"
RETURN_PERMISSION, RETURNED_EVENT = "INVOICE_RETURN", "RETURNED"
CORRECT_PERMISSION, CORRECTION_EVENTS = "TRANSACTION_CORRECT", ("REVERSED", "SETTLEMENT_CORRECTED")
ZERO = Decimal("0.00")
METHOD_NAMES = {"PHYSICAL_CASH": "نقدي", "CASH": "نقدي", "INSTAPAY": "InstaPay", "MOBILE_WALLET": "محفظة", "BANK_TRANSFER": "تحويل بنكي"}


class _Discard(Exception):
    """Carries a read result out of a transaction that is always rolled back."""


@dataclass(frozen=True)
class LifecycleEvent:
    """One structured timeline entry. Future lifecycle transactions (collection, payout, exchange,
    return, reversal, correction) add rows with their own event_type / amount / linked record."""
    event_id: str
    event_type: str
    occurred_at: object
    actor: str
    amount: Decimal | None = None
    linked_record_id: str | None = None
    status: str = "DONE"


def _decimal(value):
    return None if value in (None, "") else Decimal(str(value))


# Owner 2026-12-29: a replacement piece of an exchange is listed with the source it really came from (F7 = scrap, F5 = manual).
REPLACEMENT_LINE_TYPE = {"OLD_GOLD_STOCK": "SELL_OLD_GOLD", "MANUAL": "SELL_UNIDENTIFIED"}


def _history_lines(raw):
    """The saved lines of one invoice for the history list (old-style layout): the JSON array built by
    the list query. The array order is not guaranteed on MySQL, so the parsed lines are sorted by their
    own `no` (line_number). Missing or malformed content is an empty list — never an error and never a
    fabricated line; a legacy invoice simply shows its header row alone."""
    if not raw:
        return []
    try:
        data = raw if isinstance(raw, list) else json.loads(raw)
    except (TypeError, ValueError):
        return []
    if not isinstance(data, list):
        return []
    lines = []
    for item in data:
        if not isinstance(item, dict):
            continue
        try:
            number_value = int(item.get("no") or 0)
        except (TypeError, ValueError):
            number_value = 0
        lines.append({"line_number": number_value, "line_type": str(item.get("t") or ""),
                      "karat": item.get("k"), "weight": _decimal(item.get("w")),
                      "name": item.get("n"), "making": _decimal(item.get("m")),
                      "factory": item.get("f"), "item_id": None if item.get("i") is None else str(item["i"])})
    lines.sort(key=lambda line: line["line_number"])
    return lines


def transaction_kind(sale_lines, old_gold_lines):
    """What the invoice IS, from its saved lines: SALE (shop-sold lines only), OLD_GOLD_PURCHASE (customer
    old gold only) or MIXED (both). Independent of the settlement direction (a MIXED invoice may pay the
    customer) and of the stored invoice_type."""
    if sale_lines and old_gold_lines:
        return "MIXED"
    if old_gold_lines:
        return "OLD_GOLD_PURCHASE"
    return "SALE"


class InvoiceHistoryService:
    def __init__(self, session, *, transaction_factory=invoice_transaction, invoice_repository=InvoiceRepository,
                 page_size=PAGE_SIZE, print_service=None, lifecycle_repository=None, authorization=None):
        from services.authorization_service import AuthorizationService
        self._authorization = authorization or AuthorizationService(session)
        self._session = session
        self._lifecycle = lifecycle_repository
        self._transaction = transaction_factory
        self._invoices = invoice_repository
        self._page_size = page_size
        self._print_service = print_service

    # ------------------------------------------------------------ access
    def _actor(self, expected_actor, permission=VIEW_PERMISSION):
        actor = self._session.require_authenticated()
        if expected_actor is not None and not self._session.is_current(expected_actor):
            raise PermissionError("انتهت جلسة الدخول.")
        if permission not in actor.permissions:
            raise PermissionError("لا توجد صلاحية لإعادة طباعة الفواتير." if permission == REPRINT_PERMISSION
                                  else "لا توجد صلاحية لعرض سجل الفواتير.")
        return actor

    def _read_verified(self, actor, work, permission=VIEW_PERMISSION):
        """One read transaction: the permission is re-checked against the database first (non-locking)."""
        try:
            with self._transaction() as connection:
                verified = self._authorization.require_permission_read(connection, actor, permission)
                raise _Discard((verified, work(self._invoices(connection))))
        except _Discard as done:
            return done.args[0]

    def _read(self, actor, work, permission=VIEW_PERMISSION):
        return self._read_verified(actor, work, permission)[1]

    # ------------------------------------------------------------ search (one summary query per page)
    def search(self, *, text="", date_from=None, date_to=None, invoice_type=None, settlement_status=None, page=1,
               customer_id=None, item_type=None, karat=None, _expected_actor=None):
        """One page, newest first. date_to is inclusive; returns {items, page, has_more}. `item_type` / `karat`: only the invoices
        that have a saved line of that type and karat (the whole invoice is listed)."""
        actor = self._actor(_expected_actor)
        item_type = (item_type or "").strip() or None
        if item_type is not None and len(item_type) > 150:
            raise ValueError("الصنف غير صحيح.")
        if karat in (None, "", 0, "0"):
            karat = None
        else:
            try:
                karat = int(karat)
            except (TypeError, ValueError):
                raise ValueError("العيار غير صحيح.") from None
            if not 1 <= karat <= 24:
                raise ValueError("العيار غير صحيح.")
        line_filter = {k: v for k, v in (("item_type", item_type), ("karat", karat)) if v is not None}
        customer_filter = {}
        if customer_id is not None:
            from services.customer_service import CustomerService
            customer_filter['customer_id'] = str(CustomerService._customer_id(customer_id))
        for value in (date_from, date_to):
            if value is not None and not isinstance(value, date):
                raise ValueError("تاريخ البحث غير صحيح.")
        if date_from and date_to and date_from > date_to:
            raise ValueError("تاريخ البداية بعد تاريخ النهاية.")
        if invoice_type not in (None,) + INVOICE_TYPES:
            raise ValueError("نوع العملية غير صحيح.")
        if settlement_status not in (None,) + SETTLEMENT_STATUSES:
            raise ValueError("حالة الفاتورة غير صحيحة.")
        page = max(1, int(page))
        rows = self._read(actor, lambda invoices: invoices.search_invoice_history(
            text=text, date_from=date_from,
            date_to_exclusive=None if date_to is None else date_to + timedelta(days=1),
            invoice_type=invoice_type, settlement_status=settlement_status,
            limit=self._page_size + 1, offset=(page - 1) * self._page_size, **customer_filter, **line_filter))
        items = [self._summary(row) for row in rows[:self._page_size]]
        self._attach_corrected_totals(actor, items)
        self._attach_exchanges(actor, items)
        return {"items": items, "page": page, "has_more": len(rows) > self._page_size}

    def filter_options(self, *, _expected_actor=None):
        """{types: [...], karats: [...]} for the type / karat filters of the list (active master data)."""
        actor = self._actor(_expected_actor)
        return self._read(actor, lambda invoices: invoices.history_filter_options())

    def _attach_corrected_totals(self, actor, items):
        """Owner 2026-11-17: a settlement-corrected invoice is listed with its CORRECTED total and moved money (display only; one extra read per page, never fails the list)."""
        ids = [item["invoice_id"] for item in items if not item["is_legacy"]]
        if not ids:
            return
        from repositories.correction_repository import CorrectionRepository
        from services import invoice_amount_rules

        def read(invoices):
            return CorrectionRepository(invoices.connection).invoice_settlement_chains(ids)
        try:
            chains = self._read(actor, read)
        except Exception:
            return
        for item in items:
            try:
                header = invoice_amount_rules.corrected_header(
                    {"net_amount": item["invoice_total"], "net_direction": item["net_direction"]}, chains.get(str(item["invoice_id"])) or [])
                if header is None:
                    continue
                item["invoice_total"], item["net_direction"] = header["net_amount"], header["net_direction"]
                item["money_moved"] = sum((Decimal(str(leg.get("amount") or 0)) for leg in header["legs"]), ZERO)
                item["settlement_corrected"] = True
            except Exception:
                continue

    def _attach_exchanges(self, actor, items):
        """Invoices with an effective exchange carry its date and difference for the list (display only; one extra read per page)."""
        ids = [item["invoice_id"] for item in items if not item["is_legacy"]]
        if not ids:
            return
        from repositories.invoice_lifecycle_repository import InvoiceLifecycleRepository

        def read(invoices):
            repo = (self._lifecycle or InvoiceLifecycleRepository)(invoices.connection)
            return repo.exchange_notes(ids) if hasattr(repo, "exchange_notes") else {}
        try:
            notes = self._read(actor, read)
        except Exception:                           # the list never fails because of a display note
            return
        for item in items:
            item["exchanges"] = [dict(x, signed_amount=_decimal(x["signed_amount"]))
                                 for x in notes.get(str(item["invoice_id"]), [])]
            # The list shows the CURRENT pieces: the exchanged ones leave, their replacements (type, karat, weight) take their place.
            gone = {i for x in item["exchanges"] for i in x["returned"]}
            if item["exchanges"] and item.get("lines") is not None:
                item["lines"] = [l for l in item["lines"] if l.get("item_id") not in gone] + [
                    {"line_number": 10_000, "line_type": REPLACEMENT_LINE_TYPE.get(r.get("method"), "SELL_INVENTORY"), "karat": r["karat"],
                     "weight": _decimal(r["weight"]), "name": r["name"], "making": None, "factory": None, "item_id": r["item_id"],
                     "exchanged": True}
                    for x in item["exchanges"] for r in x["replacements"]]

    @staticmethod
    def _summary(row):
        legacy = row["record_origin"] == "LEGACY"
        received, paid = _decimal(row.get("money_received")) or ZERO, _decimal(row.get("money_paid")) or ZERO
        return {
            "invoice_id": row["invoice_id"], "invoice_number": row["invoice_number"],
            "finalized_at": row.get("finalized_at") or row["invoice_date"],
            "invoice_type": row["invoice_type"], "invoice_status": row["invoice_status"],
            # From the saved lines (computed in the list query), consistent with the detail page.
            "transaction_kind": row.get("transaction_kind")
                                or {"SELL": "SALE", "BUY": "OLD_GOLD_PURCHASE"}.get(row["invoice_type"], "MIXED"),
            "settlement_status": row["settlement_status"], "is_legacy": legacy,
            "customer_name": row.get("customer_name_snapshot"), "salesperson": row.get("employee_name"),
            "invoice_total": row["net_amount"], "net_direction": row["net_direction"],
            # Real money that moved, in the invoice's own direction (IN for a sale, OUT when the shop pays).
            "money_moved": paid if row["net_direction"] == "SHOP_PAYS_CUSTOMER" else received,
            # The saved lines themselves, for the old-style list layout (one group of rows per invoice).
            "lines": _history_lines(row.get("lines_json")),
        }

    # ------------------------------------------------------------ exact invoice-number lookup
    def find_by_number(self, invoice_number, *, _expected_actor=None):
        """The printed invoice barcode is Code128 of the invoice number: resolve it exactly (never an
        inventory lookup, never a partial match). Returns the invoice id or None."""
        actor = self._actor(_expected_actor)
        number = (invoice_number or "").strip()
        if not number:
            return None
        import re
        correction = re.fullmatch(r"(?i)(RV|FC)([0-9]{6})", number)
        if correction:                                     # an exact correction reference opens its invoice
            from repositories.correction_repository import CorrectionRepository
            return self._read(actor, lambda invoices: CorrectionRepository(invoices.connection).invoice_id_for_code(
                int(correction.group(2))) if int(correction.group(2)) else None)
        return self._read(actor, lambda invoices: invoices.get_invoice_id_by_number(number))

    # ------------------------------------------------------------ detail (loaded only when opened)
    def detail(self, invoice_id, *, _expected_actor=None):
        actor = self._actor(_expected_actor)

        def read(invoices):
            invoice = invoices.get_invoice(invoice_id)
            if invoice is None:
                return None
            invoice["payment_accounts"] = invoices.get_payment_accounts(invoice_id)
            invoice = self._after_corrections(invoices, invoice_id, invoice)
            invoice["account_entries"] = invoices.invoice_account_allocation(invoice_id, invoice.get("customer_id"))
            invoice["account_correction"] = self._account_correction(invoices, invoice_id, invoice)
            invoice["exchanges"] = self._exchanges(invoices, invoice_id, invoice.get("events", []))
            from services.correction_rules import reversal_of
            for x in invoice["exchanges"]:            # display only: a reversed exchange no longer replaces anything
                x["reversed"] = bool(reversal_of(invoice, "EXCHANGE", x["lifecycle_id"]))
            invoice["returns"] = self._returns(invoices, invoice_id, invoice.get("events", []))
            invoice["corrections"] = self._corrections(invoices, invoice_id, invoice.get("events", []))
            invoice["post_invoice"] = self._post_invoice(invoices, invoice)
            return invoice
        actor, invoice = self._read_verified(actor, read)        # manager-only details follow database grants
        if invoice is None:
            raise ValueError("الفاتورة غير موجودة.")
        manager = MANAGER_PERMISSION in actor.permissions
        legacy = invoice["record_origin"] == "LEGACY"
        finalized = next((e for e in invoice.get("events", []) if e["event_type"] == "FINALIZED"), None)
        saved = self._details(finalized)

        accounts = {row["payment_id"]: row.get("bank_account_name") for row in invoice["payment_accounts"]}
        payments = [{"payment_id": p["payment_id"], "method_code": p["payment_method_code"],
                     "method_name": p["payment_method_name"], "direction": p["direction"],
                     "amount": _decimal(p["amount"]), "account_name": accounts.get(p["payment_id"]),
                     "occurred_at": p.get("occurred_at")} for p in invoice["payments"]]
        received = sum((p["amount"] for p in payments if p["direction"] == "IN"), ZERO)
        paid = sum((p["amount"] for p in payments if p["direction"] == "OUT"), ZERO)
        entries = invoice["account_entries"]
        account = sum((_decimal(e["amount_delta"]) for e in entries), ZERO) if entries else (
            _decimal(saved.get("L")) if saved.get("L") not in (None, "") else ZERO)
        account += invoice.get("account_correction") or ZERO        # owner 2026-11-17: what the settlement corrections moved on the customer's account

        sale_lines = [self._sale_line(line) for line in invoice["lines"] if line["line_type"] in SALE_LINE_TYPES]
        if legacy and not saved:
            saved = self._legacy_economics(sale_lines)                 # the values the old bill's own stored lines prove (never today's prices)
        self._return_tracking(sale_lines, invoice)
        old_gold_lines = [self._old_gold_line(line) for line in invoice["lines"] if line["line_type"] == "BUY_OLD_GOLD"]
        economics = {
            # The values saved when the invoice was finalized; None = not stored (older / legacy invoice).
            "gold_value": _decimal(saved.get("gold_value_total")),
            "effective_sale": _decimal(saved.get("effective_sale_total")),
            "average_making": _decimal(saved.get("average_making_per_gram")),
            "making_total": _decimal(saved.get("making_total")) if manager else None,
            "making_status": saved.get("making_status"),
        }
        self._apply_settlement_correction(economics, sale_lines, invoice)
        return {
            "invoice_id": invoice["invoice_id"], "invoice_number": invoice["invoice_number"],
            "invoice_type": invoice["invoice_type"], "invoice_status": invoice["invoice_status"],
            "settlement_status": invoice["settlement_status"], "record_origin": invoice["record_origin"],
            "is_legacy": legacy, "legacy_label": LEGACY_LABEL if legacy else "", "read_only": True,
            "finalized_at": invoice.get("finalized_at") or invoice["invoice_date"],
            "salesperson": invoice.get("employee_name"), "finalized_by": invoice.get("finalized_by_name"),
            "customer": {"customer_id": invoice.get("customer_id"),
                         "code": invoice.get("customer_code_snapshot"), "name": invoice.get("customer_name_snapshot"),
                         "mobile": invoice.get("mobile_snapshot"), "place": invoice.get("place_snapshot")},
            "invoice_total": invoice["net_amount"], "net_direction": invoice["net_direction"],
            # Owner 2026-11-17: after a settlement correction the invoice shows the CORRECTED amount; the stored one stays in the archive below.
            "settlement_corrected": "stored_total" in invoice,
            "stored_total": invoice.get("stored_total"),
            "sell_total": invoice.get("sell_total"), "buy_total": invoice.get("buy_total"),
            "sale_lines": sale_lines,
            "old_gold_lines": old_gold_lines,
            # What the invoice IS comes from its saved lines, never from the money direction.
            "transaction_kind": transaction_kind(sale_lines, old_gold_lines),
            "payments": payments, "money_received": received, "money_paid": paid,
            "account_signed": account,                    # + على العميل, − للعميل (this invoice only)
            "economics": economics,
            "price_snapshots": [{"karat": p["karat_value"], "buy": _decimal(p.get("shop_buy_price_per_gram")),
                                 "sell": _decimal(p.get("shop_sell_price_per_gram")),
                                 "source": p.get("source_code_snapshot"),
                                 "provider_timestamp": p.get("provider_timestamp")}
                                for p in invoice.get("price_snapshots", [])],
            "timeline": self._timeline(invoice.get("events", [])),
            # Papers printed at the full sale total (owner 2026-11-12), newest first: who, when, which amount.
            "sale_total_prints": self._sale_total_prints(invoice.get("events", [])),
            # Exchanges of this invoice, shown inside the same detail (no second, repeating page).
            "exchanges": invoice.get("exchanges", []),
            "notes": invoice.get("notes") or "",
            # A purchase of customer old gold only is save-only: it is never offered for (re)printing.
            "can_reprint": (REPRINT_PERMISSION in actor.permissions
                            and transaction_kind(sale_lines, old_gold_lines) != "OLD_GOLD_PURCHASE"),
            # The Exchange action; the service still checks the permission and every rule itself.
            "can_exchange": (EXCHANGE_PERMISSION in actor.permissions and not legacy and not self._reversed_by(invoice)
                             and invoice["invoice_status"] == "FINALIZED"
                             and invoice["invoice_type"] in ("SELL", "MIXED")
                             and self._has_unexchanged_piece(sale_lines, invoice.get("exchanges", []))),
            # Returns of this invoice (finalized ones; the invoice itself stays exactly as finalized).
            "returns": invoice.get("returns", []),
            "can_return": (RETURN_PERMISSION in actor.permissions and not legacy and not self._reversed_by(invoice)
                           and invoice["invoice_status"] == "FINALIZED"
                           and invoice["invoice_type"] in ("SELL", "MIXED") and bool(sale_lines)),
            "can_see_manager_details": manager,
            # Reversal / Correction V1: the invoice above stays as finalized; corrections are listed apart.
            "corrections": invoice.get("corrections", []),
            "reversed_by": self._reversed_by(invoice),
            "can_correct": CORRECT_PERMISSION in actor.permissions and not legacy
                           and invoice["invoice_status"] == "FINALIZED",
            # Owner 2026-10-30: a wrong seller name can be corrected (also on an imported invoice); the seller service re-checks the right and the state.
            "can_change_seller": CORRECT_PERMISSION in actor.permissions and invoice["invoice_status"] == "FINALIZED" and not self._reversed_by(invoice),
            # Owner 2026-11-25: a wrong customer can be changed on a finalized, not reversed invoice (the customer service re-checks the right, the state and the dependents).
            "can_change_customer": CORRECT_PERMISSION in actor.permissions and invoice["invoice_status"] == "FINALIZED" and not self._reversed_by(invoice),
            # REQ-BILL-12: what happened AFTER the invoice; the snapshot above is never rewritten.
            "post_invoice": invoice.get("post_invoice"),
        }

    @staticmethod
    def _account_correction(invoices, invoice_id, invoice):
        """The customer-account change the invoice's settlement corrections posted (0 for none, a legacy invoice or a failing read: display only)."""
        connection = getattr(invoices, "connection", None)
        if connection is None or invoice.get("record_origin") == "LEGACY" or invoice.get("customer_id") in (None, ""):
            return ZERO
        try:
            from repositories.correction_repository import CorrectionRepository
            return _decimal(CorrectionRepository(connection).settlement_account_delta(invoice_id)) or ZERO
        except Exception:
            return ZERO

    @staticmethod
    def _after_corrections(invoices, invoice_id, invoice):
        """Owner 2026-11-17: the invoice shows its LATEST settlement (corrected total, direction and real money legs); the stored header total stays available as `stored_total`.
        Display only: nothing is written and a failure keeps the stored content."""
        from services.invoice_print_service import InvoicePrintService
        changed = InvoicePrintService._after_corrections(invoices, invoice_id, invoice)
        if changed is invoice:
            return invoice
        names = {p["payment_method_code"]: p.get("payment_method_name") for p in invoice.get("payments", [])}
        for p in changed["payments"]:
            p["payment_method_name"] = p.get("payment_method_name") or names.get(p["payment_method_code"]) or METHOD_NAMES.get(p["payment_method_code"], p["payment_method_code"])
        changed["stored_total"], changed["stored_direction"] = invoice["net_amount"], invoice["net_direction"]
        return changed

    @staticmethod
    def _apply_settlement_correction(economics, sale_lines, invoice):
        """Owner 2026-11-21: after a settlement correction (FC) that changed a SALE invoice's amount the making follows it. The delta (corrected total - stored total) goes to the sale lines
        by weight, as making (the gold value is fixed by grams and price), exactly as the home page and the reports do (services/invoice_amount_rules.py); the effective sale, the making
        total and the AVERAGE making per gram are recomputed from the corrected lines (pieces of 1 g and more only, like the figure saved at finalization). Display only: nothing is
        written. A money-out (scrap purchase) correction or a turned-around direction changes nothing here."""
        if ("stored_total" not in invoice or not sale_lines or invoice.get("net_direction") != "CUSTOMER_PAYS_SHOP"
                or invoice.get("stored_direction") != invoice.get("net_direction")):
            return
        try:
            delta = _decimal(invoice.get("net_amount")) - _decimal(invoice.get("stored_total"))
        except Exception:
            return
        if not delta:
            return
        from services import invoice_amount_rules, setting_rules
        shares = invoice_amount_rules.line_shares(
            {"x": {"direction": "IN", "delta": delta}},
            [{"line_id": l["line_id"], "invoice_id": "x", "line_type": l["line_type"], "weight_grams": l["weight"]} for l in sale_lines])
        for line in sale_lines:
            share = shares.get(str(line["line_id"]), ZERO)
            if line["making_total"] is not None:
                line["making_total"] = line["making_total"] + share
            if line["line_total"] is not None:
                line["line_total"] = line["line_total"] + share
        for key in ("effective_sale", "making_total"):
            if economics.get(key) is not None:
                economics[key] = economics[key] + delta
        if economics.get("average_making") is not None:
            regular = [l for l in sale_lines if not setting_rules.is_small_piece(l["weight"])]
            weight = sum((l["weight"] for l in regular), ZERO)
            if weight > 0 and all(l["making_total"] is not None for l in regular):
                economics["average_making"] = (sum((l["making_total"] for l in regular), ZERO) / weight).quantize(Decimal("0.01"))

    @staticmethod
    def _post_invoice(invoices, invoice):
        """The original deferred part (L), the customer's LATER ledger movements (e.g. CS settlements) and
        the current balance. CS settlements belong to the customer's overall balance, not to this invoice:
        nothing here attributes them to the invoice (no allocation is invented)."""
        entries = invoice.get("account_entries") or []
        customer_id = invoice.get("customer_id")
        if not entries or customer_id in (None, "") or not hasattr(invoices, "customer_movements_after"):
            return None
        original = sum((_decimal(e["amount_delta"]) for e in entries), ZERO)
        if original == 0:
            return None
        last = max(int(e["transaction_id"]) for e in entries)
        movements = invoices.customer_movements_after(customer_id, last)
        balance = _decimal(invoices.customer_balance(customer_id))
        return {"original_account": original, "current_balance": balance,
                "movements": [{"transaction_id": m["transaction_id"], "occurred_at": m.get("occurred_at"),
                               "amount": _decimal(m["amount_delta"]), "type_code": m.get("type_code"),
                               "type_name": m.get("type_name"), "reference": m.get("reference_code") or "",
                               "actor": m.get("actor") or "",
                               "legs": [{"method_code": leg.split(":")[0], "amount": _decimal(leg.split(":")[1])}
                                        for leg in (m.get("settlement_legs") or "").split("|") if ":" in leg]}
                              for m in movements]}

    @staticmethod
    def _reversed_by(invoice):
        from services.correction_rules import reversal_of
        return reversal_of(invoice)

    def _corrections(self, invoices, invoice_id, events):
        """Only read when a correction exists (a REVERSED / SETTLEMENT_CORRECTED event)."""
        if not any(e["event_type"] in CORRECTION_EVENTS for e in events):
            return []
        from repositories.correction_repository import CorrectionRepository
        from services.correction_rules import correction_code
        rows = []
        for c in CorrectionRepository(invoices.connection).corrections_for_invoice(invoice_id):
            rows.append({"code": correction_code(c["correction_type"], c["correction_id"]),
                         "correction_type": c["correction_type"], "source_type": c["source_type"],
                         "source_reference": c["source_reference"], "reason": c["reason"],
                         "occurred_at": c["occurred_at"], "actor": c.get("performed_by_name") or "",
                         "chain_sequence": c.get("chain_sequence"), "direction": c.get("money_direction"),
                         "before": c.get("before_json") or {}, "after": c.get("after_json") or {},
                         "effects": c.get("effects_json") or {},
                         "posted": [{"kind": p["leg_kind"], "amount": _decimal(p["amount"]),
                                     "ledger": "BANK" if p.get("bank_movement_id") else "CASH" if p.get("cash_movement_id")
                                     else "ACCOUNT", "account_name": p.get("bank_account_name")} for p in c["posted"]]})
        return rows


    @staticmethod
    def _has_unexchanged_piece(sale_lines, exchanges):
        """Display only: a stock piece of this invoice that no ACTIVE exchange has taken back yet, or an identified
        replacement piece of an active exchange that can still be exchanged again (migration 115, at most 3 times).
        A reversed exchange gives its pieces back and counts for nothing."""
        from services.exchange_service import MAX_EXCHANGES_PER_PIECE
        active = [x for x in exchanges if not x.get("reversed")]
        returned = {str(p["inventory_item_id"]) for x in active for p in x["returned"]}
        if any(line["kind"] == "INVENTORY" and line.get("inventory_item_id") not in (None, "")
               and str(line["inventory_item_id"]) not in returned for line in sale_lines):
            return True
        return any(p.get("inventory_item_id") not in (None, "") and str(p["inventory_item_id"]) not in returned
                   and int(p.get("exchange_depth") or 0) < MAX_EXCHANGES_PER_PIECE
                   for x in active for p in x.get("replacements", []))

    def _exchanges(self, invoices, invoice_id, events):
        """Only read when the invoice was exchanged (an EXCHANGED event exists): one lifecycle read each."""
        if not any(e["event_type"] == EXCHANGED_EVENT for e in events):
            return []
        from repositories.invoice_lifecycle_repository import InvoiceLifecycleRepository
        from services.exchange_service import exchange_summary
        lifecycle = (self._lifecycle or InvoiceLifecycleRepository)(invoices.connection)
        return [exchange_summary(lifecycle.get_transaction(row["lifecycle_id"]))
                for row in lifecycle.for_invoice(invoice_id)]

    def _returns(self, invoices, invoice_id, events):
        """Only read when the invoice has a finalized Return (a RETURNED event): one query set each."""
        if not any(e["event_type"] == RETURNED_EVENT for e in events):
            return []
        from repositories.invoice_return_repository import InvoiceReturnRepository
        from services.return_service import return_summary
        from services.correction_rules import reversal_of
        rows = []
        for row in InvoiceReturnRepository(invoices.connection).for_invoice(invoice_id):
            if row["return_status"] != "FINALIZED":
                continue
            summary = return_summary(row)
            summary["reversed_by"] = reversal_of({"events": events}, "RETURN", row["return_id"])
            summary["tracking_lines"] = row["lines"]
            rows.append(summary)
        return rows

    @staticmethod
    def _return_tracking(sale_lines, invoice):
        """Read-side cumulative facts; original snapshots and all posting rules stay unchanged.

        Refund allocation is for display only: distribute the stored final total by stored
        line bases in line order. Historical remainder uses historical bases, not rounded money.
        CURRENT_BUY consumption follows the existing proportional historical-basis convention.
        """
        from services.correction_rules import reversal_of
        from services.return_valuation import allocate_by_weight, share
        tracked = {}
        for r in invoice.get("returns", []):
            if (r.get("reversed_by") or reversal_of(invoice, "RETURN", r["return_id"])
                    or r.get("status") != "FINALIZED"):
                continue
            lines = r.get("tracking_lines", [])
            bases = [(str(l["line_id"]), _decimal(l.get("historical_line_value"))
                      if l.get("valuation_mode") == "HISTORICAL" else
                      _decimal(l["gold_amount"]) + _decimal(l["making_refund"])) for l in lines]
            refunds = (allocate_by_weight(_decimal(r["total_amount"]), bases)
                       if bases and all(b is not None and b >= 0 for _, b in bases)
                       and sum((b for _, b in bases), ZERO) > 0 else {})
            for l in lines:
                if l.get("reversed_by_correction_id") or not l.get("source_invoice_line_id"):
                    continue
                tracked.setdefault(str(l["source_invoice_line_id"]), []).append(
                    (l, refunds.get(str(l["line_id"]))))
        exchanged = {str(p["inventory_item_id"]) for x in invoice.get("exchanges", [])
                     if not reversal_of(invoice, "EXCHANGE", x["lifecycle_id"])
                     for p in x["returned"]}
        invoice_reversed = bool(reversal_of(invoice))
        for line in sale_lines:
            if line["kind"] not in ("INVENTORY", "OLD_GOLD_STOCK"):
                continue
            entries = tracked.get(str(line["line_id"]), [])
            returned = sum((_decimal(l["weight_grams"]) for l, _ in entries), ZERO)
            refunds = [amount for _, amount in entries]
            refund = None if any(v is None for v in refunds) else sum(refunds, ZERO)
            is_exchanged = str(line.get("inventory_item_id")) in exchanged
            remaining = ZERO if is_exchanged or invoice_reversed else max(ZERO, line["weight"] - returned)
            bases = []
            for l, _ in entries:
                historical = _decimal(l.get("historical_line_value"))
                bases.append(historical if historical is not None else
                             share(line["line_total"], l["weight_grams"], line["weight"])
                             if line["line_total"] is not None else None)
            remaining_value = (ZERO if remaining == 0 else None if line["line_total"] is None
                               or any(v is None for v in bases) else
                               max(ZERO, line["line_total"] - sum(bases, ZERO)))
            line["return_tracking"] = {"returned_weight": returned, "refund": refund,
                                       "remaining_weight": remaining, "remaining_value": remaining_value,
                                       "exchanged": is_exchanged, "invoice_reversed": invoice_reversed}

    @staticmethod
    def _details(event):
        if not event:
            return {}
        value = event.get("details_json")
        if isinstance(value, str):
            try:
                return json.loads(value) or {}
            except ValueError:
                return {}
        return value or {}

    @staticmethod
    def _legacy_economics(sale_lines):
        """Gold value / making of a legacy bill from its stored lines: a figure is given only when EVERY sold line carries it; the average making is the making over the sold grams."""
        pieces = list(sale_lines)
        if not pieces:
            return {}
        out = {}
        if all(line["gold_value"] is not None for line in pieces):
            out["gold_value_total"] = str(sum((line["gold_value"] for line in pieces), ZERO))
        if all(line["making_total"] is not None for line in pieces):
            making, grams = sum((line["making_total"] for line in pieces), ZERO), sum((line["weight"] for line in pieces), ZERO)
            out["making_total"] = str(making)
            if grams > 0:
                out["average_making_per_gram"] = str((making / grams).quantize(Decimal("0.01")))
            if all(line["line_total"] is not None for line in pieces):
                out["effective_sale_total"] = str(sum((line["line_total"] for line in pieces), ZERO))
        return out

    @staticmethod
    def _sale_line(line):
        """Everything a future exchange / return needs, straight from the line's own snapshots."""
        kind = {"SELL_INVENTORY": "INVENTORY", "SELL_UNIDENTIFIED": "MANUAL",
                "SELL_OLD_GOLD": "OLD_GOLD_STOCK", "SELL_RAFAYEA": "CLASP_STOCK"}[line["line_type"]]
        weight, price = _decimal(line["weight_grams"]), _decimal(line.get("gold_price_per_gram"))
        return {"line_id": line["line_id"], "line_number": line.get("line_number"), "line_type": line["line_type"],
                "kind": kind, "identification_method": line.get("identification_method"),
                "inventory_item_id": line.get("inventory_item_id"), "barcode": line.get("barcode_snapshot"),
                "item_name": line.get("item_name_snapshot"), "category": line.get("category_snapshot"),
                "factory": line.get("factory_snapshot"), "karat": line["karat_value"], "weight": weight,
                "quantity": line.get("quantity") or 1, "size": line.get("size_snapshot"),
                "notes": line.get("notes") or "", "gold_price": price,
                "gold_value": None if price is None else (weight * price).quantize(Decimal("0.01")),
                "making_total": _decimal(line.get("making_total")), "line_total": _decimal(line.get("line_total"))}

    @staticmethod
    def _old_gold_line(line):
        return {"line_id": line["line_id"], "karat": line["karat_value"], "weight": _decimal(line["weight_grams"]),
                "gold_price": _decimal(line.get("gold_price_per_gram")), "gross": _decimal(line.get("gross_total")),
                "discount_type": line.get("discount_type"), "discount_value": _decimal(line.get("discount_value")),
                "discount_amount": _decimal(line.get("discount_amount")),
                "line_total": _decimal(line.get("line_total")), "notes": line.get("notes") or ""}

    @classmethod
    def _timeline(cls, events):
        """The stored invoice_events, oldest first (deterministic: time, then id). An EXCHANGED event
        carries the exchange's signed difference and links to its lifecycle transaction."""
        ordered = sorted(events, key=lambda e: (e["occurred_at"], int(e["event_id"])))
        timeline = []
        for e in ordered:
            linked = None if e.get("related_invoice_id") is None else str(e["related_invoice_id"])
            amount = None
            if e["event_type"] == EXCHANGED_EVENT:
                saved = cls._details(e)
                amount = _decimal(saved.get("signed_amount"))
                linked = None if saved.get("lifecycle_id") in (None, "") else str(saved["lifecycle_id"])
            elif e["event_type"] in CORRECTION_EVENTS:
                saved = cls._details(e)
                linked = None if saved.get("correction_id") in (None, "") else str(saved["correction_id"])
            elif e["event_type"] == RETURNED_EVENT:
                saved = cls._details(e)                   # money the shop paid back: negative for the shop
                amount = None if saved.get("total_amount") in (None, "") else -_decimal(saved["total_amount"])
                linked = None if saved.get("return_id") in (None, "") else str(saved["return_id"])
            timeline.append(LifecycleEvent(event_id=str(e["event_id"]), event_type=e["event_type"],
                                           occurred_at=e["occurred_at"], actor=e.get("performed_by_name") or "",
                                           amount=amount, linked_record_id=linked))
        return timeline

    @classmethod
    def _sale_total_prints(cls, events):
        prints = [{"occurred_at": e["occurred_at"], "actor": e.get("performed_by_name") or "",
                   "total": _decimal(cls._details(e).get("printed_total"))}
                  for e in events or []
                  if e["event_type"] in ("PRINTED", "REPRINTED") and cls._details(e).get("print_mode") == "SALE_TOTAL"]
        return sorted(prints, key=lambda p: p["occurred_at"], reverse=True)

    # ------------------------------------------------------------ PDF for the customer (read-only)
    def share_pdf(self, invoice_id, *, sale_total=False, _expected_actor=None):
        """The finalized invoice as a PDF on the shop's letterhead, to send to the customer. Reads only, same right as a reprint."""
        actor = self._actor(_expected_actor, REPRINT_PERMISSION)
        self._read(actor, lambda invoices: None, REPRINT_PERMISSION)
        service = self._print_service
        if service is None:
            from services.invoice_print_service import InvoicePrintService
            service = self._print_service = InvoicePrintService(self._session)
        return service.share_pdf(invoice_id, sale_total=sale_total, _expected_actor=_expected_actor)

    # ------------------------------------------------------------ reprint (read-only)
    def reprint(self, invoice_id, *, sale_total=False, _expected_actor=None):
        """The ORIGINAL finalized invoice through the frozen print service: no number, no payment,
        no ledger, no inventory, no timestamp change — a printer failure changes nothing either."""
        actor = self._actor(_expected_actor, REPRINT_PERMISSION)
        self._read(actor, lambda invoices: None, REPRINT_PERMISSION)     # current database grant, no lock
        service = self._print_service
        if service is None:
            from services.invoice_print_service import InvoicePrintService
            service = self._print_service = InvoicePrintService(self._session)
        if sale_total:                       # a MIXED invoice at its full sale total, only when the customer asks (owner 2026-11-12)
            return service.print_invoice(invoice_id, sale_total=True, reprint=True, _expected_actor=_expected_actor)
        return service.print_invoice(invoice_id, _expected_actor=_expected_actor)
