# Places sales report («مبيعات البلدان») — short design

Date: 2026-12-06. Status: waiting for owner approval. Nothing is built.

## Intent
The owner wants to see which towns (بلدان) the shop sells to, per month and per year, **as charts** (with a table underneath), so that sales effort and the marketer's trips can follow the money.

## Goals
- A new report in the existing reports page: «مبيعات البلدان».
- **Month mode** (pick a month): a horizontal bar ranking of the places by net sales, plus the table.
- **Year mode** (pick a year): a line chart of the top places by month, plus a bar ranking of each place's year total, plus the table (place × 12 months + total).
- The town of a customer is the customer's `المكان` field (`customers.place`), not the name text (owner choice 2026-12-06).

## Non-goals / anti-goals
- No new table, no migration, no new way of computing amounts. The numbers must equal the sales report's numbers.
- No change to customers, invoices, or the sales report itself.
- No guessing of a town from the customer's name.

## Approaches considered
- **A (chosen)** New report `places` that reuses the sales report's own documents (invoices, returns, exchanges, reversals, latest settlement correction amount) and adds the customer's place. Same filters / CSV export / permission gate as the other reports.
- B. Add a place column and filter to the sales report. Rejected: no ranking, clutters that report.
- C. A new SQL aggregate. Rejected: it would repeat the reversal / correction / legacy-unknown logic and could drift from the sales report.

## Design
- `services/report_service.py` → `ReportService` → new `_places()`, registered in `REPORT_TITLES` and `REPORT_PERMISSIONS` (`INVOICE_VIEW` + `CUSTOMERS_VIEW`: the place is customer data — my call).
- `repositories/report_repository.py` → `ReportRepository` → the sales queries also return the customer's place (join on the document's `customer_id`).
- Documents counted: effective only (not reversed, not voided). Amount of an invoice = the sales report's own amount (latest settlement correction applied). Returns are subtracted on the date they were finalized. Old-gold-only purchases are not sales and are left out. A legacy invoice whose amount is unknown is left out and the figure is marked «جزئي» with the count, never counted as zero.
- Place text is cleaned before grouping (trim, collapse spaces, fold alef / ta-marbuta / ya forms using the existing Arabic folding helper); the display name is the most frequent spelling. A customer with no place, or an invoice with no customer, goes under «غير محدد».
- Columns: place, net sales, sales, returns, invoice count, buying customers, share of total. Cards: total net sales, number of places, top place and its share, share of «غير محدد».
- Chart rows come from the service (`bars` and `lines`, the shapes the page already draws with `ChartKit`), so QML only draws. Top 12 places in the bar chart and top 5 in the line chart, the rest summed as «أخرى». Money values stay `Decimal` until display strings.
- Filter: `mode` (month / year) with `month` or `year`; defaults to the current month. The reports page gets the small mode / month / year controls for this report only.

## Tests
- Service tests with fake repositories: grouping and folding, returns netting, reversed / voided excluded, legacy unknown marked partial, no-place bucket, month vs year shape, permission refusal.
- Real-click QML test at 1440×900, 1280×800, 1080×680: controls inside the window, charts drawn, tooltip on hover; screenshots looked at before reporting.

## Left to the builder
Exact chart colours (theme tokens: net sales uses the existing sales tone), column order, and the wording of the notes.
