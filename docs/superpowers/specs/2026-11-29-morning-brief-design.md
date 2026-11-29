# Morning brief (ملخص الصبح) — short design

Status: proposed 2026-11-29, approach A + B approved by the owner in chat; this document awaits approval. Not committed.

## Intent
Once a day the owner opens the iPad (or the desktop home) and sees at most 5 prioritized risk signals built from the shop's own buying/selling data, plus 3 public market headlines.
Purpose: notice a problem (stock about to run out, scrap sitting unsold while the price falls, too much of the position in one form) before it costs money.

## Goals / non-goals / anti-goals
- Goals: read-only; explainable rules; every line shows the numbers behind it; a part that has no data is left out (never a zero, never a guess).
- Non-goals: no price prediction, no LLM, no buy/sell orders, no migration, no database writes, no change to any accounting figure.
- Anti-goals: **no shop number, customer name or amount ever leaves the machine** (owner, 2026-11-29). The only outbound call stays the existing public Investing.com RSS fetch (`services/gold_news.py`), which carries no shop data.
  A confident-sounding recommendation the data cannot support is a failure even if it "works".

## What already exists (reused, not rebuilt)
`services/market_reading.py` (price position in 90 days, 30-day average, 7-day move, tied to scrap held), `services/gold_news.py` (cached headlines, gold first),
`services/price_alert.py`, `services/dashboard_service.py` (dead stock, scrap vs sold, overdue debts, below-minimum), `services/gold_position_service.py` (position),
`services/demand_forecast.py` / `season_patterns.py`, `webapp/extras.py` → `attention()` / `news()`.
Missing: nothing connects stock to sales speed, or the price move to how much gold the shop actually holds.

## Approaches considered
- A (rules over own data only): reliable, no outbound traffic. Picked.
- B (A + headlines shown beside, the owner judges): picked, headlines are display only, nothing analyzes them.
- C (LLM analysis of news tied to the shop numbers): needs an external service and would send figures out. Rejected for now; only with explicit owner approval later.

## Design
- `services/morning_brief_rules.py` (new, pure, no database / Qt): thresholds as named constants and one function per signal returning `{key, tone, title, text, module}` or `None`.
- `services/morning_brief_service.py` (new): gathers inputs from the existing services (each inside its own try, permission-gated from the AppSession actor), calls the rules, sorts by severity, keeps 5.
- `webapp/extras.py` → `brief()` and route `/api/brief`; `webapp/static` home card above «attention»; same payload reusable by the desktop home later.
- Signals (first version):
  1. Price move × holding: |7-day move of 21K SHOP_BUY| at least 2% and the shop's total gold position (21K-equivalent) is known → "السعر نزل/ارتفع X% آخر 7 أيام ومعاك Y جم".
  2. Stock cover by karat: stock grams ÷ average daily sold grams over the last 30 days; below 5 days or above 90 days.
  3. Scrap not moving: counted old gold that has had no OUT for 14+ days while the price is in the lower third or falling.
  4. Reused counts: dead stock, below the minimum, overdue customer debts (existing figures, link to the existing pages).
  5. Headlines: top 3 from the existing news snapshot, gold first.
- Every line ends with the existing disclaimer: indicative, not financial advice.

## Constraints
Arabic RTL; price colours per CLAUDE.md §14; Decimal for money and weights; BIGINT ids as strings; QML/JS hold no business rules; verified at 1440x900, 1280x800, 1080x680 (desktop) and on the iPad layout.

## Left to the builder
Exact wording, exact sort order inside the same severity, and the card layout (follow the neighbouring `attention` card).

## My calls (not agreed with the owner yet)
iPad first, desktop later; the thresholds above (2%, 5 days, 90 days, 14 days); max 5 signals; permission gating per signal.

## Changes after the independent review (2026-11-29)
- Stock cover counts only `SELL_INVENTORY` lines whose piece is still `SOLD` (stock and sales are measured in the same unit; Returns and Exchanges drop out). The divisor is the calendar days of history including today.
- "Scrap not moving" counts only real outflows by movement-type CODE (manufacture, market / F7 / exchange-replacement sale, trip custody issue, supplier settlement); reversals, adjustments, karat conversions and returns to stock do not count.
- A part that failed is never reported as "all calm"; a degraded answer is not cached; the cache time is 30 s.
- Deferred minors: the news fetch is synchronous on a cold cache (up to two feeds, 8 s each); scrap of a karat outside 18 / 21 / 22 / 24 is not checked for idleness (the snapshot lists those four); a "7 day" price move spans longer when stored days are missing; a piece returned and sold again counts its first sale once more.
