# Morning brief (ملخص الصبح) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A read-only daily card on the iPad home with at most 5 prioritized risk signals from the shop's own data plus 3 public headlines, no shop figure leaving the machine.

**Architecture:** Pure rules (`services/morning_brief_rules.py`) turn already-read numbers into signals; `MorningBriefService` gathers the numbers from the existing `DashboardService` snapshot, `GoldPositionService` and three small new read-only queries, each part in its own try and permission gated; `Extras.brief()` exposes it as `/api/brief`; the iPad home renders one card.

**Tech Stack:** Python, MySQL (read only), the stdlib web app in `webapp/` (plain JS, no `innerHTML`), unittest.

**Spec:** `docs/superpowers/specs/2026-11-29-morning-brief-design.md`

## Global Constraints

- No migration, no database write, no change to any accounting figure; the only outbound call stays `services/gold_news.py` (public RSS).
- Decimal for grams and money; no float in any rule; BIGINT ids (none are used here) stay strings.
- Employee wording is Arabic. **Inside Arabic text write differences in words, never `+`, `-` or `%`** (they flip: see `services/manual_price_rules.py`): «نزل 2.80 بالمئة».
- Actor comes from the AppSession (`_expected_actor` pattern), never from the page. A part the user may not see is left out, never zero.
- Thresholds (named constants in the rules module): price move 2 percent over 7 days, stock cover low 5 days / high 90 days over a 30-day window, scrap idle 14 days, at most 5 signals, 3 headlines.
- Tests run per module: `QT_QPA_PLATFORM=offscreen .venv/Scripts/python.exe -B -m unittest tests.<module>`.
- **No commit and no push without the owner's explicit approval** (repo rule); the plan's last step stops there.

## Review Focus

- A shop with fewer than 7 days of sales history: no stock-cover signal (the average would be invented). Pinned in Task 1 (`test_cover_needs_at_least_seven_days_of_history`).
- Stock 0 with sales, and stock with no sales at all: «خلص» / «ما اتباعش», never a division by zero; both zero: nothing. Task 1.
- A cashier or salesperson (no position / stock rights): the payload has no position grams and no stock lines at all. Task 3.
- The news feed or any one part failing: the brief still returns the other parts; all parts failing returns an empty list with a message, not a 500. Task 3 and 4.
- Cover is per karat, never summed across karats; a 24K sale never hides a 21K shortage. Task 1.

---

### Task 1: Pure rules

**Files:**
- Create: `services/morning_brief_rules.py`
- Test: `tests/test_morning_brief_rules.py`

**Interfaces:**
- Produces (a signal is `{"key": str, "severity": int, "tone": str, "title": str, "text": str, "module": str}`; severity 1 = most urgent; tone is one of `"payable"`, `"gold"`, `""`; module is an existing iPad module key or `""`):
  - `price_move_signal(week_pct: Decimal | None, position_eq21: Decimal | None) -> dict | None`
  - `stock_cover_signals(stock: dict[int, Decimal], sold: dict[int, Decimal], history_days: int | None) -> list[dict]`
  - `idle_scrap_signal(balance: dict[int, Decimal], last_out_days: dict[int, int | None], price_position: int | None, week_pct: Decimal | None) -> dict | None`
  - `count_signal(key: str, title: str, count: int, module: str, severity: int, tone: str) -> dict | None`
  - `assemble(signals: list[dict | None], limit: int = MAX_SIGNALS) -> list[dict]`
  - constants `MAX_SIGNALS = 5`, `PRICE_MOVE_PCT = Decimal("2")`, `COVER_WINDOW_DAYS = 30`, `COVER_MIN_HISTORY_DAYS = 7`, `COVER_LOW_DAYS = Decimal("5")`, `COVER_HIGH_DAYS = Decimal("90")`, `SCRAP_IDLE_DAYS = 14`, `LOW_THIRD = 30` (reuse `market_reading.LOW_THIRD`), `DISCLAIMER = market_reading.DISCLAIMER`.

- [ ] **Step 1: Write the failing tests** in `tests/test_morning_brief_rules.py`
  - `test_price_move_signal_needs_two_percent_and_a_known_position`: `price_move_signal(D("-2.8"), D("1240.000"))` → severity 2, tone `"payable"`, text contains `"نزل 2.80 بالمئة"` and `"1,240.000"`; `D("-5")` → severity 1; `D("3")` → tone `"gold"` and `"ارتفع"`; `D("1.99")`, `None` week, or `None` position → `None`.
  - `test_no_sign_or_percent_mark_in_any_text`: every text from the tests above matches `assertNotRegex(text, r"[+\-−%]")` (digits like `-` inside numbers do not occur because values are shown as `abs`).
  - `test_cover_low_high_and_idle_per_karat`: with `stock={21: D("100"), 18: D("500"), 24: D("50")}`, `sold={21: D("300"), 18: D("30"), 24: D("0")}`, `history_days=30` → 21K: cover `100/(300/30)=10` days → no signal; use `sold 21 = D("900")` → 3.3 days → severity 2 text contains `"عيار 21"`, `"3.3 يوم"`; 18K cover 500/(30/30)=500 days → severity 3 text contains `"500 يوم"`; 24K no sales → severity 3 text contains `"ما اتباعش"`.
  - `test_stock_gone_while_selling_is_urgent_and_both_zero_is_silent`: `stock={21: D("0")}, sold={21: D("60")}` → severity 1 text contains `"خلص"`; `stock={21: D("0")}, sold={}` → `[]`.
  - `test_cover_needs_at_least_seven_days_of_history`: `history_days=6` or `None` → `[]`; `history_days=10` divides by 10, not 30 (stock 100, sold 100 over 10 days → 10 days cover → no signal; sold 400 → 2.5 days → signal).
  - `test_idle_scrap_only_when_the_price_is_low_or_falling`: `balance={21: D("310")}`, `last_out_days={21: 20}`, `price_position=20` → signal severity 2 text contains `"عيار 21"` and `"20 يوم"`; position 80 with `week_pct=D("1")` → `None`; position 80 with `week_pct=D("-1")` → signal; `last_out_days={21: None}` (never) → signal text contains `"من غير ما يخرج"`; `last_out_days={21: 5}` → `None`; balance 0 → `None`.
  - `test_count_signal_is_none_for_zero_and_assemble_sorts_by_severity_then_input_order_and_caps_at_five`: seven signals of mixed severity, `None`s dropped, result length 5, severities non-decreasing, equal severities keep input order.

- [ ] **Step 2: Run** `tests.test_morning_brief_rules`. Expected: ImportError (module missing).

- [ ] **Step 3: Implement the module** with the signatures above. Approach: cover days = `stock / (sold / divisor)` with `divisor = min(COVER_WINDOW_DAYS, history_days)`; signal when days < 5 (severity 1 if days < 2, else 2) or days > 90 (severity 3); stock 0 and sold > 0 → severity 1 «المخزون خلص»; sold 0 and stock > 0 → severity 3 «ما اتباعش منه حاجة آخر N يوم»; `history_days is None or < 7` → `[]`. Texts exactly as the tests assert; numbers formatted `f"{x:,.3f}"` for grams, `f"{x:,.1f}"` for days below 100 and `f"{x:,.0f}"` above. `assemble` is a stable sort on severity.

- [ ] **Step 4: Run** the module. Expected: all pass.

### Task 2: Three read-only queries

**Files:**
- Modify: `repositories/dashboard_repository.py` (next to `month_sold_by_karat`)
- Test: `tests/test_dashboard.py` (follow the fake-connection test at line ~545, which asserts on the SQL text)

**Interfaces:**
- Produces on `DashboardRepository`:
  - `sold_grams_by_karat(days: int) -> list[dict]` rows `{karat_value, grams}`: grams sold over the last `days` days including today, same sale line types and same fully-reversed exclusion as `month_sold_by_karat`.
  - `last_old_gold_out_days() -> list[dict]` rows `{karat_value, days}`: for each karat, `DATEDIFF(CURDATE(), MAX(occurred_at))` over COUNTED old-gold movements with negative `weight_delta_grams`; a karat that never had an OUT has `days = NULL`.
  - `sales_history_days() -> int | None`: `DATEDIFF(CURDATE(), MIN(invoice_date))` of FINALIZED invoices, `None` when there are none.

- [ ] **Step 1: Write failing tests**: for each method, a fake connection records the SQL; assert it contains `FINALIZED` and the `transaction_corrections` / `FULL_REVERSAL` exclusion (first and third), `balance_effect = 'COUNTED'` and `weight_delta_grams < 0` (second), the `days` parameter is passed as a bound parameter (never formatted into the text), and the returned values are shaped as above (`sales_history_days` returns `None` for an empty row).
- [ ] **Step 2: Run** `tests.test_dashboard`; expected: the three new tests fail.
- [ ] **Step 3: Implement** the three methods with the existing `_fetch_all` / `_fetch_one` helpers; date window as in `sales_by_day` (`CURDATE() - INTERVAL %s DAY` with `days - 1`).
- [ ] **Step 4: Run** `tests.test_dashboard` fully; expected: pass. Then, only with the owner's approval of a read-only check, run each method once against DEV and confirm the shapes; otherwise state this was not done.

### Task 3: The service

**Files:**
- Create: `services/morning_brief_service.py`
- Test: `tests/test_morning_brief_service.py`

**Interfaces:**
- Consumes: Task 1 functions; Task 2 methods; `DashboardService(session, gold_news=callable).today(_expected_actor=...)` snapshot keys `can_see_sales`, `can_see_stock`, `price_series` (`[{day, buy, sell}]`, strings), `readings["gold"]["position"]`, `old_gold` (`[{karat, balance, ...}]`), `below_min`, `dead_stock["rows"]`, `overdue["customers"]`, `gold_news["items"]`; `GoldPositionService(session).can_view()` / `.position(_expected_actor=...)["summary"]["total_eq21"]`; `InventoryRepository(connection).get_stock_weight_by_karat()`; `market_reading.stats(points)["week"]`.
- Produces: `MorningBriefService(session, *, dashboard=DashboardService, position=GoldPositionService, transaction_factory=read_transaction, repository=DashboardRepository, inventory=InventoryRepository, news=None)` with `brief(*, _expected_actor=None) -> {"signals": [signal...], "headlines": [{"title","link","time"}], "message": str, "disclaimer": str}`. `message` is `""` normally and «لا يوجد ما يستدعي الانتباه الآن» when there are no signals and no part failed, and «تعذر إعداد الملخص الآن.» when every part failed.

- [ ] **Step 1: Write failing tests** with fakes (no database):
  - `test_owner_gets_signals_from_every_part`: a fake dashboard snapshot (sales and stock allowed, 30 price days falling 3 percent over the last 7, 21K scrap 310 g, `below_min` with 1 rule, overdue 2 customers), fake position `total_eq21 = "1240.000"`, fake repository (sold 900 g of 21K, history 30 days, last scrap OUT 20 days ago), fake inventory stock 100 g of 21K → signals include keys for price move, 21K low cover, idle scrap, below minimum, overdue; length ≤ 5; `headlines` has at most 3 items; `disclaimer == market_reading.DISCLAIMER`.
  - `test_a_user_without_sales_stock_or_position_rights_gets_no_figures_of_those_parts`: snapshot with `can_see_sales=False`, `can_see_stock=False`, position `can_view()` False → `json.dumps(result)` contains neither `"1,240"` nor `"سعر شراء المحل"` nor `"المخزون"`; the position and inventory fakes are never called.
  - `test_one_failing_part_does_not_remove_the_others`: the news callable raises → `headlines == []`, signals unchanged; the repository raises → no cover and no idle-scrap signal, the price and count signals remain.
  - `test_all_parts_failing_returns_the_message_not_an_exception`: every fake raises → `signals == []`, `message == "تعذر إعداد الملخص الآن."`.
  - `test_no_signals_without_failure_says_all_is_calm`: message «لا يوجد ما يستدعي الانتباه الآن».
  - `test_headlines_are_at_most_three_and_are_the_snapshot_order`.
- [ ] **Step 2: Run** `tests.test_morning_brief_service`; expected: ImportError.
- [ ] **Step 3: Implement** `brief()`: verify the actor like `DashboardService._actor`; take the dashboard snapshot once; then one read-only transaction for the three queries and the inventory stock (skipped when the user lacks `STOCK_PERMISSIONS` / `SALES_PERMISSIONS`); each part in its own `try` that logs with `logger.exception` and records failure; build the series for `stats` from `price_series` buy values; call the rules; `assemble`.
- [ ] **Step 4: Run** the module; expected: pass.

### Task 4: The endpoint

**Files:**
- Modify: `webapp/extras.py` (add `brief` next to `attention`), `webapp/server.py` (`NO_PARAMS`, `HOME_ROUTES`, `ROUTES["/api/brief"] = "brief"`)
- Test: `tests/test_webapp_extras.py`

**Interfaces:**
- Consumes: `MorningBriefService.brief`; `Extras._home(token, name, compute, ttl)` with `LONG_TTL`.
- Produces: `Extras.brief(self, token) -> dict` (the service payload; a `PermissionError` becomes `ApiError(403, ...)`, any other exception is logged and returns `{"signals": [], "headlines": [], "message": "تعذر إعداد الملخص الآن.", "disclaimer": ""}`); `GET /api/brief`, cached `LONG_TTL` per user, dropped by `forget(token)`.

- [ ] **Step 1: Write failing tests** (patch `webapp.extras.MorningBriefService` with a fake like `FakeFinancial`): `test_brief_returns_the_service_payload_for_the_session_user` (the fake receives the session and `_expected_actor` equal to the session actor, never anything from the request); `test_brief_failure_returns_the_message_not_a_500`; `test_brief_is_cached_per_user_and_forgotten_by_the_refresh_button` (two calls → one service call; after `forget(token)` → two). In `tests/test_webapp.py` add `/api/brief` to the route whitelist assertions if the neighbouring test lists routes.
- [ ] **Step 2: Run** `tests.test_webapp_extras` and `tests.test_webapp`; expected: the new tests fail.
- [ ] **Step 3: Implement** `Extras.brief` and the route entries.
- [ ] **Step 4: Run** both modules in full; expected: pass.

### Task 5: The iPad card

**Files:**
- Modify: `webapp/static/app.js` (`loadBrief`, `renderBrief`, call sites next to `loadAttention` / `renderAttention`), `webapp/static/style.css`

**Interfaces:**
- Consumes: `GET /api/brief` payload; existing `el()`, `call()`, `state`, `openModule(module)`, CSS classes `todaybox`, `section`, `cards`, `card`, `note-box`, tones `payable` / `gold`.
- Produces: `state.brief`, `loadBrief()` (called with `loadAttention(false)` at page entry and on the ↻ button; **not** on the 60-second attention poll), `renderBrief()` placed after `renderAttention()` in the home array at `app.js:209`.

- [ ] **Step 1: Implement**: a section titled «ملخص الصبح»; one card per signal (title bold, text as a wrapped note, tone class, a tap opens `signal.module` when non-empty); a «الأخبار» list of up to 3 headlines as plain text links (`el("a", {href, target: "_blank", rel: "noopener"})`); the disclaimer as a muted note; the empty message in a `note-box`. Text only through `text:` (no `innerHTML`); right-aligned Arabic; no horizontal scroll.
- [ ] **Step 2: Run** `node --check webapp/static/app.js`; expected: no output. Run `tests.test_webapp`; expected: pass (it asserts no `innerHTML`).
- [ ] **Step 3: Look at it.** Serve `webapp/static` from a scratchpad harness that stubs `/api/*` with a sample payload (5 signals, 3 headlines, one long Arabic text line) and screenshot with the browser tool at 390x844 (phone), 820x1180 and 1024x768 (iPad); check: nothing clipped, no sideways scroll, no sign or percent mark flipped, signals readable. Report what was actually seen; do not claim more.

### Task 6: Regression, docs, handoff

**Files:**
- Modify: `docs/feature-history.md` (one bullet, same style as the manual-price one)

- [ ] **Step 1:** Run each affected module in its own process: `tests.test_morning_brief_rules`, `tests.test_morning_brief_service`, `tests.test_dashboard`, `tests.test_webapp_extras`, `tests.test_webapp`, `tests.test_market_reading`; expected: all pass.
- [ ] **Step 2:** Add the feature-history bullet: what the card shows, the thresholds, "no shop figure leaves the machine", read-only, iPad first.
- [ ] **Step 3:** `git status` and report the file list. **Stop for the owner's approval before any commit, push or exe build.**

---

## Self-review

- Spec coverage: signals 1–3 → Task 1; reused counts (below minimum, dead stock, overdue) → Task 3 through `count_signal`; headlines → Task 3; iPad card → Task 5; privacy / read-only / permission gating → Global Constraints and Task 3 tests; desktop home is deliberately later (spec "My calls").
- Names checked across tasks: `price_move_signal`, `stock_cover_signals`, `idle_scrap_signal`, `count_signal`, `assemble`, `MorningBriefService.brief`, `Extras.brief`, `/api/brief`, `loadBrief`, `renderBrief`.
- Proportion: five code tasks plus a handoff; no function bodies, only signatures, assertions and the values the spec fixes.
