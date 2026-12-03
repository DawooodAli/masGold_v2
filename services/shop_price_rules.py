"""Shop price entry (owner 2026-12-03): the pure rules behind the sidebar price card (no database, no Qt).

The employee enters the 21K SHOP_BUY and SHOP_SELL price; those are the invoice prices. The automatic (GoldTimo) price is information and the yardstick of the manager's review. A difference is
`entered - automatic` (positive = the shop's price is higher). The 30 EGP range (`PRICE_RANGE_EGP`, buy and sell each) never blocks a price: outside it the manager gets an urgent review. Without a recent
automatic price nothing is compared and the review says so (never a zero difference). Texts say differences in words, never with `+`, `-` or `%`: they flip to the wrong side inside Arabic text.
"""
from decimal import ROUND_HALF_UP, Decimal

PRICE_RANGE_EGP = Decimal("30")
PRICE_GUARD_PERCENT = Decimal("10")               # owner 2026-12-03: a price MORE than this far from the yardstick is refused (a missing zero, an extra digit); up to it is never blocked
REFERENCE_MAX_AGE_SECONDS = 900                   # an automatic price older than this is not "the automatic price at that moment"
SUMMARY_LIMIT = 480                               # management_reviews.summary is VARCHAR(500)
KARATS = (18, 21, 24)
MONEY = Decimal("0.01")
PRICE = Decimal("0.0001")


def _money(value):
    return Decimal(value).quantize(MONEY, rounding=ROUND_HALF_UP)


def _both(auto):
    return bool(auto) and auto.get("buy") is not None and auto.get("sell") is not None


def differences(buy, sell, auto):
    """{available, diff_buy, diff_sell, out_of_range}; `auto` is {"buy", "sell"} or None. Out of range when either absolute difference (to the piaster) is above `PRICE_RANGE_EGP`."""
    if not _both(auto):
        return {"available": False, "diff_buy": None, "diff_sell": None, "out_of_range": False}
    diff_buy, diff_sell = _money(Decimal(buy) - Decimal(auto["buy"])), _money(Decimal(sell) - Decimal(auto["sell"]))
    return {"available": True, "diff_buy": diff_buy, "diff_sell": diff_sell, "out_of_range": abs(diff_buy) > PRICE_RANGE_EGP or abs(diff_sell) > PRICE_RANGE_EGP}


def typo_guard(buy, sell, auto, previous):
    """{blocked, basis}: the entered price is refused only when buy or sell is more than PRICE_GUARD_PERCENT away from the yardstick: the AUTOMATIC price when there is one, otherwise the price in
    force (PREVIOUS). With neither (the very first price) nothing is compared and nothing is blocked. The 30 EGP range never blocks: only this guard does."""
    for basis, reference in (("AUTOMATIC", auto), ("PREVIOUS", previous)):
        if _both(reference):
            far = any(abs(Decimal(value) - Decimal(ref)) * 100 > Decimal(ref) * PRICE_GUARD_PERCENT for value, ref in ((buy, reference["buy"]), (sell, reference["sell"])))
            return {"blocked": far, "basis": basis}
    return {"blocked": False, "basis": None}


def guard_text(basis):
    """The refusal, in words (a percent mark flips inside Arabic text)."""
    yardstick = "السعر التلقائي" if basis == "AUTOMATIC" else "السعر الحالي"
    return f"السعر بعيد جدًا عن {yardstick} (أكتر من {PRICE_GUARD_PERCENT:f} بالمئة)؛ راجع الرقم."


def derive_karat_quotes(buy21, sell21, auto_by_karat):
    """{karat: {buy, sell, method}} for 18, 21 and 24. 21K is what the employee entered (method ENTERED). Another karat is its automatic price plus the 21K difference (OFFSET, buy and sell apart) when the
    automatic 21K and that karat both exist, otherwise the fixed ratio karat / 21 of the entered price (RATIO). 22K is derived later by the engine from the 24K row."""
    buy21, sell21 = Decimal(buy21), Decimal(sell21)
    auto_by_karat = auto_by_karat or {}
    auto21 = auto_by_karat.get(21)
    out = {21: {"buy": buy21.quantize(PRICE, rounding=ROUND_HALF_UP), "sell": sell21.quantize(PRICE, rounding=ROUND_HALF_UP), "method": "ENTERED"}}
    for karat in (18, 24):
        auto = auto_by_karat.get(karat)
        if _both(auto21) and _both(auto):
            offset_buy, offset_sell = buy21 - Decimal(auto21["buy"]), sell21 - Decimal(auto21["sell"])
            buy = (Decimal(auto["buy"]) + offset_buy).quantize(PRICE, rounding=ROUND_HALF_UP)
            sell = (Decimal(auto["sell"]) + offset_sell).quantize(PRICE, rounding=ROUND_HALF_UP)
            if buy <= sell:                                  # a narrow 21K spread can turn another karat's spread upside down: that karat then uses the ratio instead (review 2026-12-03)
                out[karat] = {"buy": buy, "sell": sell, "method": "OFFSET"}
                continue
        out[karat] = {"buy": (buy21 * karat / 21).quantize(PRICE, rounding=ROUND_HALF_UP), "sell": (sell21 * karat / 21).quantize(PRICE, rounding=ROUND_HALF_UP), "method": "RATIO"}
    return out


def difference_text(diff):
    """«أعلى بـ 28.57 ج», «أقل بـ …», «مطابق للتلقائي», «غير متاح»."""
    if diff is None:
        return "غير متاح"
    diff = Decimal(str(diff))
    if diff == 0:
        return "مطابق للتلقائي"
    return ("أعلى بـ " if diff > 0 else "أقل بـ ") + f"{abs(diff):,.2f} ج"


def summary(result, entered, auto, urgent):
    """The one line the manager reads first (also what the iPad list shows)."""
    head = f"سعر عيار 21: شراء {_money(entered['buy']):,.2f} • بيع {_money(entered['sell']):,.2f}"
    if not result["available"]:
        text = head + " • بدون مقارنة (السعر التلقائي غير متاح)"
    else:
        text = (head + f" • التلقائي: شراء {_money(auto['buy']):,.2f} • بيع {_money(auto['sell']):,.2f}"
                + f" • الفرق: شراء {difference_text(result['diff_buy'])}، بيع {difference_text(result['diff_sell'])}")
    if urgent:
        text = "تنبيه عاجل — " + text + f" • أبعد من {PRICE_RANGE_EGP} ج عن التلقائي"
    return text[:SUMMARY_LIMIT]


def review_details(result, entered, auto, previous, methods, reason, now, *, auto_at=None):
    """The JSON stored with the review (Decimals stay exact; the viewer formats them)."""
    return {"entered": entered, "auto": auto if _both(auto) else None, "auto_available": result["available"], "auto_at": auto_at, "diff_buy": result["diff_buy"],
            "diff_sell": result["diff_sell"], "out_of_range": result["out_of_range"], "range_egp": PRICE_RANGE_EGP, "previous": previous, "methods": methods,
            "reason": reason, "occurred_at": now}
