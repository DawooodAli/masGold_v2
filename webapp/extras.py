"""The other cards of the iPad app: today's figures, a customer's statement, a stock piece lookup, the open manager reviews (all READ ONLY), a CSV download, and the transfers card (the second
write of the app, after the Dead Cash write-off).

The old (paper ledger) balance of a customer is the third write: it puts a balance on the customer's account only (no cash, bank or wallet), OWNER only, with the current password.

Transfers move real money between BANK / wallet accounts and to / from the owner's private account through the existing `FinancialAccountService.transfer` / `private_transfer`: the user's CURRENT
password is re-verified first (the shared `AuthenticationService`, its failure cooldown), FINANCIAL_ACCOUNT_OPERATE (and PRIVATE_ACCOUNT_MANAGE for the private account) is rechecked by the service in its
transaction, only active bank / wallet accounts that the service itself listed are accepted (never the main safe), and the client request key makes a retry idempotent."""
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
import copy
import logging
import re
import threading
from pathlib import Path
import time
import shutil
import tempfile

from app.formatting import money
from app.viewmodels.customer_account_viewmodel import CustomerAccountViewModel, balance_text
from app.viewmodels.inventory_viewmodel import STATUS_TEXT
from app.viewmodels.reports_viewmodel import _cell
from services.audit_view_service import AuditViewService
from services.authentication_service import AuthenticationError
from services.correction_service import CorrectionError
from services.customer_account_service import CustomerAccountService
from services.financial_account_service import FinancialAccountService
from services.gold_position_service import GoldPositionService
from services.gold_price_service import GoldPriceService
from services.inventory_service import InventoryService
from services.invoice_service import PaymentInput
from services.management_review_service import InspectionError, ManagementReviewService
from services import morning_brief_service as brief_service
from services.morning_brief_service import MorningBriefService
from services import report_labels
from services.report_service import ReportService
from webapp import stocktake_link
from webapp.errors import ApiError

logger = logging.getLogger("webapp")
MAX_TEXT = 100
SALES_CARDS = (report_labels.SALES_VALUE, report_labels.OLD_GOLD_VALUE, report_labels.RETURN_VALUE, report_labels.COLLECTED)
SCRAP_KARATS = (18, 21, 22, 24)
SIMPLE_REVIEWS = ("MAKING_PRICE", "CASH_SETTLEMENT", "OLD_GOLD_DISCOUNT", "MANUAL_PRICE", "PRICE_CHANGE")                 # the reviews a manager closes with «تمت المراجعة»
REVIEW_TITLES = (("MAKING_PRICE", "مراجعة سعر ومصنعية"), ("CASH_SETTLEMENT", "تسوية فرق نقدي"), ("OLD_GOLD_DISCOUNT", "خصم كسر"), ("MANUAL_PRICE", "سعر ذهب يدوي"), ("PRICE_CHANGE", "تغيير سعر ذهب"),
                 ("INVENTORY_MATCH", "قطع يدوية تحتاج مطابقة بالمخزون"), ("INSPECTION", "فحص بضاعة مرتجعة"), ("RETURN_APPROVAL", "موافقات مرتجع بعد 72 ساعة"))


_MONEY_WITH_PIASTERS = re.compile(r"^(-?)([\d,]+)\.(\d+) ج$")


def _whole_pounds(text):
    """Home-card money is shown in whole pounds (no piasters): '1,234.56 ج' -> '1,235 ج'. A sub-pound residue (under one pound) returns None (the line is left out); anything that is not a plain EGP amount is returned unchanged. The reports keep their exact figures."""
    match = _MONEY_WITH_PIASTERS.match(text.strip())
    if not match:
        return text
    sign, whole, frac = match.groups()
    exact = Decimal(whole.replace(",", "") + "." + frac)
    if exact < 1:                                                                                  # under one pound is rounding dust, not a balance
        return None
    return f"{sign}{exact.quantize(Decimal('1'), rounding=ROUND_HALF_UP):,} ج"


class _DegradedBrief(Exception):
    def __init__(self, payload):
        super().__init__('degraded brief')
        self.payload = payload


class Extras:
    # The three home endpoints (`today`, `tiles`, `attention`) are fired at the same moment and ran the same reports again and again (customers twice, the treasury four times, the accounts twice,
    # about 400 statements on a small database), and `attention` repeats every minute. Every report they use is now computed ONCE per user and kept for a short time: figures that are looked at
    # as "now" (today's sales, the treasury of today, the balances) 30 s, the heavy aggregates 120 s; the ↻ button on the page (`?fresh=1`) drops all of it. Never shared between users.
    SHORT_TTL = 30
    LONG_TTL = 120

    def __init__(self, api):
        self._api = api
        self._home_cache, self._home_locks, self._home_guard = {}, {}, threading.Lock()

    def _home(self, token, name, compute, ttl):
        """compute() once per (user, name) inside `ttl` seconds; concurrent callers wait for the first one. An error is never kept."""
        key = (token, name)
        with self._home_guard:
            lock = self._home_locks.setdefault(key, threading.Lock())
        with lock:
            hit = self._home_cache.get(key)
            if hit and time.monotonic() - hit[0] < ttl:
                return copy.deepcopy(hit[1])
            value = compute()
            now = time.monotonic()
            with self._home_guard:
                self._home_cache[key] = (now, value)
                for old in [k for k, v in self._home_cache.items() if now - v[0] > self.LONG_TTL * 10]:         # a closed session's leftovers
                    self._home_cache.pop(old, None)
                    self._home_locks.pop(old, None)
            return copy.deepcopy(value)

    def _home_report(self, token, key, params, ttl):
        return self._home(token, ("report", key, tuple(sorted(params.items()))), lambda: self._api.report(token, key, params), ttl)

    def forget(self, token):
        """The ↻ button: the next home read of this user is computed again."""
        with self._home_guard:
            for key in [k for k in self._home_cache if k[0] == token]:
                self._home_cache.pop(key, None)
        self._kpi_cache.pop(token, None)

    # ------------------------------------------------------------------ today's figures (each part is left out when the user may not see it)
    def today(self, token):
        entry = self._api._entry(token)
        session, actor = entry.session, entry.session.current_actor()
        today = self._api._today().isoformat()
        cards, prices = [], []
        try:
            sales = self._home_report(token, "sales", {"from": today, "to": today}, self.SHORT_TTL)
            by_label = {t["label"]: t for t in sales["totals"]}
            for label in SALES_CARDS:
                if label in by_label:
                    cards.append({"label": label + " اليوم", "value": by_label[label]["value"], "note": "", "tone": "receivable" if label == report_labels.SALES_VALUE else ""})
        except ApiError:
            pass
        try:
            flow = self._home_report(token, "cashflow", {"from": today, "to": today}, self.SHORT_TTL)
            by_flow = {t["label"]: t for t in flow["totals"]}
            for label, tone in ((report_labels.RECORDED_EXPENSE, "payable"), (report_labels.RECORDED_INCOME, "receivable")):
                if label in by_flow:
                    cards.append({"label": label.replace("مسجلة", "اليوم"), "value": by_flow[label]["value"], "note": "", "tone": tone})
        except ApiError:
            pass
        except Exception:
            logger.exception("today: cashflow cards failed")
        try:
            accounts = self._home(token, ("accounts",), lambda: FinancialAccountService(session).accounts(_expected_actor=actor), self.SHORT_TTL)["accounts"]
            for ledger, label in (("CASH", "رصيد الخزنة"), ("BANK", "رصيد البنوك والمحافظ")):
                rows = [a for a in accounts if a["ledger"] == ledger and a["is_active"]]
                if rows:
                    cards.append({"label": label, "value": _cell("money", sum((Decimal(a["balance"]) for a in rows), Decimal("0"))), "note": f"{len(rows)} حساب", "tone": ""})
        except PermissionError:
            pass
        except Exception:
            logger.exception("today: balances failed")
        stock_cards = []
        try:
            position = GoldPositionService(session).position(_expected_actor=actor)
            summary = position["summary"]
            stock_cards.append({"label": "الذهب في المحل (مكافئ 21)", "value": f"{Decimal(str(summary['total_eq21'])):,.3f} جرام", "note": "مخزون وكسر وعهدة ومسوقجية", "tone": "gold"})
            by_karat = {int(r["karat"]): r for r in position.get("shop", {}).get("scrap", [])}
            for karat in SCRAP_KARATS:
                row = by_karat.get(karat)
                grams = Decimal(str(row["physical"])) if row else Decimal("0")
                cards.append({"label": f"كسر عيار {karat}", "value": f"{grams:,.3f} جرام", "note": "", "tone": "gold"})
        except PermissionError:
            pass
        except Exception:
            logger.exception("today: gold position failed")
        status = ""
        try:
            snapshot = GoldPriceService(session).snapshot()
            status = snapshot.get("status", "")
            for p in snapshot.get("prices", []):
                if str(p["karat"]) in ("18", "21", "24"):
                    prices.append({"karat": str(p["karat"]), "buy": f"{Decimal(p['shop_buy_price_per_gram']):,.0f}", "sell": f"{Decimal(p['shop_sell_price_per_gram']):,.0f}",
                                   "buyRaw": str(Decimal(p['shop_buy_price_per_gram'])), "sellRaw": str(Decimal(p['shop_sell_price_per_gram']))})
        except Exception:
            logger.exception("today: prices failed")
        return {"date": today, "cards": cards, "stockCards": stock_cards, "prices": prices, "priceStatus": status}

    # ------------------------------------------------------------------ live figures on the module cards of the home page (owner request 2026-11-04), read only
    def _confirm_password(self, actor, password):
        """The user's CURRENT password, re-verified through the ONE shared authentication service (so its failure cooldown spans every write); a refusal is a plain 400."""
        try:
            self._api._authentication.verify_user_password(int(actor.user_id), password if isinstance(password, str) else "")
        except AuthenticationError:
            raise ApiError(400, "كلمة المرور غير صحيحة أو انتظر قليلاً ثم أعد المحاولة.") from None

    def tiles(self, token):
        """{module key: {lines: [{label, value, tone}], badge, spark: [0..1 ratios of the last 7 days]}} built from the existing reports and services, every part inside its own try: a part the
        user may not see, or one that fails, is simply left out (never a zero). The card keeps working without any of it."""
        entry = self._api._entry(token)
        session, actor = entry.session, entry.session.current_actor()
        today = self._api._today()
        out = {}

        def run(key, params):
            try:
                return self._home_report(token, key, params, self.SHORT_TTL if key == "treasury" else self.LONG_TTL)
            except ApiError:
                return None
            except Exception:
                logger.exception("tiles: %s failed", key)
                return None

        def pick(report, *prefixes):
            found = []
            for prefix in prefixes:
                row = next((t for t in (report or {}).get("totals", []) if str(t["label"]).startswith(prefix)), None)
                if row:
                    found.append(row)
            return found

        def line(row, label=None, tone=None):
            note = str(row.get("note") or "")
            value = _whole_pounds(str(row["value"]))
            if value is None:                                                                      # a sub-pound residue (rounding dust): not a figure worth a line
                return None
            return {"label": label or row["label"], "value": value + (" • " + note if note and len(note) < 18 else ""), "tone": tone if tone is not None else row.get("tone") or ""}

        def put(key, **parts):
            slot = out.setdefault(key, {"lines": [], "badge": "", "spark": []})
            for name, value in parts.items():
                if value:
                    slot[name] = (slot[name] + value) if name == "lines" else value

        # customers
        report = run("customers", {})
        rows = pick(report, report_labels.CUSTOMERS_OWE_US, report_labels.CUSTOMERS_WE_OWE)
        put("customers", lines=[x for x in (line(r) for r in rows) if x])
        # treasury: what moved today (the balances, the bank accounts and the 7-day line are not repeated on the cards: the figures box of the home page has the balances)
        try:
            flow = self.cashflow(token)
            put("treasury", lines=[{"label": "الداخل للخزنة اليوم", "value": flow["totalIn"], "tone": "receivable"}, {"label": "الخارج من الخزنة اليوم", "value": flow["totalOut"], "tone": "payable"}])
        except ApiError:
            pass
        fx = self.currency(token)
        if fx["enabled"] and fx["rows"]:
            put("markets", lines=[{"label": r["name"], "value": r["price"] + " ج", "tone": ""} for r in fx["rows"][:3]])
        # (the open manager reviews are counted once, in «الأهم دلوقتي» at the top of the home page: no badge or line on the card)
        # suppliers
        report = run("suppliers", {})
        put("suppliers", lines=[x for x in (line(t) for t in (report or {}).get("totals", [])[:4]) if x])
        return {"tiles": out}

    # ------------------------------------------------------------------ money in / out of the bank and wallet accounts over TODAY (owner request 2026-11-04), read only
    def bankflow(self, token):
        return self._flow(token, "بنكي", "BANK")

    def cashflow(self, token):
        """The same for the cash accounts (the main safe): money IN and OUT of today."""
        return self._flow(token, "نقدي", "CASH")

    def _flow(self, token, prefix, ledger):
        """Per active bank / wallet account the money IN and OUT of today (internal transfers apart, as in the treasury report) and the totals; the numbers are the treasury report's own account rows
        (`ReportService.run('treasury')`, the CURRENT BANK_VIEW right rechecked there), so they equal that report exactly."""
        entry = self._api._entry(token)
        today = self._api._today().isoformat()
        try:
            built = self._home(token, ("treasury-raw", today), lambda: entry.service.run("treasury", {"from": today, "to": today}, _expected_actor=entry.session.current_actor()), self.SHORT_TTL)
        except PermissionError as exc:
            raise ApiError(403, str(exc) or "ليس لديك صلاحية عرض الحركة.") from None
        except Exception:
            logger.exception("%s flow failed", ledger)
            raise ApiError(500, "تعذر تحميل الحركة؛ أعد المحاولة.") from None
        rows = next((t["rows"] for t in built["tables"] if t["key"] == "accounts"), [])
        banks = [r for r in rows if str(r["account"]).startswith(prefix)]
        zero = Decimal("0")
        accounts = [{"name": str(r["account"]).split(":", 1)[-1].strip(), "in": _cell("money", r["in"]), "out": _cell("money", r["out"]),
                     "transferIn": _cell("money", r["t_in"]), "transferOut": _cell("money", r["t_out"]), "closing": _cell("money", r["closing"])} for r in banks]
        return {"date": today, "accounts": accounts, "totalIn": _cell("money", sum((Decimal(str(r["in"])) for r in banks), zero)),
                "totalOut": _cell("money", sum((Decimal(str(r["out"])) for r in banks), zero)),
                "transferIn": _cell("money", sum((Decimal(str(r["t_in"])) for r in banks), zero)), "transferOut": _cell("money", sum((Decimal(str(r["t_out"])) for r in banks), zero))}

    # ------------------------------------------------------------------ currency rates (the program's shared cached GoldTimo /rates read), display only
    def currency(self, token):
        """{enabled, available, rows: [{code, name, price}], updated, error}: the same cached snapshot as the desktop home page (it follows the Settings choice of currencies and refresh); nothing is
        stored or posted and a provider failure only changes `error`."""
        self._api._entry(token)
        try:
            from services import currency_rates
            data = currency_rates.shared().snapshot()
        except Exception:
            logger.exception("currency failed")
            return {"enabled": True, "available": False, "rows": [], "updated": "", "error": "تعذر قراءة أسعار العملات."}
        return {"enabled": bool(data.get("enabled")), "available": bool(data.get("available")), "updated": str(data.get("updated") or ""), "error": str(data.get("error") or ""),
                "rows": [{"code": str(r["code"]), "name": str(r["name"]), "price": f"{Decimal(r['price']):,.2f}"} for r in data.get("rows") or []]}

    # ------------------------------------------------------------------ readings of the gold / dollar / euro charts (the same text as the desktop home page), read only
    def readings(self, token):
        entry = self._api._entry(token)
        actor = entry.session.current_actor()
        try:
            from services import fx_history
            from services.dashboard_service import DashboardService
            snapshot = DashboardService(entry.session, fx_history=lambda: {c: fx_history.shared().series(c) for c in fx_history.CODES}).today(_expected_actor=actor)
        except PermissionError as exc:
            raise ApiError(403, str(exc)) from None
        except Exception:
            logger.exception("readings failed")
            return {"gold": {"available": False, "text": "تعذرت قراءة الأسعار الآن.", "tone": "muted"}, "usd": {"available": False, "text": ""}, "eur": {"available": False, "text": ""}}
        return snapshot.get("readings") or {}

    # ------------------------------------------------------------------ إقفال اليوم (day close): the expected cash, every balance and the unfinished invoices; saving only records the count (no money moves)
    def dayclose(self, token):
        entry = self._api._entry(token)
        actor = entry.session.current_actor()
        if "DAY_CLOSE" not in actor.permissions:
            raise ApiError(403, "ليس لديك صلاحية إقفال اليوم.")
        from services.day_close_service import DayCloseError, DayCloseService
        try:
            data = DayCloseService(entry.session).overview(_expected_actor=actor)
        except DayCloseError as exc:
            raise ApiError(409, str(exc)) from None
        except PermissionError as exc:
            raise ApiError(403, str(exc)) from None
        except Exception:
            logger.exception("day close overview failed")
            raise ApiError(500, "تعذرت قراءة بيانات الإقفال.") from None
        fmt = lambda v: f"{Decimal(str(v)):,.2f}"
        return {"date": data["date"], "expected": data["expected"], "expectedText": fmt(data["expected"]),
                "cash": [{"name": a["name"], "balance": fmt(a["balance"])} for a in data["cash"]],
                "bank": [{"name": a["name"], "balance": fmt(a["balance"])} for a in data["bank"]],
                "drafts": len(data["drafts"]) if isinstance(data["drafts"], (list, tuple)) else int(data["drafts"] or 0),
                "recent": [{"date": r["date"], "expected": fmt(r["expected"]), "counted": fmt(r["counted"]), "difference": fmt(r["difference"]), "reason": r["reason"], "user": r["user"]}
                           for r in data["recent"][:5]]}

    def dayclose_save(self, token, body):
        """Record the day close from the iPad: the current password is re-verified, the right is rechecked by the service in its transaction, the difference is derived there (a reason is required when it is not zero)."""
        entry = self._api._entry(token)
        actor = entry.session.current_actor()
        password = body.get("password")
        if "DAY_CLOSE" not in actor.permissions:
            raise ApiError(403, "ليس لديك صلاحية إقفال اليوم.")
        self._confirm_password(actor, password)
        password = None
        from services.day_close_service import DayCloseError, DayCloseService
        text = lambda name: str(body.get(name) if body.get(name) is not None else "")
        try:
            result = DayCloseService(entry.session).close(text("counted"), text("reason"), text("note"), text("request_key"), _expected_actor=actor)
        except DayCloseError as exc:
            raise ApiError(409 if getattr(exc, "code", "") == "REQUEST_CONFLICT" else 400, str(exc)) from None
        except PermissionError as exc:
            raise ApiError(403, str(exc)) from None
        except ValueError as exc:
            raise ApiError(400, str(exc) or "بيانات غير صحيحة.") from None
        except Exception:
            logger.exception("day close failed")
            raise ApiError(500, "تعذر حفظ الإقفال؛ راجع الإقفالات السابقة ثم أعد المحاولة.") from None
        return {"difference": f"{Decimal(result['difference']):,.2f}", "replayed": bool(result["replayed"])}

    # ------------------------------------------------------------------ Arabic market news (the program's shared cached Investing.com RSS read), display only
    def news(self, token):
        """{available, items: [{title, link, time}], updated, error}: the same cached snapshot as the desktop home page; a source failure only changes `error`."""
        self._api._entry(token)
        try:
            from services import gold_news
            data = gold_news.shared().snapshot()
        except Exception:
            logger.exception("news failed")
            return {"available": False, "items": [], "updated": "", "error": "تعذر قراءة الأخبار."}
        return {"available": bool(data.get("available")), "updated": str(data.get("updated") or ""), "error": str(data.get("error") or ""),
                "items": [{"title": str(i["title"]), "link": str(i["link"]), "time": str(i["time"])} for i in data.get("items") or []]}

    # ------------------------------------------------------------------ a customer's statement (كشف الحساب), read only
    def statement(self, token, params):
        entry = self._api._entry(token)
        text = lambda name: str(params.get(name) or "")[:MAX_TEXT]
        page = text("page")
        try:
            result = CustomerAccountService(entry.session).statement(text("customer"), text("from"), text("to"), "", text("text"), int(page) if page.isdigit() and int(page) > 0 else 1,
                                                                     _expected_actor=entry.session.current_actor())
        except PermissionError as exc:
            raise ApiError(403, str(exc) or "ليس لديك صلاحية عرض الحساب.") from None
        except ValueError as exc:
            raise ApiError(400, str(exc) or "بيانات غير صحيحة.") from None
        except Exception:
            logger.exception("statement failed")
            raise ApiError(500, "تعذر تحميل كشف الحساب؛ أعد المحاولة.") from None
        vm = CustomerAccountViewModel(entry.session)
        vm._data = result
        keep = ("key", "date", "source", "reference", "invoiceId", "invoiceNumber", "amount", "balance", "description", "actor", "notes", "payments")
        rows = [{k: str(r.get(k) or "") for k in keep} for r in vm.rows]
        customer = result["customer"]
        return {"customer": {"id": text("customer"), "name": customer.get("name") or "", "code": customer.get("customer_code") or "", "mobile": customer.get("mobile") or "",
                             "balance": balance_text(customer.get("balance") or 0)},
                "rows": rows, "page": int(result.get("page") or 1), "hasMore": bool(result.get("has_more")),
                "settle": self._settle_info(result)}

    @staticmethod
    def _settle_info(result):
        """What the settlement form needs: the side of the balance, the exact amount and the real accounts (cash, or an active bank / wallet account)."""
        balance = Decimal(str(result["customer"].get("balance") or 0))
        if not result.get("can_settle") or not balance:
            return {"can": False}
        return {"can": True, "direction": "IN" if balance > 0 else "OUT", "directionText": "نستلم من العميل" if balance > 0 else "ندفع للعميل",
                "amount": str(abs(balance)), "amountText": _cell("money", abs(balance)),
                "accounts": [{"id": str(a["id"]), "name": a["name"]} for a in result.get("accounts") or []]}

    def settle(self, token, body):
        """تسوية حساب عميل (CSxxxxxx) from the iPad: ONE real payment leg (cash or one bank / wallet account) against the balance; the current password is re-verified, the right is rechecked by the
        service in its transaction, the oversettlement and direction rules are the service's, and the client request key makes a retry idempotent."""
        entry = self._api._entry(token)
        actor = entry.session.current_actor()
        text = lambda name: str(body.get(name) if body.get(name) is not None else "")
        password = body.get("password")
        if "CUSTOMER_ACCOUNT_SETTLE" not in actor.permissions:
            raise ApiError(403, "ليس لديك صلاحية تسوية الحساب.")
        self._confirm_password(actor, password)
        password = None
        service = CustomerAccountService(entry.session)
        try:
            current = service.statement(text("customer"), "", "", "", "", 1, _expected_actor=actor)
            info = self._settle_info(current)
            if not info["can"]:
                raise ApiError(409, "الحساب متوازن أو لا يمكنك تسويته.")
            account = text("account")
            if account:
                chosen = next((a for a in current.get("accounts") or [] if str(a["id"]) == account), None)
                if chosen is None:
                    raise ApiError(400, "اختر حسابًا صحيحًا.")
                method = "MOBILE_WALLET" if chosen.get("account_type") == "MOBILE_WALLET" else "BANK_TRANSFER"
                leg = PaymentInput(method, text("amount"), info["direction"], None, account)
            else:
                leg = PaymentInput("PHYSICAL_CASH", text("amount"), info["direction"], None, None)
            result = service.finalize(text("customer"), (leg,), text("request_key"), text("note"), _expected_actor=actor)
        except ApiError:
            raise
        except PermissionError as exc:
            raise ApiError(403, str(exc)) from None
        except CorrectionError as exc:
            raise ApiError(409 if getattr(exc, "code", "") == "REQUEST_CONFLICT" else 400, str(exc)) from None
        except ValueError as exc:
            raise ApiError(400, str(exc) or "بيانات غير صحيحة.") from None
        except Exception:
            logger.exception("customer settlement failed")
            raise ApiError(500, "تعذرت التسوية؛ راجع حساب العميل ثم أعد المحاولة.") from None
        return {"code": result["code"], "balanceAfter": balance_text(result["balance_after"])}

    # ------------------------------------------------------------------ what needs attention now (also polled by the open page), read only
    def attention(self, token):
        entry = self._api._entry(token)
        session, actor = entry.session, entry.session.current_actor()
        items, reviews = [], 0
        try:
            data = ManagementReviewService(session).open_reviews(_expected_actor=actor)
            reviews = sum(len(rows or []) for rows in data.values())
            if reviews:
                items.append({"label": "مراجعات بانتظارك", "value": str(reviews), "module": "reviews", "tone": "payable"})
        except PermissionError:
            pass
        except Exception:
            logger.exception("attention: reviews failed")
        for key, label, module, tone, wanted in (("alerts", "تحت الحد الأدنى للمخزون", "inventory", "payable", report_labels.BELOW_MIN),
                                                 ("customers", "ديون العملاء", "customers", "receivable", report_labels.CUSTOMERS_OWE_US)):
            try:
                built = self._home_report(token, key, {}, self.LONG_TTL)
                total = next((t for t in built["totals"] if t["label"].startswith(wanted)), None)
                if total and str(total["value"]).strip() not in ("", "0", "0.00", "٠"):
                    items.append({"label": label, "value": str(total["value"]), "module": module, "tone": tone})
            except ApiError:
                pass
            except Exception:
                logger.exception("attention: %s failed", key)
        kpi = self._kpi_counts(token)
        if kpi is not None and (kpi[0] or kpi[1]):
            items.append({"label": "KPI — آخر 7 أيام", "value": f"{kpi[0]} حمراء • {kpi[1]} صفراء", "module": "kpi", "tone": "payable" if kpi[0] else "gold"})
        return {"items": items, "reviews": reviews}

    BRIEF_FAILED = {"signals": [], "headlines": [], "message": "تعذر إعداد الملخص الآن.", "disclaimer": ""}

    def brief(self, token):
        """ملخص الصبح: the risk signals and headlines of `MorningBriefService` for the session user (read only, cached like the other home reads, never a 500)."""
        entry = self._api._entry(token)
        session, actor = entry.session, entry.session.current_actor()
        def compute():
            payload = MorningBriefService(session).brief(_expected_actor=actor)
            if payload.get("message") in (brief_service.FAILED, brief_service.PARTIAL):
                raise _DegradedBrief(payload)                                  # `_home` keeps nothing that raised: a failed or incomplete summary is never served from the cache
            return payload
        try:
            return self._home(token, ("brief",), compute, self.SHORT_TTL)      # short: a right taken away is honoured within seconds (the service rechecks the current grants)
        except _DegradedBrief as degraded:
            return degraded.payload
        except PermissionError as exc:
            raise ApiError(403, str(exc) or "انتهت جلسة الدخول.") from None
        except Exception:
            logger.exception("brief failed")
            return dict(self.BRIEF_FAILED)

    KPI_TTL_SECONDS = 300
    _kpi_cache = {}

    def _kpi_counts(self, token):
        """(red, yellow) KPI items of the last 7 days (owner 2026-11-13: catch it early), cached for a few minutes because the page polls every minute and the KPI report reads a lot. None when the user may not see it."""
        cached = self._kpi_cache.get(token)
        now = time.monotonic()
        if cached and now - cached[0] < self.KPI_TTL_SECONDS:
            return cached[1]
        today = date.today()
        try:
            built = self._api.report(token, "kpi", {"from": (today - timedelta(days=6)).isoformat(), "to": today.isoformat()})
            counts = {t["label"]: str(t["value"]).strip() for t in built["totals"]}
            result = (int(counts.get(report_labels.KPI_RED, "0") or 0), int(counts.get(report_labels.KPI_YELLOW, "0") or 0))
        except ApiError:
            result = None
        except Exception:
            logger.exception("attention: kpi failed")
            return None
        for stale in [k for k, v in self._kpi_cache.items() if now - v[0] >= self.KPI_TTL_SECONDS * 4]:
            self._kpi_cache.pop(stale, None)
        self._kpi_cache[token] = (now, result)
        return result

    # ------------------------------------------------------------------ the recent activity (audit_log), owner only, read only
    def activity(self, token, params):
        entry = self._api._entry(token)
        try:
            rows = AuditViewService(entry.session).recent(str(params.get("text") or ""), _expected_actor=entry.session.current_actor())
        except PermissionError as exc:
            raise ApiError(403, str(exc) or "سجل النشاط للمالك فقط.") from None
        except Exception:
            logger.exception("activity failed")
            raise ApiError(500, "تعذر تحميل سجل النشاط؛ أعد المحاولة.") from None
        return {"rows": [{"date": str(r["occurred_at"])[:16], "user": r.get("user_name") or "—", "event": r["event_type"], "reference": r.get("entity_reference") or "",
                          "text": r.get("description") or ""} for r in rows]}


    # ------------------------------------------------------------------ the seal code of an invoice (owner 2026-11-16, anti-forgery), read only
    def verify(self, token, params):
        from services.invoice_seal_service import InvoiceSealService
        entry = self._api._entry(token)
        number = str(params.get("number") or "").strip()[:MAX_TEXT]
        code = str(params.get("code") or "").strip()[:MAX_TEXT]
        try:
            return InvoiceSealService(entry.session).verify(number, code, _expected_actor=entry.session.current_actor())
        except PermissionError as exc:
            raise ApiError(403, str(exc) or "ليس لديك صلاحية التحقق من الفواتير.") from None
        except Exception:
            logger.exception("seal verification failed")
            raise ApiError(500, "تعذر التحقق؛ أعد المحاولة.") from None

    # ------------------------------------------------------------------ a stock piece by barcode or item number (any status), read only
    def piece(self, token, params):
        entry = self._api._entry(token)
        actor = entry.session.current_actor()
        if "INVENTORY_VIEW" not in actor.permissions:
            raise ApiError(403, "ليس لديك صلاحية عرض المخزون.")
        text = str(params.get("text") or "").strip()[:MAX_TEXT]
        if not text:
            return {"found": False, "piece": None}
        try:
            found = InventoryService(session=entry.session).find_piece(text)
        except Exception:
            logger.exception("piece lookup failed")
            raise ApiError(500, "تعذر البحث؛ أعد المحاولة.") from None
        if not found:
            return {"found": False, "piece": None}
        sale = found.get("sale") or {}
        weight = Decimal(str(found.get("weight_grams") or 0)).quantize(Decimal("0.001"))
        age = self._piece_age(entry.session, found, sale)
        return {"found": True, "piece": {
            **age,
            "number": f"#{found['inventory_item_id']}", "barcode": found.get("barcode_value") or "—", "itemType": found.get("item_type_name") or "—", "karat": str(found.get("karat_value") or ""),
            "weight": f"{weight:,.3f} جرام", "factory": found.get("factory_name") or found.get("factory_code") or "—", "category": found.get("category_code") or "—", "size": found.get("size") or "—",
            "status": STATUS_TEXT.get(found.get("inventory_status"), found.get("inventory_status") or ""), "statusCode": found.get("inventory_status") or "",
            "invoiceId": str(sale["invoice_id"]) if sale.get("invoice_id") is not None else "", "invoiceNumber": sale.get("invoice_number") or "",
            "invoiceDate": str(sale.get("invoice_date") or ""), "customer": sale.get("customer_name") or ""}}

    SOURCE_TEXT = {"MARKET_PURCHASE": "شراء من السوق", "OLD_GOLD_MANUFACTURE": "تصنيع من الكسر", "OLD_STOCK_CONVERSION": "تحويل مخزون قديم", "LEGACY_MIGRATION": "من البرنامج القديم",
                   "MANUAL_ENTRY": "إدخال يدوي", "SUPPLIER_PURCHASE": "توريد مورد"}

    def _piece_age(self, session, found, sale):
        """Owner 2026-11-13 (scan a barcode, see how long it has been in stock): the date it entered stock, the days in stock (until today, or until its sale when it was sold), where it came from and, for a piece
        in stock that never sold, whether it is DEAD (older than the dead-stock days). Read only; a missing date is left empty, never guessed."""
        today = date.today()

        def as_date(value):
            if isinstance(value, datetime):
                return value.date()
            if isinstance(value, date):
                return value
            try:
                return date.fromisoformat(str(value)[:10])
            except ValueError:
                return None
        start = as_date(found.get("acquired_at"))
        out = {"acquiredAt": "", "daysInStock": "", "ageText": "", "source": self.SOURCE_TEXT.get(found.get("acquisition_source"), found.get("acquisition_source") or ""), "dead": False, "neverSold": not found.get("sales")}
        if start is None:
            return out
        status = found.get("inventory_status")
        sold = as_date(sale.get("invoice_date"))
        if status == "IN_STOCK":
            days = (today - start).days
            out["ageText"] = f"في المخزون من {days} يوم (منذ {start.isoformat()})"
            try:
                limit = ReportService(session).dead_stock_days(_expected_actor=session.current_actor())
            except Exception:
                limit = 180
            out["dead"] = out["neverSold"] and days >= limit
        elif sold is not None:
            days = max(0, (sold - start).days)
            out["ageText"] = f"كانت في المخزون {days} يوم قبل البيع (منذ {start.isoformat()})"
        else:
            days = (today - start).days
            out["ageText"] = f"دخلت المخزون منذ {start.isoformat()} ({days} يوم)"
        out["acquiredAt"], out["daysInStock"] = start.isoformat(), str(days)
        return out

    # ------------------------------------------------------------------ the iPad camera as a stocktake scanner (owner request 2026-11-04): no database write, the desktop session counts it
    def stocktake_status(self, token):
        entry = self._api._entry(token)
        if "INVENTORY_VIEW" not in entry.session.current_actor().permissions:
            raise ApiError(403, "ليس لديك صلاحية المخزون.")
        return {"open": stocktake_link.is_open()}

    def stocktake_scan(self, token, body):
        entry = self._api._entry(token)
        if "INVENTORY_VIEW" not in entry.session.current_actor().permissions:
            raise ApiError(403, "ليس لديك صلاحية المخزون.")
        code = str(body.get("code") or "").strip()[:MAX_TEXT]
        if not code:
            raise ApiError(400, "لم يصل باركود.")
        answer = stocktake_link.scan(code)
        if answer is None:
            return {"result": "CLOSED", "message": "افتح «الجرد بالباركود» على الكمبيوتر أولاً."}
        return answer

    # ------------------------------------------------------------------ the open manager reviews (read only: the approvals stay on the desktop)
    def reviews(self, token):
        entry = self._api._entry(token)
        service, actor = ManagementReviewService(entry.session), entry.session.current_actor()
        try:
            data = service.open_reviews(_expected_actor=actor)
        except PermissionError as exc:
            raise ApiError(403, str(exc) or "ليس لديك صلاحية المراجعات.") from None
        except Exception:
            logger.exception("reviews failed")
            raise ApiError(500, "تعذر تحميل المراجعات؛ أعد المحاولة.") from None
        can_resolve = service.can_resolve(actor)
        sections, total = [], 0
        for key, title in REVIEW_TITLES:
            rows = data.get(key) or []
            total += len(rows)
            if not rows:
                continue
            shown = []
            for r in rows[:50]:
                shown.append({"text": str(r.get("summary") or r.get("reason") or r.get("notes") or "—"), "invoiceNumber": str(r.get("invoice_number") or ""),
                              "invoiceId": str(r.get("invoice_id") or ""), "date": str(r.get("created_at") or r.get("sold_at") or ""), "by": str(r.get("created_by_name") or ""),
                              "reviewId": str(r.get("review_id")) if key in SIMPLE_REVIEWS and can_resolve and r.get("review_id") is not None else ""})
            sections.append({"key": key, "title": title, "count": len(rows), "rows": shown})
        return {"total": total, "sections": sections}

    def review_done(self, token, body):
        """«تمت المراجعة» on a pricing / cash-settlement / discount review: the current password is re-verified, MANAGEMENT_REVIEW is rechecked by the service in its transaction."""
        entry = self._api._entry(token)
        actor = entry.session.current_actor()
        password = body.get("password")
        if "MANAGEMENT_REVIEW" not in actor.permissions:
            raise ApiError(403, "تأكيد المراجعة للمدير فقط.")
        self._confirm_password(actor, password)
        password = None
        try:
            ManagementReviewService(entry.session).mark_reviewed(str(body.get("review_id") or ""), _expected_actor=actor)
        except PermissionError as exc:
            raise ApiError(403, str(exc)) from None
        except InspectionError as exc:
            raise ApiError(409, str(exc)) from None
        except Exception:
            logger.exception("review done failed")
            raise ApiError(500, "تعذر تسجيل المراجعة؛ حدّث الصفحة ثم أعد المحاولة.") from None
        return {"ok": True}

    # ------------------------------------------------------------------ CSV of a report (every row of the current filters), read only
    def export(self, token, params):
        entry = self._api._entry(token)
        key = str(params.get("key") or "")
        filters = self._api._filters(key, params)
        folder = tempfile.mkdtemp(prefix="masgold-export-")
        try:
            path = entry.service.export_csv(key, filters, directory=folder, _expected_actor=entry.session.current_actor())
            data = Path(path).read_bytes()
        except PermissionError as exc:
            raise ApiError(403, str(exc) or "ليس لديك صلاحية.") from None
        except ValueError as exc:
            raise ApiError(400, str(exc)) from None
        except Exception:
            logger.exception("export failed")
            raise ApiError(500, "تعذر تصدير التقرير؛ أعد المحاولة.") from None
        finally:
            shutil.rmtree(folder, ignore_errors=True)
        return f"{key}-{filters.get('from', '')}-{filters.get('to', '')}.csv".strip("-"), data

    # ------------------------------------------------------------------ an OLD (paper ledger) balance on a customer's account: no cash / bank movement
    def legacy_balance(self, token, body):
        entry = self._api._entry(token)
        actor = entry.session.current_actor()
        text = lambda name: str(body.get(name) if body.get(name) is not None else "")
        password = body.get("password")
        if "CUSTOMER_BALANCE_ADJUST" not in actor.permissions:
            raise ApiError(403, "إضافة رصيد قديم للمالك فقط.")
        self._confirm_password(actor, password)
        try:
            result = CustomerAccountService(entry.session).add_legacy_balance(text("customer"), text("direction"), text("amount"), text("note"), text("old_date"), text("request_key"),
                                                                              _expected_actor=actor)
        except PermissionError as exc:
            raise ApiError(403, str(exc)) from None
        except CorrectionError as exc:
            raise ApiError(409 if getattr(exc, "code", "") == "REQUEST_CONFLICT" else 400, str(exc)) from None
        except ValueError as exc:
            raise ApiError(400, str(exc) or "بيانات غير صحيحة.") from None
        except Exception:
            logger.exception("legacy balance failed")
            raise ApiError(500, "تعذر إضافة الرصيد؛ راجع حساب العميل ثم أعد المحاولة.") from None
        finally:
            password = None
        return {"id": result["id"], "balanceBefore": balance_text(result["balance_before"]), "balanceAfter": balance_text(result["balance_after"]), "duplicate": bool(result["duplicate"])}

    # ------------------------------------------------------------------ transfers between bank / wallet accounts and the private account
    def transfers_overview(self, token):
        entry = self._api._entry(token)
        service, actor = FinancialAccountService(entry.session), entry.session.current_actor()
        try:
            accounts = service.accounts(_expected_actor=actor)
        except PermissionError as exc:
            raise ApiError(403, str(exc) or "ليس لديك صلاحية عرض الحسابات.") from None
        except Exception:
            logger.exception("transfers overview failed")
            raise ApiError(500, "تعذر تحميل الحسابات؛ أعد المحاولة.") from None
        banks = [{"key": a["key"], "name": a["name"], "type": a["account_type"], "balance": a["balance"], "balanceText": _cell("money", Decimal(a["balance"]))}
                 for a in accounts["accounts"] if a["ledger"] == "BANK" and a["is_active"]]
        private = None
        if "PRIVATE_ACCOUNT_MANAGE" in actor.permissions:
            try:
                data = service.private_account(_expected_actor=actor)
                private = {"available": bool(data["available"]), "balance": _cell("money", Decimal(data["balance"])), "totalIn": _cell("money", Decimal(data["total_in"])),
                           "totalOut": _cell("money", Decimal(data["total_out"])),
                           "entries": [{"date": e["date"], "text": e["text"], "account": e["account"], "amount": _cell("money", Decimal(e["amount"])), "note": e["note"],
                                        "voided": e["voided"], "balance": _cell("money", Decimal(e["balance"]))} for e in data["entries"][:20]]}
            except Exception:
                logger.exception("private account failed")
        return {"accounts": banks, "private": private, "canOperate": bool(accounts.get("can_operate")), "canPrivate": private is not None}

    def transfer(self, token, body):
        entry = self._api._entry(token)
        actor, service = entry.session.current_actor(), FinancialAccountService(entry.session)
        text = lambda name: str(body.get(name) if body.get(name) is not None else "")
        kind = text("kind")
        if kind not in ("BETWEEN", "TO_PRIVATE", "FROM_PRIVATE"):
            raise ApiError(400, "اختر نوع التحويل.")
        password = body.get("password")
        try:
            allowed = {a["key"] for a in service.accounts(_expected_actor=actor)["accounts"] if a["ledger"] == "BANK" and a["is_active"]}
        except PermissionError as exc:
            raise ApiError(403, str(exc) or "ليس لديك صلاحية.") from None
        except Exception:
            logger.exception("transfer: accounts failed")
            raise ApiError(500, "تعذر تنفيذ التحويل؛ راجع الأرصدة ثم أعد المحاولة.") from None
        chosen = [text("from"), text("to")] if kind == "BETWEEN" else [text("account")]
        if any(k not in allowed for k in chosen):
            raise ApiError(400, "اختر حسابات بنك أو محفظة فعّالة فقط.")
        self._confirm_password(actor, password)
        try:
            if kind == "BETWEEN":
                result = service.transfer(text("from"), text("to"), text("amount"), text("note"), text("request_key"), _expected_actor=actor)
            else:
                result = service.private_transfer(text("account"), "TO" if kind == "TO_PRIVATE" else "FROM", text("amount"), text("note"), text("request_key"), _expected_actor=actor)
        except PermissionError as exc:
            raise ApiError(403, str(exc)) from None
        except CorrectionError as exc:
            raise ApiError(409 if getattr(exc, "code", "") in ("REQUEST_CONFLICT", "BALANCE_CHANGED") else 400, str(exc)) from None
        except ValueError as exc:
            raise ApiError(400, str(exc) or "بيانات التحويل غير صحيحة.") from None
        except Exception:
            logger.exception("transfer failed")
            raise ApiError(500, "تعذر تنفيذ التحويل؛ راجع الأرصدة ثم أعد المحاولة.") from None
        finally:
            password = None
        return {k: (v if isinstance(v, (str, int, float, bool, type(None))) else str(v)) for k, v in (result or {}).items()}
