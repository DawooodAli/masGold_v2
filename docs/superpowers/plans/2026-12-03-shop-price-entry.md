# Shop price entry Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The employee types the 21K shop buy and sell price in the sidebar card; that price prices invoices, the automatic price is information only, and every change is reviewed by the manager with the automatic price next to it.

**Architecture:** A new `GoldPriceService.set_shop_price` publishes a MANUAL activation through the existing engine (billing snapshots, provenance and the invoice-time MANUAL_PRICE review keep working) and writes a `PRICE_CHANGE` management review in the same transaction. Pure rules live in `services/shop_price_rules.py`. The ViewModel / worker / sidebar card expose two fields, a live difference line and one button.

**Tech Stack:** Python, PySide6 / QML, MySQL 8 (migration 114), unittest, real-click offscreen QML tests.

**Spec:** `docs/superpowers/specs/2026-12-03-shop-price-entry-design.md`

## Global Constraints

- Decimal for every price and difference; no float. Prices cross the QML boundary as strings; no `user_id` / actor from QML (the worker binds the logged-in actor, like `activate_manual`).
- Permission `GOLD_PRICE_SET` granted to OWNER, MANAGER, CASHIER, SALESPERSON; rechecked inside the service transaction (`require_permission`), never only by button visibility.
- `PRICE_RANGE_EGP = Decimal("30")`: buy and sell each against the automatic price. **Outside the range the price is still saved** and the review is urgent; with no automatic price (older than 15 min or none) it is saved and the review says «بدون مقارنة».
- 18K / 24K = automatic karat price plus the 21K difference (entered 21K minus automatic 21K, buy and sell apart); a karat without an automatic price falls back to the fixed ratio karat/21; 22K is derived by the existing `_with_derived`.
- Differences are written in words, never `+`, `-` or `%` inside Arabic text.
- Migration 114 only (next after 113): forward file, guarded rollback, `SHA256SUMS`, chain tooling; never edit applied migrations; the DEV / production apply needs the owner's approval. No price, quote or activation row is touched by the migration.
- Arabic RTL UI, Cairo, theme tokens only, no global `LayoutMirroring`; SHOP_BUY green/teal, SHOP_SELL gold/amber, red only for danger; verified at 1440x900, 1280x800, 1080x680 with real clicks.
- Test commands run per module: `QT_QPA_PLATFORM=offscreen .venv/Scripts/python.exe -B -m unittest tests.<module>`. **No commit and no push without the owner's approval.**

## Review Focus

- The entered sell price below the buy price, zero, negative, empty, non-numeric (`"1e3"`, `"NaN"`, Arabic digits, a thousands separator): refused with an Arabic message and nothing saved. Task 2 and 4.
- A cashier whose permission was revoked after login, and a stale session: the service refuses (not only the hidden button). Task 4.
- Exactly 30 EGP difference is inside the range; 30.01 is outside; buy inside and sell outside is outside. Task 2.
- The automatic price is stale or missing for some karats only: those karats use the ratio, the others the offset; the review says which. Task 2 and 4.
- Two employees press the button together: the second publication wins, both reviews exist, no lost update (the settings row is locked like `activate_manual`). Task 4.

---

### Task 1: Migration 114 (permission and review type)

**Files:**
- Create: `database/schema/114_gold_price_set_permission.sql`, `database/schema/rollback/114_gold_price_set_permission_rollback.sql`
- Modify: `database/schema/SHA256SUMS` (via `python -m tools.schema_rehearsal write-manifest`), `services/schema_level.py` (`REQUIRED_SCHEMA_LEVEL = 114`), `tools/schema_rehearsal/chain.py` (`LAST = 114`), `CLAUDE.md` and `AGENTS.md` ("001–114 … next migration is `115`"), the tests that pin the chain length 113 (grep `113` in `tests/`; mechanical, as done for 113)
- Test: `tests/test_shop_price_schema.py` (model on `tests/test_manual_price_review_schema.py`)

**Interfaces:**
- Produces: permission code `GOLD_PRICE_SET` in `permissions` and in `role_permissions` for roles OWNER, MANAGER, CASHIER, SALESPERSON; review type `PRICE_CHANGE` accepted by `chk_management_review_type` (keeping every earlier type incl. `MANUAL_PRICE`).

- [ ] **Step 1: Write the failing test** `tests/test_shop_price_schema.py`: the chain replays and 114 requires 113 (`MIGRATION_114_REFUSED_missing_113`); the forward file inserts the permission with `ON DUPLICATE KEY UPDATE` and grants it only to the four role codes guarded by `NOT EXISTS`; the CHECK list contains `PRICE_CHANGE` and every earlier type and is replaced only while it lacks `PRICE_CHANGE` (`NOT LIKE '%PRICE_CHANGE%'`); no `UPDATE` / `DELETE` / `TRUNCATE` / price table touched; the rollback refuses with later migrations or `PRICE_CHANGE` reviews present (`ROLLBACK_114_REFUSED_…`), then removes the grants, the permission and restores the old CHECK list and deletes `schema_migrations` 114.
- [ ] **Step 2: Run** `tests.test_shop_price_schema`. Expected: FAIL (files missing).
- [ ] **Step 3: Implement** the forward and rollback files in the style of `113_manual_price_review.sql` and the permission block of `023_transaction_corrections.sql` (roles by code, never numeric ids); update `schema_level.py`, `chain.py`, the manifest and the chain-length pins.
- [ ] **Step 4: Run** `tests.test_shop_price_schema`, `python -m tools.schema_rehearsal verify`, and the chain-pin modules. Expected: all pass, `OK: 114 files verified`.

### Task 2: Pure shop-price rules

**Files:**
- Create: `services/shop_price_rules.py`
- Test: `tests/test_shop_price_rules.py`

**Interfaces:**
- Produces: `PRICE_RANGE_EGP = Decimal("30")`, `REFERENCE_MAX_AGE_SECONDS = 900`;
  - `differences(buy, sell, auto) -> dict` where `auto` is `{"buy": Decimal, "sell": Decimal} | None`; returns `{"available": bool, "diff_buy": Decimal | None, "diff_sell": Decimal | None, "out_of_range": bool}` (difference = entered minus automatic, two decimals; `out_of_range` when either absolute difference is above 30; `False` and `available False` without `auto`);
  - `derive_karat_quotes(buy21, sell21, auto_by_karat) -> dict[int, dict]` for karats 18, 21, 24: `{"buy", "sell", "method": "OFFSET" | "RATIO"}`; 21K is the entered price; 18K / 24K use the automatic price plus the 21K difference when both the automatic 21K and that karat exist, else `buy21 * karat / 21` rounded to 4 places half up;
  - `difference_text(diff) -> str` (words: «أعلى بـ 12.50 ج», «أقل بـ …», «مطابق للتلقائي», «غير متاح»);
  - `summary(result, entered, auto, urgent) -> str` (≤ 480 chars, starts «تنبيه عاجل — » when `urgent`, names the new prices, the automatic prices and the differences, says «بدون مقارنة» when unavailable);
  - `review_details(result, entered, auto, previous, methods, reason, now) -> dict` (Decimals stay exact; includes `out_of_range`, `range_egp`, `auto_at`, `previous`).

- [ ] **Step 1: Write the failing tests**: `differences(D("5810"), D("5760"), {"buy": D("5790"), "sell": D("5780")})` gives `diff_buy 20.00`, `diff_sell -20.00`, `out_of_range False`; exactly 30.00 is inside, 30.01 outside, buy inside and sell outside is outside; `auto None` gives `available False` and `out_of_range False`; `derive_karat_quotes` with an automatic 21K `5790/5840`, 18K `4962/5006` and 24K `6617/6674` and an entered 21K `5810/5860` gives 18K `4982.0000/5026.0000` method `OFFSET`, 24K `6637.0000/6694.0000`; with no automatic 24K gives `5810*24/21` method `RATIO`; no automatic 21K makes every karat `RATIO`; `difference_text(D("-12.5"))` has no `+`, `-` or `%` (`assertNotRegex(text, r"[+\-−%]")`); `summary` starts with «تنبيه عاجل — » only when urgent and stays ≤ 480 chars with long reasons.
- [ ] **Step 2: Run** `tests.test_shop_price_rules`. Expected: ImportError.
- [ ] **Step 3: Implement** the module (half-up quantize with a named rounding mode; texts exactly as the tests assert).
- [ ] **Step 4: Run** the module. Expected: pass.

### Task 3: Repository reads and the review insert

**Files:**
- Modify: `repositories/gold_price_repository.py`
- Test: `tests/test_gold_price_repository.py` (extend; model on the reference-quote tests of migration 113)

**Interfaces:**
- Produces on `GoldPriceRepository`: `latest_reference_quotes(karat_ids, seen_since, seen_until) -> dict[int, dict]` (the newest row per karat by `last_seen_at`; the existing `recent_reference_quotes` may already do this: reuse it and add a test pinning "newest per karat" instead of a new method if so); `insert_price_change_review(summary: str, details: dict, user_id: int) -> int` (INSERT into `management_reviews` with `review_type 'PRICE_CHANGE'`, `invoice_id NULL`, `details_json` via `json.dumps(default=str)`).

- [ ] **Step 1: Write failing tests** (fake connection): the insert uses a bound parameter list, `PRICE_CHANGE`, no `invoice_id`, JSON from the details; the reference read selects by karat ids and the time window with bound parameters.
- [ ] **Step 2: Run** `tests.test_gold_price_repository`. Expected: FAIL.
- [ ] **Step 3: Implement** with the existing `_fetch_all` / `_execute` helpers.
- [ ] **Step 4: Run** the module. Expected: pass.

### Task 4: `GoldPriceService.set_shop_price` and the reference snapshot

**Files:**
- Modify: `services/gold_price_service.py`
- Test: `tests/test_gold_price_service.py` (extend)

**Interfaces:**
- Consumes: Task 2 functions; Task 3 repository methods; existing `_manual_value`, `_with_derived`, `append_publication`, `set_mode`, `validate_quotes`, `NormalizedQuote`.
- Produces: `GoldPriceService.set_shop_price(buy21, sell21, reason="", *, _expected_actor=None) -> dict` (the new snapshot, like `activate_manual`); the snapshot dict (`snapshot()` / `_snapshot`) gains `"reference": {"buy21": str | None, "sell21": str | None, "at": str | None, "range_egp": "30"}`; `GoldPriceService.shop_price_preview(buy21, sell21) -> dict` (no database write: `{"diff_buy": str|None, "diff_sell": str|None, "out_of_range": bool, "text": str}`) for the live line.

- [ ] **Step 1: Write failing tests** (fake repository / clock like the neighbouring tests): `set_shop_price("5810", "5860")` publishes a MANUAL activation whose 21K row is exactly the entered prices and whose 18K / 24K follow the offset rule, sets mode MANUAL and inserts one `PRICE_CHANGE` review in the same transaction with the actor id; inside the range the review summary has no «تنبيه عاجل»; a 31 EGP difference saves the price and the summary starts «تنبيه عاجل — »; no automatic price saves it with «بدون مقارنة» and `auto_available False`; `"5700","5800"` with sell below buy refused (`"5800","5700"`) and `"abc"`, `""`, `"0"`, `"-5"`, `"1e3"` refused with Arabic messages and nothing written (no publication, no review); a user without `GOLD_PRICE_SET` gets `PermissionError` and nothing is written; a stale session gets `PermissionError`; an exception while inserting the review rolls the publication back (one transaction); the reason is optional and stored when given; `snapshot()["reference"]` carries the newest 21K automatic quote and its time, `None` values without one.
- [ ] **Step 2: Run** `tests.test_gold_price_service`. Expected: new tests FAIL.
- [ ] **Step 3: Implement** `set_shop_price` next to `activate_manual` (same locking of the settings row, `require_permission(..., "GOLD_PRICE_SET")`, quotes built from `derive_karat_quotes` and validated with `validate_quotes(quotes, "MANUAL", now)`), the `reference` part of the snapshot and `shop_price_preview`. Keep `activate_manual` unchanged (the manager's dialog and its `SETTINGS_MANAGE` stay).
- [ ] **Step 4: Run** the module. Expected: all pass.

### Task 5: PRICE_CHANGE in the manager's review lists (desktop and iPad)

**Files:**
- Modify: `repositories/management_review_repository.py` (`REVIEW_TYPES`, `open_counts`, the `IN (...)` lists of `lock_simple_review` and `mark_reviewed`), `services/management_review_service.py` (`open_reviews`), `app/viewmodels/management_review_viewmodel.py` (`TYPE_TEXT` «تغيير سعر الذهب», `CARD_ORDER`, `CARD_TITLE`, details branch, `priceChangeReviews` property; mirror every `MANUAL_PRICE` line), `qml/ManagementReviewPage.qml` (a `reviewPriceChangeSection` like `reviewManualPriceSection`), `webapp/extras.py` (`SIMPLE_REVIEWS`, `REVIEW_TITLES` add `PRICE_CHANGE`, title «تغيير سعر ذهب»)
- Test: `tests/test_manual_price_review.py`-style new module `tests/test_price_change_review.py`, `tests/test_webapp_extras.py`, `tests/test_post_review_qml.py`

**Interfaces:**
- Consumes: reviews written by Task 4 (`details_json` keys of Task 2 `review_details`).
- Produces: `PRICE_CHANGE` reviews listed, counted in the attention total, closed with «تمت المراجعة» (both surfaces), an urgent one shown with the «تنبيه عاجل» title and the warning colour.

- [ ] **Step 1: Write failing tests**: the list contains a `PRICE_CHANGE` review with its summary and detail rows (new price, automatic price, differences, `out_of_range`); `mark_reviewed` closes it and refuses a second time; the iPad `reviews` endpoint lists it and `review_done` accepts it with the current password path unchanged; a real-click test on `ManagementReviewPage` at 1440x900, 1280x800 and 1080x680 opens the section and presses «تمت المراجعة» (follow `tests/test_post_review_qml.py` for the manual-price review; screenshots to `MASGOLD_UI_REVIEW_DIR`).
- [ ] **Step 2: Run** the modules. Expected: FAIL.
- [ ] **Step 3: Implement** by mirroring every `MANUAL_PRICE` touch point (list in the Files line); an urgent review is the one whose `details.out_of_range` is true.
- [ ] **Step 4: Run** the modules; then look at the screenshots at 1080x680.

### Task 6: ViewModel and worker

**Files:**
- Modify: `app/viewmodels/gold_price_viewmodel.py`, `app/workers/gold_price_worker.py`
- Test: `tests/test_gold_price_viewmodel.py` (extend or create next to the existing gold price VM tests)

**Interfaces:**
- Consumes: `GoldPriceService.set_shop_price`, `snapshot()["reference"]`, `shop_price_preview`.
- Produces: `canSetPrice` (bool, `session.hasPermission("GOLD_PRICE_SET")`), `autoBuy21` / `autoSell21` (display strings, «—» when unknown), `autoAgeText` (existing Arabic age wording), `rangeEgp` (str), `@Slot(str, str, result=str) shopPriceDifference(buy, sell)` (the live line from `shop_price_preview`, never raises into QML), `@Slot(str, str, result=bool) setShopPrice(buy, sell)` (starts worker operation `"shop"` mapped to `set_shop_price`; refuses when not authenticated, busy or without the right, with Arabic messages); success message «تم اعتماد السعر وإرسال التغيير للمدير»; the worker's failure text for `"shop"`.

- [ ] **Step 1: Write failing tests** with a fake service and session: `setShopPrice` calls `set_shop_price(buy, sell, "", _expected_actor=<session actor>)` through the worker and updates the headline; refused without `GOLD_PRICE_SET` (no service call); refused while busy; the live line text for an out-of-range pair mentions the difference in words; a service `ValueError` message is shown, a generic failure shows the worker text; `autoBuy21` shows the formatted automatic price from the snapshot.
- [ ] **Step 2: Run** the module. Expected: FAIL.
- [ ] **Step 3: Implement** (reuse `_start`, `_completed`; `_completed` success text for `"shop"`).
- [ ] **Step 4: Run** the module and `tests.test_gold_price_service`. Expected: pass.

### Task 7: The sidebar card

**Files:**
- Modify: `qml/Main.qml` (the card around the `goldTopMode_*` repeater: remove the mode switch; add the automatic line, two fields, the live difference line, the button), the price dialog «العودة للتلقائي» button (hide it; the method stays)
- Test: `tests/test_shop_price_card_qml.py` (build on `tests/test_invoice_page_qml.py` / the gold price UI tests)

**Interfaces:**
- Consumes: Task 6 properties and slots.
- Produces: objectNames `goldTopAutoLine`, `shopBuyField`, `shopSellField`, `shopPriceDiff`, `shopPriceSave`, `shopPriceMessage`.

- [ ] **Step 1: Write failing real-click tests** at 1440x900, 1280x800 and 1080x680: the card shows the entered price, the automatic line, two fields and the button inside the window and not covered; typing two prices fills `shopPriceDiff` (a warning colour beyond 30); clicking `shopPriceSave` calls the VM once and clears the busy state; a user without the right sees no fields (only the price); the old `goldTopMode_*` items no longer exist; nothing computes a difference in QML.
- [ ] **Step 2: Run** the module. Expected: FAIL.
- [ ] **Step 3: Implement** with the existing tokens (`priceBuy` / `priceSell` for the fields' accent, `statusWarning` / red only for the beyond-range warning), right-aligned Arabic, `Layout.fillWidth`, field `inputMethodHints: Qt.ImhFormattedNumbersOnly`; the card must stay inside the 282 px sidebar at 1080x680.
- [ ] **Step 4: Run** the module and `tests.test_post_review_qml`; save screenshots and look at them at all three sizes (the 1080x680 one first).

### Task 8: Docs, regression, handoff

**Files:**
- Modify: `docs/feature-history.md` (one bullet), `CLAUDE.md` §9 (one line: from 2026-12-03 prices are entered by employees with `GOLD_PRICE_SET`, the automatic price is information only)

- [ ] **Step 1:** Add the bullet and the CLAUDE.md line; run `python -m tools.schema_rehearsal verify`.
- [ ] **Step 2:** Run each affected module in its own process: Tasks 1–7 modules, `tests.test_gold_price_service`, `tests.test_gold_price_repository`, `tests.test_invoice_service`, `tests.test_manual_price_review`, `tests.test_dashboard`, `tests.test_webapp_extras`, `tests.test_webapp`. Expected: all pass.
- [ ] **Step 3:** `git status`; report the file list. **Stop for the owner's approval before applying migration 114 to any database, committing, pushing or building the exe.**

---

## Self-review

- Spec coverage: decisions 1–4 → Tasks 2, 4, 5, 6, 7; migration → Task 1; the removed switch and the hidden return-to-auto → Task 7; unchanged invoice-time review → no task touches `invoice_service.py`; docs → Task 8.
- Names checked across tasks: `set_shop_price`, `shop_price_preview`, `snapshot()["reference"]`, `GOLD_PRICE_SET`, `PRICE_CHANGE`, `PRICE_RANGE_EGP`, `differences`, `derive_karat_quotes`, `review_details`, `setShopPrice`, `shopPriceDifference`.
- Proportion: eight tasks, signatures, assertions and the values the spec fixes; no bodies.
