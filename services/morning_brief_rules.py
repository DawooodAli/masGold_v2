"""Morning brief (owner 2026-11-29): the risk signals of the iPad home card, from numbers the caller already read (pure functions, no database, no Qt).

Every signal is `{key, severity, tone, title, text, module}`: severity 1 is the most urgent, tone is `payable` (danger), `gold` (caution) or empty, module is an existing iPad module key or empty.
These are explainable indications from the shop's own history, not a forecast and not financial advice (`DISCLAIMER`). A part without enough data gives no signal (never a zero, never a guess).
Differences are written in WORDS, never with `+`, `-` or `%`: a sign or a percent mark flips to the wrong side inside Arabic text.
"""
from decimal import ROUND_HALF_UP, Decimal

from services import market_reading

MAX_SIGNALS = 5
PRICE_MOVE_PCT = Decimal("2")                      # the 7-day move of the 21K SHOP_BUY price that is worth a line
PRICE_MOVE_URGENT_PCT = Decimal("5")
COVER_WINDOW_DAYS = 30
COVER_MIN_HISTORY_DAYS = 7                         # a shorter sales history would make the daily average a guess
COVER_LOW_DAYS = Decimal("5")
COVER_URGENT_DAYS = Decimal("2")
COVER_HIGH_DAYS = Decimal("90")
SCRAP_IDLE_DAYS = 14
LOW_THIRD = market_reading.LOW_THIRD
DISCLAIMER = market_reading.DISCLAIMER


def _signal(key, severity, tone, title, text, module=""):
    return {"key": key, "severity": severity, "tone": tone, "title": title, "text": text, "module": module}


def _fmt(value, places):
    """A shown number: the rounding mode is named (half up, like every other figure of the shop), never the context default (half even)."""
    return f"{Decimal(value).quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP):,.{places}f}"


def _days(value):
    return _fmt(value, 1) if value < 100 else _fmt(value, 0)


def price_move_signal(week_pct, position_eq21):
    """The 21K SHOP_BUY price moved at least PRICE_MOVE_PCT in the last 7 days and the shop's total gold (21K equivalent grams, owner only) is known."""
    if week_pct is None or position_eq21 is None or abs(week_pct) < PRICE_MOVE_PCT:
        return None
    falling = week_pct < 0
    text = (f"سعر شراء المحل لعيار 21 {'نزل' if falling else 'ارتفع'} {_fmt(abs(week_pct), 2)} بالمئة آخر 7 أيام، "
            f"ومعاك {_fmt(position_eq21, 3)} جرام (مكافئ عيار 21)")
    return _signal("price_move", 1 if abs(week_pct) >= PRICE_MOVE_URGENT_PCT else 2, "payable" if falling else "gold", "حركة السعر", text)


def stock_cover_signals(stock, sold, history_days):
    """How many days the stock of each karat lasts at the average daily sale of the last 30 days (or of the whole history when it is shorter); one karat never hides another."""
    if history_days is None or history_days < COVER_MIN_HISTORY_DAYS:
        return []
    window = min(COVER_WINDOW_DAYS, history_days)
    out = []
    for karat in sorted(set(stock) | set(sold)):
        have, did = Decimal(stock.get(karat, 0)), Decimal(sold.get(karat, 0))
        if have <= 0 and did <= 0:
            continue
        if have <= 0:
            out.append(_signal(f"cover_{karat}", 1, "payable", "كفاية المخزون",
                               f"عيار {karat}: المخزون خلص وبيتباع بمعدل {_fmt(did / window, 3)} جرام في اليوم", "inventory"))
        elif did <= 0:
            out.append(_signal(f"cover_{karat}", 3, "gold", "كفاية المخزون",
                               f"عيار {karat}: {_fmt(have, 3)} جرام ما اتباعش منه حاجة آخر {window} يوم", "inventory"))
        else:
            rate = did / window
            cover = have / rate
            if cover < COVER_LOW_DAYS:
                out.append(_signal(f"cover_{karat}", 1 if cover < COVER_URGENT_DAYS else 2, "payable", "كفاية المخزون",
                                   f"عيار {karat}: المخزون {_fmt(have, 3)} جرام يكفي {_days(cover)} يوم بس بمعدل بيع {_fmt(rate, 3)} جرام في اليوم", "inventory"))
            elif cover > COVER_HIGH_DAYS:
                out.append(_signal(f"cover_{karat}", 3, "gold", "كفاية المخزون",
                                   f"عيار {karat}: المخزون {_fmt(have, 3)} جرام يكفي {_days(cover)} يوم، البيع بطيء", "inventory"))
    return out


def idle_scrap_signal(balance, last_out_days, price_position, week_pct):
    """Counted scrap that has not gone out for SCRAP_IDLE_DAYS or more while the price is in the lower third of its range or fell this week."""
    low = price_position is not None and price_position <= LOW_THIRD
    falling = week_pct is not None and week_pct < 0
    if not (low or falling):
        return None
    parts = []
    for karat in sorted(balance):
        held, idle = Decimal(balance[karat]), last_out_days.get(karat)
        if held <= 0 or (idle is not None and idle < SCRAP_IDLE_DAYS):
            continue
        parts.append(f"كسر عيار {karat}: {_fmt(held, 3)} جرام " + ("من غير ما يخرج منه حاجة" if idle is None else f"ما خرجش من {idle} يوم"))
    if not parts:
        return None
    return _signal("idle_scrap", 2, "gold", "كسر راكد", " ؛ ".join(parts) + " والسعر نازل أو في الثلث الأدنى من مداه", "inventory")


def count_signal(key, title, count, module, severity, tone):
    """A figure the home page already knows (below the minimum, dead stock, overdue debts) as one line; zero gives nothing."""
    return None if not count else _signal(key, severity, tone, title, f"العدد: {count}", module)


def assemble(signals, limit=MAX_SIGNALS):
    """Drop the empty ones, most urgent first, equal severities keep the order they were given in, at most `limit`."""
    return sorted((s for s in signals if s), key=lambda s: s["severity"])[:limit]
