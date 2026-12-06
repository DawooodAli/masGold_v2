# Places sales report («مبيعات البلدان») Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A new report «مبيعات البلدان» in the reports page: net sales per customer town (`customers.place`), per month or per year, drawn as charts with a table underneath.

**Architecture:** `ReportService._places` reuses the sales report's own documents (extracted into one shared helper so the numbers cannot drift), adds the customer's place, groups on a folded place text, and returns the existing result shapes (`tables`, `totals`, `bars`, `lines`). The page already draws `bars` and `lines`; only the line palette is extended. No schema change, no migration.

**Tech Stack:** Python / Decimal, PySide6 + QML Canvas (`ChartKit.js`), MySQL 8 (plain SELECT), `unittest`.

**Spec:** `docs/superpowers/specs/2026-12-06-places-sales-report-design.md`

## Deviation from the spec (to confirm with the owner)
The spec said a separate month / year picker. The page already has a precedent that does the same with less new UI: the `scrapcost` report's `group` filter (شهري / سنوي) over the normal period. This plan follows that precedent: **period (from / to) + filter `group` = month | year**. A single month picked as the period gives the ranking chart; a whole year with `group=month` gives the 12-month lines; `group=year` compares years. The default period of this report is 1 January of the current year up to today.

## Global Constraints
- Architecture: QML → ViewModel → Service → Repository → MySQL. No SQL in QML / ViewModel; no accounting in QML.
- Money is `Decimal` (`services.shared_helpers.dec`); floats only inside `_lines` (picture only); BIGINT ids as strings.
- Arabic RTL; colours only from `theme.*`; SHOP_SELL semantics untouched. Red = error only.
- Reports are READ ONLY; a missing right is a clear refusal; unknown legacy amounts stay unknown and mark the total «جزئي», never zero.
- Do not edit migrations, `golddb`, `masgold_prod`; do not commit or push without the owner's go-ahead.
- Run each test module in its own process: `.venv/Scripts/python.exe -B -m unittest tests.<module>`; QML tests with `QT_QPA_PLATFORM=offscreen`.

## Review Focus
1. Same place spelled differently («اجهور » / «أجهور» / double space) → one row; display = most frequent spelling.
2. Customer with no place, an invoice with no customer, and a place that is only spaces → all under «غير محدد».
3. A reversed or voided invoice, and a return of a sale from an earlier month → reversed excluded; the return is subtracted in ITS month (net of a month can be negative).
4. A legacy invoice with unknown amount → left out of the figures, counted in the «جزئي» note, never zero.
5. A period holding one bucket (one month) → no line chart (needs ≥ 2 points) but ranking and table still show; an empty period → clear empty state, no crash.

---

### Task 1: Shared sales documents + customer places

**Files:**
- Modify: `repositories/report_repository.py` (class `ReportRepository`)
- Modify: `services/report_service.py` (`ReportService._sales`)
- Test: `tests/test_report_service.py` (class `SalesTests`, `FakeRepo`)

**Interfaces:**
- Produces: `ReportRepository.customer_places(ids) -> list[dict]` rows `{"id": int, "place": str | None}` for the given customer ids (one SELECT, `IN (...)`, empty ids → `[]` without a query).
- Produces: `ReportService._sales_documents(repo, start, end) -> list[dict]` — exactly the `docs` list `_sales` builds today (invoice, return and exchange documents, with `effective` / `reversed` flags set), each dict now also carrying `"customer_id": str | None`.
- Consumes: nothing new.

- [ ] **Step 1: Write the failing test** in `SalesTests`: `test_sales_documents_carry_the_customer_id` — run the report through `ReportService._sales_documents(FakeRepo(...), start, end)` (use the existing `FakeRepo` rows; add `customer_id` to its invoice / return / exchange rows) and assert every doc has a `customer_id` equal to the row's id as a string (or `None`), and that `len(docs)` equals the previous number of documents. Add `customer_places` to `FakeRepo` returning `[{"id": 1, "place": "اجهور "}]`.
- [ ] **Step 2: Run** `.venv/Scripts/python.exe -B -m unittest tests.test_report_service.SalesTests` — expect FAIL (`_sales_documents` missing).
- [ ] **Step 3: Extract** the first part of `_sales` (from `docs = []` through the loop that sets `d["reversed"]` / `d["effective"]`, i.e. everything before `kept = ...`) into `_sales_documents(self, repo, start, end)`; `_sales` calls it. Add `"customer_id": None if r["customer_id"] is None else str(r["customer_id"])` to the three doc dicts. The existing sales tests must stay green untouched.
- [ ] **Step 4: Implement** `ReportRepository.customer_places(ids)` with `self._fetch_all("SELECT id, place FROM customers WHERE id IN (%s,...)", tuple(ids))`.
- [ ] **Step 5: Run** `tests.test_report_service` (whole module) — expect all PASS.

### Task 2: `_places` service — grouping, figures, table, ranking chart

**Files:**
- Modify: `services/report_service.py` (`REPORT_TITLES`, `REPORT_PERMISSIONS`, `ReportService._places`, a module helper `place_key(text)`)
- Test: `tests/test_report_service.py` (new class `PlacesTests(Case)`)

**Interfaces:**
- Consumes: `_sales_documents`, `customer_places` (Task 1).
- Produces: `place_key(text: str | None) -> str` — folded grouping key: `normalize_search_text` (existing, `utils/search_normalization.py`) of the text with whitespace collapsed; empty → `""`.
- Produces: `ReportService._places(repo, gate, filters, start, end) -> dict` with `tables=[table("places", "البلدان", ...)]`, `totals`, `bars`, `lines` (lines filled in Task 3), `meaning`. Report key `places`, title «مبيعات البلدان», permissions `("INVOICE_VIEW", "CUSTOMERS_VIEW")`.
- Filter: `group` in `{"month", "year"}` (default `"month"`), else `ReportError("FILTER_INVALID", "تجميع غير صحيح.")`.
- Bucket label: `YYYY-MM` for month, `YYYY` for year. A place row: `{"place", "net", "sales", "returns", "invoices", "buyers", "share", "b_<label>": net-in-bucket ...}`; columns `place, <one money column per bucket, key "b_"+label, title = label>, net, sales, returns, invoices, buyers, share`. Rows sorted by net descending, «غير محدد» always last.

- [ ] **Step 1: Write failing tests** in `PlacesTests` (fake docs through `FakeRepo`), each with the spec's exact values:
  - `test_same_place_with_different_spelling_is_one_row` — «اجهور » and «أجهور» → one row, display = the more frequent spelling.
  - `test_no_place_no_customer_and_blank_place_go_to_unknown` → row place «غير محدد», sorted last.
  - `test_net_is_sales_minus_returns_in_each_own_month` — sale 10,000 in 2026-10, return 2,000 in 2026-11 → bucket `b_2026-10` = 10,000, `b_2026-11` = -2,000, net 8,000.
  - `test_reversed_and_voided_documents_are_left_out`.
  - `test_old_gold_purchase_is_not_a_sale`.
  - `test_unknown_legacy_amount_is_left_out_and_marks_the_total_partial` — total label contains «جزئي» and note names the count.
  - `test_group_year_buckets_by_year_and_bad_group_is_refused`.
  - `test_places_needs_both_invoice_and_customer_rights` — a gate that denies `CUSTOMERS_VIEW` → `PermissionError`; `available_reports()` omits it.
  - `test_bars_rank_the_places_and_sum_the_rest_as_others` — 14 places → 12 bars + «أخرى»; bar rows `{"label", "value"}`; key `places_rank`, tone `receivable`.
  - `test_empty_period_returns_an_empty_report_not_an_error`.
- [ ] **Step 2: Run** `tests.test_report_service.PlacesTests` — expect FAIL.
- [ ] **Step 3: Implement** `place_key`, register the report (it is NOT added to `NO_PERIOD` in either file: it keeps the period fields), implement `_places`: documents → effective only → skip docs whose amount is `None` (count them) → net per document = `sales` for invoice docs, `-returns` for returns; exchanges and old-gold purchases contribute nothing; place of a doc = `place_key` of `customer_places` lookup (batch the customer ids of the period in ONE call). Totals cards: «صافي المبيعات» (money, «— جزئي» when anything unknown), «عدد البلدان» (count, without «غير محدد»), «أعلى بلد» (text: name + share %), «غير محدد» share. `meaning` lines: place = customer card «المكان»; returns subtracted on their own date; legacy unknown excluded.
- [ ] **Step 4: Run** `tests.test_report_service` — expect all PASS.

### Task 3: Line chart data (top places across the buckets)

**Files:**
- Modify: `services/report_service.py` (`_places`)
- Test: `tests/test_report_service.py` (`PlacesTests`)

**Interfaces:**
- Consumes: bucket totals from Task 2.
- Produces: `lines=[{"key": "places_time", "title": "صافي المبيعات حسب البلد", "labels": [bucket labels], "series": [{"name": place, "tone": "place", "values": [Decimal per bucket]}, ...]}]` — at most 5 series (the 5 largest by net; «غير محدد» never in the lines), every series has one value per bucket (a bucket with no sale = `Decimal("0")`, not `None`); `lines=[]` when there are fewer than 2 buckets.

- [ ] **Step 1: Write failing tests**: `test_lines_show_the_top_five_places_per_month` (7 places, 3 months → 5 series, 3 values each, ordered by net); `test_lines_are_empty_for_a_single_month`; `test_unknown_place_is_not_a_line`; `test_months_without_sales_are_zero_not_missing` (a month between two sales appears in `labels` with `0`).
- [ ] **Step 2: Run** — expect FAIL. **Step 3: Implement** (all months/years between the first and last bucket of the period are labels, not only those with sales). **Step 4: Run** `tests.test_report_service` — PASS.

### Task 4: ViewModel filter, default period, report list

**Files:**
- Modify: `app/viewmodels/reports_viewmodel.py` (`FILTER_SPECS`, `default_period`, a new `YEAR_REPORTS = {"places"}`)
- Modify: `qml/ReportsPage.qml` (none expected: unlisted keys fall in the general row at line ~439; verify)
- Test: `tests/test_reports_ui.py`, `tests/test_web_reports_ui.py`, `tests/test_embedded_reports.py`

**Interfaces:**
- Produces: `FILTER_SPECS["places"] = [{"key": "group", "label": "التجميع", "options": [("month", "شهري"), ("year", "سنوي")]}]`; `default_period("places", today)` → `(date(today.year, 1, 1).isoformat(), today.isoformat())`.

- [ ] **Step 1: Write failing tests**: `reports_ui` — the report list contains `places` after `cashflow`-group rules (update the expected key list at `test_reports_ui.py:98`), default period of `places` is `YYYY-01-01 … today` (extend the loop near line 405), `setFilter("group", "year")` is accepted and `"bogus"` key is ignored as today.
- [ ] **Step 2: Run** `tests.test_reports_ui` — expect FAIL. **Step 3: Implement** the three small changes. **Step 4: Run** `tests.test_reports_ui`, `tests.test_web_reports_ui`, `tests.test_embedded_reports` — if the iPad app enumerates every report key and fails on `places`, add `places` to `webapp/api.py` `GROUPS` general row (smallest change) and say so.

### Task 5: Multi-colour line palette on the page + real-click checks

**Files:**
- Modify: `qml/ReportsPage.qml` (the `reportLines_*` Repeater, lines ~680-765: series colour, legend swatch, tooltip colour)
- Test: `tests/test_reports_ui.py` (new `PlacesReportUiTests` on the existing harness `open_reports`)

**Interfaces:**
- Consumes: series with `tone: "place"` (Task 3). Series with `tone` `"total"` or any other value keep today's colours (goldflow report unchanged).
- Produces: for `tone === "place"`, colour = `palette[seriesIndex % palette.length]` with the page-level palette `["#DDB961", "#70B0F1", "#5EC3CE", "#A5B2C3", "#77C599", "#E7AA5B"]` (the same list the demand chart uses; define once as a `readonly property var linePalette` on the page and use it for the swatch, the Canvas and the tooltip). Only the first series gets the wash.

- [ ] **Step 1: Write failing tests** (offscreen, fake service returning a `places` result with 3 series, 4 labels, 6 bars, one table): `reportLines_places_time` and `reportBars_places_rank` exist; the legend shows 3 swatches with 3 different colours; hovering the canvas shows the tooltip with the place names; at each of `(1440, 900), (1280, 800), (1080, 680)` the group filter, the period fields, the chart and the first table row are inside the window (`assert_inside_window`), no QML warnings (`self.warnings == []`). A second test: single-month result (no `lines`) shows the ranking and the table, and no line group.
- [ ] **Step 2: Run** — expect FAIL. **Step 3: Implement** the palette edit. **Step 4: Run** `tests.test_reports_ui`, `tests.test_gold_price_qml` not needed; run `tests.test_post_review_qml` only if it touches ReportsPage (grep first).
- [ ] **Step 5: Screenshots**: set `MASGOLD_UI_REVIEW_DIR` to the scratchpad, save the three sizes, Read the PNGs, look for clipped legend / overlapping labels / unreadable Arabic; fix and repeat. Report what was actually seen.

### Task 6: Records, full check, commit on approval

**Files:**
- Modify: `docs/feature-history.md` (one bullet: the places report, with the design / plan paths and the `group` filter), `CLAUDE.md` only if a rule changed (none expected).

- [ ] **Step 1:** Run in separate processes: `tests.test_report_service`, `tests.test_reports_ui`, `tests.test_web_reports_ui`, `tests.test_embedded_reports`, `tests.test_report_alerts`, `tests.test_report_market`; expect all OK.
- [ ] **Step 2:** Compile check `.venv/Scripts/python.exe -B -m compileall -q services repositories app`, and `git diff --stat` shows only the files above.
- [ ] **Step 3:** Ask the owner before committing / pushing / rebuilding the exe (one message with the screenshots).
