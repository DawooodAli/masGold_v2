"""A manual gold price on an invoice and how far it is from the automatic one (pure functions, no database, no Qt).

Owner 2026-11-29: when an invoice is finalized with a MANUALLY entered gold price, the manager receives a review that shows the difference from the automatic price (the GoldTimo price recorded
as a reference while the engine is in MANUAL mode). A difference is `manual - automatic`: positive = the shop's manual price is higher. Nothing here decides whether the invoice may be saved; it only
describes the difference. Without a recent automatic price the review still exists and says that the comparison is unavailable (never a zero difference).
"""
from decimal import ROUND_HALF_UP, Decimal

MONEY = Decimal("0.01")
PERCENT = Decimal("0.01")
SUMMARY_LIMIT = 480                                          # management_reviews.summary is VARCHAR(500)
MAX_REFERENCE_AGE_SECONDS = 900                              # a reference older than this is not "the automatic price at that moment"
MANUAL_SOURCE = "MANUAL"


def is_manual(provenance):
    """True when the price set of the invoice came from a manual activation."""
    provenance = provenance or {}
    return provenance.get("source_code") == MANUAL_SOURCE or provenance.get("activation_type") == MANUAL_SOURCE


def _dec(value):
    return None if value in (None, "") else Decimal(str(value))


def _diff(manual, auto):
    if manual is None or auto is None:
        return None, None
    delta = manual - auto
    percent = None if auto == 0 else (delta * 100 / auto).quantize(PERCENT, rounding=ROUND_HALF_UP)
    return delta.quantize(MONEY, rounding=ROUND_HALF_UP), percent


def comparison(used, references):
    """`used` = the invoice's prices per karat [{karat, karat_id, buy, sell}], `references` = {karat_id: {buy, sell, provider_timestamp, fetched_at}} (only recent ones).
    Returns one row per karat with both prices and the signed differences; `available` is true when at least one karat has an automatic price to compare with."""
    rows = []
    for u in sorted(used, key=lambda x: int(x["karat"])):
        ref = references.get(int(u["karat_id"])) or {}
        manual_buy, manual_sell = _dec(u.get("buy")), _dec(u.get("sell"))
        auto_buy, auto_sell = _dec(ref.get("buy")), _dec(ref.get("sell"))
        diff_buy, pct_buy = _diff(manual_buy, auto_buy)
        diff_sell, pct_sell = _diff(manual_sell, auto_sell)
        rows.append({"karat": int(u["karat"]), "karat_id": int(u["karat_id"]), "manual_buy": manual_buy, "manual_sell": manual_sell, "auto_buy": auto_buy, "auto_sell": auto_sell,
                     "diff_buy": diff_buy, "diff_buy_percent": pct_buy, "diff_sell": diff_sell, "diff_sell_percent": pct_sell,
                     "auto_at": ref.get("provider_timestamp"), "available": bool(ref) and (auto_buy is not None or auto_sell is not None)})
    return {"rows": rows, "available": any(r["available"] for r in rows)}


def difference_text(diff, percent=None):
    """The difference in WORDS, not signs (a sign or a percent mark inside Arabic text flips to the wrong side): «أعلى بـ 28.57 ج (0.43 بالمئة)», «أقل بـ ...», «مطابق للتلقائي»."""
    if diff is None:
        return "غير متاح"
    diff = Decimal(str(diff))
    if diff == 0:
        return "مطابق للتلقائي"
    text = ("أعلى بـ " if diff > 0 else "أقل بـ ") + f"{abs(diff):,.2f} ج"
    return text + ("" if percent in (None, "") else f" ({abs(Decimal(str(percent))):,.2f} بالمئة)")


def summary(number, result):
    """The one line the manager reads first (also what the iPad list shows)."""
    head = f"سعر ذهب يدوي — فاتورة {number}"
    if not result["available"]:
        return head + " • السعر التلقائي غير متاح للمقارنة"
    parts = []
    for r in result["rows"]:
        if not r["available"]:
            parts.append(f"عيار {r['karat']}: غير متاح")
            continue
        sell = "" if r["diff_sell"] is None else f"بيع {difference_text(r['diff_sell'], r['diff_sell_percent'])}"
        buy = "" if r["diff_buy"] is None else f"شراء {difference_text(r['diff_buy'])}"
        parts.append(f"عيار {r['karat']}: " + "، ".join(v for v in (sell, buy) if v))
    return (head + " • الفرق عن التلقائي: " + " ؛ ".join(parts))[:SUMMARY_LIMIT]


def review_details(number, provenance, result, now):
    """The JSON stored with the review (Decimals stay exact; the viewer formats them)."""
    provenance = provenance or {}
    return {"invoice_number": number, "price_source": provenance.get("source_code"), "activation_type": provenance.get("activation_type"),
            "manual_reason": provenance.get("reason"), "manual_activated_at": provenance.get("activated_at"),
            "manual_activated_by_user_id": provenance.get("activated_by_user_id"), "auto_available": result["available"],
            "max_reference_age_seconds": MAX_REFERENCE_AGE_SECONDS, "rows": result["rows"], "occurred_at": now}
