"""Basic reports (packet26): sales and returns, available stock, gold movements, customers, suppliers, treasury. READ ONLY.

Principles (every number below follows them):
- The sources are the existing ledgers and document tables (through `ReportRepository`, plain SELECTs, one snapshot, no locks, a fixed number of statements per report).
  Nothing is computed from another report's summary and no JOIN multiplies a movement: payments, ledger rows and reversals are read as separate sets or as per-row aggregates.
- Every total is computed here, in Decimal, over the WHOLE filtered result; the page only slices the detail rows. A result larger than `MAX_ROWS` is refused (never truncated).
- A section that cannot be read (a missing table at this schema level, a missing right) says so (`available=False` + reason); it is never shown as zero or as an empty successful report.
- Reversed documents stay visible with their reversal reference and date; the totals of EFFECTIVE documents are separate from the reversed ones. Documents are dated by their own
  effective date (invoice: finalization; return / exchange: finalization / occurrence). Nothing here says that the effective documents add up to the cash movement of the period
  (a sale on account, a payment on a later day, an old-gold purchase and a return all move money differently): the treasury report is the money report.
- Sales value is never «profit»; no cost, margin or stock valuation exists in this phase.
- Weights of different karats are never added; supplier gold stays in the supplier's own karat; the BOOK balance is a 21K-equivalent posted figure and is not a weight."""
from contextlib import contextmanager
import csv
from datetime import date, datetime, time, timedelta
from decimal import Decimal, ROUND_HALF_UP
from services.shared_helpers import dec as _dec
from pathlib import Path

from repositories.invoice_lifecycle_repository import exchange_code
from repositories.invoice_return_repository import return_code
from repositories.market_trip_repository import entry_code, trip_code
from repositories.report_repository import ReportRepository
from services import eq21_math
from services import invoice_amount_rules
from services import kpi_rules
from services import position_snapshot_rules as snapshot_math
from services import price_indicators as indicators_math
from services import report_labels
from services import setting_rules
from services.authorization_service import AuthorizationService
from services.correction_rules import correction_code
from services.gold_position_service import read_transaction

PAGE_SIZE = 50
MAX_ROWS = 50000
ZERO = Decimal("0")
ZERO3, ZERO2 = Decimal("0.000"), Decimal("0.00")
LEGACY_MAKING_COST = Decimal("300")                                   # EGP per gram: the making cost assumed for a piece with no stored cost (owner decision 2026-10-31)
BASE_PERMISSION = "REPORTS_VIEW"
REPORT_PERMISSIONS = {"sales": ("INVOICE_VIEW",), "stock": ("INVENTORY_VIEW",), "alerts": ("INVENTORY_VIEW",), "stockweights": ("INVENTORY_VIEW",), "indicators": (), "gold": (), "employees": ("INVOICE_VIEW",), "makingprofit": ("INVOICE_VIEW", "INVENTORY_VIEW"), "scrapcost": ("INVOICE_VIEW",), "demand": ("INVOICE_VIEW",), "customers": ("CUSTOMERS_VIEW",), "deadcash": ("CUSTOMERS_VIEW",),
                      "suppliers": ("SUPPLIER_VIEW",), "treasury": (), "cashflow": (), "market": ("MARKET_TRIP_MANAGE",),
                      "profit": ("MANAGEMENT_REVIEW", "MARKET_TRIP_MANAGE", "INTERMEDIARY_HOLDING_VIEW"),
                      "goldflow": ("MANAGEMENT_REVIEW", "MARKET_TRIP_MANAGE", "INTERMEDIARY_HOLDING_VIEW"), "kpi": ("INVOICE_VIEW",), "places": ("INVOICE_VIEW", "CUSTOMERS_VIEW")}                      # treasury: CASH_VIEW and / or BANK_VIEW per section
REPORT_TITLES = {"sales": "المبيعات والمرتجعات", "stock": "المخزون المتاح", "alerts": "تنبيهات المخزون", "stockweights": "جرد الأوزان والمقاسات", "indicators": "مؤشرات الذهب", "gold": "حركة الأصناف", "employees": "أداء الموظفين", "makingprofit": "ربح المصنعية", "scrapcost": "تكلفة الكسر", "demand": "الموسمية والطلب", "customers": "العملاء", "deadcash": "الديون المعدومة (Dead Cash)", "suppliers": "الموردون", "treasury": "الخزنة والبنوك", "cashflow": "المصروفات والإيرادات", "market": "عهدة السوق والخسائر", "profit": "ربح الذهب (مكافئ 21)", "goldflow": "الذهب في المحل", "kpi": "KPI", "places": "مبيعات البلدان"}
KIND_TEXT = {"SALE": "بيع", "MIXED": "بيع مع شراء كسر", "OLD_GOLD_PURCHASE": "شراء كسر", "RETURN": "مرتجع", "EXCHANGE": "استبدال"}
STATUS_TEXT = {"IN_STOCK": "متاح", "SOLD": "مباع", "SCRAPPED": "كسر", "REMOVED": "مُخرج", "RETURNED_PENDING": "مرتجع بانتظار الفحص", "CONVERTED_TO_OLD_GOLD": "حُوّل إلى كسر"}
CLASS_TEXT = {"NEW_STOCK": "جديد", "OLD_STOCK": "قديم"}
LINE_TEXT = {"SELL_INVENTORY": "بيع قطعة", "SELL_OLD_GOLD": "بيع من الكسر", "SELL_RAFAYEA": "بيع رفايع", "BUY_OLD_GOLD": "شراء كسر", "SELL_MANUAL": "بيع يدوي"}
REF_TEXT = {"INVOICE": "فاتورة", "RETURN": "مرتجع", "EXCHANGE": "استبدال", "CUSTOMER_ACCOUNT_SETTLEMENT": "تحصيل / تسوية حساب", "CUSTOMER_DEPOSIT": "عربون",
            "CUSTOMER_DEPOSIT_REFUND": "رد عربون", "FULL_REVERSAL": "عكس", "SETTLEMENT_CORRECTION": "تصحيح تسوية", "DEAD_CASH_WRITE_OFF": "شطب رصيد",
            "DEAD_CASH_REVERSAL": "عكس شطب", "UNKNOWN": "غير محدد"}
NO_PERIOD = frozenset({"stock", "alerts", "stockweights", "indicators", "demand", "customers", "deadcash", "suppliers"})          # reports of the CURRENT state: the period is neither offered nor printed
PRICE_KARATS = (24, 21, 18)                                                                    # the karats the price indicators are shown for (the provider's three)
HINT_TEXT = {indicators_math.BUY_FAVOURABLE: "الشراء مناسب نسبيًا", indicators_math.SELL_FAVOURABLE: "البيع مناسب نسبيًا", indicators_math.NEUTRAL: "محايد",
             indicators_math.UNKNOWN: "بيانات غير كافية"}
HINT_DISCLAIMER = "إرشاد مبني على حركة أسعار المحل المخزنة وليس توصية مالية"
NO_TYPE = "بدون صنف"
SIZED_TYPE_WORDS = frozenset({"خاتم", "خواتم", "دبلة", "دبل", "دبله", "غويشة", "غوايش", "غويشه"})   # owner 2026-10-31: only rings, wedding bands and bangles carry a size in the weight stocktake


def is_sized_type(name):
    """True for a ring / wedding band / bangle type; an earring such as «حلق دبلة» is not one. Chains may get lengths later (not now)."""
    words = str(name or "").split()
    return "حلق" not in words and any(w in SIZED_TYPE_WORDS for w in words)
NO_EMPLOYEE = "غير محدد"
NO_CATEGORY = "بدون حرف"
# cash-flow report: how a ledger movement is named (by what posted it) and what is NOT income / expense (money that only changes place)
FLOW_LABELS = {"INVOICE": "المبيعات وشراء الكسر", "INVOICE_LIFECYCLE": "الاستبدال", "INVOICE_RETURN": "المرتجعات", "CUSTOMER_ACCOUNT_SETTLEMENT": "سداد العملاء والدفع لهم",
               "CUSTOMER_DEPOSIT": "العربون", "SUPPLIER_MAKING_PAYMENT": "مصنعيات الموردين"}
CORRECTION_FLOW = {"INVOICE": "INVOICE", "EXCHANGE": "INVOICE_LIFECYCLE", "RETURN": "INVOICE_RETURN", "CUSTOMER_ACCOUNT_SETTLEMENT": "CUSTOMER_ACCOUNT_SETTLEMENT",
                   "CUSTOMER_DEPOSIT": "CUSTOMER_DEPOSIT", "SUPPLIER_MAKING_PAYMENT": "SUPPLIER_MAKING_PAYMENT"}
INTERNAL_FLOW = {"MARKET_TRIP_ENTRY": "عهدة السوق (إخراج / رجوع / إيداع)", "MARKETER_DOCUMENT": "عهدة المسوقجي", "ACCOUNT_TRANSFER": "تحويلات بين الحسابات"}
DEAD_STOCK_DAYS = 180                  # DEFAULT for how long a piece may sit in stock without a sale before it is dead stock; the effective figure comes from System Settings (081)
VELOCITY_DAYS, RECENT_DAYS = 90, 30    # the window the sales rate is measured on (081), and the "recent" figure shown beside it (a hard rule, no setting)
STOCK_BAND = Decimal("2")                  # the weight band of the automatic weight stocktake (owner 2026-10-30): 0 - 2, 2 - 4 ... grams
WEIGHT_BAND_TOP = 10                  # DEFAULT: weight bands are one gram wide (1 – 2, 2 – 3 ...); every piece of WEIGHT_BAND_TOP grams or more is in the last band (081)
LOW_COVER_DAYS, MIN_SALES = 14, 3      # DEFAULTS: an item sold at least MIN_SALES times in the window whose stock covers fewer than LOW_COVER_DAYS days of sales is about to run out (081)
UNKNOWN_TEXT = "غير معلوم"
FILTER_LABELS = {"category_name": "الحرف", "employee_name": "الموظف", "factory_name": "المصنع", "weight_min": "الوزن من", "weight_max": "الوزن إلى", "kind": "النوع", "state": "الحالة", "status": "الحالة", "classification": "التصنيف", "karat": "العيار", "source": "المصدر", "balance": "الرصيد",
                 "inactive": "العملاء المتوقفون", "supplier": "المورد", "account": "الحساب"}


class _Gate:
    """The CURRENT right of the actor, re-read from the database inside the report's own read transaction (`require_permission_read`, no lock). The ActorContext of the
    session may be older than a revoked grant; every section decides from this gate, never from `actor.permissions`."""

    def __init__(self, authorization, connection, actor):
        self._authorization, self._connection, self._actor, self._memo = authorization, connection, actor, {}

    def __call__(self, code):
        if code not in self._memo:
            try:
                self._authorization.require_permission_read(self._connection, self._actor, code)
                self._memo[code] = True
            except PermissionError:
                self._memo[code] = False
        return self._memo[code]


class ReportError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def _parse_day(value, label):
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise ReportError("DATE_INVALID", f"{label} غير صحيح (yyyy-MM-dd).") from None


def _range(filters, today):
    first = _parse_day(filters.get("from"), "تاريخ البداية") or today.replace(day=1)
    last = _parse_day(filters.get("to"), "تاريخ النهاية") or today
    if first > last:
        raise ReportError("RANGE_INVALID", "تاريخ البداية بعد تاريخ النهاية.")
    return first, last, datetime.combine(first, time.min), datetime.combine(last + timedelta(days=1), time.min)


def _text_filter(filters):
    from utils.search_normalization import normalize_search_text
    text = str(filters.get("text") or "").strip()
    if len(text) > 100:
        raise ReportError("TEXT_LONG", "نص البحث طويل.")
    return text, normalize_search_text(text)


def _matches(folded, raw, *values):
    if not raw:
        return True
    from utils.search_normalization import normalize_search_text
    return any(folded in normalize_search_text(str(v or "")) or raw in str(v or "") for v in values)


def _id_text(value):
    return None if value is None else str(value)


def _dateish(value):
    if isinstance(value, datetime):
        return value
    if isinstance(value, date):
        return datetime.combine(value, time.min)
    return value


def time_slot(value, start, end):
    """The chart bucket of a date: a day (YYYY-MM-DD) for a period of 35 days or less, else a month (YYYY-MM). Returns (label, unit word)."""
    daily = (end - start).days <= 35
    return _dateish(value).strftime("%Y-%m-%d" if daily else "%Y-%m"), ("اليوم" if daily else "الشهر")


def time_rows(slots, *, positive=None):
    """Chronological bar rows from {label: value}; never re-sorted by size, zero buckets left out. `positive` True keeps only values above zero."""
    return [{"label": k, "value": v} for k, v in sorted(slots.items()) if v and (positive is None or v > 0)]


SCRAP_CHART_BUCKETS = 12                                      # the accumulation charts show the last N buckets of each karat


def top_rows(pairs, limit=10):
    """Bar rows from (label, value) pairs: values aggregated per label, only non-zero, largest magnitude first, at most `limit`."""
    totals = {}
    for label, value in pairs:
        if value:
            totals[label] = totals.get(label, 0) + value
    return [{"label": k, "value": v} for k, v in sorted(totals.items(), key=lambda kv: (-abs(kv[1]), kv[0])) if v][:limit]


UNKNOWN_PLACE = "غير محدد"
PLACE_RANK_LIMIT = 12                       # bars: the largest places by net sales, the rest summed as «أخرى»
PLACE_LINE_LIMIT = 5                        # lines: the largest places over time
PLACE_MAX_BUCKETS = 36                      # a period of more months than this must be grouped by year (the table has one column per bucket)


def place_key(text):
    """The grouping key of a customer's place: Arabic search folding (hamza / ta marbuta / ya forms, marks) and collapsed whitespace. Empty = no place."""
    from utils.search_normalization import normalize_search_text
    return normalize_search_text(text)


def place_buckets(group, start, end):
    """The labels of every month (YYYY-MM) or year (YYYY) from `start` up to the day before `end`, oldest first."""
    labels, last = [], (end - timedelta(days=1)).date()
    year, month = start.year, start.month
    while (year, month) <= (last.year, last.month):
        labels.append(f"{year:04d}-{month:02d}" if group == "month" else f"{year:04d}")
        year, month = (year + 1, 1) if group == "year" or month == 12 else (year, month + 1)
    return labels


def col(key, title, kind="text"):
    return {"key": key, "title": title, "kind": kind}


def table(key, title, columns, rows, *, paged=False, note="", karat=None):
    return {"key": key, "title": title, "columns": columns, "rows": rows, "paged": paged, "note": note, "karat": karat}


def total(label, value, kind, note="", group="", karat=None, tone=None):
    return {"label": label, "value": value, "kind": kind, "note": note, "group": group, "karat": karat, "tone": tone}


BASELINE_DAYS = 7          # the KPI baseline: the 7 days before the period (owner 2026-11-09)

class ReportService:
    def __init__(self, session, *, transaction_factory=read_transaction, repository=ReportRepository, authorization=None, today=None):
        self._session = session
        self._transaction = transaction_factory
        self._repository = repository
        self._authorization = authorization or AuthorizationService(session)
        self._today = today or date.today

    # ------------------------------------------------------------------ public
    def available_reports(self):
        actor = self._session.current_actor()
        if actor is None or BASE_PERMISSION not in actor.permissions:
            return []
        out = []
        for key, needed in REPORT_PERMISSIONS.items():
            ok = self._allowed(key, needed, set(actor.permissions))
            if ok:
                out.append({"key": key, "title": REPORT_TITLES[key]})
        return out

    @staticmethod
    def _allowed(key, needed, has):
        """`has` is a set of codes or a gate callable. treasury: cash and / or bank; gold: (invoices and inventory) and / or old gold; every other report: all its rights."""
        have = has if callable(has) else (lambda code: code in has)
        if key in ("treasury", "cashflow"):
            return bool(have("CASH_VIEW") or have("BANK_VIEW"))
        if key == "gold":
            return bool((have("INVOICE_VIEW") and have("INVENTORY_VIEW")) or have("OLD_GOLD_VIEW"))
        return all(have(code) for code in needed)

    def run(self, report, filters=None, *, _expected_actor=None):
        """The report with its WHOLE-result totals and ONE page of its paged detail table."""
        built = self._build(report, dict(filters or {}), _expected_actor)
        page = max(1, int(built["filters"].get("page") or 1))
        for t in built["tables"]:
            if t["paged"]:
                count = len(t["rows"])
                t["row_count"], t["page"], t["page_size"] = count, page, PAGE_SIZE
                t["rows"] = t["rows"][(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
                t["has_more"] = count > page * PAGE_SIZE
        return built

    def export_csv(self, report, filters=None, directory=None, *, _expected_actor=None):
        """Every row of every table of the report for the current filters (not the page), UTF-8 with BOM for Excel. Returns the file path."""
        built = self._build(report, dict(filters or {}), _expected_actor)
        folder = Path(directory) if directory else Path.home() / "Documents" / "masGold-reports"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"{report}-{built['filters']['from']}-{built['filters']['to']}-{datetime.now():%H%M%S}.csv"
        with open(path, "w", newline="", encoding="utf-8-sig") as handle:
            writer = csv.writer(handle)
            writer.writerow([built["title"]])
            for line in built["applied"]:
                writer.writerow([line])
            for line in built["meaning"]:
                writer.writerow([line])
            for t in built["tables"]:
                writer.writerow([])
                writer.writerow([t["title"]])
                if not t.get("available", True):
                    writer.writerow([t.get("reason", "غير متاح")])
                    continue
                writer.writerow([c["title"] for c in t["columns"]])
                for row in t["rows"]:
                    writer.writerow([self._cell(row.get(c["key"])) for c in t["columns"]])
            writer.writerow([])
            writer.writerow(["الإجماليات (كما هي معرَّفة في عمود الملاحظة؛ المبالغ كاملة للفلتر المعروض، وأرصدة الحسابات لا يغيّرها البحث)"])
            for item in built["totals"]:
                writer.writerow([item["label"].replace(" (فعّال)", "").replace("(فعّال)", "").strip(), self._cell(item["value"]), item["note"]])
        return str(path)

    @staticmethod
    def _cell(value):
        if isinstance(value, Decimal):
            return format(value, "f")
        if isinstance(value, (datetime, date)):
            return value.isoformat(sep=" ") if isinstance(value, datetime) else value.isoformat()
        return "" if value is None else value

    # ------------------------------------------------------------------ plumbing
    def _build(self, report, filters, expected_actor):
        if report not in REPORT_TITLES:
            raise ReportError("REPORT_INVALID", "التقرير غير معروف.")
        actor = self._session.require_authenticated()
        if expected_actor is not None and not self._session.is_current(expected_actor):
            raise PermissionError("انتهت جلسة الدخول.")
        first, last, start, end = _range(filters, self._today())
        filters = {**filters, "from": first.isoformat(), "to": last.isoformat()}
        with self._transaction() as connection:
            gate = _Gate(self._authorization, connection, actor)
            denied = PermissionError("ليس لديك صلاحية عرض هذا التقرير.")
            if not gate(BASE_PERMISSION):
                raise denied
            if not self._allowed(report, REPORT_PERMISSIONS[report], gate):                  # the last right needed is gone: a clear refusal, nothing is read
                raise denied
            repo = self._repository(connection)
            built = getattr(self, f"_{report}")(repo, gate, filters, start, end)
            if not self._session.is_current(actor):
                raise PermissionError("انتهت جلسة الدخول.")
        built.update(report=report, title=REPORT_TITLES[report], filters=filters, applied=self._applied(filters, report not in NO_PERIOD))
        for t in built["tables"]:
            if len(t["rows"]) > MAX_ROWS:
                raise ReportError("TOO_MANY_ROWS", "نتيجة التقرير أكبر من الحد المسموح: ضيّق الفترة أو الفلتر.")
        return built

    @staticmethod
    def _applied(filters, with_period=True):
        """The filters that were really applied (the same words on the screen and in the CSV)."""
        out = [f"الفترة: من {filters['from']} إلى {filters['to']}"] if with_period else []
        if str(filters.get("text") or "").strip():
            out.append(f"البحث: {str(filters['text']).strip()}")
        for key, label in FILTER_LABELS.items():
            if str(filters.get(key) or "") not in ("", "ALL"):
                out.append(f"{label}: {filters[key]}")
        return out

    @staticmethod
    def _unavailable(key, title, reason):
        return {"key": key, "title": title, "columns": [], "rows": [], "paged": False, "note": "", "available": False, "reason": reason}

    # ------------------------------------------------------------------ 9. income and expenses (owner request): the real money that came in and went out, named by what posted it
    def _cashflow(self, repo, gate, filters, start, end):
        """Every cash / bank movement of the period, named by what posted it, netted per name (a reversal / correction lands on the SAME name as its original, so it nets). Money that only
        changes place (transfers between accounts, market custody issue / return / bank deposit, the marketer's cash) is shown apart and is neither income nor expense. Opening balances
        are not movements of the period. «مصروفات مسجلة» and «إيرادات مسجلة» are the categorised manual entries of the treasury (إيجار، مرتبات، كهرباء...)."""
        from services.cash_category_service import is_retired as is_retired_category
        from services.financial_account_service import CASH_LABELS as FIXED_LABELS
        reader = getattr(repo, "cash_categories", None)
        named = reader() if reader else None
        CASH_LABELS = {**FIXED_LABELS, **{r["code"]: r["name"] for r in (named or [])}}                       # a category's CURRENT name (renamed in Settings), otherwise the fixed names
        ledgers = tuple(k for right, k in (("CASH_VIEW", "CASH"), ("BANK_VIEW", "BANK")) if gate(right))
        operating, internal = {}, {}
        recorded_out = recorded_in = ZERO2
        recorded = {}                                                                       # owner 2026-10-29: only the categorised entries of the treasury (البنود)
        by_time = {}                                                                        # the same recorded entries over TIME (a day each for a short period, else a month each)
        daily = (end - start).days <= 35
        for m in repo.cashflow_movements(start, end, ledgers):
            amount = _dec(m["amount"])
            if m["type_code"] == "OPENING_BALANCE":
                continue
            reference = m["reference_type"]
            source, category, label, bucket = reference, m["category"], None, operating
            if reference == "TRANSACTION_CORRECTION":
                original = m["correction_source"] or ""
                source = CORRECTION_FLOW.get(original, original)
                if original == "FINANCIAL_OPERATION":
                    source, category = "FINANCIAL_OPERATION", m["corrected_category"]
                reference = original if original in INTERNAL_FLOW else reference
                if original == "FINANCIAL_OPERATION" and m.get("corrected_operation_type") == "ACCOUNT_TRANSFER":
                    reference = "ACCOUNT_TRANSFER"                                          # the reversal of a manual transfer between accounts is still only a change of place
            if m["transfer_group_id"] is not None:
                bucket, label = internal, INTERNAL_FLOW["ACCOUNT_TRANSFER"]
            elif reference in INTERNAL_FLOW:
                bucket, label = internal, INTERNAL_FLOW[reference]
            elif m["type_code"] == "TRIP_CUSTODY_BANK_IN":
                bucket, label = internal, INTERNAL_FLOW["MARKET_TRIP_ENTRY"]
            elif source == "FINANCIAL_OPERATION" and category in ("PRIVATE_OUT", "PRIVATE_IN"):
                bucket, label = internal, "الحساب الخاص (المالك)"                          # the owner's own money: neither income nor expense
            elif source == "FINANCIAL_OPERATION" and category == "SALARY":
                bucket, label = internal, "المرتبات (بند مستقل في مراجعات المدير)"            # owner 2026-11-08: salaries are paid from the payroll section, not an expense
            elif source == "FINANCIAL_OPERATION" and category in ("STAFF_ADVANCE", "CUSTOMER_CUSTODY", "ADVANCE_REPAY", "BORROWED_CASH", "BORROW_REPAY"):
                bucket, label = internal, "سلف وعهد مؤقتة (تعود للمحل)" if category in ("STAFF_ADVANCE", "CUSTOMER_CUSTODY", "ADVANCE_REPAY") else "سلف مستلفة (تُسدد لأصحابها)"                  # money lent and taken back: neither income nor expense
            elif source == "FINANCIAL_OPERATION" and is_retired_category(CASH_LABELS.get(category or "")):
                bucket, label = internal, "فرق فواتير (بند مؤقت قديم)"                  # owner 2026-11-13: a temporary workaround, no longer an expense (the cash really moved: it stays in the account ledgers)
            elif source == "FINANCIAL_OPERATION" and "عميل" in CASH_LABELS.get(category or "", ""):
                bucket, label = internal, "نقدية العملاء (ليست إيرادًا ولا مصروفًا)"                  # owner 2026-10-30: cash that comes from / goes to a customer is not income or expense
            elif source == "FINANCIAL_OPERATION":
                label = CASH_LABELS.get(category or "", "إيداع يدوي" if amount > 0 else "سحب يدوي")
                if category:                                                              # a categorised entry counts on the side of its ORIGINAL direction; its reversal reduces that side
                    direct = m["reference_type"] == "FINANCIAL_OPERATION"
                    item = recorded.setdefault(label, {"in": ZERO2, "out": ZERO2})
                    when = m.get("occurred_at")
                    slot = by_time.setdefault(_dateish(when).strftime("%Y-%m-%d" if daily else "%Y-%m"), {"in": ZERO2, "out": ZERO2}) if when else None
                    if (amount < 0) == direct:
                        recorded_out += -amount
                        item["out"] += -amount
                        if slot:
                            slot["out"] += -amount
                    else:
                        recorded_in += amount
                        item["in"] += amount
                        if slot:
                            slot["in"] += amount
            else:
                label = FLOW_LABELS.get(source) or m["type_name"] or "حركة أخرى"
            row = bucket.setdefault(label, {"in": ZERO2, "out": ZERO2})
            if amount > 0:
                row["in"] += amount
            else:
                row["out"] += -amount
        market_rows, market_note = [], ""
        reader = getattr(repo, "market_expenses", None)
        if reader:
            if gate("MARKET_TRIP_MANAGE"):
                # owner 2026-11-08: an expense paid from the market custody posts no cash / bank movement (the cash stays in custody), so it is read from its own document. A reversed one is not counted.
                label = "مصروف السوق"
                for r in reader(start, end):
                    if r["reversal_id"]:
                        continue
                    amount = _dec(r["amount"])
                    item = recorded.setdefault(label, {"in": ZERO2, "out": ZERO2})
                    item["out"] += amount
                    recorded_out += amount
                    slot = by_time.setdefault(_dateish(r["doc_date"]).strftime("%Y-%m-%d" if daily else "%Y-%m"), {"in": ZERO2, "out": ZERO2})
                    slot["out"] += amount
                    market_rows.append({"date": _dateish(r["doc_date"]).strftime("%Y-%m-%d"), "trip": f"رحلة {r['trip_id']} • حركة {r['entry_no']}", "description": r["description"] or "", "amount": amount})
            else:
                market_note = " • لا تشمل: مصروف السوق"
        cols = [col("label", "البند"), col("in", "داخل", "money"), col("out", "خارج", "money"), col("net", "الصافي", "money")]

        def rows_of(bucket):
            return [{"label": k, "in": v["in"], "out": v["out"], "net": v["in"] - v["out"]} for k, v in sorted(bucket.items(), key=lambda kv: (-(kv[1]["in"] + kv[1]["out"]), kv[0]))]
        tables = [table("operating", "الإيرادات والمصروفات حسب البند", cols, rows_of(recorded))]
        if market_rows:
            tables.append(table("market_expenses", "تفصيل مصروف السوق", [col("date", "التاريخ"), col("trip", "الرحلة"), col("description", "البيان"), col("amount", "المبلغ", "money")], market_rows))
        reader = getattr(repo, "sales_invoices", None)
        if reader and gate("INVOICE_VIEW"):
            # owner 2026-11-05: an invoice that moved no (or only part of its) money still shows with its FULL total: the part left on the customer's account is the «خارج»
            # (the customer owes it), the real money received / paid is the matching «المقاصة». Display only: no cash movement is invented, nothing here is income or expense.
            ledger_rows = []
            for r in reader(start, end):
                if r["origin"] == "LEGACY" or r["status"] != "FINALIZED" or r["reversal_id"] is not None:
                    continue
                sell, buy = _dec(r["sell_total"] or 0), _dec(r["buy_total"] or 0)
                total_amount = sell if r["kind"] == "SALE" else buy if r["kind"] == "OLD_GOLD_PURCHASE" else abs(sell - buy)
                account, money = _dec(r["account_delta"]), _dec(r["money_in"]) - _dec(r["money_out"])
                if account == 0 and money != 0:
                    continue                                                                   # fully settled in real money: it is already in the treasury movements
                if account == 0:
                    account = total_amount if r["kind"] != "OLD_GOLD_PURCHASE" else -total_amount
                ledger_rows.append({"number": r["number"], "customer": r["customer_name"] or "", "total": total_amount, "in": -account if account < 0 else ZERO2,
                                    "out": account if account > 0 else ZERO2, "offset": money})
            if ledger_rows:
                tables.append(table("on_account", "فواتير على حساب العميل (مقاصة)",
                                    [col("number", "رقم الفاتورة"), col("customer", "العميل"), col("total", "إجمالي الفاتورة", "money"), col("out", "خارج (على العميل)", "money"),
                                     col("in", "داخل (للعميل)", "money"), col("offset", "المقاصة (نقدي فعلي)", "money")], ledger_rows))
        missing = [name for right, name in (("CASH_VIEW", "النقدية"), ("BANK_VIEW", "البنوك والمحافظ")) if not gate(right)]
        for name in missing:
            tables.append(self._unavailable("missing_" + name, name, "ليست لديك صلاحية عرض هذا القسم: الأرقام لا تشملها."))
        note = ((" • لا تشمل: " + "، ".join(missing)) if missing else "") + market_note
        bars = [{"key": "expenses", "title": "المصروفات حسب البند", "tone": "payable",
                 "rows": sorted(({"label": k, "value": v["out"] - v["in"]} for k, v in recorded.items() if v["out"] - v["in"] > 0), key=lambda r: (-r["value"], r["label"]))},
                {"key": "income", "title": "الإيرادات حسب البند", "tone": "receivable",
                 "rows": sorted(({"label": k, "value": v["in"] - v["out"]} for k, v in recorded.items() if v["in"] - v["out"] > 0), key=lambda r: (-r["value"], r["label"]))}]
        unit = "اليوم" if daily else "الشهر"
        timeline = sorted(by_time.items())                                                  # chronological, never re-sorted by size
        if len(timeline) >= 1:
            bars = [{"key": "cashflow_in_time", "title": f"الإيرادات المسجلة حسب {unit}", "tone": "receivable", "rows": [{"label": k, "value": v["in"]} for k, v in timeline if v["in"]]},
                    {"key": "cashflow_out_time", "title": f"المصروفات المسجلة حسب {unit}", "tone": "payable", "rows": [{"label": k, "value": v["out"]} for k, v in timeline if v["out"]]},
                    {"key": "cashflow_net_time", "title": f"الصافي (إيرادات − مصروفات) حسب {unit}", "rows": [{"label": k, "value": v["in"] - v["out"]} for k, v in timeline if v["in"] != v["out"]]}] + bars
            bars = [b for b in bars if b["rows"]]
        totals = [total(report_labels.RECORDED_EXPENSE, recorded_out, "money", "إيجار، مرتبات، كهرباء، نقل، صيانة، ضيافة... من حركة الخزنة + مصروف السوق" + note, "recorded", tone="payable"),
                  total(report_labels.RECORDED_INCOME, recorded_in, "money", "إيرادات مسجلة يدويًا من حركة الخزنة" + note, "recorded", tone="receivable"),
                  total("الصافي", recorded_in - recorded_out, "money", "الإيرادات − المصروفات المسجلة", "recorded")]
        meaning = ["بنود المصروفات والإيرادات المسجّلة من «حركة نقدية جديدة» في حركة النقدية فقط. الإلغاء والتصحيح يُحسبان على نفس بند الأصل فيُخصمان منه.",
                   "مصروفات السوق (المدفوعة من عهدة السوق) تظهر هنا بند «مصروف السوق» رغم أنها لا تمس الخزنة. المبيعات ودفعات العملاء وتحويلات الحسابات وبقية عهدة السوق ليست من هذه البنود ولا تظهر هنا. والنقدية الداخلة من عميل أو الخارجة لعميل لا تُحسب إيرادًا ولا مصروفًا."]
        income_names = getattr(repo, "income_category_names", None)
        return {"meaning": meaning, "tables": tables, "totals": totals, "bars": bars, "income_labels": income_names() if income_names else None}

    # ------------------------------------------------------------------ 8. gold profit (owner definition): the gold at the end of the period minus the gold at its start, in 21K equivalent
    @staticmethod
    def _sell21_prices(repo):
        """price_of(day): the stored SHOP_SELL price of 21K of that day, otherwise the latest earlier one, otherwise the earliest later one; None when no price is stored at all
        (owner 2026-11-12: the shop's money buys gold at the selling price). Shared by «الذهب في المحل», «ربح الذهب» and the KPI so they never disagree."""
        prices = {}

        def as_date(value):
            value = _dateish(value)
            return value.date() if isinstance(value, datetime) else value
        if repo.has_table("gold_price_history_legacy"):
            for r in repo.gold_price_history_legacy():
                if int(r["karat_value"]) == 21 and r["sell"] is not None:
                    prices[as_date(r["day"])] = _dec(r["sell"])
        for r in repo.gold_price_daily():
            if int(r["karat_value"]) == 21 and r["sell"] is not None:
                prices[as_date(r["day"])] = _dec(r["sell"])
        known = sorted(prices)

        def price_of(day):
            if day in prices:
                return prices[day]
            before = [d for d in known if d < day]
            after = [d for d in known if d > day]
            return prices[before[-1]] if before else prices[after[0]] if after else None
        return price_of

    @staticmethod
    def _with_money(sheet, price_of):
        """One stocktaking sheet with its money as gold: {money (cash + bank), price (SHOP_SELL 21 of the sheet's day), money_gold (money / price, 21K grams, 0.001 HALF_UP),
        total (the sheet's gold, already net of the suppliers, + money_gold)}. Without a stored price money_gold and total are None, never a zero."""
        taken = _dateish(sheet["taken_at"])
        day = taken.date() if isinstance(taken, datetime) else taken
        money = _dec(sheet["cash_egp"]) + _dec(sheet["bank_egp"])
        price = price_of(day)
        as_gold = None if price is None or price <= 0 else (money / price).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        return {"money": money, "price": price, "money_gold": as_gold, "total": None if as_gold is None else _dec(sheet["gold_total_eq21"]) + as_gold}

    @staticmethod
    def _with_debts(sheet, price_of, repo=None):
        """`_with_money` PLUS the money the shop owes (owner 2026-11-24: «ربح الذهب» must take away the money we owe: customers' credit, the suppliers' making account, a marketer's negative cash).
        Adds {debts (EGP), debts_gold (debts / the same SHOP_SELL 21K price, 0.001 HALF_UP), total = gold + money_gold - debts_gold}. A sheet taken before migration 107 recorded no debts (NULL): debts,
        debts_gold and total are None - never a zero - so the profit that needs it is «غير متاح»; `gross_total` keeps the figure without the debts for information."""
        base = ReportService._with_money(sheet, price_of)
        columns = [sheet.get(key) for key in snapshot_math.DEBTS]
        rebuilt = False
        ledger_debts = getattr(repo, "debts_as_of", None) if repo is not None else None
        if any(v is None for v in columns) and callable(ledger_debts):
            # owner 2026-11-29: a sheet taken before migration 107 stored no debts, which made the whole period "before the debts" and the profit absurd (the customers' credit that grew in the period
            # counted as profit). The ledgers are dated and append-only, so the debts AT THE SHEET'S TIME are read from them: a real figure, never a zero and never an estimate.
            found = snapshot_math.debts_figures(ledger_debts(sheet["taken_at"]))
            columns, rebuilt = [found[key] for key in snapshot_math.DEBTS], True
        debts = None if any(v is None for v in columns) else sum((_dec(v) for v in columns), Decimal(0))
        price = base["price"]
        debts_gold = None if debts is None or price is None or price <= 0 else (debts / price).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        total = None if base["total"] is None or debts_gold is None else base["total"] - debts_gold
        # owner 2026-11-29 (corrected the same day): the customers' debts that ENTERED from 1 Nov 2026 are shown as INFORMATION in 21K grams and are NOT inside the total (the rule stays
        # gold + money as gold - what we owe). Read from the dated ledger at the sheet's time for EVERY sheet; a repository without the read, or a sheet before the cut-off, gives 0.
        receivable = receivable_gold = None
        ledger_since = getattr(repo, "customer_ledger_since", None) if repo is not None else None
        if callable(ledger_since):
            receivable = Decimal("0.00")                                                            # a sheet before the cut-off: no debt has entered yet
            if sheet["taken_at"] >= snapshot_math.NEW_DEBTS_FROM:
                receivable = snapshot_math.new_customer_debts(ledger_since(sheet["taken_at"], snapshot_math.NEW_DEBTS_FROM)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            receivable_gold = None if price is None or price <= 0 else (receivable / price).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP)
        return {**base, "debts": debts, "debts_gold": debts_gold, "gross_total": base["total"], "total": total, "debts_rebuilt": rebuilt, "receivable": receivable, "receivable_gold": receivable_gold}

    def _profit(self, repo, gate, filters, start, end):
        """The owner's definition (2026-11-12, replacing the gold-only figure): profit = how much the shop's gold GREW over the period, in 21K-equivalent grams, where the shop's gold is the
        consolidated position (stock, Scrap, bars, market custody, marketer and intermediary holdings) plus the NET supplier gold (what the suppliers hold for the shop counts, what the shop
        owes is subtracted) PLUS its money (cash + bank) converted to gold at that day's SHOP_SELL 21K price: gold sold for cash or bought with cash is then no profit or loss by itself.
        The two figures come from stored stocktaking sheets (position snapshots), never from a recomputed history; the gold-only change stays shown apart."""
        if not repo.has_table("position_snapshots"):
            return {"meaning": [], "tables": [self._unavailable("missing", "بيانات غير متاحة", "جدول لقطات الرصيد غير موجود في مستوى قاعدة البيانات الحالي: طبّق التحديثات.")], "totals": []}
        sheets = [{**dict(r), "taken_at": _dateish(r["taken_at"])} for r in repo.position_snapshots()]
        opening, closing, problem = snapshot_math.choose(sheets, start, end)
        if problem == "SAME_SNAPSHOT":                                                       # owner 2026-12-01: one sheet in the period (today): measure from the first sheet by itself
            widened = snapshot_math.since_first(sheets, start, end)
            if widened:
                (opening, closing), problem = widened, None
        meaning = ["ربح الذهب = (ذهب آخر الفترة + فلوسها بالذهب − الفلوس اللي علينا بالذهب) − (ذهب أول الفترة + فلوسها بالذهب − الفلوس اللي علينا بالذهب)، بجرام مكافئ عيار 21. الذهب: مخزون + كسر + سبائك + عهدة السوق + ذهب المسوقجية + ذهب الموردين (لنا موجب وعلينا سالب).",
                   "الفلوس بالذهب = (الكاش + البنوك) ÷ سعر بيع المحل لعيار 21 في يوم الجرد؛ فبيع ذهب بكاش أو شراء ذهب بكاش لا يظهر ربحًا أو خسارة لوحده.",
                   "الفلوس اللي علينا = رصيد العملاء «للعميل» + مصنعية الموردين المستحقة (صافي) + رصيد المسوقجي السالب؛ تُحوَّل لذهب بنفس سعر بيع 21 وتُخصم. تُسجَّل في كل جرد جديد؛ والجرد القديم (قبل تسجيلها) تُحسب ديونه من دفاتر الحسابات حتى وقت الجرد.",
                   "ديون العملاء لنا (للمعلومية فقط، لا تدخل في الربح): ما بقي على العملاء من الديون التي دخلت من أول نوفمبر 2026 فقط (الأرصدة الأقدم لا تُحسب)؛ يُسدَّد الأقدم أولًا وأي رصيد دائن للعميل يُستهلك قبل أي دين جديد. تُقرأ من دفتر العملاء المؤرَّخ عند وقت كل جرد وتُحوَّل لذهب عيار 21 بنفس سعر بيع 21.",
                   "الأرقام من لقطات الرصيد (جرد يُحفظ أول فتح للبرنامج كل يوم)، وليست إعادة حساب لتاريخ قديم. تغير الذهب الفعلي بدون الفلوس ظاهر لوحده للمعلومية."]
        notes = {"NO_SNAPSHOT": "لا توجد لقطات رصيد: سجّل الرصيد الافتتاحي من الإعدادات.", "NO_CLOSING": "لا توجد لقطة تغطي نهاية هذه الفترة.",
                 "SAME_SNAPSHOT": "يوجد جرد واحد فقط لهذه الفترة، فلا يمكن قياس الفرق: اختر فترة أطول أو خذ لقطة جديدة."}
        if problem:
            return {"meaning": meaning, "tables": [self._unavailable("profit", "ربح الذهب", notes[problem])],
                    "totals": [total("ربح الذهب (مكافئ 21)", "غير متاح", "text", notes[problem], "profit", tone="deadcash")]}
        diff = snapshot_math.profit(opening, closing)

        def day(row):
            return _dateish(row["taken_at"]).strftime("%Y-%m-%d %H:%M")
        early = " • تنبيه: الفترة تبدأ قبل أول جرد فاستُخدم أول جرد كمرجع" if opening["before_first"] else ""
        if opening.get("since_first"):
            early = f" • الفترة المختارة فيها جرد واحد فقط، فعُرض الربح تلقائيًا من أول جرد ({day(opening)[:10]}): ليس ربح يوم واحد"
        grams_text = lambda v: f"{v:+,.3f} جرام" if v else "0.000 جرام"
        money_text = lambda v: f"{v:+,.2f} ج" if v else "0.00 ج"
        price_of = self._sell21_prices(repo)
        first, last = self._with_debts(opening, price_of, repo), self._with_debts(closing, price_of, repo)
        if first["total"] is not None and last["total"] is not None:
            change = last["total"] - first["total"]
            from_ledgers = " و".join(name for name, sheet in (("أول", first), ("آخر", last)) if sheet["debts_rebuilt"])
            ledger_note = f" • ديون جرد {from_ledgers} الفترة محسوبة من دفاتر العملاء والموردين حتى وقت الجرد (الجرد نفسه سُجّل قبل تسجيل الديون)" if from_ledgers else ""
            info = first["receivable_gold"] is not None and last["receivable_gold"] is not None
            headline = [total("ربح الذهب (مكافئ 21)", grams_text(change), "text", f"ذهب + فلوس بالذهب − الفلوس اللي علينا: من جرد {day(opening)} إلى جرد {day(closing)}{early}{ledger_note}", "profit", tone="receivable" if change >= 0 else "payable"),
                        total("أول الفترة (بعد خصم الفلوس اللي علينا)", f"{first['total']:,.3f} جرام", "text", f"جرد {day(opening)} • سعر بيع 21 {first['price']:,.0f}", "ends"),
                        total("آخر الفترة (بعد خصم الفلوس اللي علينا)", f"{last['total']:,.3f} جرام", "text", f"جرد {day(closing)} • سعر بيع 21 {last['price']:,.0f}", "ends"),
                        total("الفلوس اللي علينا — التغير", money_text(last["debts"] - first["debts"]), "text", f"أول {first['debts']:,.2f} → آخر {last['debts']:,.2f} ج (عملاء + موردين + مسوقجي)", "ends")]
            if info:
                headline.append(total("ديون العملاء لنا (من 1 نوفمبر 2026) — للمعلومية", f"{last['receivable_gold']:,.3f} جرام عيار 21", "text",
                                      f"أول {first['receivable_gold']:,.3f} → آخر {last['receivable_gold']:,.3f} جرام • {first['receivable']:,.2f} → {last['receivable']:,.2f} ج (المتبقي من الديون اللي دخلت من أول نوفمبر 2026، السداد يخصم من الأقدم) • لا تدخل في الربح", "ends"))
        elif first["gross_total"] is not None and last["gross_total"] is not None:
            # owner 2026-11-25: the debts are recorded from the first sheet taken after migration 107; an older boundary sheet has none and is NOT estimated -> the period shows the change BEFORE the debts, named so
            missing = " و".join(name for name, sheet in (("أول", first), ("آخر", last)) if sheet["total"] is None)
            change = last["gross_total"] - first["gross_total"]
            note = f"قبل خصم الفلوس اللي علينا: جرد {missing} الفترة سُجّل قبل تسجيل الديون فلم تُخصم من أي طرف. الخصم يبدأ في الفترات التي تبدأ من أول جرد مسجّل فيه الديون. من جرد {day(opening)} إلى جرد {day(closing)}{early}"
            headline = [total("ربح الذهب (مكافئ 21) — قبل خصم الفلوس اللي علينا", grams_text(change), "text", note, "profit", tone="receivable" if change >= 0 else "payable")]
        else:
            headline = [total("ربح الذهب (مكافئ 21)", "غير متاح", "text", "لا يوجد سعر بيع عيار 21 مخزن لتحويل الفلوس لذهب.", "profit", tone="deadcash")]
        totals = headline + [
            total("الذهب الفعلي بدون الفلوس — التغير", grams_text(diff["gold_total_eq21"]), "text", f"من {_dec(opening['gold_total_eq21']):,.3f} إلى {_dec(closing['gold_total_eq21']):,.3f} جرام (للمعلومية)", "ends"),
            total("الكاش (الخزنة) — التغير", money_text(diff["cash_egp"]), "text", f"أول {_dec(opening['cash_egp']):,.2f} → آخر {_dec(closing['cash_egp']):,.2f} ج", "cash"),
            total("البنوك والمحافظ — التغير", money_text(diff["bank_egp"]), "text", f"أول {_dec(opening['bank_egp']):,.2f} → آخر {_dec(closing['bank_egp']):,.2f} ج", "cash")]
        labels = (("gold_shop_eq21", "مخزون وكسر وسبائك المحل"), ("gold_custody_eq21", "عهدة السوق"), ("gold_intermediary_eq21", "ذهب المسوقجية"),
                  ("gold_suppliers_eq21", "ذهب الموردين (صافي)"), ("gold_total_eq21", "الذهب الفعلي"))
        rows = [{"part": label, "opening": _dec(opening[key]), "closing": _dec(closing[key]), "change": diff[key]} for key, label in labels]
        if first["money_gold"] is not None and last["money_gold"] is not None:
            rows.append({"part": "الفلوس بالذهب (كاش + بنوك ÷ سعر بيع 21)", "opening": first["money_gold"], "closing": last["money_gold"], "change": last["money_gold"] - first["money_gold"]})
            if first["total"] is not None and last["total"] is not None:
                rows.append({"part": "الفلوس اللي علينا بالذهب (عملاء + موردين + مسوقجي ÷ سعر بيع 21)", "opening": -first["debts_gold"], "closing": -last["debts_gold"], "change": first["debts_gold"] - last["debts_gold"]})
                rows.append({"part": "الإجمالي (ذهب + فلوس بالذهب − الفلوس اللي علينا)", "opening": first["total"], "closing": last["total"], "change": last["total"] - first["total"]})
                if first["receivable_gold"] is not None and last["receivable_gold"] is not None:
                    rows.append({"part": "للمعلومية فقط (خارج الإجمالي): ديون العملاء لنا من 1 نوفمبر 2026 بالذهب عيار 21", "opening": first["receivable_gold"], "closing": last["receivable_gold"], "change": last["receivable_gold"] - first["receivable_gold"]})
        unknown = _dec(closing.get("unknown_grams") or 0)
        if unknown:
            rows.append({"part": "جرامات بعيار غير معلوم (خارج الإجمالي)", "opening": _dec(opening.get("unknown_grams") or 0), "closing": unknown, "change": unknown - _dec(opening.get("unknown_grams") or 0)})
        tables = [table("parts", "مكونات الذهب (جرام مكافئ عيار 21)", [col("part", "البند"), col("opening", "أول الفترة", "eq21"), col("closing", "آخر الفترة", "eq21"), col("change", "التغير", "eq21")], rows)]
        return {"meaning": meaning, "tables": tables, "totals": totals}

    # ------------------------------------------------------------------ 8b. gold in the shop over time (owner request 2026-11-03): does the gold of the shop grow or shrink?
    def _goldflow(self, repo, gate, filters, start, end):
        """One line over time of ALL the gold the shop has: the stocktaking sheets' gold (stock, Scrap, bars, custody, intermediaries, net suppliers; 21K-equivalent grams) PLUS the money in the shop
        (cash + bank) converted to 21K grams at that day's SHOP_SELL 21K price (owner 2026-11-12: money buys gold at the selling price). The answer the owner wants: is the gold increasing or not. Sheets come from the stored position snapshots (the first sheet
        of each day); the price of a day is the stored price of that day, otherwise the latest earlier one, otherwise the earliest later one. A day without any stored price shows no money-as-gold figure,
        never a zero."""
        meaning = ["الذهب في المحل = ذهب لقطات الجرد (مخزون + كسر + سبائك + عهدة السوق + ذهب المسوقجية + صافي الموردين) بجرام مكافئ عيار 21، زائد الفلوس الموجودة (كاش + بنوك) محوّلة لذهب.",
                   "تحويل الفلوس لذهب = (الكاش + البنوك) ÷ سعر بيع المحل لعيار 21 في نفس اليوم؛ فتغير سعر الذهب وحده يغيّر جزء الفلوس، لذلك الذهب الفعلي يظهر في خط مستقل.",
                   "كل نقطة هي أول جرد في اليوم (الجرد يُحفظ أول فتح للبرنامج كل يوم)؛ لا يُعاد حساب تاريخ قديم."]
        if not repo.has_table("position_snapshots"):
            return {"meaning": meaning, "tables": [self._unavailable("goldflow", "الذهب في المحل", "جدول لقطات الرصيد غير موجود في مستوى قاعدة البيانات الحالي: طبّق التحديثات.")], "totals": [], "lines": []}
        sheets = [{**dict(r), "taken_at": _dateish(r["taken_at"])} for r in repo.position_snapshots()]
        by_day = {}
        for r in sorted(sheets, key=lambda r: (r["taken_at"], int(r["id"]))):
            by_day.setdefault(r["taken_at"].date(), r)                                      # the first sheet of each day
        days = sorted(d for d in by_day if start.date() <= d < end.date())
        earlier = [d for d in sorted(by_day) if d < start.date()]
        if earlier:
            days.insert(0, earlier[-1])                                                     # the sheet that stands for the start of the period
        price_of = self._sell21_prices(repo)
        points = [{"day": day, "gold": _dec(by_day[day]["gold_total_eq21"]), **self._with_money(by_day[day], price_of)} for day in days]
        if len(points) < 2:
            note = "لا توجد لقطات جرد كافية: سجّل الرصيد الافتتاحي من مراجعات المدير، وسيُحفظ جرد جديد كل يوم." if not points else "يوجد جرد واحد فقط في هذه الفترة، فلا يمكن رسم حركة: اختر فترة أطول."
            return {"meaning": meaning, "tables": [self._unavailable("goldflow", "الذهب في المحل", note)], "totals": [total("الذهب في المحل", "غير متاح", "text", note, "goldflow", tone="deadcash")], "lines": []}
        first, last = points[0], points[-1]
        gold_change = last["gold"] - first["gold"]
        both = first["total"] is not None and last["total"] is not None
        total_change = (last["total"] - first["total"]) if both else None
        money_change = (last["money_gold"] - first["money_gold"]) if both else None
        grams_text = lambda v: f"{v:+,.3f} جرام" if v else "0.000 جرام"
        verdict = lambda v: "الذهب زاد" if v > 0 else "الذهب نقص" if v < 0 else "الذهب ثابت"
        cards = []
        if both:
            cards.append(total(verdict(total_change), grams_text(total_change), "text", f"إجمالي الذهب + الفلوس بالذهب: من {first['day']:%Y-%m-%d} ({first['total']:,.3f}) إلى {last['day']:%Y-%m-%d} ({last['total']:,.3f}) جرام مكافئ 21", "goldflow", tone="receivable" if total_change >= 0 else "payable"))
            cards.append(total("الذهب في المحل الآن (ذهب + فلوس)", f"{last['total']:,.3f} جرام", "text", f"آخر جرد {last['day']:%Y-%m-%d}", "goldflow"))
        cards.append(total("الذهب الفعلي: " + verdict(gold_change).replace("الذهب ", ""), grams_text(gold_change), "text", f"مخزون + كسر + سبائك + عهدة + مسوقجية + موردين: من {first['gold']:,.3f} إلى {last['gold']:,.3f} جرام", "goldflow", tone="receivable" if gold_change >= 0 else "payable"))
        if both:
            cards.append(total("الفلوس بالذهب — التغير", grams_text(money_change), "text", f"كاش + بنوك بسعر بيع عيار 21 كل يوم: من {first['money_gold']:,.3f} إلى {last['money_gold']:,.3f} جرام (يتأثر بسعر الذهب)", "goldflow"))
        labels = [f"{p['day']:%m-%d}" for p in points]
        series = [{"name": "الذهب الفعلي", "tone": "gold", "values": [p["gold"] for p in points]}]
        if all(p["total"] is not None for p in points):
            series.append({"name": "الذهب + الفلوس بالذهب", "tone": "total", "values": [p["total"] for p in points]})
        rows, previous = [], None
        for p in points:
            rows.append({"day": p["day"], "gold": p["gold"], "money": p["money"], "price": p["price"], "money_gold": p["money_gold"], "total": p["total"],
                         "change": None if previous is None or p["total"] is None or previous["total"] is None else p["total"] - previous["total"]})
            previous = p
        cols = [col("day", "اليوم", "date"), col("gold", "الذهب الفعلي (جرام 21)", "eq21"), col("money", "الفلوس (كاش + بنوك)", "money"), col("price", "سعر بيع 21", "rate"),
                col("money_gold", "الفلوس بالذهب (جرام 21)", "eq21"), col("total", "الإجمالي (جرام 21)", "eq21"), col("change", "تغير الإجمالي عن اليوم السابق", "eq21")]
        return {"meaning": meaning, "tables": [table("goldflow", "الذهب في المحل يوميًا", cols, rows)], "totals": cards,
                "lines": [{"key": "goldflow", "title": "الذهب في المحل (جرام مكافئ عيار 21)", "labels": labels, "series": series}]}

    # ------------------------------------------------------------------ 7. market custody: ONE total of loss (owner: totals only, no detail tables)
    def _market(self, repo, gate, filters, start, end):
        """Read only. The owner wants only the TOTAL of the loss: the melt loss (weight loss + fineness loss), the crucible loss and the market loss, all in 21K-equivalent grams so the
        karats can be added (the bar is already in 21K-equivalent grams; unmelted gold and logo are converted grams x karat / 21, posted once per line at 0.001 g). Documents sit in the
        period by their OWN date; reversed documents are not counted (their number is shown apart). A missing table is «غير متاح», never a zero."""
        first, last = start.date(), (end - timedelta(days=1)).date()
        until = last + timedelta(days=1)
        meaning = ["هذا التقرير أرقام إجمالية فقط للفقد والخسية، كلها بمكافئ عيار 21 حتى يمكن جمع الأعيار.",
                   "المستندات المعكوسة لا تدخل الإجماليات (عددها يظهر منفصلًا). كل مستند يُحسب في الفترة بتاريخه الفعلي. الفقد السالب = زيادة.",
                   "المصروفات وإعدام النقدية ليست فقد ذهب فلا تظهر هنا."]
        rows, totals = [], []
        melt_weight = melt_fineness = crucible = market = ZERO3
        reversed_count = 0
        unavailable = []
        by_time = {}                                                                        # the total loss over TIME (a day each for a short period, else a month each)
        daily = (end - start).days <= 35

        def stamp(row, grams_):
            if row.get("doc_date"):
                slot = _dateish(row["doc_date"]).strftime("%Y-%m-%d" if daily else "%Y-%m")
                by_time[slot] = by_time.get(slot, ZERO3) + grams_
        if repo.has_table("market_trip_settle_melts"):
            for m in repo.trip_melts(first, until):
                if m["reversal_id"]:
                    reversed_count += 1
                    continue
                melt_weight += _dec(m["weight_loss_eq21"])
                melt_fineness += _dec(m["fineness_loss_eq21"])
                stamp(m, _dec(m["weight_loss_eq21"]) + _dec(m["fineness_loss_eq21"]))
        else:
            unavailable.append("السبك")
        if repo.has_table("market_trip_settle_lines"):
            for l in repo.trip_settle_lines(first, until):
                if l["entry_kind"] != "ST_LOSS":
                    continue
                if l["reversal_id"]:
                    reversed_count += 1
                    continue
                grams_ = _dec(l["weight_grams"])
                if l["source"] != "BAR":
                    grams_ = eq21_math.post(eq21_math.analytical(grams_, eq21_math.MASTER_KARAT, int(l["karat_value"])))
                stamp(l, grams_)
                if l["classification"] == "CRUCIBLE":
                    crucible += grams_
                else:
                    market += grams_
        else:
            unavailable.append("الخسية")
        melt_total = melt_weight + melt_fineness
        grand = melt_total + crucible + market
        for label, value in (("فاقد السبك — وزن", melt_weight), ("فاقد السبك — عيار", melt_fineness), ("إجمالي فاقد السبك", melt_total), ("خسية البوتقة", crucible), ("خسية السوق", market),
                             ("إجمالي الفقد والخسية", grand)):
            rows.append({"label": label, "grams": value})
        tables = [table("summary", "الفقد والخسية (مكافئ عيار 21)", [col("label", "البند"), col("grams", "جرام مكافئ عيار 21", "eq21")], rows)]
        if unavailable:
            tables.append(self._unavailable("missing", "بيانات غير متاحة", "جداول غير موجودة في مستوى قاعدة البيانات الحالي: " + "، ".join(unavailable) + " — الإجمالي ناقص."))
        incomplete = (" • ناقص: " + "، ".join(unavailable)) if unavailable else ""

        def gram_card(label, value, note, group):
            return total(label, f"{value:,.3f} جرام", "text", ("زيادة (سالب = زيادة)" if value < 0 else note) + incomplete, group)
        totals = [gram_card("فاقد السبك", melt_total, f"وزن {melt_weight:,.3f} + عيار {melt_fineness:,.3f} (مكافئ عيار 21)", "losses"),
                  gram_card("خسية البوتقة", crucible, "مكافئ عيار 21", "losses"),
                  gram_card("خسية السوق", market, "مكافئ عيار 21", "losses"),
                  total("إجمالي الفقد والخسية", f"{grand:,.3f} جرام", "text", "فاقد السبك + خسية البوتقة + خسية السوق" + (f" • {reversed_count} مستند معكوس غير محسوب" if reversed_count else "") + incomplete, "grand", tone="deadcash")]
        bars = [{"key": "market_loss", "title": "الفقد والخسية (جرام مكافئ عيار 21)", "kind": "grams", "tone": "payable",
                 "rows": [r for r in ({"label": "فاقد السبك", "value": melt_total}, {"label": "خسية البوتقة", "value": crucible}, {"label": "خسية السوق", "value": market}) if r["value"]]}]
        bars.append({"key": "market_loss_time", "title": f"الفقد والخسية حسب {'اليوم' if daily else 'الشهر'} (جرام مكافئ عيار 21)", "kind": "grams", "tone": "payable",
                     "rows": [{"label": k, "value": v} for k, v in sorted(by_time.items()) if v]})          # chronological, never re-sorted by size
        return {"meaning": meaning, "tables": tables, "totals": totals, "bars": [b for b in bars if b["rows"]]}

    # ------------------------------------------------------------------ 1. sales and returns
    def _sales_documents(self, repo, start, end):
        """Every invoice, return and exchange of the period as one list of documents (flags `reversed` / `effective` set; each carries its `customer_id` as a string or None). The sales report
        and the places report both read their documents from here, so their figures cannot drift apart."""
        docs = []
        changes = invoice_amount_rules.read(repo)[0]                # owner 2026-11-12: an invoice counts at the amount of its LATEST settlement correction
        for r in repo.sales_invoices(start, end):
            kind = r["kind"]
            legacy = r["origin"] == "LEGACY"
            sell = None if r["sell_total"] is None else _dec(r["sell_total"])
            buy = None if r["buy_total"] is None else _dec(r["buy_total"])
            payments = int(r.get("payment_count") or 0)
            ledger = int(r.get("account_count") or 0)
            docs.append({"doc": "INVOICE", "kind": kind, "id": str(r["id"]), "customer_id": _id_text(r["customer_id"]), "number": r["number"], "date": _dateish(r["doc_date"]), "customer": r["customer_name"] or "", "legacy": legacy,
                         # NULL stays NULL. For a LEGACY invoice the kind is only INFERRED from its saved lines (no purchase line => «SALE»), and a missing historical line proves
                         # nothing: both stored amounts are taken as stored (NULL = unknown, a stored 0 = proven zero), whatever the inferred kind. For a NATIVE invoice the
                         # kind is authoritative: the side that does not belong to it is a proven zero.
                         "sales": sell if legacy else (sell if kind in ("SALE", "MIXED") else ZERO2),
                         "oldgold": buy if legacy else (buy if kind in ("MIXED", "OLD_GOLD_PURCHASE") else ZERO2),
                         "returns": ZERO2, "exchange": ZERO2,
                         # a legacy invoice with no payment row / no ledger row carries no EVIDENCE of how it was paid: unknown, not zero (a native one with none is a proven zero)
                         "in": None if legacy and payments == 0 else _dec(r["money_in"]), "out": None if legacy and payments == 0 else _dec(r["money_out"]),
                         "account": None if legacy and ledger == 0 else _dec(r["account_delta"]),
                         "voided": r["status"] == "VOIDED", "reversal_id": r["reversal_id"], "reversal_at": r["reversal_at"], "source": None})
            change = changes.get(str(r["id"]))
            if change and not legacy:
                d, side = docs[-1], "sales" if change["direction"] == "IN" else "oldgold"
                d[side] += change["delta"]                           # the amount moved by the FCs (the money is on the side the invoice settles)
                if change["direction"] == "IN":
                    d["in"] += change["money"]                       # what the FCs posted: real money in (signed) and the customer-account part
                else:
                    d["out"] -= change["money"]
                d["account"] += change["account"]
        for r in repo.sales_returns(start, end):
            docs.append({"doc": "RETURN", "kind": "RETURN", "id": str(r["id"]), "customer_id": _id_text(r["customer_id"]), "number": return_code(r["id"]), "date": _dateish(r["doc_date"]), "customer": r["customer_name"] or "", "legacy": False,
                         "sales": ZERO2, "oldgold": ZERO2, "returns": _dec(r["total_amount"]), "exchange": ZERO2, "in": ZERO2, "out": _dec(r["money_paid"]),
                         "account": -_dec(r["account_amount"]), "voided": False, "reversal_id": r["reversal_id"], "reversal_at": r["reversal_at"],
                         "source": {"type": "INVOICE", "id": str(r["source_invoice_id"])}, "source_number": r["source_number"]})
        for r in repo.sales_exchanges(start, end):
            docs.append({"doc": "EXCHANGE", "kind": "EXCHANGE", "id": str(r["id"]), "customer_id": _id_text(r["customer_id"]), "number": exchange_code(r["id"]), "date": _dateish(r["doc_date"]), "customer": r["customer_name"] or "", "legacy": False,
                         "sales": ZERO2, "oldgold": ZERO2, "returns": ZERO2, "exchange": _dec(r["signed_amount"]), "in": _dec(r["money_received"]), "out": _dec(r["money_paid"]),
                         "account": _dec(r["account_signed"]), "voided": False, "reversal_id": r["reversal_id"], "reversal_at": r["reversal_at"],
                         "source": {"type": "INVOICE", "id": str(r["source_invoice_id"])}, "source_number": r["source_number"]})
        for d in docs:
            d["reversed"] = d["reversal_id"] is not None
            d["effective"] = not d["reversed"] and not d["voided"]
        return docs

    def _sales(self, repo, gate, filters, start, end):
        kind_filter = str(filters.get("kind") or "ALL")
        state_filter = str(filters.get("state") or "ALL")
        if kind_filter not in ("ALL", "SALE", "MIXED", "OLD_GOLD_PURCHASE", "RETURN", "EXCHANGE") or state_filter not in ("ALL", "EFFECTIVE", "REVERSED", "VOIDED"):
            raise ReportError("FILTER_INVALID", "فلتر غير صحيح.")
        raw, folded = _text_filter(filters)
        docs = self._sales_documents(repo, start, end)
        kept = [d for d in docs if (kind_filter in ("ALL", d["kind"])) and _matches(folded, raw, d["number"], d["customer"], d.get("source_number"))
                and (state_filter == "ALL" or (state_filter == "EFFECTIVE" and d["effective"]) or (state_filter == "REVERSED" and d["reversed"])
                     or (state_filter == "VOIDED" and d["voided"] and not d["reversed"]))]
        kept.sort(key=lambda d: (d["date"], int(d["id"])), reverse=True)
        eff = [d for d in kept if d["effective"]]
        rev = [d for d in kept if d["reversed"]]
        void = [d for d in kept if d["voided"] and not d["reversed"]]

        def known(items, key):
            return sum((d[key] for d in items if d[key] is not None), ZERO2)

        def unknown(items, key):
            return sum(1 for d in items if d[key] is None)

        def show(value):
            return UNKNOWN_TEXT if value is None else value
        rows = []
        for d in kept:
            state = ("معكوس " + correction_code("FULL_REVERSAL", d["reversal_id"]) + " • " + (d["reversal_at"].strftime("%Y-%m-%d") if d["reversal_at"] else "")) if d["reversed"] \
                else "ملغاة" if d["voided"] else "فعّال"
            if d["legacy"] and any(d[k] is None for k in ("sales", "oldgold", "in", "out", "account")):
                state += " • قديمة: بعض القيم غير معلومة"
            ref = {"type": "INVOICE", "id": d["id"]} if d["doc"] == "INVOICE" else d["source"]
            rows.append({"date": d["date"], "kind": KIND_TEXT.get(d["kind"], d["kind"]), "number": d["number"] + (f" (على فاتورة {d['source_number']})" if d.get("source_number") else ""),
                         "customer": d["customer"], "sales": show(d["sales"]), "oldgold": show(d["oldgold"]), "returns": d["returns"], "exchange": d["exchange"], "in": show(d["in"]),
                         "out": show(d["out"]), "account": show(d["account"]), "state": state, "ref": ref})
        cols = [col("date", "التاريخ الفعلي", "date"), col("kind", "النوع"), col("number", "الرقم"), col("customer", "العميل"), col("sales", "قيمة البيع", "money"),
                col("oldgold", "قيمة شراء الكسر", "money"), col("returns", "قيمة المرتجع", "money"), col("exchange", "فرق الاستبدال", "money"), col("in", "المحصَّل", "money"),
                col("out", "المدفوع للعميل", "money"), col("account", "أثره على حساب العميل", "money"), col("state", "الحالة")]
        sales_total, returns_total = known(eff, "sales"), known(eff, "returns")
        totals = [total("عدد المستندات الفعّالة", len(eff), "count")]
        for label, key, note in ((f"{report_labels.SALES_VALUE} (فعّال)", "sales", "مجموع قيمة فواتير البيع والبيع مع شراء كسر، بغض النظر عن التحصيل"), (f"{report_labels.OLD_GOLD_VALUE} (فعّال)", "oldgold", ""),
                                 (f"{report_labels.RETURN_VALUE} (فعّال)", "returns", ""), ("فرق الاستبدال الصافي (فعّال)", "exchange", "موجب: على العميل، سالب: للعميل — لا يُجمع مع البيع")):
            missing = unknown(eff, key)
            totals.append(total(label + (" — جزئي" if missing else ""), known(eff, key), "money", (note + " • " if note else "") + (f"يستثني {missing} مستندًا قديمًا غير معلوم القيمة" if missing else "")))
        totals.append(total("فرق قيمة البيع والمرتجع" + (" — جزئي" if unknown(eff, "sales") else ""), sales_total - returns_total, "money",
                            "ليس ربحًا: لا تكلفة ولا هامش في هذه المرحلة" + (" • يستثني بيعًا قديمًا غير معلوم" if unknown(eff, "sales") else "")))
        for label, key, note in ((f"{report_labels.COLLECTED} (فعّال)", "in", "حركة نقدية/بنكية مرتبطة بالمستندات؛ لا تساوي بالضرورة قيمة البيع"), ("المدفوع للعملاء (فعّال)", "out", ""),
                                 ("أثر المستندات على حسابات العملاء (فعّال)", "account", "موجب: زاد المستحق على العملاء")):
            missing = unknown(eff, key)
            totals.append(total(label + (" — جزئي" if missing else ""), known(eff, key), "money", (note + " • " if note else "") + (f"يستثني {missing} فاتورة قديمة بلا دليل" if missing else "")))
        incomplete = [d for d in eff if d["legacy"] and any(d[k] is None for k in ("sales", "oldgold", "in", "out", "account"))]
        totals += [total("مستندات قديمة ناقصة المعرفة (عددها)", len(incomplete), "count", "قيمها غير معلومة لا صفر؛ لا يُستنتج بيعها من الصافي ولا تُنشأ لها دفعات"),
                   total("المستندات المعكوسة (عددها)", len(rev), "count", "لا تدخل الإجماليات أعلاه"), total("قيمة البيع المعكوسة", known(rev, "sales"), "money"),
                   total("قيمة المرتجع المعكوسة", known(rev, "returns"), "money"), total("الفواتير الملغاة (عددها)", len(void), "count")]
        reversed_unknown = unknown(rev, "sales")
        if reversed_unknown:                                                    # the reversed total excludes unknown values too: it is partial as well
            for item in totals:
                if item["label"] == "قيمة البيع المعكوسة":
                    item["label"] += " — جزئي"
                    item["note"] = f"يستثني {reversed_unknown} مستندًا قديمًا معكوسًا غير معلوم القيمة"
        meaning = ["التاريخ: تاريخ إتمام كل مستند (الفاتورة: وقت الإتمام، المرتجع والاستبدال: وقت إتمامهما).",
                   "قيمة البيع غير المحصَّل: البيع الآجل أو على الحساب أو المقابل بكسر؛ المحصَّل مأخوذ من دفعات المستند الفعلية كما في سجل الفواتير.",
                   "المرتجع: قيمته كما سُجّلت في مستند المرتجع، وأثره على الحساب يظهر بإشارة حساب العميل (سالب = للعميل).",
                   "المستند المعكوس يظهر برقم العكس وتاريخه ولا يدخل إجماليات الفعّال.",
                   "الفاتورة التي صُحّح مبلغها (تصحيح طريقة التسوية بمبلغ أكثر أو أقل) تُحسب بآخر مبلغ مصحَّح، والفرق على مصنعية البيع أو قيمة شراء الكسر.",
                   "«غير معلوم»: فاتورة قديمة لم يثبت مصدرها هذا التقسيم أو لا دليل على دفعها؛ يُعرض غير معلوم ولا يُحسب صفرًا، والإجمالي المتأثر موسوم «جزئي»."]
        sold_t, back_t, unit = {}, {}, time_slot(start, start, end)[1]
        for d in eff:                                                                       # the effective documents over TIME, by their own effective date
            label = time_slot(d["date"], start, end)[0]
            if d["sales"] is not None:
                sold_t[label] = sold_t.get(label, ZERO2) + d["sales"]
            if d["returns"] is not None:
                back_t[label] = back_t.get(label, ZERO2) + d["returns"]
        time_bars = [{"key": "sales_time", "title": f"قيمة البيع حسب {unit} (جنيه)", "tone": "receivable", "rows": time_rows(sold_t)},
                     {"key": "returns_time", "title": f"قيمة المرتجع حسب {unit} (جنيه)", "tone": "payable", "rows": time_rows(back_t)}]
        bars = [{"key": "sales_compare", "title": "مقارنة قيمة المستندات الفعّالة (جنيه)", "tone": "receivable",
                 "rows": [r for r in ({"label": "البيع", "value": sales_total}, {"label": "شراء الكسر", "value": known(eff, "oldgold")},
                                      {"label": "المرتجع", "value": returns_total}) if r["value"]]}]
        return {"meaning": meaning, "tables": [table("documents", "المستندات", cols, rows, paged=True)], "totals": totals,
                "bars": [b for b in time_bars if b["rows"]] + (bars if bars[0]["rows"] else [])}

    # ------------------------------------------------------------------ places (owner 2026-12-06): net sales per customer town, by month or by year
    def _places(self, repo, gate, filters, start, end):
        """Net sales (sale value minus return value, each on its own date) per customer `place` (المكان). The documents are the sales report's own (`_sales_documents`): effective only, an invoice at
        its latest settlement-corrected amount; old-gold purchases and exchanges are not sales; an unknown legacy amount is left out and counted, never zero. A customer with no place and an
        invoice with no customer are «غير محدد»."""
        group = str(filters.get("group") or "month")
        if group not in ("month", "year"):
            raise ReportError("FILTER_INVALID", "تجميع غير صحيح.")
        buckets = place_buckets(group, start, end)
        if len(buckets) > PLACE_MAX_BUCKETS:
            raise ReportError("PERIOD_TOO_LONG", "الفترة أطول من 36 شهرًا: اختر التجميع السنوي أو فترة أقصر." if group == "month" else "الفترة أطول من 36 سنة: اختر فترة أقصر.")
        label_format = "%Y-%m" if group == "month" else "%Y"
        contributions, unknown_amounts = [], 0
        for d in self._sales_documents(repo, start, end):
            if not d["effective"]:
                continue
            if d["doc"] == "INVOICE" and d["kind"] in ("SALE", "MIXED"):
                if d["sales"] is None:
                    unknown_amounts += 1
                else:
                    contributions.append((d, d["sales"], ZERO2, True))
            elif d["doc"] == "RETURN":
                contributions.append((d, ZERO2, d["returns"], False))
        ids = {int(d["customer_id"]) for d, _, _, _ in contributions if d["customer_id"]}
        raw_place = {str(r["id"]): r["place"] for r in repo.customer_places(ids)} if ids else {}
        places = {}
        for d, sold, back, is_sale in contributions:
            shown = " ".join(str(raw_place.get(d["customer_id"]) or "").split())
            row = places.setdefault(place_key(shown), {"spellings": {}, "sales": ZERO2, "returns": ZERO2, "invoices": 0, "buyers": set(), "buckets": {}})
            if shown:
                row["spellings"][shown] = row["spellings"].get(shown, 0) + 1
            row["sales"] += sold
            row["returns"] += back
            label = _dateish(d["date"]).strftime(label_format)
            row["buckets"][label] = row["buckets"].get(label, ZERO2) + sold - back
            if is_sale:
                row["invoices"] += 1
                if d["customer_id"]:
                    row["buyers"].add(d["customer_id"])
        for row in places.values():
            row["net"] = row["sales"] - row["returns"]
        ranked = sorted(((k, r) for k, r in places.items() if k), key=lambda kr: (-kr[1]["net"], kr[0]))
        name_of = {k: max(r["spellings"].items(), key=lambda kv: (kv[1], kv[0]))[0] for k, r in ranked}
        order = ranked + ([("", places[""])] if "" in places else [])
        net_total = sum((r["net"] for _, r in order), ZERO2)

        def share(value):
            return f"{(value / net_total * 100).quantize(Decimal('0.1'), rounding=ROUND_HALF_UP)}%" if net_total > 0 else "—"
        rows = []
        for key, r in order:
            row = {"place": name_of.get(key, UNKNOWN_PLACE), "net": r["net"], "sales": r["sales"], "returns": r["returns"], "invoices": r["invoices"], "buyers": len(r["buyers"]), "share": share(r["net"])}
            row.update({f"b_{label}": r["buckets"].get(label, ZERO2) for label in buckets})
            rows.append(row)
        cols = [col("place", "البلد"), col("net", "صافي المبيعات", "money"), col("sales", "قيمة البيع", "money"), col("returns", "قيمة المرتجع", "money"), col("invoices", "عدد الفواتير", "count"),
                col("buyers", "عدد العملاء", "count"), col("share", "النسبة")]
        time_cols = [col("place", "البلد")] + [col(f"b_{label}", label, "money") for label in buckets] + [col("net", "الإجمالي", "money")]
        partial = " — جزئي" if unknown_amounts else ""
        totals = [total("صافي المبيعات" + partial, net_total, "money", "قيمة البيع ناقص المرتجع" + (f" • يستثني {unknown_amounts} فاتورة قديمة غير معلومة القيمة" if unknown_amounts else "")),
                  total("عدد البلدان", len(ranked), "count", "بدون «غير محدد»")]
        if ranked:
            totals.append(total("أعلى بلد", f"{name_of[ranked[0][0]]} — {share(ranked[0][1]['net'])}", "text", "من صافي المبيعات"))
        if "" in places:
            unknown_net = places[""]["net"]
            totals.append(total("مبيعات بلا بلد محدد", unknown_net, "money", f"{share(unknown_net)} من الصافي: عميل بلا «مكان» أو فاتورة بلا عميل"))
        top = [{"label": name_of[k], "value": r["net"]} for k, r in ranked if r["net"] > 0]                      # a bar is a length: a place with a negative net stays in the table only
        rest = top[PLACE_RANK_LIMIT:]
        rank_rows = top[:PLACE_RANK_LIMIT] + ([{"label": "أخرى", "value": sum((x["value"] for x in rest), ZERO2)}] if rest else [])
        bars = [{"key": "places_rank", "title": "ترتيب البلدان بصافي المبيعات (جنيه)", "tone": "receivable", "rows": rank_rows}] if rank_rows else []
        series = [{"name": name_of[k], "tone": f"y{n}", "values": [r["buckets"].get(label, ZERO2) for label in buckets]} for n, (k, r) in enumerate(ranked[:PLACE_LINE_LIMIT])]
        lines = [{"key": "places_time", "title": "صافي المبيعات حسب البلد (جنيه)", "labels": buckets, "series": series}] if series and len(buckets) >= 2 else []
        meaning = ["البلد: حقل «المكان» في بطاقة العميل كما هو؛ تُوحَّد الهمزات والتاء المربوطة والمسافات عند التجميع، والعميل بلا مكان أو الفاتورة بلا عميل تحت «غير محدد».",
                   "صافي المبيعات: قيمة فواتير البيع والبيع مع شراء كسر ناقص قيمة المرتجع، وكل مستند في شهره؛ المعكوس والملغي لا يدخل، وشراء الكسر والاستبدال ليسا مبيعات.",
                   "الفاتورة القديمة غير معلومة القيمة لا تُحسب صفرًا: تُستثنى ويُوسَم الإجمالي «جزئي».",
                   "الرسم يعرض أكبر 12 بلدًا (والباقي «أخرى»)، والخط أكبر 5 بلاد عبر الأشهر أو السنين؛ الأرقام الدقيقة في الجدول."]
        return {"meaning": meaning, "tables": [table("places", "البلدان", cols, rows), table("places_time", "صافي المبيعات حسب " + ("الشهر" if group == "month" else "السنة"), time_cols, rows)], "totals": totals, "bars": bars, "lines": lines}

    # ------------------------------------------------------------------ 2. available stock
    def _stock(self, repo, gate, filters, start, end):
        status = str(filters.get("status") or "IN_STOCK")
        statuses = ["IN_STOCK", "SOLD", "SCRAPPED", "REMOVED", "RETURNED_PENDING", "CONVERTED_TO_OLD_GOLD"] if status == "ALL" else [status]
        if status != "ALL" and status not in STATUS_TEXT:
            raise ReportError("FILTER_INVALID", "حالة غير صحيحة.")
        classification = str(filters.get("classification") or "")
        if classification and classification not in CLASS_TEXT:
            raise ReportError("FILTER_INVALID", "تصنيف غير صحيح.")
        karat = str(filters.get("karat") or "")
        raw, folded = _text_filter(filters)
        items = [r for r in repo.stock_items(statuses)
                 if (not classification or r["stock_classification"] == classification) and (not karat or str(r["karat_value"]) == karat)
                 and _matches(folded, raw, r["barcode"], r["item_type"], r["category"], r["factory"], r["invoice_number"])]
        groups = {}
        for r in items:
            g = groups.setdefault((int(r["karat_value"]), r["stock_classification"], r["inventory_status"]), {"count": 0, "weight": ZERO3})
            g["count"] += 1
            g["weight"] += _dec(r["weight_grams"])
        summary = [{"karat": f"عيار {k}", "classification": CLASS_TEXT.get(c, c), "status": STATUS_TEXT.get(s, s), "count": g["count"], "weight": g["weight"]}
                   for (k, c, s), g in sorted(groups.items(), key=lambda kv: (-kv[0][0], kv[0][1], kv[0][2]))]
        per_karat = {}
        for (k, _, _), g in groups.items():
            p = per_karat.setdefault(k, {"count": 0, "weight": ZERO3})
            p["count"] += g["count"]
            p["weight"] += g["weight"]
        rows = [{"barcode": r["barcode"] or "—", "karat": f"عيار {int(r['karat_value'])}", "classification": CLASS_TEXT.get(r["stock_classification"], r["stock_classification"]),
                 "status": STATUS_TEXT.get(r["inventory_status"], r["inventory_status"]), "type": r["item_type"] or "", "category": r["category"] or "", "factory": r["factory"] or "",
                 "weight": _dec(r["weight_grams"]), "size": r["size"] or "",
                 "invoice": (r["invoice_number"] + (f" ({LINE_TEXT.get(r['invoice_line_type'], r['invoice_line_type'] or '')})" if r["invoice_line_type"] else "")) if r["invoice_number"] else "غير مرتبطة بفاتورة",
                 "ref": {"type": "INVOICE", "id": str(r["invoice_id"])} if r["invoice_id"] else None} for r in items]
        rows.sort(key=lambda x: (x["karat"], x["barcode"]))
        scols = [col("karat", "العيار"), col("classification", "التصنيف"), col("status", "الحالة"), col("count", "عدد القطع", "count"), col("weight", "الوزن (جرام)", "grams")]
        dcols = [col("barcode", "الباركود"), col("karat", "العيار"), col("classification", "التصنيف"), col("status", "الحالة"), col("type", "الصنف"), col("category", "الفئة"),
                 col("factory", "المصنع"), col("weight", "الوزن (جرام)", "grams"), col("size", "المقاس"), col("invoice", "الفاتورة المرتبطة")]
        # Owner review: ONE card per karat with the piece count and, under it, that karat's weight (karats are never added); then one card per karat of the shop Scrap (weight only, its
        # own karat). The Scrap cards need the old-gold right and are left out (never shown as zero) without it.
        totals = [total(f"عيار {k}", f"{v['weight']:,.3f} جرام", "text", f"{v['count']} قطعة", "pieces", karat=k) for k, v in sorted(per_karat.items(), reverse=True)]
        if gate("OLD_GOLD_VIEW"):
            scrap = {}
            for r in repo.scrap_opening(datetime(9999, 12, 31)):
                if not karat or str(r["karat_value"]) == karat:
                    scrap[int(r["karat_value"])] = scrap.get(int(r["karat_value"]), ZERO3) + _dec(r["grams"])
            totals += [total(f"كسر المحل — عيار {k}", f"{g:,.3f} جرام", "text", "الرصيد الحالي (الكسر المحسوب فقط)", "scrap", karat=k) for k, g in sorted(scrap.items(), reverse=True)]
        meaning = ["المخزون المتاح = القطع بحالة «متاح» (الافتراضي)؛ يمكن عرض الحالات الأخرى لمراجعة القطع المباعة أو المرتجعة.",
                   "الأوزان تُجمع داخل كل عيار فقط؛ لا يوجد إجمالي وزن لعيارات مختلفة. هذا التقرير للقطع المشغولة، وكسر المحل في تقرير «حركة المخزون والذهب».",
                   "الفاتورة المرتبطة: آخر فاتورة غير مسودة تحمل هذه القطعة في أحد أسطرها (الرابط `invoice_lines.inventory_item_id`)؛ ليست بالضرورة فاتورة أصل اقتناء القطعة، وتفتح من شاشة الفواتير."]
        bars = [{"key": "stock_weight", "title": "وزن المخزون حسب العيار (جرام، لا يُجمع بين الأعيار)", "kind": "grams",
                 "rows": [{"label": f"عيار {k}", "value": v["weight"]} for k, v in sorted(per_karat.items(), reverse=True) if v["weight"]]},
                {"key": "stock_count", "title": "عدد قطع المخزون حسب العيار", "kind": "count",
                 "rows": [{"label": f"عيار {k}", "value": v["count"]} for k, v in sorted(per_karat.items(), reverse=True) if v["count"]]}]
        return {"meaning": meaning, "tables": [table("summary", "الملخص حسب العيار والتصنيف والحالة", scols, summary), table("items", "القطع", dcols, rows, paged=True)], "totals": totals,
                "bars": [b for b in bars if b["rows"]]}

    # ------------------------------------------------------------------ 2b. inventory alerts (dead stock and items about to run out) - plain rules over our own data, no forecast
    def _alerts(self, repo, gate, filters, start, end):
        """Owner request (2026-10-21), rule based and explainable; every threshold comes from System Settings (081), with the hard-coded figure as its fallback. (1) DEAD STOCK: a piece IN_STOCK acquired `dead_stock_days` ago or earlier that was never on an invoice (a piece that came back
        from a sale is not dead, it is recent). Grouped per KARAT (never across karats) by type and factory with count, weight and the oldest age. (2) ABOUT TO RUN OUT: for every (karat, type, factory,
        size) sold at least `min_sales` times in the last `velocity_days`, stock / (sales per day) = the days the stock covers; fewer than `low_cover_days` (or no stock left) is an alert; needs the invoice
        right. It reads the CURRENT state (no period) and suggests nothing by itself: the owner decides."""
        karat = str(filters.get("karat") or "")
        if karat not in ("", "18", "21", "22", "24"):
            raise ReportError("FILTER_INVALID", "عيار غير صحيح.")
        raw, folded = _text_filter(filters)
        limits = setting_rules.report_thresholds(repo)                    # System Settings (081), the hard-coded defaults when a key is absent or unusable
        dead_stock_days, velocity_days = limits["dead_stock_days"], limits["velocity_days"]
        low_cover_days, weight_band_top, min_sales = limits["low_cover_days"], limits["weight_band_top"], limits["min_sales_for_velocity"]
        today = self._today()
        cutoff = today - timedelta(days=dead_stock_days)
        all_stock = list(repo.stock_items(("IN_STOCK",)))
        stock = [r for r in all_stock if (not karat or str(r["karat_value"]) == karat) and _matches(folded, raw, r["item_type"], r["category"], r["factory"], r.get("barcode"))]
        tables, cards = [], []
        dead = {}
        for r in stock:
            if not self._is_dead(r, cutoff):
                continue
            acquired = _dateish(r["acquired_at"])
            g = dead.setdefault((int(r["karat_value"]), r["item_type"] or NO_TYPE, r["factory"] or "بدون مصنع"), {"count": 0, "weight": ZERO3, "oldest": 0})
            g["count"] += 1
            g["weight"] += _dec(r["weight_grams"])
            g["oldest"] = max(g["oldest"], (today - acquired.date()).days)
        per_karat = {}
        for (k, _, _), g in dead.items():
            p = per_karat.setdefault(k, {"count": 0, "weight": ZERO3, "oldest": 0})
            p["count"] += g["count"]
            p["weight"] += g["weight"]
            p["oldest"] = max(p["oldest"], g["oldest"])
        dead_cols = [col("type", "الصنف"), col("factory", "المصنع"), col("count", "عدد القطع", "count"), col("weight", "الوزن (جرام)", "grams"), col("oldest", "أقدم قطعة (يوم)", "count")]
        for k in sorted(per_karat, reverse=True):
            rows = [{"type": t, "factory": f, "count": g["count"], "weight": g["weight"], "oldest": g["oldest"], "ref": {"type": "PIECES", "id": t, "extra": f"{k}|{f}||dead"}}
                    for (kk, t, f), g in sorted(dead.items(), key=lambda kv: (-kv[1]["weight"], kv[0][1])) if kk == k]
            tables.append(table(f"dead_{k}", f"قطع راكدة (أكثر من {dead_stock_days} يوم) — عيار {k}", dead_cols, rows, karat=k))
            cards.append(total(f"راكد عيار {k}", f"{per_karat[k]['weight']:,.3f} جرام", "text", f"{per_karat[k]['count']} قطعة • أقدمها {per_karat[k]['oldest']} يوم", "dead", karat=k))
        if not per_karat:
            tables.append(table("dead", f"قطع راكدة (أكثر من {dead_stock_days} يوم)", dead_cols, []))
        # owner 2026-11-13: the dead PIECES themselves (barcode, type, karat, weight, age), so they can be found on the shelf; search by barcode / type / factory narrows it, the CSV has every row
        tables.append(table("dead_pieces", f"القطع الراكدة بالباركود (أكثر من {dead_stock_days} يوم)", self._DEAD_PIECE_COLUMNS, self._dead_piece_rows(stock, cutoff, today), paged=True))
        # ---- items about to run out
        sold_weights = []
        if gate("INVOICE_VIEW"):
            low, sold_weights = self._low_stock(repo, stock, today, limits, lambda r: (not karat or str(r["karat_value"]) == karat)
                                                and _matches(folded, raw, r["item_type"], r["category"], r["factory"]))
            low_cols = [col("type", "الصنف"), col("factory", "المصنع"), col("size", "المقاس"), col("sold30", "مباع آخر 30 يوم", "count"), col("sold90", f"مباع آخر {velocity_days} يوم", "count"),
                        col("stock", "المتاح", "count"), col("cover", "يكفي (يوم)")]
            low_karats = sorted({k for k, *_ in low}, reverse=True)
            for k in low_karats:
                rows = [{"type": t, "factory": f, "size": sz or "—", "sold30": v["sold30"], "sold90": v["sold90"], "stock": v["stock"], "cover": "نفد" if v["stock"] == 0 else f"{int(v['cover'])}",
                         "ref": {"type": "PIECES", "id": t, "extra": f"{k}|{f}|{sz}|stock"} if v["stock"] else None}
                        for (kk, t, f, sz), v in sorted(low.items(), key=lambda kv: (kv[1]["cover"], kv[0][1])) if kk == k]
                tables.append(table(f"low_{k}", f"قاربت على النفاد — عيار {k}", low_cols, rows, karat=k))
                cards.append(total(f"قارب النفاد عيار {k}", f"{len(rows)} صنف", "text", f"من أصناف بيعت {min_sales} مرات فأكثر وتكفي أقل من {low_cover_days} يوم", "low", karat=k))
            if not low_karats:
                tables.append(table("low", "قاربت على النفاد", low_cols, []))
        else:
            tables.append(self._unavailable("low", "قاربت على النفاد", "تحتاج صلاحية عرض الفواتير لحساب معدل البيع."))
        # ---- the minimum levels the owner set in Settings: a type of a karat below its minimum pieces / grams is a reorder alert (it only alerts)
        levels = getattr(repo, "stock_min_levels", lambda: None)()
        if levels:
            have = {}
            for r in all_stock:
                h = have.setdefault((r["item_type"] or NO_TYPE, int(r["karat_value"])), [0, ZERO3])
                h[0] += 1
                h[1] += _dec(r["weight_grams"])
            below = []
            for lv in levels:
                k = int(lv["karat_value"])
                if karat and str(k) != karat:
                    continue
                pieces, grams = have.get((lv["item_type"], k), [0, ZERO3])
                short_p = max(0, int(lv["min_pieces"]) - pieces) if lv["min_pieces"] else 0
                short_g = max(ZERO3, _dec(lv["min_grams"]) - grams) if lv["min_grams"] else ZERO3
                if short_p or short_g:
                    below.append({"type": lv["item_type"], "karat": f"عيار {k}", "have": f"{pieces} قطعة • {grams:,.3f} جرام",
                                  "minimum": " و ".join(x for x in (f"{int(lv['min_pieces'])} قطعة" if lv["min_pieces"] else "", f"{_dec(lv['min_grams']):,.3f} جرام" if lv["min_grams"] else "") if x),
                                  "short": " و ".join(x for x in (f"{short_p} قطعة" if short_p else "", f"{short_g:,.3f} جرام" if short_g else "") if x), "_k": k})
            below.sort(key=lambda r: (-r["_k"], r["type"]))
            tables.append(table("below_min", "تحت الحد الأدنى للمخزون", [col("type", "الصنف"), col("karat", "العيار"), col("have", "الموجود"), col("minimum", "الحد الأدنى"), col("short", "العجز")], below))
            cards.append(total(report_labels.BELOW_MIN, len(below), "count", f"من {len(levels)} حدًّا حدّدته في الإعدادات", "minimum"))
        # ---- the weights: stock and sales per ONE-GRAM weight band, per KARAT and per item TYPE (information for the owner to decide with; no alert)
        def band(weight):
            return min(int(weight), weight_band_top)

        def band_label(index):
            return f"{weight_band_top} جرام فأكثر" if index >= weight_band_top else "0.01 – 1 جرام" if index == 0 else f"{index} – {index + 1} جرام"      # the first band starts at 0.01 g (owner)
        bands = {}
        for r in stock:
            b = bands.setdefault((int(r["karat_value"]), r["item_type"] or NO_TYPE, band(_dec(r["weight_grams"]))), {"stock": 0, "weight": ZERO3, "sold30": 0, "sold90": 0})
            b["stock"] += 1
            b["weight"] += _dec(r["weight_grams"])
        for k, kind, weight, recent in sold_weights:
            b = bands.setdefault((k, kind, band(weight)), {"stock": 0, "weight": ZERO3, "sold30": 0, "sold90": 0})
            b["sold90"] += 1
            b["sold30"] += 1 if recent else 0
        weight_cols = [col("type", "الصنف"), col("band", "شريحة الوزن"), col("stock", "المتاح (عدد)", "count"), col("weight", "الوزن المتاح (جرام)", "grams"), col("sold30", "مباع آخر 30 يوم", "count"),
                       col("sold90", f"مباع آخر {velocity_days} يوم", "count"), col("cover", "يكفي (يوم)")]
        has_sales = gate("INVOICE_VIEW")
        for k in sorted({k for k, _, _ in bands}, reverse=True):
            rows = []
            for (kk, kind, index), b in sorted(bands.items(), key=lambda kv: (kv[0][1], kv[0][2])):
                if kk != k:
                    continue
                cover = "—" if not has_sales or not b["sold90"] else "نفد" if b["stock"] == 0 else f"{int(Decimal(b['stock']) * velocity_days / Decimal(b['sold90']))}"
                rows.append({"type": kind, "band": band_label(index), "stock": b["stock"], "weight": b["weight"], "sold30": b["sold30"] if has_sales else None,
                             "sold90": b["sold90"] if has_sales else None, "cover": cover})
            tables.append(table(f"weights_{k}", f"الأوزان حسب الصنف — عيار {k}", weight_cols, rows, karat=k))
        meaning = [f"راكد = قطعة متاحة منذ {dead_stock_days} يومًا أو أكثر ولم تظهر في أي فاتورة. قارب النفاد = صنف بيع {min_sales} مرات فأكثر في آخر {velocity_days} يومًا والمتاح منه يكفي أقل من {low_cover_days} يومًا بمعدل البيع.",
                   "جداول الأوزان لكل عيار وكل صنف: شرائح وزنها جرام واحد (الحد الأدنى داخل الشريحة والأعلى خارجها) معلومات للمقارنة ولا تنبّه ولا تقرّر. التقرير تنبيه وليس قرارًا: لا يقترح سعرًا ولا يغيّر شيئًا. الأعيار منفصلة دائمًا."]
        return {"meaning": meaning, "tables": tables, "totals": cards}

    # ---- shared by the inventory alerts and the KPI (owner 2026-11-13): ONE rule for a dead piece and for a fast seller about to run out
    @staticmethod
    def _is_dead(r, cutoff):
        """IN_STOCK piece acquired on or before `cutoff` that was never on a non-draft invoice (a piece that came back from a sale is not dead)."""
        acquired = _dateish(r["acquired_at"])
        return r["invoice_id"] is None and acquired is not None and acquired.date() <= cutoff

    _DEAD_PIECE_COLUMNS = [col("barcode", "الباركود"), col("type", "الصنف"), col("karat", "العيار"), col("weight", "الوزن (جرام)", "grams"), col("factory", "المصنع"), col("category", "الفئة"),
                           col("size", "المقاس"), col("days", "في المخزون من (يوم)", "count"), col("since", "منذ", "date")]

    def _dead_piece_rows(self, stock, cutoff, today):
        """One row per dead piece: type, factory, then heavier first, so the pieces of a shelf sit together. `eq21` is the 21K-equivalent weight (for the KPI share, not shown)."""
        rows = []
        for r in stock:
            if not self._is_dead(r, cutoff):
                continue
            acquired = _dateish(r["acquired_at"]).date()
            weight = _dec(r["weight_grams"])
            rows.append({"barcode": r.get("barcode") or "بدون باركود", "type": r["item_type"] or NO_TYPE, "karat": f"عيار {int(r['karat_value'])}", "weight": weight, "factory": r["factory"] or "بدون مصنع",
                         "category": r["category"] or "—", "size": str(r.get("size") or "").strip() or "—", "days": (today - acquired).days, "since": acquired,
                         "eq21": weight * int(r["karat_value"]) / 21})
        rows.sort(key=lambda x: (x["type"], x["factory"], -x["weight"], x["barcode"]))
        return rows

    def _low_stock(self, repo, stock, today, limits, accept):
        """(low, sold_weights): every (karat, type, factory, size) sold at least `min_sales_for_velocity` times in the last `velocity_days` whose stock covers fewer than `low_cover_days` (or is gone), and the
        sold pieces' weights; `accept(row)` narrows the sold pieces (the alerts' karat / text filters). Needs the caller to have checked the invoice right."""
        velocity_days, low_cover_days, min_sales = limits["velocity_days"], limits["low_cover_days"], limits["min_sales_for_velocity"]
        since = datetime.combine(today - timedelta(days=velocity_days), time.min)
        recent_from = today - timedelta(days=RECENT_DAYS)
        sold90, sold30, sold_weights = {}, {}, []
        for r in repo.gold_sold_pieces(since, datetime.combine(today + timedelta(days=1), time.min)):
            if r["reversal_id"] or not accept(r):
                continue
            key = (int(r["karat_value"]), r["item_type"] or NO_TYPE, r["factory"] or "بدون مصنع", str(r.get("size") or "").strip())
            sold90[key] = sold90.get(key, 0) + 1
            recent = _dateish(r["doc_date"]).date() >= recent_from
            if recent:
                sold30[key] = sold30.get(key, 0) + 1
            sold_weights.append((int(r["karat_value"]), r["item_type"] or NO_TYPE, _dec(r["weight_grams"]), recent))
        in_stock = {}
        for r in stock:
            key = (int(r["karat_value"]), r["item_type"] or NO_TYPE, r["factory"] or "بدون مصنع", str(r["size"] or "").strip())
            in_stock[key] = in_stock.get(key, 0) + 1
        low = {}
        for key, n90 in sold90.items():
            have = in_stock.get(key, 0)
            if n90 < min_sales:
                continue
            cover = Decimal(have) * velocity_days / Decimal(n90)
            if have == 0 or cover < low_cover_days:
                low[key] = {"sold30": sold30.get(key, 0), "sold90": n90, "stock": have, "cover": cover}
        return low, sold_weights

    # ------------------------------------------------------------------ 2d. automatic stocktake by weight (and size) - owner request 2026-10-30
    def _stockweights(self, repo, gate, filters, start, end):
        """جرد تلقائي بالأوزان: the stock IN_STOCK counted per KARAT (never mixed) and per item TYPE in TWO-gram weight bands (0 - 2, 2 - 4 ... up to the band of the heaviest piece of that type; nothing
        after it). The lower limit is inside the band. A type whose pieces carry a size (rings, wedding bands, bangles: detected from the stock itself, nothing is configured) gets a weight x size
        matrix instead. Every table has a total row and a bar chart of the counts. Current state, no period; it only counts."""
        karat = str(filters.get("karat") or "")
        if karat not in ("", "18", "21", "22", "24"):
            raise ReportError("FILTER_INVALID", "عيار غير صحيح.")
        raw, folded = _text_filter(filters)
        stock = [r for r in repo.stock_items(("IN_STOCK",)) if (not karat or str(r["karat_value"]) == karat) and _matches(folded, raw, r["item_type"], r["category"], r["factory"])]
        groups = {}
        for r in stock:
            groups.setdefault((int(r["karat_value"]), r["item_type"] or NO_TYPE), []).append((_dec(r["weight_grams"]), str(r["size"] or "").strip()))

        def band_index(weight):
            return int(weight // STOCK_BAND)

        def band_label(index):
            return f"{index * int(STOCK_BAND)} – {(index + 1) * int(STOCK_BAND)} جرام"

        def size_key(size):
            try:
                return (0, Decimal(size), size)
            except Exception:
                return (1, ZERO3, size)
        # ---- the weights that may be MISSING (owner 2026-10-30): a weight band (and size) that SOLD at least `min_sales` times in the last `velocity_days` but whose stock is gone or covers
        # fewer than `low_cover_days` at the sales rate. It is a warning from the shop's own sales, not an order; it needs the invoice right.
        limits = setting_rules.report_thresholds(repo)
        velocity_days, low_cover_days, min_sales = limits["velocity_days"], limits["low_cover_days"], limits["min_sales_for_velocity"]
        has_sales = gate("INVOICE_VIEW")
        sold = {}
        if has_sales:
            today = self._today()
            since = datetime.combine(today - timedelta(days=velocity_days), time.min)
            for r in repo.gold_sold_pieces(since, datetime.combine(today + timedelta(days=1), time.min)):
                if r["reversal_id"] or (karat and str(r["karat_value"]) != karat) or not _matches(folded, raw, r["item_type"], r["category"], r["factory"]):
                    continue
                sold.setdefault((int(r["karat_value"]), r["item_type"] or NO_TYPE), []).append((_dec(r["weight_grams"]), str(r.get("size") or "").strip()))
        sized_pairs = {key for key in list(groups) + list(sold) if is_sized_type(key[1])}

        def cell_key(key, weight, size):
            return (band_index(weight), (size or "بدون مقاس") if key in sized_pairs else "")
        missing = {}                                                                          # (karat, type) -> [{band, size, sold, stock, cover}]
        flagged = {}                                                                          # (karat, type) -> {band index: [size, ...]}
        for key in sold:
            sold_cells, stock_cells = {}, {}
            for w, s in sold[key]:
                sold_cells[cell_key(key, w, s)] = sold_cells.get(cell_key(key, w, s), 0) + 1
            for w, s in groups.get(key, []):
                stock_cells[cell_key(key, w, s)] = stock_cells.get(cell_key(key, w, s), 0) + 1
            for cell, n in sold_cells.items():
                have = stock_cells.get(cell, 0)
                if n < min_sales:
                    continue
                cover = Decimal(have) * velocity_days / Decimal(n)
                if have == 0 or cover < low_cover_days:
                    missing.setdefault(key, []).append({"band": cell[0], "size": cell[1], "sold": n, "stock": have, "cover": cover})
                    flagged.setdefault(key, {}).setdefault(cell[0], []).append(cell[1])
        tables, cards, bars = [], [], []
        per_karat = {}
        for (k, kind) in sorted(groups, key=lambda key: (-key[0], key[1])):
            pieces = groups[(k, kind)]
            top = max(band_index(w) for w, _ in pieces)
            sized = (k, kind) in sized_pairs
            sizes = sorted({s or "بدون مقاس" for _, s in pieces}, key=lambda s: (1, ZERO3, s) if s == "بدون مقاس" else size_key(s)) if sized else []
            cells = {}
            for w, s in pieces:
                c = cells.setdefault(band_index(w), {"count": 0, "weight": ZERO3, "sizes": {}})
                c["count"] += 1
                c["weight"] += w
                if sized:
                    c["sizes"][s or "بدون مقاس"] = c["sizes"].get(s or "بدون مقاس", 0) + 1
            rows = []
            for i in range(top + 1):                                                          # every band up to the heaviest piece, empty ones included; nothing beyond
                c = cells.get(i, {"count": 0, "weight": ZERO3, "sizes": {}})
                row = {"band": band_label(i), "count": c["count"], "weight": c["weight"]}
                if c["count"]:
                    row["ref"] = {"type": "PIECES", "id": kind, "extra": f"{k}|{i}"}                 # owner 2026-10-31: the pieces (barcodes) of this band
                warn = flagged.get((k, kind), {}).get(i)
                row["alert"] = "" if not warn else ("⚠ ناقص" + (" — مقاس " + "، ".join(sorted({x for x in warn if x})) if any(warn) else ""))
                for s in sizes:
                    row["s_" + s] = c["sizes"].get(s, 0)
                rows.append(row)
            totals_row = {"band": "الإجمالي", "count": sum(r["count"] for r in rows), "weight": sum((r["weight"] for r in rows), ZERO3), "alert": ""}
            for s in sizes:
                totals_row["s_" + s] = sum(r["s_" + s] for r in rows)
            rows.append(totals_row)
            columns = [col("band", "شريحة الوزن")] + [col("s_" + s, f"مقاس {s}" if s != "بدون مقاس" else s, "count") for s in sizes] + [col("count", "العدد", "count"), col("weight", "الوزن (جرام)", "grams")] + ([col("alert", "تنبيه")] if has_sales else [])
            tables.append(table(f"w_{k}_{len(tables)}", f"{kind} — عيار {k}" + (" (بالوزن والمقاس)" if sized else ""), columns, rows, karat=k))
            bars.append({"key": f"band_{k}_{len(bars)}", "title": f"{kind} — عيار {k}: عدد القطع حسب شريحة الوزن", "karat": k, "kind": "count",
                         "rows": [{"label": r["band"], "value": r["count"]} for r in rows[:-1]]})
            if sized:
                bars.append({"key": f"size_{k}_{len(bars)}", "title": f"{kind} — عيار {k}: عدد القطع حسب المقاس", "karat": k, "kind": "count",
                             "rows": [{"label": f"مقاس {s}" if s != "بدون مقاس" else s, "value": totals_row["s_" + s]} for s in sizes]})
            p = per_karat.setdefault(k, {"count": 0, "weight": ZERO3, "max": ZERO3})
            p["count"] += totals_row["count"]
            p["weight"] += totals_row["weight"]
            p["max"] = max(p["max"], max(w for w, _ in pieces))
        for k in sorted(per_karat, reverse=True):
            p = per_karat[k]
            cards.append(total(f"عيار {k}", f"{p['count']} قطعة", "text", f"{p['weight']:,.3f} جرام • أثقل قطعة {p['max']:,.3f} جرام", "stockweights", karat=k))
        miss_cols = [col("type", "الصنف"), col("band", "شريحة الوزن"), col("size", "المقاس"), col("sold", f"مباع آخر {velocity_days} يوم", "count"), col("stock", "المتاح", "count"), col("cover", "يكفي (يوم)")]
        flagged_total = 0
        if has_sales:
            for k in sorted({k for k, _ in missing}, reverse=True):
                rows = []
                for (kk, kind), items in sorted(missing.items(), key=lambda kv: kv[0][1]):
                    if kk != k:
                        continue
                    for m in sorted(items, key=lambda m: (m["band"], m["size"])):
                        rows.append({"type": kind, "band": band_label(m["band"]), "size": m["size"] or "—", "sold": m["sold"], "stock": m["stock"],
                                     "cover": "نفد" if m["stock"] == 0 else f"{int(m['cover'])}"})
                flagged_total += len(rows)
                tables.append(table(f"missing_{k}", f"أوزان قد تكون ناقصة — عيار {k}", miss_cols, rows, karat=k))
            if not missing:
                tables.append(table("missing", "أوزان قد تكون ناقصة", miss_cols, []))
            cards.append(total("أوزان قد تكون ناقصة", flagged_total, "count", f"شرائح بيعت {min_sales} مرات فأكثر في آخر {velocity_days} يوم ومخزونها نفد أو يكفي أقل من {low_cover_days} يوم", "missing", tone="deadcash"))
        else:
            tables.append(self._unavailable("missing", "أوزان قد تكون ناقصة", "تحتاج صلاحية عرض الفواتير لمعرفة ما يُباع."))
        if not tables:
            tables.append(table("empty", "جرد الأوزان", [col("band", "شريحة الوزن")], []))
        meaning = [f"جرد تلقائي لما هو متاح بالمخزون الآن: شرائح وزن {int(STOCK_BAND)} جرام (الحد الأدنى داخل الشريحة والأعلى خارجها) من الصفر حتى شريحة أثقل قطعة من الصنف، ولا شريحة بعدها. الأعيار منفصلة دائمًا.",
                   "الخواتم والدبل والغوايش فقط تظهر بالوزن والمقاس معًا؛ ولا مقاس لغيرها (السلاسل قد يُضاف لها الطول لاحقًا). التقرير يعدّ فقط ولا يقرّر.",
                   f"«أوزان قد تكون ناقصة»: شريحة وزن (ومقاس للأصناف ذات المقاس) بيعت منها {min_sales} مرات فأكثر في آخر {velocity_days} يومًا ومخزونها نفد أو يكفي أقل من {low_cover_days} يومًا بمعدل البيع. تحذير من مبيعات المحل نفسه، وليس أمر شراء، وحدّاه في إعدادات النظام."]
        return {"meaning": meaning, "tables": tables, "totals": cards, "bars": bars}

    # ------------------------------------------------------------------ 2c. gold price indicators (owner request): standard formulas over the shop's own stored daily prices
    @staticmethod
    def _price_series(repo):
        """{karat: [(date, buy, sell)]} = the imported history of the old shop (karat 21) merged with the live daily prices (every karat): legacy days stop the day before the first live day."""
        legacy, live = {}, {}
        if repo.has_table("gold_price_history_legacy"):
            for r in repo.gold_price_history_legacy():
                legacy.setdefault(int(r["karat_value"]), []).append((_dateish(r["day"]).date(), _dec(r["buy"]), _dec(r["sell"])))
        for r in repo.gold_price_daily():
            live.setdefault(int(r["karat_value"]), []).append((_dateish(r["day"]).date(), _dec(r["buy"]), _dec(r["sell"])))
        return {k: indicators_math.merge_series(legacy.get(k, []), live.get(k, [])) for k in set(legacy) | set(live)}

    def _indicators(self, repo, gate, filters, start, end):
        """Indicative figures, NOT a forecast and NOT advice: per karat the latest SHOP_BUY / SHOP_SELL with their change, the 30-day average, the position inside the last 90 days, the daily
        volatility and a plain hint (the SHOP_BUY price in the lower quarter of its 90-day range = buying is relatively favourable; the SHOP_SELL price in the upper quarter = selling is). A figure
        that needs more history than stored is shown as unavailable. Current state: no period."""
        karat = str(filters.get("karat") or "21")                  # owner 2026-10-29: only karat 21 is shown
        if karat not in ("", "18", "21", "24"):
            raise ReportError("FILTER_INVALID", "عيار غير صحيح.")
        series_by_karat = self._price_series(repo)
        cards, coverage = [], []
        signed = lambda v, unit="%": "—" if v is None else f"{'+' if v > 0 else ''}{v:,.2f}{unit}"
        for k in PRICE_KARATS:
            series = series_by_karat.get(k) or []
            if len(series) < 1 or (karat and str(k) != karat):
                continue
            latest = series[-1]
            group = f"price{k}"
            c1, c7 = indicators_math.change(series, 1, 1), indicators_math.change(series, 1, 7)
            cards.append(total(f"عيار {k} — سعر شراء المحل", latest[1], "money", f"عن اليوم السابق {signed(c1 and c1[1])} • عن أسبوع {signed(c7 and c7[1])} • آخر سعر {latest[0].isoformat()}", group, karat=k))
            spread = indicators_math.spread_percent(series)
            cards.append(total(f"عيار {k} — سعر بيع المحل", latest[2], "money", f"الفرق بين الشراء والبيع {spread:,.2f}%", group, karat=k))
            average = indicators_math.moving_average(series, 1, 30)
            cards.append(total(f"عيار {k} — متوسط 30 يوم", average[0] if average else "بيانات غير كافية", "money" if average else "text",
                               (f"سعر الشراء الحالي {'أعلى' if average[1] > 0 else 'أقل' if average[1] < 0 else 'مساوٍ'} منه بنسبة {abs(average[1]):,.2f}%" if average else "تحتاج 10 أيام على الأقل"), group, karat=k))
            position = indicators_math.range_position(series, 1, indicators_math.HINT_DAYS)
            if position:
                where = "الربع الأدنى" if position[0] <= indicators_math.QUARTER else "الربع الأعلى" if position[0] >= 1 - indicators_math.QUARTER else "في المنتصف"
                cards.append(total(f"عيار {k} — موقع سعر الشراء (آخر {indicators_math.HINT_DAYS} يوم)", f"{where} ({position[0] * 100:,.0f}%)", "text", f"أدنى {position[1]:,.0f} • أعلى {position[2]:,.0f}", group, karat=k))
            else:
                cards.append(total(f"عيار {k} — موقع سعر الشراء (آخر {indicators_math.HINT_DAYS} يوم)", "بيانات غير كافية", "text", "تحتاج 5 أيام على الأقل بأسعار مختلفة", group, karat=k))
            volatility = indicators_math.volatility(series, 1)
            cards.append(total(f"عيار {k} — التذبذب اليومي (30 يوم)", "بيانات غير كافية" if volatility is None else f"{volatility:,.2f}%", "text",
                               "متوسط تحرك السعر في اليوم" if volatility is not None else "تحتاج 8 أيام على الأقل", group, karat=k))
            coverage.append({"karat": f"عيار {k}", "days": len(series), "first": series[0][0], "last": latest[0], "ref": {"type": "PRICE_CHART", "id": str(k)}})
        cols = [col("karat", "العيار"), col("days", "أيام الأسعار المتاحة", "count"), col("first", "أقدم يوم", "date"), col("last", "آخر يوم", "date")]
        tables = [table("coverage", "الأسعار المخزنة (للرسم البياني)", cols, coverage)]
        meaning = ["مؤشرات إرشادية من أسعار المحل المخزنة بمعادلات قياسية (متوسط، موقع بين الأدنى والأعلى، تذبذب). ليست توقعًا ولا توصية مالية.",
                   "عيار 21 له تاريخ طويل من بيانات المحل القديمة؛ عيارا 18 و24 من الأسعار الحية فقط، فتظهر مؤشراتهما الأطول عند تراكم البيانات."]
        return {"meaning": meaning, "tables": tables, "totals": cards}

    def price_chart(self, karat, days, *, _expected_actor=None):
        """The daily SHOP_BUY / SHOP_SELL prices of one karat for the chart (the last `days` days, 0 = everything stored) with the 30-day average of every point."""
        actor = self._session.require_authenticated()
        if _expected_actor is not None and not self._session.is_current(_expected_actor):
            raise PermissionError("انتهت جلسة الدخول.")
        try:
            number, span = int(karat), int(days)
        except (TypeError, ValueError):
            raise ReportError("FILTER_INVALID", "عيار أو مدة غير صحيحة.") from None
        if number not in PRICE_KARATS or span < 0:
            raise ReportError("FILTER_INVALID", "عيار أو مدة غير صحيحة.")
        with self._transaction() as connection:
            gate = _Gate(self._authorization, connection, actor)
            if not gate(BASE_PERMISSION):
                raise PermissionError("ليس لديك صلاحية عرض هذا الرسم.")
            series = self._price_series(self._repository(connection)).get(number, [])
            if not self._session.is_current(actor):
                raise PermissionError("انتهت جلسة الدخول.")
        shown = indicators_math.window(series, span) if span else list(series)
        points, low, running, total = [], 0, Decimal(0), 0
        for day, buy, sell in shown:
            while low < len(series) and series[low][0] < day - timedelta(days=29):          # a sliding 30-day window over the (date ordered) series: one pass instead of a rescan per point
                low += 1
            window = [r for r in series[low:] if r[0] <= day]
            points.append({"date": day, "buy": buy, "sell": sell, "average": (sum((r[1] for r in window), Decimal(0)) / len(window)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if len(window) >= 3 else None})
        return {"karat": number, "days": span, "points": points,
                "low": min((p["buy"] for p in points), default=None), "high": max((p["sell"] for p in points), default=None)}

    # ------------------------------------------------------------------ 3. gold movement: the pieces SOLD by type and the scrap BOUGHT by karat (owner redesign)
    def _gold(self, repo, gate, filters, start, end):
        """The PHYSICAL gold movement of the period. Table 1: the pieces sold (effective finalized invoices) grouped by TYPE (دبلة، خاتم، غويشة…) and karat, filterable by factory and a weight range;
        one card per karat (weight on top, piece count under it). Table 2: the scrap bought from customers, per karat. Karats are never added together. A section whose right is missing is
        marked unavailable (never a zero). Reversed / voided invoices are not counted; returns are NOT netted (this is the SALES movement)."""
        karat, factory, weight_min, weight_max, folded, raw = self._gold_filter_values(filters)
        can_sales, can_scrap = gate("INVOICE_VIEW") and gate("INVENTORY_VIEW"), gate("OLD_GOLD_VIEW")
        tables, cards, options = [], [], {}
        title_sales, title_scrap = "حركة البيع حسب الصنف", "شراء الكسر بالعيار"
        if can_sales:
            options["factory"] = [{"value": "", "text": "الكل"}] + [{"value": str(f["id"]), "text": f["name"]} for f in repo.factories()]
            if factory:
                filters["factory_name"] = next((o["text"] for o in options["factory"] if o["value"] == factory), factory)
            groups, per_karat = {}, {}
            for r in repo.gold_sold_pieces(start, end):
                if not self._gold_keep(r, karat, factory, weight_min, weight_max, folded, raw):
                    continue
                weight = _dec(r["weight_grams"])
                k = int(r["karat_value"])
                g = groups.setdefault((k, r["item_type"] or NO_TYPE), {"count": 0, "weight": ZERO3})
                g["count"] += 1
                g["weight"] += weight
                p = per_karat.setdefault(k, {"count": 0, "weight": ZERO3})
                p["count"] += 1
                p["weight"] += weight
            columns = [col("type", "الصنف"), col("count", "عدد القطع", "count"), col("weight", "الوزن (جرام)", "grams")]
            for k in sorted(per_karat, reverse=True):                                                  # a SEPARATE table per karat: pieces of different karats are never grouped together
                rows = [{"type": t, "count": g["count"], "weight": g["weight"], "ref": {"type": "CHART", "id": t, "extra": str(k)}}
                        for (kk, t), g in sorted(groups.items(), key=lambda kv: (-kv[1]["weight"], kv[0][1])) if kk == k]
                tables.append(table(f"sales_{k}", f"{title_sales} — عيار {k}", columns, rows, karat=k))
            if not per_karat:
                tables.append(table("sales", title_sales, columns, []))
            cards += [total(f"مبيع عيار {k}", f"{v['weight']:,.3f} جرام", "text", f"{v['count']} قطعة", "pieces", karat=k) for k, v in sorted(per_karat.items(), reverse=True)]
        else:
            tables.append(self._unavailable("sales", title_sales, "تحتاج صلاحية عرض الفواتير والمخزون."))
        if can_scrap:
            per = {}
            for r in repo.scrap_purchases(start, end):
                if karat and str(r["karat_value"]) != karat:
                    continue
                p = per.setdefault(int(r["karat_value"]), {"count": 0, "weight": ZERO3})
                p["weight"] += _dec(r["grams"])                                                       # purchases plus their (negative) reversals
                if r["movement_code"] == "CUSTOMER_BUY_IN":
                    p["count"] += int(r["n"])
            rows = [{"karat": f"عيار {k}", "count": v["count"], "weight": v["weight"]} for k, v in sorted(per.items(), reverse=True)]
            tables.append(table("scrap", title_scrap, [col("karat", "العيار"), col("count", "عدد عمليات الشراء", "count"), col("weight", "الوزن المشترى (جرام)", "grams")], rows))
        else:
            tables.append(self._unavailable("scrap", title_scrap, "تحتاج صلاحية عرض الكسر."))
        return {"meaning": [], "tables": tables, "totals": cards, "options": options}

    # ------------------------------------------------------------------ 3b. employee KPI (owner request): sold grams, average making and scrap bought per employee and karat
    SELL_LINES = ("SELL_INVENTORY", "SELL_OLD_GOLD", "SELL_UNIDENTIFIED", "SELL_RAFAYEA")

    def _employees(self, repo, gate, filters, start, end):
        """Per employee (the invoice's salesperson) and per KARAT (never added across karats): grams sold, the average making per gram (making total / weight over the lines whose making is
        KNOWN; a line without a stored making is counted apart and never turned into zero), the grams of scrap bought and the average price paid per gram. Only FINALIZED invoices dated in the
        period; fully reversed invoices are not counted (their number is shown). Returns are not netted (this is the employee's SALES activity)."""
        karat = str(filters.get("karat") or "")
        if karat not in ("", "18", "21", "22", "24"):
            raise ReportError("FILTER_INVALID", "عيار غير صحيح.")
        wanted = str(filters.get("employee") or "")
        if wanted and not wanted.isdigit():
            raise ReportError("FILTER_INVALID", "موظف غير صحيح.")
        options = {"employee": [{"value": "", "text": "الكل"}, {"value": "0", "text": NO_EMPLOYEE}] + [{"value": str(e["id"]), "text": e["name"]} for e in repo.employees()]}
        if wanted:
            filters["employee_name"] = next((o["text"] for o in options["employee"] if o["value"] == wanted), wanted)
        stats, names, reversed_invoices, people = {}, {}, set(), set()
        for r in invoice_amount_rules.corrected(repo.employee_lines(start, end), invoice_amount_rules.read(repo)[1]):
            if r["reversal_id"]:
                reversed_invoices.add(int(r["invoice_id"]))
                continue
            key = str(r["employee_id"] or 0)
            if (wanted and key != wanted) or (karat and str(r["karat_value"]) != karat):
                continue
            names[key] = r["employee"] or NO_EMPLOYEE
            people.add(key)
            weight = _dec(r["weight_grams"])
            s = stats.setdefault((key, int(r["karat_value"])), {"sold": ZERO3, "making": ZERO2, "making_weight": ZERO3, "unknown": ZERO3, "bought": ZERO3, "paid": ZERO2, "small": 0, "small_making": ZERO2})
            if r["line_type"] in self.SELL_LINES:
                s["sold"] += weight
                if r["making_total"] is None:
                    s["unknown"] += weight
                elif weight < Decimal("1"):                  # owner 2026-11-04: a piece under 1 g carries a making PER PIECE; it never enters the per-gram average
                    s["small"] += 1
                    s["small_making"] += _dec(r["making_total"])
                else:
                    s["making"] += _dec(r["making_total"])
                    s["making_weight"] += weight
            else:
                s["bought"] += weight
                s["paid"] += _dec(r["line_total"])
        columns = [col("karat", "العيار"), col("sold", "جرامات البيع", "grams"), col("making", "متوسط المصنعية للجرام (من جرام فأكثر)", "rate"),
                   col("small", "قطع أقل من جرام (العدد • متوسط المصنعية للقطعة)"),
                   col("bought", "جرامات الكسر المشتراة", "grams"), col("paid", "متوسط سعر شراء الكسر للجرام", "rate")]
        tables = []
        for key in sorted(people, key=lambda k: (names[k], k)):
            rows, unknown = [], ZERO3
            for k in sorted({kk for (ek, kk) in stats if ek == key}, reverse=True):
                s = stats[(key, k)]
                unknown += s["unknown"]
                rows.append({"karat": f"عيار {k}", "sold": s["sold"],
                             "making": (s["making"] / s["making_weight"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if s["making_weight"] else "غير معلوم" if s["sold"] else "—",
                             "small": (f"{s['small']} • {(s['small_making'] / s['small']).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP):,.2f} ج/قطعة" if s["small"] else "—"),
                             "bought": s["bought"], "paid": (s["paid"] / s["bought"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if s["bought"] else "—"})
            note = f"المصنعية غير معروفة في {unknown:,.3f} جرام مباع: لا تدخل في المتوسط." if unknown else ""
            tables.append(table(f"employee_{key}", names[key], columns, rows, note=note))
        if not tables:
            tables.append(table("employees", "أداء الموظفين", columns, []))
        meaning = ["لكل موظف وكل عيار على حدة (لا يُجمع بين الأعيار). المتوسطان موزونان بالوزن: المصنعية ÷ الجرامات المباعة المعروفة المصنعية، وسعر الشراء ÷ جرامات الكسر المشتراة. القطع الأقل من جرام تُباع بمصنعية للقطعة، فتظهر في عمود مستقل ولا تدخل متوسط الجرام.",
                   "الفواتير النهائية فقط بتاريخها، والمعكوسة بالكامل لا تُحسب. المرتجعات لا تُخصم (هذا نشاط البيع)."]
        cards = [total("موظفون لهم حركة", len(people), "count", "", "summary")]
        if reversed_invoices:
            cards.append(total("فواتير معكوسة غير محسوبة", len(reversed_invoices), "count", "", "summary"))
        # owner request 2026-10-31: a bar chart that COMPARES the employees, for the sales and for the scrap purchases, one chart per karat (karats are never added together)
        bars = []
        for k in sorted({kk for (_, kk) in stats}, reverse=True):
            for field, what in (("sold", "جرامات البيع"), ("bought", "جرامات الكسر المشتراة")):
                rows = [{"label": names[key], "value": stats[(key, k)][field]} for key in sorted(people, key=lambda x: (names[x], x)) if (key, k) in stats]
                rows = sorted(rows, key=lambda r: r["value"], reverse=True)
                if any(r["value"] for r in rows):
                    bars.append({"key": f"emp_{field}_{k}", "title": f"مقارنة الموظفين — عيار {k}: {what}", "karat": k, "kind": "grams", "rows": rows})
        return {"meaning": meaning, "tables": tables, "totals": cards, "options": options, "bars": bars}

    # ------------------------------------------------------------------ KPI (owner request 2026-11-08): «am I on track?» with a status and a decision sentence per item
    def _kpi(self, repo, gate, filters, start, end):
        """Sales, making, scrap-buying discount, gold-profit speed, expenses and a verdict per employee, each against the PREVIOUS period of the same length. Statuses are indicators for the owner's
        attention, not proof. Gold profit comes from the stored position snapshots (a period without two sheets is GRAY), expenses from the cash-flow report (GRAY without the cash / bank rights)."""
        span = end - start
        whole_month = start.day == 1 and end.day == 1 and span >= timedelta(days=28)
        if whole_month:                                                                        # owner 2026-11-09: a whole calendar month is compared with the month before it
            previous_start = (start - timedelta(days=1)).replace(day=1)
            scale, baseline_label = Decimal("1"), "الشهر السابق"
        else:                                                                                  # any other period: the AVERAGE of the 7 days before it, scaled to its length
            previous_start = start - timedelta(days=BASELINE_DAYS)                             # (a one-day period is compared with 1/7 of the week)
            scale = Decimal(str(span.total_seconds())) / Decimal(str(timedelta(days=BASELINE_DAYS).total_seconds()))
            baseline_label = "متوسط آخر 7 أيام"
        lines = [{**dict(r), "invoice_date": _dateish(r["invoice_date"])}
                 for r in invoice_amount_rules.corrected(repo.kpi_lines(previous_start, end), invoice_amount_rules.read(repo)[1])]
        now, before = kpi_rules.split(lines, start, end, previous_start)
        try:
            default = Decimal(str(repo.default_old_gold_discount() or kpi_rules.DEFAULT_DISCOUNT))
        except ArithmeticError:
            default = kpi_rules.DEFAULT_DISCOUNT
        below, known = kpi_rules.below_cost_counts(kpi_rules.pieces(now))
        profit_now = profit_before = None
        shop_gold_eq21 = None                                                                  # the shop's gold of the latest stocktake sheet (the dead-stock share is measured on it)
        if gate("MANAGEMENT_REVIEW") and gate("MARKET_TRIP_MANAGE") and gate("INTERMEDIARY_HOLDING_VIEW") and repo.has_table("position_snapshots"):
            sheets = [{**dict(r), "taken_at": _dateish(r["taken_at"])} for r in repo.position_snapshots()]
            if sheets:
                shop_gold_eq21 = _dec(max(sheets, key=lambda sh: sh["taken_at"])["gold_shop_eq21"])
            price_of = self._sell21_prices(repo)

            def gold_profit(a, b):
                """Owner 2026-11-12: how much gold + money-as-gold grew (the same figure as «ربح الذهب» and «الذهب في المحل»); None without two sheets or a price."""
                opening, closing, problem = snapshot_math.choose(sheets, a, b)
                if problem:
                    return None
                first, last = self._with_debts(opening, price_of, repo), self._with_debts(closing, price_of, repo)
                return None if first["total"] is None or last["total"] is None else last["total"] - first["total"]
            profit_now, profit_before = gold_profit(start, end), gold_profit(previous_start, start)
            if profit_before is not None:
                profit_before = Decimal(str(profit_before)) * scale
        profit = kpi_rules.profit_item(profit_now, profit_before)
        spent_now = spent_before = income_now = income_before = None
        flows_ok = False
        flow_items = {}                                                                     # label -> {"now": (out, in), "before": (out, in)}: where the recorded figures come from
        income_labels = None                                                                # owner 2026-11-10: income = ONLY the items of the active income categories of «حركة نقدية جديدة»
        if gate("CASH_VIEW") or gate("BANK_VIEW"):
            def flow(a, b, side):
                shown = {**filters, "from": a.date().isoformat(), "to": (b - timedelta(days=1)).date().isoformat()}
                nonlocal income_labels
                result = self._cashflow(repo, gate, shown, a, b)
                if result.get("income_labels") is not None:
                    income_labels = set(result["income_labels"])
                values = {item["label"]: _dec(item["value"]) for item in result["totals"]}
                for r in (result["tables"][0]["rows"] if result["tables"] else []):
                    flow_items.setdefault(r["label"], {"now": (ZERO2, ZERO2), "before": (ZERO2, ZERO2)})[side] = (_dec(r["out"]), _dec(r["in"]))
                return values.get(report_labels.RECORDED_EXPENSE), values.get(report_labels.RECORDED_INCOME)
            try:
                flow(start, end, "now"), flow(previous_start, start, "before")
                # compulsory items (salaries, invoice differences) are no indicator: they are left out of both periods, but stay listed in the detail table
                for v in flow_items.values():
                    v["before"] = (v["before"][0] * scale, v["before"][1] * scale)               # the 7-day total becomes the average for a period of this length
                kept = {k: v for k, v in flow_items.items() if not kpi_rules.is_mandatory_expense(k)}
                spent_now, spent_before = (sum((v[side][0] for v in kept.values()), ZERO2) for side in ("now", "before"))
                earning = {k: v for k, v in kept.items() if income_labels is None or k in income_labels}
                income_now, income_before = (sum((v[side][1] for v in earning.values()), ZERO2) for side in ("now", "before"))
                flows_ok = True
            except (ReportError, PermissionError):
                spent_now = spent_before = income_now = income_before = None
                flow_items = {}
        items = [kpi_rules.sales_item(now, before, scale), kpi_rules.profit_pct_item(now, before, max(span.days, 1)), kpi_rules.making_item(now, before, below, known),
                 kpi_rules.making_info_item("making_scrap", "متوسط مصنعية بيع الكسر للجرام", kpi_rules.scrap_sales(now), kpi_rules.scrap_sales(before)),
                 kpi_rules.making_info_item("making_bullion", "متوسط مصنعية السبائك والجنيهات للجرام", kpi_rules.bullion(now), kpi_rules.bullion(before)),
                 kpi_rules.scrap_item(now, default), profit,
                 kpi_rules.expenses_item(spent_now, spent_before, profit["status"]), kpi_rules.income_item(income_now, income_before)]
        extra_items, extra_tables = self._kpi_extras(repo, gate, start, end, now, flow_items if flows_ok else None, shop_gold_eq21)
        items += extra_items                                                                   # owner 2026-11-13: the items to catch early
        employees = kpi_rules.employee_rows(now, default)
        columns = [col("status", "الحالة"), col("title", "المؤشر"), col("value", "الفترة"), col("compare", baseline_label), col("advice", "القرار")]
        rows = [{**i, "status": kpi_rules.STATUS_TEXT[i["status"]]} for i in items]
        staff = [col("employee", "الموظف"), col("status_text", "الحالة"), col("lines", "بنود محسوبة"), col("low_making", "بنود مصنعية قليلة"), col("low_discount", "بنود خصم كسر قليل"), col("note", "الملاحظة")]
        meaning = ["كل مؤشر يقارن الفترة المختارة بالفترة السابقة لها بنفس الطول، وله حالة وجملة قرار. الحالات مؤشرات لانتباهك وليست إثباتًا.",
                   "مصنعية قليلة = ربح البند أقل من 2% من قيمة ذهبه (المصنعية − تكلفة الحرف). خصم كسر قليل = أقل من 1.5%. قطع أقل من جرام لا تدخل. السبائك والجنيهات (صنف سبيكة / جنية) والمشتراة منها بسعر السوق مع زيادة خارج مؤشرات المصنعية والموظفين.",
                   "مؤشرات الالتقاط المبكر: ذهب راكد (نسبته من ذهب المحل، وتحته القطع بالباركود)، مصنعية الموظف عيار 21 مقابل باقي الموظفين، خسية السوق وفاقد السبك (نسبتها من الذهب الخارج للسوق في آخر 90 يوم)، وأصناف بتتباع وخلصت.",
                   "ربح الذهب = زيادة (ذهب لقطات الجرد بعد الموردين + الكاش والبنوك محوّلة لذهب بسعر بيع 21) بجرام مكافئ عيار 21؛ المصروفات المسجلة من حركة الخزنة بدون المرتبات (إلزامية). غير المتاح يظهر رماديًا ولا يتحول لصفر."]
        cards = [total(report_labels.KPI_RED, sum(1 for i in items if i["status"] == kpi_rules.RED), "count", "", "summary", tone="deadcash"),
                 total(report_labels.KPI_YELLOW, sum(1 for i in items if i["status"] == kpi_rules.YELLOW), "count", "", "summary"),
                 total("موظفون يحتاجون مراجعة", sum(1 for r in employees if r["status"] == kpi_rules.RED), "count", "", "summary")]
        tables = [table("kpi", "KPI — هل أنا ماشي صح؟", columns, rows), table("kpi_staff", "الموظفون", staff, employees)]
        flagged = kpi_rules.flagged_lines(now, default)
        if flagged:
            # owner 2026-11-08: the lines behind every «انتبه», so nothing has to be searched for: open the invoice from the row
            tables.append(table("kpi_flagged", "البنود اللي محتاجة انتباه", [col("employee", "الموظف"), col("invoice", "الفاتورة"), col("date", "التاريخ", "date"), col("kind", "السبب"), col("karat", "العيار"),
                                                                           col("weight", "الوزن (جرام)", "grams"), col("detail", "التفصيل")], flagged))
        if flow_items:
            # owner 2026-11-08: show WHAT the recorded expenses / income of both periods are made of (the categorised treasury entries + market expenses), so a big figure can be traced.
            detail = [{"label": k + (" (إلزامي: خارج المؤشر)" if kpi_rules.is_mandatory_expense(k) else ""), "out_now": v["now"][0], "out_before": v["before"][0], "in_now": v["now"][1], "in_before": v["before"][1]}
                      for k, v in sorted(flow_items.items(), key=lambda kv: -(kv[1]["now"][0] + kv[1]["before"][0] + kv[1]["now"][1] + kv[1]["before"][1]))]
            tables.append(table("kpi_flow", "من إيه المصروفات والإيرادات المسجلة؟", [col("label", "البند"), col("out_now", "مصروف الفترة", "money"), col("out_before", "مصروف الفترة السابقة", "money"),
                                                                                   col("in_now", "إيراد الفترة", "money"), col("in_before", "إيراد الفترة السابقة", "money")], detail))
        tables.extend(extra_tables)
        return {"meaning": meaning, "tables": tables, "totals": cards}

    def _kpi_extras(self, repo, gate, start, end, now, flow_items, shop_gold_eq21):
        """Owner 2026-11-13, the items to catch early: dead stock (with its pieces by barcode), invoice differences, an employee's 21K making, market loss and sold-out fast sellers. Each one is GRAY
        (never a zero) when its right or its data is missing. Read only, on the caller's transaction."""
        items, tables = [], []
        today = self._today()
        limits = setting_rules.report_thresholds(repo)
        dead_eq21 = dead_count = sold_out = None
        if gate("INVENTORY_VIEW"):
            stock = list(repo.stock_items(("IN_STOCK",)))
            dead_rows = self._dead_piece_rows(stock, today - timedelta(days=limits["dead_stock_days"]), today)
            dead_eq21, dead_count = sum((r["eq21"] for r in dead_rows), ZERO3), len(dead_rows)
            tables.append(table("kpi_dead", f"القطع الراكدة بالباركود (أكثر من {limits['dead_stock_days']} يوم)", self._DEAD_PIECE_COLUMNS, dead_rows, paged=True,
                                note="مرتبة بالصنف ثم المصنع ثم الأثقل: تلاقيها على الرف بسهولة. التفاصيل الكاملة وفلتر العيار والبحث بالباركود في «تنبيهات المخزون»."))
            if gate("INVOICE_VIEW"):
                low, _ = self._low_stock(repo, stock, today, limits, lambda r: True)
                gone = sorted(((k, v) for k, v in low.items() if v["stock"] == 0), key=lambda kv: (-kv[1]["sold90"], kv[0][1]))
                sold_out = len(gone)
                tables.append(table("kpi_stockout", "أصناف بتتباع وخلصت", [col("type", "الصنف"), col("karat", "العيار"), col("factory", "المصنع"), col("size", "المقاس"), col("sold30", "مباع آخر 30 يوم", "count"),
                                                                           col("sold90", f"مباع آخر {limits['velocity_days']} يوم", "count")],
                                    [{"type": t, "karat": f"عيار {k}", "factory": f, "size": sz or "—", "sold30": v["sold30"], "sold90": v["sold90"]} for (k, t, f, sz), v in gone]))
        items.append(kpi_rules.dead_stock_item(dead_eq21, shop_gold_eq21, dead_count))
        rows21 = kpi_rules.making21_rows(now)
        items.append(kpi_rules.making21_item(rows21))
        if rows21:
            tables.append(table("kpi_making21", "مصنعية عيار 21 حسب الموظف", [col("employee", "الموظف"), col("grams", "جرامات البيع", "grams"), col("per_gram", "مصنعيته للجرام", "money"),
                                                                              col("others", "متوسط باقي الموظفين", "money"), col("share", "نسبته من الباقي (%)"), col("status_text", "الحالة")], rows21))
        loss_period = loss_window = issued = None
        if gate("MARKET_TRIP_MANAGE"):
            until = (end - timedelta(days=1)).date() + timedelta(days=1)
            window = until - timedelta(days=kpi_rules.MARKET_WINDOW_DAYS)
            loss_period, loss_window = self._market_loss_eq21(repo, start.date(), until), self._market_loss_eq21(repo, window, until)
            issued = self._issued_eq21(repo, window, until)
        items.append(kpi_rules.market_loss_item(loss_period, loss_window, issued))
        items.append(kpi_rules.stockout_item(sold_out))
        return items, tables

    @staticmethod
    def _market_loss_eq21(repo, first, until):
        """Melt loss + crucible loss + market loss in 21K-equivalent grams over [first, until): the SAME rule as the market report (_market), reversed documents not counted. None when a table is missing."""
        if not (repo.has_table("market_trip_settle_melts") and repo.has_table("market_trip_settle_lines")):
            return None
        grams = ZERO3
        for m in repo.trip_melts(first, until):
            if not m["reversal_id"]:
                grams += _dec(m["weight_loss_eq21"]) + _dec(m["fineness_loss_eq21"])
        for l in repo.trip_settle_lines(first, until):
            if l["entry_kind"] != "ST_LOSS" or l["reversal_id"]:
                continue
            weight = _dec(l["weight_grams"])
            grams += weight if l["source"] == "BAR" else eq21_math.post(eq21_math.analytical(weight, eq21_math.MASTER_KARAT, int(l["karat_value"])))
        return grams

    @staticmethod
    def _issued_eq21(repo, first, until):
        """The gold sent to the market (ISSUE legs that were not reversed) in 21K-equivalent grams over [first, until); None when the table is missing."""
        if not repo.has_table("market_trip_entry_gold"):
            return None
        return sum((_dec(g["weight_grams"]) * int(g["karat_value"]) / 21 for g in repo.trip_gold_legs(first, until) if g["entry_kind"] == "ISSUE" and not g["reversal_id"]), ZERO3)

    # ------------------------------------------------------------------ 3c. making profit (owner request): the making charged on a sale against the making COST of the piece
    def _makingprofit(self, repo, gate, filters, start, end):   # LEGACY_MAKING_COST: owner decision 2026-10-31
        """For every identified piece SOLD in the period (SELL_INVENTORY lines of FINALIZED, not fully reversed invoices): the making charged on the line minus the making COST of the piece =
        its profit or loss on the making. The cost is the CURRENT making cost of the piece's letter (owner 2026-11-08: a new cost applies to every piece, sold or in stock, old or new, because the
        next piece costs that much to replace); only a piece whose letter has NO cost set falls back to its own stored acquisition making per gram, and a piece with neither is ESTIMATED with the
        owner's default (shown apart as an estimate). A sale line whose making is unknown (legacy) is counted and left out of the margin, never turned into zero. Karats stay in separate tables (the cost is the same number for every karat). Sales activity only: returns are not netted."""
        karat = str(filters.get("karat") or "")
        if karat not in ("", "18", "21", "22", "24"):
            raise ReportError("FILTER_INVALID", "عيار غير صحيح.")
        wanted = str(filters.get("category") or "")
        if wanted and not wanted.isdigit():
            raise ReportError("FILTER_INVALID", "حرف غير صحيح.")
        costs = repo.category_costs()
        current = {int(r["category_id"]): _dec(r["cost"]) for r in (costs or [])}
        options = {"category": [{"value": "", "text": "الكل"}, {"value": "0", "text": NO_CATEGORY}] + [{"value": str(c["id"]), "text": c["code"]} for c in repo.item_categories()]}
        if wanted:
            filters["category_name"] = next((o["text"] for o in options["category"] if o["value"] == wanted), wanted)
        stats, reversed_invoices, by_time = {}, set(), {}
        daily = (end - start).days <= 35                                                                    # the margin over TIME: a day each for a short period, else a month each
        for r in invoice_amount_rules.corrected(repo.making_profit_lines(start, end), invoice_amount_rules.read(repo)[1]):
            if r["reversal_id"]:
                reversed_invoices.add(int(r["invoice_id"]))
                continue
            r = dict(r)
            bullion = False
            if r.get("line_type") == "SELL_OLD_GOLD" and r.get("z_category_id") and kpi_rules.is_bullion({"item_type": r.get("line_name")}):
                # owner 2026-11-28: a bar / pound sold from the scrap by weight (its line is named سبيكة / جنيه, as the KPI report recognises it) is NOT ordinary scrap: it carries the letter Z and the
                # letter Z's CURRENT cost (the cashback it was bought with), not letter W at zero cost
                r["category_id"], r["category_code"], bullion = r["z_category_id"], r.get("z_code") or "Z", True
            key = str(r["category_id"] or 0)
            if (wanted and key != wanted) or (karat and str(r["karat_value"]) != karat):
                continue
            weight = _dec(r["weight_grams"])
            s = stats.setdefault((int(r["karat_value"]), r["category_code"] or NO_CATEGORY), {"pieces": 0, "grams": ZERO3, "sold": ZERO2, "cost": ZERO2, "margin": ZERO2, "estimated": ZERO2,
                                                                                          "estimated_pieces": 0, "left_out": 0})
            s["pieces"] += 1
            s["grams"] += weight
            if r["making_total"] is None:
                s["left_out"] += 1                                                                          # legacy sale line: the making charged is unknown
                continue
            sold = _dec(r["making_total"])
            if r.get("line_type") == "SELL_OLD_GOLD":
                per_gram, estimated = (current.get(int(r["category_id"]), ZERO2) if bullion else ZERO2), False      # owner 2026-11-11: scrap sold by weight costs no making; 2026-11-28: a bar / pound carries Z's cost
            elif r.get("real_cost") is not None:
                per_gram, estimated = _dec(r["real_cost"]), False                                          # owner 2026-11-11: a piece bought from a supplier keeps its REAL purchase making
            elif r["category_id"] and int(r["category_id"]) in current:
                per_gram, estimated = current[int(r["category_id"])], False                                 # owner 2026-11-08: the letter's CURRENT cost applies to every piece, old or new
            elif r["piece_cost"] is not None:
                per_gram, estimated = _dec(r["piece_cost"]), False                                          # a letter without a set cost: the piece's own stored cost
            else:
                per_gram, estimated = LEGACY_MAKING_COST, True                                              # old stock with no stored cost: the owner's default (300 EGP/g), shown as an estimate
            cost = (per_gram * weight).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            s["sold"] += sold
            s["cost"] += cost
            s["margin"] += sold - cost
            if r.get("doc_date"):
                slot = (int(r["karat_value"]), _dateish(r["doc_date"]).strftime("%Y-%m-%d" if daily else "%Y-%m"))
                by_time[slot] = by_time.get(slot, ZERO2) + sold - cost
            if estimated:
                s["estimated"] += sold - cost
                s["estimated_pieces"] += 1
        columns = [col("category", "الحرف"), col("pieces", "القطع المباعة", "count"), col("grams", "الجرامات", "grams"), col("sold", "مصنعية البيع", "money"), col("cost", "تكلفة المصنعية", "money"),
                   col("margin", "الفرق (ربح / خسارة)", "money"), col("estimated", "منه تقديري", "money"), col("left_out", "قطع بدون حساب", "count")]
        tables, tot_margin, tot_estimated, tot_sold, tot_left = [], ZERO2, ZERO2, ZERO2, 0
        for k in sorted({kk for kk, _ in stats}, reverse=True):
            rows = [{"category": code, **{n: v for n, v in s.items() if n != "estimated_pieces"}} for (kk, code), s in sorted(stats.items(), key=lambda kv: kv[0][1]) if kk == k]
            for s in (s for (kk, _), s in stats.items() if kk == k):
                tot_margin += s["margin"]
                tot_estimated += s["estimated"]
                tot_sold += s["sold"]
                tot_left += s["left_out"]
            tables.append(table(f"making_{k}", f"ربح المصنعية — عيار {k}", columns, rows, karat=k))
        if not tables:
            tables.append(table("making", "ربح المصنعية", columns, []))
        meaning = ["الفرق = مصنعية البيع − تكلفة المصنعية. القطعة اللي اتشرت من مورد تُحسب بمصنعية شرائها الفعلية، والقطعة المصنوعة من الكسر تكلفتها صفر؛ غيرها = جراماتها × تكلفة جرام حرفها الحالية. لما تغيّر تكلفة حرف، التغيير يسري على كل القطع القديمة والجديدة لأن القطعة البديلة هتكلّف بالسعر الجديد؛ فأرقام الفترات السابقة تتغير معه.",
                   "الحرف اللي ملوش تكلفة مضبوطة تُحسب قطعه بتكلفتها المحفوظة، وقطعة بلا تكلفة أصلًا تُقدَّر بالرقم الافتراضي ويظهر فرقها منفصلًا في «منه تقديري». بيع مصنعيته مجهولة (قديم) يُعدّ في «قطع بدون حساب» ولا يدخل الفرق.",
                   "نشاط بيع فقط: المرتجعات لا تُخصم. بيع الكسر بالوزن (F7) في صف «W» بتكلفة صفر: ربحه = جراماته × متوسط مصنعية الجرام اللي اتباع بيها (يعني مصنعية البيع كلها). السبيكة والجنيه المباعان من الكسر (السطر اسمه سبيكة أو جنيه) في صف «Z» بتكلفة الحرف Z (الكاش باك)، مش في W. البيع اليدوي بدون هوية (F5) ليس في هذا التقرير.",
                   "الفاتورة التي صُحّح مبلغها تُحسب بآخر مبلغ مصحَّح: الفرق يتوزّع على مصنعية سطور بيعها بالوزن."]
        if costs is None:
            meaning.append("جدول تكلفة الحروف غير موجود في مستوى قاعدة البيانات الحالي: طبّق التحديثات.")
        cards = [total("الفرق على المصنعية", tot_margin, "money", "مصنعية البيع − تكلفتها للقطع المحسوبة" + (f" • منه تقديري {tot_estimated:,.2f}" if tot_estimated else ""), "margin",
                       tone="receivable" if tot_margin >= 0 else "payable"),
                 total("مصنعية البيع المحسوبة", tot_sold, "money", "للقطع التي لها تكلفة", "margin"),
                 total("قطع بدون حساب", tot_left, "count", "بلا تكلفة أو مصنعية بيعها مجهولة", "margin")]
        if reversed_invoices:
            cards.append(total("فواتير معكوسة غير محسوبة", len(reversed_invoices), "count", "", "margin"))
        bars = []
        for k in sorted({kk for kk, _ in stats}, reverse=True):
            timeline = [{"label": day, "value": v} for (kk, day), v in sorted(by_time.items(), key=lambda kv: kv[0][1]) if kk == k and v]        # chronological, never re-sorted by size
            if timeline:
                bars.append({"key": f"making_time_{k}", "title": f"الفرق على المصنعية حسب {'اليوم' if daily else 'الشهر'} — عيار {k} (جنيه)", "karat": k, "rows": timeline})
            rows_k = top_rows(((f"حرف {code}", s["margin"]) for (kk, code), s in stats.items() if kk == k), 12)
            if rows_k:
                bars.append({"key": f"making_margin_{k}", "title": f"الفرق على المصنعية حسب الحرف — عيار {k} (جنيه)", "karat": k, "rows": rows_k})
        return {"meaning": meaning, "tables": tables, "totals": cards, "options": options, "bars": bars}

    # ------------------------------------------------------------------ 3d. scrap cost (owner request): what the shop really paid per gram for the scrap it bought
    def _scrapcost(self, repo, gate, filters, start, end):
        """Per KARAT: the grams of scrap bought from customers and the value paid for them, as the weighted average price per gram, for the PERIOD and cumulatively from the first stored purchase up
        to the end of the period; and, for information, the latest stored SHOP_BUY price of that karat with the difference (average of the period minus that price: positive = the shop paid more than
        the price it would pay today). Only FINALIZED invoices; fully reversed ones are not counted. The value is the line total before the invoice's final EGP-5 rounding. It is a price comparison,
        NOT a valuation of the stock."""
        karat = str(filters.get("karat") or "")
        if karat not in ("", "18", "21", "22", "24"):
            raise ReportError("FILTER_INVALID", "عيار غير صحيح.")
        group = str(filters.get("group") or "month")
        if group not in ("week", "month", "year"):
            raise ReportError("FILTER_INVALID", "تجميع غير صحيح.")
        period, cumulative, reversed_invoices, in_period, coins = {}, {}, set(), [], {}
        for r in invoice_amount_rules.corrected(repo.scrap_cost_lines(end), invoice_amount_rules.read(repo)[1]):
            if r["reversal_id"]:
                if _dateish(r["doc_date"]) >= start:
                    reversed_invoices.add(int(r["invoice_id"]))
                continue
            k = int(r["karat_value"])
            if karat and str(k) != karat:
                continue
            grams, paid = _dec(r["weight_grams"]), _dec(r["line_total"])
            if _dateish(r["doc_date"]) < start:
                continue
            if r.get("scrap_kind"):                                                # pound coins / bars are bought at the market price plus a premium, not as scrap: never in the scrap average
                c = coins.setdefault((str(r["scrap_kind"]), k), {"grams": ZERO3, "paid": ZERO2})
                c["grams"] += grams
                c["paid"] += paid
                continue
                                                                      # owner 2026-11-02: only the selected period counts (older, imported history mixed other prices in)
            in_period.append((k, _dateish(r["doc_date"]).date(), grams, paid))
            b = period.setdefault(k, {"grams": ZERO3, "paid": ZERO2})
            b["grams"] += grams
            b["paid"] += paid
        cumulative = period                                                        # kept as the name the market / signal helpers take: it is now the period itself
        latest = {}
        if repo.has_table("gold_price_quotes"):
            for r in repo.gold_price_daily():                                      # ascending by day: the last one per karat is the latest stored price
                latest[int(r["karat_value"])] = (_dateish(r["day"]).date(), _dec(r["buy"]))

        def average(b):
            return (b["paid"] / b["grams"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if b and b["grams"] else None
        columns = [col("karat", "العيار"), col("p_grams", "جرامات الفترة", "grams"), col("p_paid", "المدفوع في الفترة", "money"), col("p_avg", "متوسط سعر الجرام (الفترة)", "rate"),
                   col("price", "سعر شراء المحل الحالي", "rate"),
                   col("diff", "الفرق عن السعر الحالي", "rate")]
        rows, cards = [], []
        for k in sorted(set(period) | set(cumulative), reverse=True):
            p = period.get(k)
            p_avg = average(p)
            price = latest.get(k)
            rows.append({"karat": f"عيار {k}", "p_grams": p["grams"] if p else ZERO3, "p_paid": p["paid"] if p else ZERO2, "p_avg": p_avg if p_avg is not None else "—",
                         "price": price[1] if price else "—",
                         "diff": (p_avg - price[1]) if p_avg is not None and price else "—"})
            if p_avg is not None:
                note = f"{p['grams']:,.3f} جرام بقيمة {p['paid']:,.2f} ج"
                cards.append(total(f"متوسط تكلفة كسر عيار {k}", f"{p_avg:,.2f} ج/جرام", "text", note, "scrapavg", karat=k))
        meaning = ["متوسط مرجح: كل ما دفعناه ÷ كل جرامات الكسر المشتراة من العملاء، لكل عيار على حدة (لا يُجمع بين الأعيار). يُحسب من مشتريات الفترة المختارة فقط.",
                   "القيمة هي إجمالي بند شراء الكسر (بعد خصم الكسر) قبل تقريب الفاتورة النهائي. الفواتير المعكوسة بالكامل لا تُحسب.",
                   "الفرق عن السعر الحالي = متوسط الفترة − آخر سعر شراء مخزن: الموجب يعني أن الشراء كان بأعلى من سعر اليوم. هو مقارنة أسعار وليس تقييمًا للمخزون."]
        if reversed_invoices:
            cards.append(total("فواتير معكوسة غير محسوبة", len(reversed_invoices), "count", "", "summary"))
        tables = [table("scrapcost", "تكلفة الكسر المشترى", columns, rows)]
        coin_rows = [{"kind": {"POUND": "جنيه ذهب", "BAR": "سبيكة"}.get(kind, kind), "karat": f"عيار {k}", "grams": c["grams"], "paid": c["paid"],
                      "avg": (c["paid"] / c["grams"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if c["grams"] else "—"}
                     for (kind, k), c in sorted(coins.items(), key=lambda kv: (kv[0][0], -kv[0][1])) if not karat or str(k) == karat]
        if coin_rows:
            tables.append(table("scrap_coins", "الجنيهات والسبائك المشتراة (منفصلة عن الكسر)", [col("kind", "النوع"), col("karat", "العيار"), col("grams", "الجرامات", "grams"),
                                                                                         col("paid", "المدفوع (شامل الزيادة)", "money"), col("avg", "متوسط سعر الجرام", "rate")], coin_rows))
        if gate("MARKET_TRIP_MANAGE") and repo.has_table("market_trip_entries"):
            tables.append(self._scrap_market_result(repo, gate, start, end, karat, cumulative, latest, average))
        accumulation = self._scrap_accumulation(in_period, group, latest)
        if accumulation:
            label = {"week": "الأسبوع", "month": "الشهر", "year": "السنة"}[group]
            tables.append(table("scrap_accumulation", f"التجميع حسب {label} (يتراكم داخل الفترة المختارة)", [
                col("bucket", label), col("karat", "العيار"), col("grams", "جرامات", "grams"), col("paid", "المدفوع", "money"), col("avg", "متوسط سعر الجرام", "rate"),
                col("run_grams", "الجرامات المتراكمة", "grams"), col("run_paid", "المدفوع المتراكم", "money")], accumulation))
            meaning.append("«التجميع» يجمع مشتريات الكسر في أسابيع أو شهور أو سنين (اختر من فلتر التجميع) ويتراكم داخل الفترة التي اخترتها؛ كل عيار على حدة ولا يُجمع بين الأعيار. الكسب / الخسارة بسعر شراء المحل الحالي (غير محقق).")
        meaning.append("الجنيهات والسبائك المشتراة (scrap_kind) تُعرض في جدول منفصل ولا تدخل في متوسط الكسر: تُشترى بسعر السوق مع زيادة وبلا خصم كسر، فتشوّه متوسط الكسر العادي.")
        bars = []
        for k in sorted({int(r["karat"].split()[-1]) for r in accumulation}, reverse=True):
            mine = [r for r in accumulation if r["karat"] == f"عيار {k}" and r["avg"] != "—"][-SCRAP_CHART_BUCKETS:]         # chronological, the last buckets only
            if mine:
                bars.append({"key": f"scrap_avg_{k}", "title": f"متوسط سعر شراء الجرام لكل فترة — عيار {k} (جنيه)", "karat": k, "rows": [{"label": r["bucket"], "value": r["avg"]} for r in mine]})
        return {"meaning": meaning, "tables": tables, "totals": cards, "bars": bars}

    # ------------------------------------------------------------------ 3e. demand and seasonality (owner request): sold grams per month, a simple seasonal forecast and the price association
    def _scrap_market_result(self, repo, gate, start, end, karat, cumulative, latest, average):
        """What went to the market and how it came out, ONE CUSTODY TRIP AT A TIME (owner 2026-11-01): per trip and karat the scrap issued (cost = grams x the cumulative average cost of that
        karat), what came back to the shop (valued at the CURRENT shop buy price), the proceeds of the custody gold sales of that trip and its melt / crucible / market loss (valued at the current
        21K shop buy price). Approximate realised result of the trip = sales proceeds + current value of the returned gold - cost of the issued gold; gold still in custody unsold is NOT in it.
        Documents sit in the period by their own entry date; a reversed document is left out."""
        first, until = start.date(), (end - timedelta(days=1)).date() + timedelta(days=1)
        trips = {}

        def trip(r):
            return trips.setdefault(int(r["trip_id"]), {"out": {}, "back": {}, "proceeds": ZERO2, "sold": ZERO3, "loss": ZERO3})
        if repo.has_table("market_trip_entry_gold"):
            for r in repo.trip_gold_legs(first, until):
                k = int(r["karat_value"])
                if r["reversal_id"] or (karat and str(k) != karat):
                    continue
                side = trip(r)["out" if r["entry_kind"] == "ISSUE" else "back"]
                side[k] = side.get(k, ZERO3) + _dec(r["weight_grams"])
        if repo.has_table("market_trip_gold_sales"):
            for r in repo.trip_gold_sales(first, until):
                if not r["reversal_id"]:
                    t = trip(r)
                    t["proceeds"] += _dec(r["total_price"])
                    t["sold"] += _dec(r["weight_grams"])
        if repo.has_table("market_trip_settle_melts"):
            for m in repo.trip_melts(first, until):
                if not m["reversal_id"]:
                    trip(m)["loss"] += _dec(m["weight_loss_eq21"]) + _dec(m["fineness_loss_eq21"])
        if repo.has_table("market_trip_settle_lines"):
            for l in repo.trip_settle_lines(first, until):
                if l["entry_kind"] != "ST_LOSS" or l["reversal_id"]:
                    continue
                grams_ = _dec(l["weight_grams"])
                if l["source"] != "BAR":
                    grams_ = eq21_math.post(eq21_math.analytical(grams_, eq21_math.MASTER_KARAT, int(l["karat_value"])))
                trip(l)["loss"] += grams_
        columns = [col("trip", "الخرجة"), col("karat", "البند"), col("out", "خرج للعهدة (جرام)", "grams"), col("cost", "تكلفته (متوسط التكلفة)", "money"), col("back", "جرامات", "grams"),
                   col("back_value", "القيمة / العائد", "money")]
        price21 = latest.get(21)
        rows = []
        for trip_id in sorted(trips):
            t, code = trips[trip_id], f"MT{trip_id:06d}"
            cost_total, back_total = ZERO2, ZERO2
            for k in sorted(set(t["out"]) | set(t["back"]), reverse=True):
                avg, price = average(cumulative.get(k)), latest.get(k)
                cost = (t["out"].get(k, ZERO3) * avg).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if avg is not None else None
                value = (t["back"].get(k, ZERO3) * price[1]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if price else None
                cost_total += cost or ZERO2
                back_total += value or ZERO2
                rows.append({"trip": code, "karat": f"عيار {k} (راجع للمحل بالسعر الحالي)", "out": t["out"].get(k, ZERO3), "cost": cost if cost is not None else "غير معلوم",
                             "back": t["back"].get(k, ZERO3), "back_value": value if value is not None else "غير معلوم"})
            loss_value = (-t["loss"] * price21[1]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if price21 else None          # shown as a NEGATIVE value (a loss), a gain positive
            rows.append({"trip": code, "karat": "عائد بيع ذهب العهدة", "out": ZERO3, "cost": ZERO2, "back": t["sold"], "back_value": t["proceeds"]})
            rows.append({"trip": code, "karat": "الفاقد والخسية (مكافئ 21، بسعر 21 الحالي)", "out": ZERO3, "cost": ZERO2, "back": t["loss"],
                         "back_value": loss_value if loss_value is not None else "غير معلوم"})
            rows.append({"trip": code, "karat": "النتيجة التقريبية المحققة", "out": ZERO3, "cost": cost_total, "back": ZERO3, "back_value": t["proceeds"] + back_total - cost_total})
        result = table("scrap_market", "ما خرج للسوق ونتيجته — كل خرجة لوحدها (تقريبي)", columns, rows)
        result["note"] = ("لكل خرجة: النتيجة = عائد البيع + قيمة الراجع للمحل بالسعر الحالي − تكلفة ما خرج (متوسط تكلفة كسر الفترة المختارة). الذهب الذي ما زال في العهدة ولم يُبَع لا يدخل فيها، "
                          "والفاقد يظهر منفصلًا لأنه ناقص من الراجع أصلًا. تُحسب المستندات بتاريخها داخل الفترة المختارة.")
        return result

    @staticmethod
    def _scrap_accumulation(lines, group, latest):
        """Purchases of the period bucketed by week (starting Saturday), month or year, per karat, with the running totals of each karat across the buckets. The gain is the grams x the latest stored
        SHOP_BUY of that karat - what was paid (unrealised); a karat with no stored price shows a dash and never a zero."""
        def key(day):
            if group == "year":
                return day.strftime("%Y"), day.strftime("%Y")
            if group == "month":
                return day.strftime("%Y-%m"), day.strftime("%Y-%m")
            monday_shift = (day.weekday() - 5) % 7                         # Python: Monday = 0, Saturday = 5
            first = day - timedelta(days=monday_shift)
            return first.isoformat(), f"أسبوع يبدأ {first.isoformat()}"
        buckets = {}
        for k, day, grams, paid in lines:
            sort_key, label = key(day)
            b = buckets.setdefault((k, sort_key), {"label": label, "grams": ZERO3, "paid": ZERO2})
            b["grams"] += grams
            b["paid"] += paid
        rows, running = [], {}
        for (k, sort_key) in sorted(buckets, key=lambda x: (x[1], -x[0])):
            b = buckets[(k, sort_key)]
            price = latest.get(k)
            gain = (b["grams"] * price[1] - b["paid"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if price else None
            run = running.setdefault(k, {"grams": ZERO3, "paid": ZERO2, "gain": ZERO2, "known": True})
            run["grams"] += b["grams"]
            run["paid"] += b["paid"]
            if gain is None:
                run["known"] = False
            else:
                run["gain"] += gain
            rows.append({"bucket": b["label"], "karat": f"عيار {k}", "grams": b["grams"], "paid": b["paid"],
                         "avg": (b["paid"] / b["grams"]).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP) if b["grams"] else "—", "gain": gain if gain is not None else "—",
                         "run_grams": run["grams"], "run_paid": run["paid"], "run_gain": run["gain"] if run["known"] else "—"})
        return rows

    def _scrap_sell_signal(self, repo, karats, period, cumulative, average):
        """Per karat an INDICATION of whether now is a reasonable time to sell the scrap bought: the current SHOP_BUY price against the average cost (the break-even: the period average, else the
        cumulative one), the trend (7-day change and the 30-day average) and the position inside the last 90 days. Rule based on the stored prices only; a missing history is stated, never guessed."""
        series_by_karat = self._price_series(repo)
        out = []
        for k in karats:
            series = series_by_karat.get(k) or []
            base = average(period.get(k)) or average(cumulative.get(k))
            if not series or base is None:
                continue
            price = Decimal(series[-1][1])
            gap_pct = ((price - base) / base * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
            above = price >= base
            week = indicators_math.change(series, 1, 7)
            avg30 = indicators_math.moving_average(series, 1, 30)
            position = indicators_math.range_position(series, 1, indicators_math.HINT_DAYS)
            rising = (week is not None and week[0] > 0) or (avg30 is not None and avg30[1] is not None and avg30[1] > 0)
            falling = (week is not None and week[0] < 0) and (avg30 is None or avg30[1] is None or avg30[1] <= 0)
            trend = "صاعد" if rising and not falling else "نازل" if falling else "متذبذب / غير واضح" if week is not None or avg30 is not None else "بيانات غير كافية"
            high = position is not None and position[0] >= 1 - indicators_math.QUARTER
            where = "غير متاح" if position is None else ("الربع الأعلى" if high else "الربع الأدنى" if position[0] <= indicators_math.QUARTER else "في المنتصف") + f" ({position[0] * 100:,.0f}%)"
            if above and (high or trend == "نازل"):
                advice = "وقت مناسب للبيع: السعر فوق التعادل" + (" وقريب من أعلى آخر 90 يوم." if high else " والسعر بدأ ينزل.")
            elif above and trend == "صاعد":
                advice = "فوق التعادل والسعر صاعد: البيع يحقق ربح، ولو تستنى قد يزيد؛ ممكن تبيع جزءًا."
            elif above:
                advice = "فوق التعادل: البيع الآن يغطي فلوسك والسعر مش في قمته."
            elif trend == "صاعد":
                advice = f"تحت التعادل والسعر صاعد: استنى، يلزم {base:,.2f} للتعادل."
            else:
                advice = f"تحت التعادل: البيع الآن خسارة، يلزم {base:,.2f} للتعادل."
            out.append({"karat": f"عيار {k}", "price": price, "breakeven": base, "gap": f"{'+' if gap_pct > 0 else ''}{gap_pct:,.2f}%", "trend": trend, "position": where, "advice": advice})
        return out

    def _demand(self, repo, gate, filters, start, end):
        """The shop's SOLD GRAMS per month (the old shop's imported history up to the day before the owner's initial balance, then the new system), the seasonal index of every calendar month that was
        seen at least twice, a forecast of the next three months and the association between the monthly 21K selling price and the grams. A small explainable statistic (services/demand_forecast.py),
        not a promise: every number says how many observations stand behind it and a figure that the history cannot support is not produced. The old history has no karat (all karats together)
        and its weights exist only from February 2025."""
        from services import demand_forecast as forecast_math
        today = self._today()
        daily, legacy, opening = self._demand_daily(repo)
        series = forecast_math.monthly(daily, today)
        prices = {}
        sell_prices = {}
        for day, _buy, sell in self._price_series(repo).get(21, []):
            sell_prices.setdefault((day.year, day.month), []).append(sell)
        for key, values in sell_prices.items():
            prices[key] = (sum(values, Decimal(0)) / len(values)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        grams_by_month = {(m["year"], m["month"]): m["grams"] for m in series}
        months_ar = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر")
        rows = []
        for m in series:
            before = grams_by_month.get((m["year"] - 1, m["month"]))
            change = None
            if m["complete"] and m["grams"] is not None and before:
                change = ((m["grams"] - before) / before * 100).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)
            rows.append({"month": f"{months_ar[m['month'] - 1]} {m['year']}" + ("" if m["complete"] else " (لم ينتهِ)"), "bills": m["bills"],
                         "grams": m["grams"].quantize(Decimal("0.001")) if m["grams"] is not None else "غير معلوم", "price": prices.get((m["year"], m["month"]), "—"),
                         "yoy": f"{change:+}%" if change is not None else "—"})
        indices = forecast_math.seasonal_indices(series)
        season_rows = [{"month": months_ar[i - 1], "index": f"{indices[i][0]:.2f}" if i in indices else "—", "observations": indices[i][1] if i in indices else 0} for i in range(1, 13)]
        predicted = forecast_math.forecast(series, today)
        forecast_rows = [{"month": f"{months_ar[f['month'] - 1]} {f['year']}", "grams": f["grams"], "confidence": f["confidence"], "basis": f"معامل موسمي {f['index']:.2f} ({f['observations']} سنة)" if f["index"] is not None else "متوسط آخر 6 أشهر فقط"}
                         for f in predicted]
        link = forecast_math.elasticity(series, prices)
        complete = forecast_math.usable(series)
        cards = []
        if complete:
            last_six = complete[-forecast_math.TREND_MONTHS:]
            average = sum((m["grams"] for m in last_six), Decimal(0)) / len(last_six)
            cards.append(total("متوسط المبيعات الشهري", f"{average:,.1f} جرام", "text", f"متوسط آخر {len(last_six)} أشهر كاملة بأوزان معروفة", "demand"))
            cards.append(total("آخر شهر كامل", f"{complete[-1]['grams']:,.1f} جرام", "text", f"{months_ar[complete[-1]['month'] - 1]} {complete[-1]['year']}", "demand"))
        if predicted:
            first = predicted[0]
            cards.append(total("المتوقع للشهر القادم", f"{first['grams']:,.1f} جرام", "text", f"ثقة {first['confidence']} • {forecast_rows[0]['basis']}", "demand"))
        if link is not None:
            cards.append(total("علاقة السعر بالطلب", f"{link['slope']:+.2f}", "text", f"عند ارتفاع سعر بيع 21 بنسبة 10% يتغير البيع بحوالي {link['slope'] * 10:+.1f}% • علاقة {forecast_math.strength(link['r'])} (ن = {link['n']} شهرًا)", "demand"))
        notes = []
        if legacy is None:
            notes.append("جدول تاريخ مبيعات المحل القديم غير موجود في مستوى قاعدة البيانات الحالي: طبّق التحديثات.")
        if opening is None:
            notes.append("الرصيد الافتتاحي غير مسجل: المبيعات من النظام الجديد لا تدخل التقرير بعد (تاريخ المحل القديم فقط).")
        meaning = ["إحصاء بسيط من أرقام مبيعاتك، وليس نموذج ذكاء اصطناعي ولا وعدًا بالمستقبل: كل رقم معه عدد المشاهدات خلفه، وما لا يدعمه التاريخ لا يُحسب.",
                   "تاريخ المحل القديم بجرامات كل الأعيار معًا (بدون تفصيل عيار) وأوزانه معروفة من فبراير 2025 فقط؛ الشهر الجاري لا يدخل الحساب لأنه لم ينتهِ. المعامل الموسمي يحتاج مشاهدتين على الأقل لنفس الشهر.",
                   "علاقة السعر بالطلب ارتباط إحصائي على أشهر قليلة، ولا تثبت أن السعر هو السبب (قد يكون نمو المحل أو موسم بعينه)."] + notes
        cols = [col("month", "الشهر"), col("bills", "عدد الفواتير", "count"), col("grams", "الجرامات المباعة", "grams"), col("price", "متوسط سعر بيع 21", "rate"), col("yoy", "عن نفس الشهر العام الماضي")]
        charts = [{"chart": "المبيعات على مدار السنة — شهريًا (خط)", "ref": {"type": "DEMAND_CHART", "id": "M"}}, {"chart": "المبيعات على مدار السنة — أسبوعيًا (خط)", "ref": {"type": "DEMAND_CHART", "id": "W"}}]
        tables = [table("charts", "الرسوم البيانية", [col("chart", "الرسم")], charts),
                  table("monthly", "المبيعات الشهرية (جرامات كل الأعيار)", cols, rows),
                  table("seasonal", "معامل الموسمية لكل شهر (1.00 = المتوسط العام)", [col("month", "الشهر"), col("index", "المعامل"), col("observations", "عدد السنوات", "count")], season_rows),
                  table("forecast", "التوقع للأشهر القادمة", [col("month", "الشهر"), col("grams", "الجرامات المتوقعة", "grams"), col("confidence", "الثقة"), col("basis", "الأساس")], forecast_rows)]
        if not predicted:
            tables[-1]["note"] = "التاريخ أقصر من " + str(forecast_math.TREND_MONTHS) + " أشهر كاملة بأوزان معروفة: لا يوجد توقع."
        # ---- seasons that move with the Islamic calendar, the weekday and the part of the month (daily grams; services/season_patterns.py)
        from services import season_patterns as season_math
        values, first_day, last_day = season_math.daily_values(daily, today)
        uplifts = season_math.season_uplifts(values, first_day, last_day, today)
        upcoming = season_math.next_season(today)

        def next_start(key):
            for year in (today.year, today.year + 1):
                for w in season_math.season_windows(year):
                    if w["key"] == key and w["end"] >= today:
                        return w
            return None
        season_rows = []
        for key, name in season_math.SEASONS:
            entry, window = uplifts[key], next_start(key)
            season_rows.append({"season": name, "years": len(entry["years"]), "uplift": f"×{entry['mean']:.2f}" if entry["mean"] is not None else "غير مقاس",
                                "detail": " • ".join(f"{y['year']}: ×{y['uplift']:.2f}" for y in entry["years"]) or "التاريخ لا يغطي الموسم وما حوله",
                                "next": f"{window['start']:%Y-%m-%d} → {window['end']:%Y-%m-%d}" if window else "—"})
        tables.insert(2, self._month_vs_last_year(repo, today))
        weekday = season_math.weekday_pattern(values, first_day, last_day)
        parts = season_math.month_pattern(values, first_day, last_day)
        tables.append(table("seasons", "مواسم الأعياد والمناسبات (متوسط البيع اليومي مقابل الأيام المحيطة)",
                            [col("season", "الموسم"), col("years", "سنوات مقاسة", "count"), col("uplift", "ارتفاع الطلب المعتاد"), col("detail", "كل سنة"), col("next", "الموعد القادم")], season_rows))
        tables.append(table("weekdays", "نمط أيام الأسبوع (1.00 = متوسط اليوم)", [col("name", "اليوم"), col("index", "المعامل"), col("days", "عدد الأيام", "count")],
                            [{"name": p["name"], "index": f"{p['index']:.2f}", "days": p["days"]} for p in weekday]))
        tables.append(table("monthparts", "نمط أجزاء الشهر (1.00 = متوسط اليوم)", [col("label", "الجزء"), col("index", "المعامل"), col("days", "عدد الأيام", "count")],
                            [{"label": p["label"], "index": f"{p['index']:.2f}", "days": p["days"]} for p in parts]))
        if not weekday:
            tables[-2]["note"] = "التاريخ لا يكفي لنمط الأسبوع (يلزم " + str(season_math.MIN_WEEKDAY_DAYS) + " أيام على الأقل لكل يوم)."
        if not parts:
            tables[-1]["note"] = "التاريخ لا يكفي لنمط الشهر (يلزم " + str(season_math.MIN_MONTH_PART_DAYS) + " يومًا على الأقل لكل جزء)."
        heat = season_math.heatmap(values, first_day, last_day)
        heatmap = self._demand_heatmap(heat, season_math)
        tables.append(table("heatmap", "خريطة الطلب: يوم الأسبوع × جزء الشهر (متوسط الجرامات اليومية، كل الأعيار معًا)", [col("name", "اليوم")] + [col(f"part{i}", label) for i, (_, _, label) in enumerate(season_math.MONTH_PARTS)],
                            [{"name": r["name"], **{f"part{c['col']}": c["text"] for c in heatmap["cells"] if c["row"] == r["row"]}} for r in heatmap["rows"]] if heatmap["available"] else []))
        if upcoming is not None:
            measured = uplifts[upcoming["key"]]
            typical = f"الارتفاع المعتاد ×{measured['mean']:.2f} ({len(measured['years'])} سنة)" if measured["mean"] is not None else "لم يُقَس ارتفاعه بعد"
            cards.append(total("أقرب موسم", upcoming["name"], "text", ("جارٍ الآن" if upcoming["days_left"] == 0 else f"بعد {upcoming['days_left']} يوم") + f" • من {upcoming['start']:%Y-%m-%d} إلى {upcoming['end']:%Y-%m-%d} • {typical}", "demand"))
        meaning.append("مواسم الأعياد وعيد الأم تُحسب على أيام كل سنة الفعلية (التقويم الهجري الجدولي، قد يختلف يومًا أو يومين عن الرؤية، ونوافذها أسبوع أو أكثر): متوسط البيع اليومي داخل النافذة ÷ متوسط الأيام المحيطة بها (28 يومًا قبلها وبعدها دون أي نافذة موسم أخرى). "
                       "لكل موسم سنتان على الأكثر من التاريخ الحالي، فالأرقام مؤشر لا وعد. النمط الأسبوعي والشهري من الأيام التي فيها أوزان معروفة حتى أمس؛ اليوم الذي لا فواتير فيه صفر حقيقي.")
        return {"meaning": meaning, "tables": tables, "totals": cards, "heatmap": heatmap}

    @staticmethod
    def _demand_heatmap(heat, season_math):
        """The weekday x month-part heatmap of the demand report: the numeric cells of season_patterns.heatmap() (Decimal mean, ratio 0..1, days) plus the display strings the screen draws; QML calculates nothing.
        A cell with too few days says «بيانات غير كافية» and has no number; a sparse history gives `available` False with the reason."""
        title = "خريطة الطلب: يوم الأسبوع × جزء الشهر (متوسط الجرامات اليومية، كل الأعيار معًا)"
        unit = "جرام يوميًا"
        if heat is None or heat["enough_cells"] == 0:
            return {"available": False, "title": title, "unit": unit, "min_days": season_math.MIN_HEATMAP_DAYS, "rows": [], "parts": [], "cells": [], "max_mean": Decimal(0), "max_text": "",
                    "note": "التاريخ لا يكفي لخريطة الطلب: بيانات غير كافية (يلزم " + str(season_math.MIN_HEATMAP_DAYS) + " أيام على الأقل في كل خانة وسجل مبيعات متصل)."}
        cells = []
        for c in heat["cells"]:
            if c["enough"]:
                text = f"{c['mean']:,.1f}"
                tip = f"{c['name']} • {c['label']} • المتوسط {c['mean']:,.1f} {unit} • عدد الأيام {c['days']}"
            else:
                text = "بيانات غير كافية"
                tip = f"{c['name']} • {c['label']} • بيانات غير كافية (عدد الأيام {c['days']}، يلزم {heat['min_days']} على الأقل)"
            cells.append({**c, "text": text, "tip": tip})
        missing = heat["enough_cells"] < len(heat["cells"])
        note = "اللون الأغمق = متوسط يومي أعلى؛ أعلى خانة " + f"{heat['max_mean']:,.1f}" + " " + unit + ". الخانة الفارغة لها أقل من " + str(heat["min_days"]) + " أيام فلا تُحسب (ليست صفرًا)." if missing else                "اللون الأغمق = متوسط يومي أعلى؛ أعلى خانة " + f"{heat['max_mean']:,.1f}" + " " + unit + "."
        return {"available": True, "title": title, "unit": unit, "min_days": heat["min_days"], "rows": [{"row": i, "weekday": w["weekday"], "name": w["name"]} for i, w in enumerate(heat["weekdays"])],
                "parts": [p["label"] for p in heat["parts"]], "cells": cells, "max_mean": heat["max_mean"], "max_text": f"{heat['max_mean']:,.1f}", "note": note}

    def _month_vs_last_year(self, repo, today):
        """The month so far against the SAME span of the same month LAST YEAR, per KARAT (never summed across karats): sold grams and lines, the previous grams and the change (the home-page card moved here, owner 2026-11-01)."""
        first = today.replace(day=1)
        previous_first = first.replace(year=first.year - 1)
        next_month = (previous_first.replace(day=28) + timedelta(days=4)).replace(day=1)
        previous_end = min(previous_first + timedelta(days=today.day), next_month)
        now = {int(r["karat_value"]): r for r in repo.sold_by_karat(first, today + timedelta(days=1))}
        before = {int(r["karat_value"]): Decimal(str(r["grams"])) for r in repo.sold_by_karat(previous_first, previous_end)}
        rows = []
        for karat in sorted(set(now) | set(before)):
            grams = Decimal(str(now[karat]["grams"])) if karat in now else Decimal(0)
            last = before.get(karat, Decimal(0))
            if last:
                percent = (grams - last) / last * 100
                change = f"{'▲' if percent > 0 else '▼' if percent < 0 else '='} {abs(percent):.0f}%"
            else:
                change = "لا مبيعات في الفترة المقابلة"
            rows.append({"karat": f"عيار {karat}", "grams": grams.quantize(Decimal("0.001")), "pieces": int(now[karat]["pieces"]) if karat in now else 0,
                         "previous": last.quantize(Decimal("0.001")), "change": change})
        title = f"مبيعات شهر {today:%m/%Y} حتى يوم {today.day} مقابل نفس الفترة من السنة الماضية (لكل عيار)"
        return table("month_vs_year", title, [col("karat", "العيار"), col("grams", "الجرامات المباعة", "grams"), col("pieces", "عدد البنود", "count"),
                                              col("previous", "نفس الفترة السنة الماضية", "grams"), col("change", "التغير")], rows,
                     note="" if rows else "لا مبيعات في الفترتين.")

    def _demand_daily(self, repo):
        """The sold grams per DAY: the old shop's imported history up to the day before the owner's initial balance, then the new system from that day. Returns (daily, legacy rows or None, opening date or None)."""
        legacy = repo.sales_history_legacy()
        opening = repo.opening_date()
        daily = []
        for r in legacy or []:
            day = _dateish(r["day"]).date()
            if opening is None or day < opening:
                daily.append({"date": day, "bills": int(r["bills"]), "bills_with_weight": int(r["bills_with_weight"]), "grams": _dec(r["grams"])})
        if opening is not None:
            daily += [{"date": _dateish(r["day"]).date(), "bills": int(r["bills"]), "bills_with_weight": int(r["bills_with_weight"]), "grams": _dec(r["grams"])} for r in repo.sales_new_daily(opening)]
        return daily, legacy, opening

    MAX_CHART_YEARS = 6

    def demand_chart(self, granularity, years, *, _expected_actor=None):
        """The sales line chart over the year: `granularity` M = the 12 months, W = the ISO weeks; one line per YEAR the owner chose to compare (`years` = "2026,2025,2024"; empty = the latest year with data and
        the one before it). Unfinished or unknown periods are gaps, never zeros."""
        from services import demand_forecast as forecast_math
        actor = self._session.require_authenticated()
        if _expected_actor is not None and not self._session.is_current(_expected_actor):
            raise PermissionError("انتهت جلسة الدخول.")
        if granularity not in ("M", "W"):
            raise ReportError("FILTER_INVALID", "نوع الرسم غير صحيح.")
        with self._transaction() as connection:
            gate = _Gate(self._authorization, connection, actor)
            if not gate(BASE_PERMISSION) or not gate("INVOICE_VIEW"):
                raise PermissionError("ليس لديك صلاحية عرض هذا الرسم.")
            daily, _legacy, _opening = self._demand_daily(self._repository(connection))
            if not self._session.is_current(actor):
                raise PermissionError("انتهت جلسة الدخول.")
        today = self._today()
        if granularity == "M":
            periods = {(m["year"], m["month"]): m for m in forecast_math.monthly(daily, today)}
            size = 12
        else:
            periods = {key: w for key, w in forecast_math.weekly(daily, today).items()}
            size = 53
        available = sorted({k[0] for k, p in periods.items() if p["grams"] is not None})
        try:
            chosen = [int(y) for y in str(years or "").replace("،", ",").split(",") if y.strip()]
        except (TypeError, ValueError):
            raise ReportError("FILTER_INVALID", "سنة غير صحيحة.") from None
        chosen = list(dict.fromkeys(chosen))
        if len(chosen) > self.MAX_CHART_YEARS or any(y < 1990 or y > 2200 for y in chosen):
            raise ReportError("FILTER_INVALID", f"اختر حتى {self.MAX_CHART_YEARS} سنوات صحيحة للمقارنة.")
        if not chosen:
            chosen = sorted(available[-2:], reverse=True) if available else [today.year]
        chosen.sort(reverse=True)                                                      # newest first: it gets the first (gold) line
        months_ar = ("يناير", "فبراير", "مارس", "أبريل", "مايو", "يونيو", "يوليو", "أغسطس", "سبتمبر", "أكتوبر", "نوفمبر", "ديسمبر")
        labels = list(months_ar) if granularity == "M" else [str(i) for i in range(1, size + 1)]
        lines = [{"year": y, "values": forecast_math.year_values(periods, y, size)} for y in chosen]
        known = [v for line in lines for v in line["values"] if v is not None]
        return {"granularity": granularity, "selected": chosen, "available": available, "labels": labels, "lines": lines, "high": max(known) if known else 0.0, "has_data": bool(known)}

    @classmethod
    def _gold_filter_values(cls, filters):
        """The validated filters of the gold movement report (shared by the report and its monthly chart): karat, factory, weight range and the search."""
        karat = str(filters.get("karat") or "")
        if karat not in ("", "18", "21", "22", "24"):
            raise ReportError("FILTER_INVALID", "عيار غير صحيح.")
        factory = str(filters.get("factory") or "")
        weight_min, weight_max = cls._weight_filter(filters.get("weight_min"), "الوزن من"), cls._weight_filter(filters.get("weight_max"), "الوزن إلى")
        if weight_min is not None and weight_max is not None and weight_min > weight_max:
            raise ReportError("RANGE_INVALID", "الوزن (من) أكبر من الوزن (إلى).")
        folded, raw = _text_filter(filters)
        return karat, factory, weight_min, weight_max, folded, raw

    @staticmethod
    def _gold_keep(r, karat, factory, weight_min, weight_max, folded, raw):
        """True when a sold piece counts under the filters (a reversed invoice's sale did not happen)."""
        if r["reversal_id"]:
            return False
        weight = _dec(r["weight_grams"])
        if karat and str(r["karat_value"]) != karat:
            return False
        if factory and str(r["factory_id"] or "") != factory:
            return False
        if (weight_min is not None and weight < weight_min) or (weight_max is not None and weight > weight_max):
            return False
        return _matches(folded, raw, r["item_type"], r["category"], r["factory"])

    def gold_chart(self, filters, item_type, karat=None, *, _expected_actor=None):
        """The MONTHLY sales of ONE item type (count and physical grams per calendar month of the period) under the SAME filters as the report (period, karat, factory, weight range,
        search). Months without a sale are shown as zero bars. Needs the invoice and inventory rights, re-read inside the transaction."""
        filters = dict(filters or {})
        if str(karat or "").strip():
            filters["karat"] = str(karat).strip()                                                      # the chart of a row of a KARAT table is that karat's
        actor = self._session.require_authenticated()
        if _expected_actor is not None and not self._session.is_current(_expected_actor):
            raise PermissionError("انتهت جلسة الدخول.")
        first, last, start, end = _range(filters, self._today())
        filters = {**filters, "from": first.isoformat(), "to": last.isoformat()}
        karat, factory, weight_min, weight_max, folded, raw = self._gold_filter_values(filters)
        label = str(item_type or "").strip() or NO_TYPE
        with self._transaction() as connection:
            gate = _Gate(self._authorization, connection, actor)
            if not (gate(BASE_PERMISSION) and gate("INVOICE_VIEW") and gate("INVENTORY_VIEW")):
                raise PermissionError("ليس لديك صلاحية عرض هذا الرسم.")
            repo = self._repository(connection)
            sold = repo.gold_sold_pieces(start, end)
            if factory:
                filters["factory_name"] = next((f["name"] for f in repo.factories() if str(f["id"]) == factory), factory)
            if not self._session.is_current(actor):
                raise PermissionError("انتهت جلسة الدخول.")
        months, cursor = {}, first.replace(day=1)
        while cursor <= last:
            months[f"{cursor.year}-{cursor.month:02d}"] = {"count": 0, "weight": ZERO3}
            cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
        for r in sold:
            if (r["item_type"] or NO_TYPE) != label or not self._gold_keep(r, karat, factory, weight_min, weight_max, folded, raw):
                continue
            when = _dateish(r["doc_date"])
            key = f"{when.year}-{when.month:02d}"
            if key in months:
                months[key]["count"] += 1
                months[key]["weight"] += _dec(r["weight_grams"])
        points = [{"month": m, "count": v["count"], "weight": v["weight"]} for m, v in months.items()]
        return {"type": label, "points": points, "count": sum(p["count"] for p in points), "weight": sum((p["weight"] for p in points), ZERO3), "applied": self._applied(filters)}

    def stock_pieces(self, filters, item_type, karat, band, *, _expected_actor=None):
        """The IN_STOCK pieces of ONE karat / item type / two-gram weight band of the weight stocktake (barcode, weight, size, category, factory), under the report's own text filter.
        Needs the inventory right, re-read inside the transaction."""
        filters = dict(filters or {})
        actor = self._session.require_authenticated()
        if _expected_actor is not None and not self._session.is_current(_expected_actor):
            raise PermissionError("انتهت جلسة الدخول.")
        try:
            karat_value, band_number = int(karat), int(band)
        except (TypeError, ValueError):
            raise ReportError("FILTER_INVALID", "شريحة غير صحيحة.")
        raw, folded = _text_filter(filters)
        label = str(item_type or "").strip() or NO_TYPE
        with self._transaction() as connection:
            gate = _Gate(self._authorization, connection, actor)
            if not (gate(BASE_PERMISSION) and gate("INVENTORY_VIEW")):
                raise PermissionError("ليس لديك صلاحية عرض هذه القطع.")
            stock = self._repository(connection).stock_items(("IN_STOCK",))
            if not self._session.is_current(actor):
                raise PermissionError("انتهت جلسة الدخول.")
        pieces = []
        for r in stock:
            weight = _dec(r["weight_grams"])
            if int(r["karat_value"]) != karat_value or (r["item_type"] or NO_TYPE) != label or int(weight // STOCK_BAND) != band_number:
                continue
            if not _matches(folded, raw, r["item_type"], r["category"], r["factory"]):
                continue
            pieces.append({"barcode": r.get("barcode") or "", "weight": weight, "size": str(r.get("size") or "").strip(), "category": r.get("category") or "", "factory": r.get("factory") or ""})
        pieces.sort(key=lambda p: (p["weight"], p["barcode"]))
        low = band_number * int(STOCK_BAND)
        return {"type": label, "karat": karat_value, "band": f"{low} – {low + int(STOCK_BAND)} جرام", "pieces": pieces,
                "weight": sum((p["weight"] for p in pieces), ZERO3)}

    def alert_pieces(self, item_type, extra, *, _expected_actor=None):
        """The IN_STOCK pieces behind one row of the inventory alerts: `extra` is «karat|factory|size|mode» with mode `dead` (never invoiced and older than the dead-stock days) or `stock`
        (every piece of that type / factory / size). Needs the inventory right, re-read inside the transaction."""
        actor = self._session.require_authenticated()
        if _expected_actor is not None and not self._session.is_current(_expected_actor):
            raise PermissionError("انتهت جلسة الدخول.")
        parts = str(extra or "").split("|")
        if len(parts) != 4 or parts[3] not in ("dead", "stock"):
            raise ReportError("FILTER_INVALID", "صف غير صحيح.")
        try:
            karat_value = int(parts[0])
        except ValueError:
            raise ReportError("FILTER_INVALID", "عيار غير صحيح.")
        factory, size, mode = parts[1], parts[2].strip(), parts[3]
        label = str(item_type or "").strip() or NO_TYPE
        with self._transaction() as connection:
            gate = _Gate(self._authorization, connection, actor)
            if not (gate(BASE_PERMISSION) and gate("INVENTORY_VIEW")):
                raise PermissionError("ليس لديك صلاحية عرض هذه القطع.")
            repo = self._repository(connection)
            stock = repo.stock_items(("IN_STOCK",))
            days = setting_rules.report_thresholds(repo)["dead_stock_days"]
            if not self._session.is_current(actor):
                raise PermissionError("انتهت جلسة الدخول.")
        cutoff = self._today() - timedelta(days=days)
        pieces = []
        for r in stock:
            if int(r["karat_value"]) != karat_value or (r["item_type"] or NO_TYPE) != label or (r["factory"] or "بدون مصنع") != factory:
                continue
            if mode == "stock" and str(r.get("size") or "").strip() != size:
                continue
            if mode == "dead" and not self._is_dead(r, cutoff):
                continue
            pieces.append({"barcode": r.get("barcode") or "", "weight": _dec(r["weight_grams"]), "size": str(r.get("size") or "").strip(),
                           "category": r.get("category") or "", "factory": r.get("factory") or ""})
        pieces.sort(key=lambda p: (-p["weight"], p["barcode"]))
        return {"type": label, "karat": karat_value, "band": ("قطع راكدة" if mode == "dead" else "المتاح") + " — " + factory, "pieces": pieces,
                "weight": sum((p["weight"] for p in pieces), ZERO3)}

    def dead_stock_days(self, *, _expected_actor=None):
        """The effective «dead stock» age in days (System Settings, default 180) for the piece lookup; needs the inventory right, re-read inside the transaction."""
        actor = self._session.require_authenticated()
        if _expected_actor is not None and not self._session.is_current(_expected_actor):
            raise PermissionError("انتهت جلسة الدخول.")
        with self._transaction() as connection:
            if not _Gate(self._authorization, connection, actor)("INVENTORY_VIEW"):
                raise PermissionError("ليس لديك صلاحية عرض المخزون.")
            return int(setting_rules.report_thresholds(self._repository(connection))["dead_stock_days"])

    @staticmethod
    def _weight_filter(value, label):
        text = str(value or "").strip()
        if not text:
            return None
        try:
            number = Decimal(text.replace(",", ""))
        except Exception:
            raise ReportError("FILTER_INVALID", f"{label}: أدخل رقمًا صحيحًا.") from None
        if not number.is_finite() or number < 0:
            raise ReportError("FILTER_INVALID", f"{label}: أدخل رقمًا صحيحًا.")
        return number

    # ------------------------------------------------------------------ 4. customers
    @staticmethod
    def open_items(ledger):
        """The OPEN items of ONE customer's ledger (rows in date order, signed: positive = owed by the customer, negative = owed to the customer). A new row of the same sign as the
        open items is appended; a row of the opposite sign consumes the OLDEST open items first (oldest first) and any remainder becomes an item of its own sign. The open items always add up
        to the customer's real balance; which invoice a payment settled is not stored (a settlement is not allocated to an invoice), so this is the oldest-first reading of the same ledger."""
        queue = []
        for row in ledger:
            amount = _dec(row["amount_delta"])
            if amount == 0:
                continue
            while queue and amount != 0 and (queue[0]["amount"] > 0) != (amount > 0):
                head = queue[0]
                take = min(abs(head["amount"]), abs(amount))
                head["amount"] += take if head["amount"] < 0 else -take
                amount += take if amount < 0 else -take
                if head["amount"] == 0:
                    queue.pop(0)
            if amount != 0:
                queue.append({"amount": amount, "row": row})
        return queue

    def _customers(self, repo, gate, filters, start, end):
        """Owner redesign: how much WE owe the customers and how much THEY owe us, detailed by customer and document. Two cards (the two totals), one table of the open items. Current state
        (the period dates do not apply)."""
        side = str(filters.get("balance") or "ALL")
        if side not in ("ALL", "OWES", "CREDIT"):
            raise ReportError("FILTER_INVALID", "فلتر الرصيد غير صحيح.")
        include_inactive = str(filters.get("inactive") or "") in ("1", "true", "True")
        raw, folded = _text_filter(filters)
        by_customer = {}
        for r in repo.customer_open_ledger():
            by_customer.setdefault(int(r["customer_id"]), []).append(r)
        rows, receivable, payable, shown = [], ZERO2, ZERO2, 0
        balances = []                                                                      # one entry per customer shown (the iPad app lists them and writes a balance off from here)
        for cid, ledger in by_customer.items():
            head = ledger[0]
            if not head["is_active"] and not include_inactive:
                continue
            items = self.open_items(ledger)
            balance = sum((i["amount"] for i in items), ZERO2)
            if balance == 0 or (side == "OWES" and balance < 0) or (side == "CREDIT" and balance > 0):
                continue
            matched = [i for i in items if _matches(folded, raw, head["name"], head["mobile"], head["customer_code"], self._document_label(i["row"]))]
            if not matched:
                continue
            shown += 1
            balances.append({"customer_id": str(cid), "name": head["name"], "code": head["customer_code"], "balance": balance})
            for item in matched:
                amount = item["amount"]
                receivable += amount if amount > 0 else ZERO2
                payable += -amount if amount < 0 else ZERO2
                r = item["row"]
                invoice = r["reference_type"] == "INVOICE" and r["reference_id"]
                rows.append({"name": head["name"], "document": self._document_label(r), "date": _dateish(r["occurred_at"]), "owes": amount if amount > 0 else None,
                             "credit": -amount if amount < 0 else None, "ref": {"type": "INVOICE", "id": str(r["reference_id"])} if invoice else {"type": "CUSTOMER", "id": str(cid)}})
        rows.sort(key=lambda x: (x["name"], x["date"]))
        cols = [col("name", "العميل"), col("document", "الفاتورة / المستند"), col("date", "التاريخ", "date"), col("owes", "عليه", "money"), col("credit", "له", "money")]
        totals = [total(f"{report_labels.CUSTOMERS_WE_OWE} (للعملاء)", payable, "money", "أرصدة العملاء الدائنة", "money", tone="payable"),
                  total(f"{report_labels.CUSTOMERS_OWE_US} (على العملاء)", receivable, "money", "أرصدة العملاء المدينة", "money", tone="receivable")]
        meaning = ["الإشارة: «عليه» مستحق للمحل، «له» مستحق للعميل. المصدر دفتر حساب العميل نفسه الذي يقرأه كشف الحساب.",
                   "السطور هي بنود الحساب المفتوحة بمنطق الأقدم أولًا: كل تحصيل أو مرتجع أو عربون يُخصم من أقدم بند مفتوح لأن التحصيل لا يُربط بفاتورة بعينها. مجموع بنود العميل = رصيده الحالي.",
                   "الأرقام هي رصيد اليوم، ولا تتأثر بتاريخ الفترة."]
        bars = [{"key": "customers_owe", "title": "أكبر العملاء مديونية للمحل (جنيه)", "tone": "receivable", "rows": top_rows((r["name"], r["owes"]) for r in rows if r["owes"])},
                {"key": "customers_credit", "title": "أكبر أرصدة العملاء الدائنة (لهم عندنا، جنيه)", "tone": "payable", "rows": top_rows((r["name"], r["credit"]) for r in rows if r["credit"])}]
        return {"meaning": meaning, "tables": [table("customers", "الأرصدة المفتوحة حسب العميل والفاتورة", cols, rows, paged=True)], "totals": totals,
                "bars": [b for b in bars if b["rows"]], "balances": balances}

    # ------------------------------------------------------------------ 4b. Dead Cash (its own report, beside the customers)
    def _deadcash(self, repo, gate, filters, start, end):
        """Owner request: Dead Cash apart from the customers report. Cards: the ACTIVE written-off total and the number of write-offs (a reversed one is listed, dimmed, and not counted); below them
        one table of the write-offs (customer, date, amount, reason, state). Filters: state (active / reversed), inactive customers, search. All-time history (the period dates do not apply)."""
        state = str(filters.get("state") or "ALL")
        if state not in ("ALL", "ACTIVE", "REVERSED"):
            raise ReportError("FILTER_INVALID", "فلتر الحالة غير صحيح.")
        include_inactive = str(filters.get("inactive") or "") in ("1", "true", "True")
        raw, folded = _text_filter(filters)
        rows, active_total, active_count, reversed_count, reversed_total = [], ZERO2, 0, 0, ZERO2
        for w in repo.customer_dead_cash():
            if not w["is_active"] and not include_inactive:
                continue
            if not _matches(folded, raw, w["name"], w["mobile"], w["customer_code"], w["reason"]):
                continue
            amount, reversed_ = _dec(w["amount"]), bool(w["is_reversed"])
            if (state == "ACTIVE" and reversed_) or (state == "REVERSED" and not reversed_):
                continue
            if reversed_:
                reversed_count += 1
                reversed_total += amount
            else:
                active_total += amount
                active_count += 1
            rows.append({"name": w["name"], "date": _dateish(w["occurred_at"]), "amount": amount, "reason": w["reason"] or "", "state": "معكوس" if reversed_ else "ساري",
                         "ref": {"type": "CUSTOMER", "id": str(w["customer_id"])}})
        cols = [col("name", "العميل"), col("date", "تاريخ الشطب", "date"), col("amount", "المبلغ المعدوم", "money"), col("reason", "السبب"), col("state", "الحالة")]
        totals = [total("إجمالي الديون المعدومة", active_total, "money", "الشطب السارية فقط", "deadcash", tone="deadcash"),
                  total("عدد الديون المعدومة", active_count, "count", "", "deadcash", tone="deadcash")]
        if reversed_count:
            totals.append(total("شطب معكوس (غير محسوب)", reversed_total, "money", f"{reversed_count} شطب", "deadcash"))
        meaning = ["الدين المعدوم هو رصيد على العميل شطبه المحل؛ الشطب المعكوس يبقى في القائمة بحالة «معكوس» ولا يدخل الإجماليات."]
        bars = [{"key": "deadcash_top", "title": "أكبر الديون المعدومة حسب العميل (جنيه)", "tone": "payable",
                 "rows": top_rows((r["name"], r["amount"]) for r in rows if r["state"] == "ساري")}]
        return {"meaning": meaning, "tables": [table("deadcash", "الديون المعدومة", cols, rows, paged=True)], "totals": totals, "bars": [b for b in bars if b["rows"]]}

    @staticmethod
    def _document_label(row):
        """«فاتورة INV0001» for an invoice, otherwise the kind of document and its code."""
        kind = row["reference_type"] or "UNKNOWN"
        code = row.get("invoice_number") or row.get("reference_code") or ""
        return (REF_TEXT.get(kind, kind) + (f" {code}" if code else "")).strip()

    # ------------------------------------------------------------------ 5. suppliers
    def _suppliers(self, repo, gate, filters, start, end):
        """Owner redesign: TOTALS per supplier. One table row per supplier with the balance of his GOLD account (physical grams of ITS OWN karat, never converted to 21K) and of his MAKING account
        (EGP), each split into «علينا» (we owe the supplier, positive ledger sum) and «لنا» (the supplier owes us); cards: the making totals (we owe / they owe) and one gold card per karat. Gold and
        making are never added together. The balances are the SUM of the immutable ledgers up to the end of the report date (today by default); the movements stay in the CSV, not on the screen."""
        raw, folded = _text_filter(filters)
        supplier_filter = str(filters.get("supplier") or "")
        suppliers = {int(s["id"]): s for s in repo.supplier_rows() if _matches(folded, raw, s["name"], s["phone"]) and (not supplier_filter or str(s["id"]) == supplier_filter)}
        gold_before = {(int(r["supplier_id"]), int(r["karat_id"])): _dec(r["grams"]) for r in repo.supplier_gold_before(start)}
        making_before = {int(r["supplier_id"]): _dec(r["amount"]) for r in repo.supplier_making_before(start)}
        gold = [m for m in repo.supplier_gold_movements(start, end) if int(m["supplier_id"]) in suppliers]
        making = [m for m in repo.supplier_making_movements(start, end) if int(m["supplier_id"]) in suppliers]
        karat_value = {}
        gold_close = dict(gold_before)
        for m in gold:
            k = (int(m["supplier_id"]), int(m["karat_id"]))
            karat_value[k] = int(m["karat_value"])
            gold_close[k] = gold_close.get(k, ZERO3) + _dec(m["grams"])
        for sid, sp in suppliers.items():
            if sp["karat_id"] is not None:
                karat_value[(sid, int(sp["karat_id"]))] = int(sp["karat_value"])
        making_close = dict(making_before)
        for m in making:
            making_close[int(m["supplier_id"])] = making_close.get(int(m["supplier_id"]), ZERO2) + _dec(m["amount"])
        rows, gold_by_karat = [], {}
        making_owed = making_credit = ZERO2
        for sid, sp in sorted(suppliers.items(), key=lambda kv: kv[1]["name"]):
            gold_cells = [(k, v) for (i, k), v in gold_close.items() if i == sid and v != 0]
            g_owed = ZERO3
            g_credit = ZERO3
            karat_text = ""
            for kid, balance in gold_cells:
                value = karat_value.get((sid, kid))
                karat_text = f"عيار {value}" if value else "عيار ؟"
                if balance > 0:
                    g_owed += balance
                else:
                    g_credit += -balance
                if value:
                    c = gold_by_karat.setdefault(value, ZERO3)
                    gold_by_karat[value] = c + balance
            balance_m = making_close.get(sid, ZERO2)
            if not gold_cells and balance_m == 0:
                continue                                                                               # a supplier with nothing open is not listed
            if balance_m > 0:
                making_owed += balance_m
            elif balance_m < 0:
                making_credit += -balance_m
            rows.append({"supplier": sp["name"], "karat": karat_text or "—",
                         "gold_owed": g_owed if g_owed else None, "gold_credit": g_credit if g_credit else None,
                         "making_owed": balance_m if balance_m > 0 else None, "making_credit": -balance_m if balance_m < 0 else None})
        names = {sid: sp["name"] for sid, sp in suppliers.items()}
        det = [{"date": _dateish(m["occurred_at"]), "supplier": names[int(m["supplier_id"])], "account": f"ذهب عيار {m['karat_value']}", "type": m["type_name"],
                "gold": _dec(m["grams"]), "amount": None, "source": m["source_reference"] or "", "description": m["description"] or ""} for m in gold]
        det += [{"date": _dateish(m["occurred_at"]), "supplier": names[int(m["supplier_id"])], "account": "مصنعيات", "type": m["type_name"], "gold": None, "amount": _dec(m["amount"]),
                 "source": m["source_reference"] or "", "description": m["description"] or ""} for m in making]
        det.sort(key=lambda r: r["date"], reverse=True)
        cols = [col("supplier", "المورد"), col("karat", "عيار حساب الذهب"), col("gold_owed", "ذهب علينا (جرام)", "grams"), col("gold_credit", "ذهب لنا (جرام)", "grams"),
                col("making_owed", "مصنعيات علينا", "money"), col("making_credit", "مصنعيات لنا", "money")]
        dcols = [col("date", "التاريخ", "date"), col("supplier", "المورد"), col("account", "الحساب"), col("type", "نوع الحركة (يشمل العكس)"), col("gold", "ذهب (جرام)", "grams"),
                 col("amount", "مصنعيات (ج)", "money"), col("source", "المرجع"), col("description", "البيان")]
        totals = [total("إجمالي مصنعيات علينا للموردين", making_owed, "money", "أرصدة المصنعيات التي علينا", "making", tone="payable"),
                  total("إجمالي مصنعيات لنا عند الموردين", making_credit, "money", "أرصدة المصنعيات التي لنا", "making", tone="receivable")]
        for k, net in sorted(gold_by_karat.items(), reverse=True):
            totals.append(total(f"ذهب عيار {k}", f"{abs(net):,.3f} جرام", "text", "علينا للموردين" if net > 0 else "لنا عند الموردين" if net < 0 else "متوازن", "gold", karat=k))
        meaning = ["علينا = مستحق للمورد، لنا = مستحق لنا عند المورد. الذهب بجرام فعلي بعيار حساب كل مورد ولا يُحوَّل إلى عيار 21، والمصنعيات بالجنيه حساب مستقل ولا يُجمع مع الذهب.",
                   "الأرصدة مجموع دفتر المورد حتى نهاية التاريخ (اليوم افتراضيًا). حركات الدفتر الكاملة (فواتير ومدفوعات وتسويات وعكسها) في ملف CSV."]
        making_t, unit = {}, time_slot(start, start, end)[1]
        for m in making:                                                                    # the making account over TIME: positive = the shop owes more, negative = paid / received
            label = time_slot(m["occurred_at"], start, end)[0]
            making_t[label] = making_t.get(label, ZERO2) + _dec(m["amount"])
        time_bars = [{"key": "suppliers_making_time", "title": f"حركة المصنعيات حسب {unit} (جنيه؛ موجب = زاد علينا، سالب = سُدّد)", "rows": time_rows(making_t)}]
        bars = time_bars + [{"key": "suppliers_making_owed", "title": "مصنعيات علينا حسب المورد (جنيه)", "tone": "payable", "rows": top_rows((r["supplier"], r["making_owed"]) for r in rows if r["making_owed"])},
                {"key": "suppliers_making_credit", "title": "مصنعيات لنا عند الموردين (جنيه)", "tone": "receivable", "rows": top_rows((r["supplier"], r["making_credit"]) for r in rows if r["making_credit"])}]
        return {"meaning": meaning, "tables": [table("suppliers", "أرصدة الموردين", cols, rows), table("movements", "الحركات", dcols, det, paged=True)], "totals": totals,
                "bars": [b for b in bars if b["rows"]]}

    # ------------------------------------------------------------------ 6. treasury
    def _treasury(self, repo, gate, filters, start, end):
        account_filter = str(filters.get("account") or "")
        raw, folded = _text_filter(filters)
        sections, missing = [], []
        for right, kind, label, accounts, before, moves in (("CASH_VIEW", "CASH", "نقدي", "cash_accounts", "cash_before", "cash_movements"),
                                                            ("BANK_VIEW", "BANK", "بنكي / محفظة", "bank_accounts", "bank_before", "bank_movements")):
            if gate(right):                                                      # the CURRENT right, decided before the section's data is read
                sections.append((kind, label, getattr(repo, accounts)(), getattr(repo, before)(start), getattr(repo, moves)(start, end)))
            else:
                missing.append(label)
        summary, det = [], []
        money_in = money_out = ZERO2
        net_transfers = ZERO2
        in_t, out_t, unit = {}, {}, time_slot(start, start, end)[1]                         # the money in / out over TIME (internal transfers excluded)
        tot = {"CASH": ZERO2, "BANK": ZERO2}
        for kind, label, accounts, before, moves in sections:
            opening = {int(r["account_id"]): _dec(r["total"]) for r in before}
            by = {}
            for m in moves:
                by.setdefault(int(m["account_id"]), []).append(m)
            for a in accounts:
                aid = int(a["id"])
                key = f"{kind}:{aid}"
                if account_filter and account_filter != key:
                    continue
                inn = out = t_in = t_out = ZERO2
                for m in by.get(aid, []):                                        # the account's balances use EVERY movement of the period: a search never changes them
                    amount = _dec(m["amount"])
                    transfer = m["transfer_group_id"] is not None
                    if transfer:
                        t_in += amount if amount > 0 else ZERO2
                        t_out += -amount if amount < 0 else ZERO2
                    else:
                        inn += amount if amount > 0 else ZERO2
                        out += -amount if amount < 0 else ZERO2
                        label_t = time_slot(m["occurred_at"], start, end)[0]
                        if amount > 0:
                            in_t[label_t] = in_t.get(label_t, ZERO2) + amount
                        else:
                            out_t[label_t] = out_t.get(label_t, ZERO2) - amount
                    if _matches(folded, raw, m["reference_code"], m["description"], m["type_name"]):
                        det.append({"date": _dateish(m["occurred_at"]), "account": f"{label}: {a['name']}", "type": m["type_name"] + (" (تحويل داخلي)" if transfer else ""), "amount": amount,
                                    "reference": m["reference_code"] or "", "description": m["description"] or "", "_transfer": transfer,
                                    "ref": {"type": "INVOICE", "id": str(m["reference_id"])} if m["reference_type"] == "INVOICE" and m["reference_id"] else None})
                o = opening.get(aid, ZERO2)
                closing = o + inn - out + t_in - t_out
                net_transfers += t_in - t_out
                money_in += inn
                money_out += out
                tot[kind] += closing
                if o or inn or out or t_in or t_out or a["is_active"]:
                    summary.append({"account": f"{label}: {a['name']}", "opening": o, "in": inn, "out": out, "t_in": t_in, "t_out": t_out, "closing": closing})
        det.sort(key=lambda r: r["date"], reverse=True)
        scols = [col("account", "الحساب"), col("opening", "رصيد أول الفترة", "money"), col("in", "داخل", "money"), col("out", "خارج", "money"), col("t_in", "تحويل داخلي وارد", "money"),
                 col("t_out", "تحويل داخلي صادر", "money"), col("closing", "رصيد آخر الفترة", "money")]
        dcols = [col("date", "التاريخ", "date"), col("account", "الحساب"), col("type", "نوع الحركة"), col("amount", "المبلغ (+ داخل / − خارج)", "money"), col("reference", "المرجع"), col("description", "البيان")]
        # Owner review: no movement-based cards (count / in / out / net of the shown movements); the movements table is not shown on screen (the CSV keeps every movement).
        totals = []
        if gate("INVOICE_VIEW"):                                                                       # the month's sales and scrap purchases come from the invoices: left out without the right, never a zero
            documents = {t["label"]: t["value"] for t in self._sales(repo, gate, {"from": filters["from"], "to": filters["to"], "kind": "ALL", "state": "ALL"}, start, end)["totals"]}
            sales_value = next((v for k, v in documents.items() if k.startswith("قيمة البيع")), None)
            buy_value = next((v for k, v in documents.items() if k.startswith(report_labels.OLD_GOLD_VALUE)), None)
            if sales_value is not None:
                totals.append(total("المبيعات", sales_value, "money", "قيمة فواتير البيع في الفترة (فعّالة)", "documents"))
            if buy_value is not None:
                totals.append(total("مشتريات الذهب (الكسر)", buy_value, "money", "قيمة شراء الكسر من العملاء في الفترة", "documents"))
        totals.append(total("الإيرادات", money_in, "money", "كل الداخل إلى الحسابات المعروضة بلا التحويلات الداخلية", "flow", tone="receivable"))
        totals.append(total("المصروفات", money_out, "money", "كل الخارج من الحسابات المعروضة بلا التحويلات الداخلية", "flow", tone="payable"))
        if any(k == "CASH" for k, *_ in sections):
            totals.append(total("رصيد آخر الفترة — النقدي", tot["CASH"], "money", "كل حركات الحسابات النقدية", "balances"))
        if any(k == "BANK" for k, *_ in sections):
            totals.append(total("رصيد آخر الفترة — البنكي والمحافظ", tot["BANK"], "money", "كل حركات الحسابات البنكية والمحافظ", "balances"))
        if not missing and not account_filter:
            totals.append(total("صافي التحويلات الداخلية لكل الحسابات (يجب أن يساوي صفرًا)", net_transfers, "money", "كل الحسابات", "balances"))
        meaning = ["الرصيد = مجموع حركات حساب الخزنة أو الحساب البنكي نفسه (دفتر الحركات)؛ رصيد أول الفترة = كل الحركات قبل تاريخ البداية. البحث يصفّي جدول الحركات وإجماليات «المطابقة» فقط، وأرصدة الحسابات كاملة دائمًا.",
                   "«داخل/خارج» للحركات العادية فقط؛ التحويل بين حسابين يظهر في عموده الخاص ولا يُحتسب إيرادًا ولا مصروفًا.",
                   "حركة الفترة لا تساوي بالضرورة مجموع المستندات الفعّالة في تقرير المبيعات (آجل، تحصيل لاحق، شراء كسر، مرتجع...)."]
        tables = [table("accounts", "الحسابات (أرصدة كاملة للفترة — لا يغيّرها البحث)", scols, summary), table("movements", "الحركات", dcols, det, paged=True)]
        for label in missing:
            tables.append(self._unavailable("missing_" + label, f"الحسابات ({label})", "ليست لديك صلاحية عرض هذا القسم."))
        bars = [{"key": "treasury_in_time", "title": f"الداخل حسب {unit} (جنيه، بلا التحويلات الداخلية)", "tone": "receivable", "rows": time_rows(in_t)},
                {"key": "treasury_out_time", "title": f"الخارج حسب {unit} (جنيه، بلا التحويلات الداخلية)", "tone": "payable", "rows": time_rows(out_t)},
                {"key": "treasury_closing", "title": "رصيد آخر الفترة حسب الحساب (جنيه)", "rows": top_rows(((r["account"], r["closing"]) for r in summary), 15)},
                {"key": "treasury_flow", "title": "الداخل والخارج حسب الحساب (جنيه، بلا التحويلات الداخلية)", "tone": "payable",
                 "rows": top_rows(((f"{r['account']} — خارج", r["out"]) for r in summary), 10)}]
        return {"meaning": meaning, "tables": tables, "totals": totals, "bars": [b for b in bars if b["rows"]]}
