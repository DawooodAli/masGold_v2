# Shop price entry (إدخال سعر المحل من الشريط الجانبي) — design

Status: proposed 2026-12-03 from the owner's request and four owner answers in chat; awaits approval. Not committed. Needs migration 114.

## Intent
The employee types the 21K SHOP_BUY and SHOP_SELL price directly in the sidebar card. These two prices are the ones invoices are priced with. The automatic (GoldTimo) price stays on screen **for information only**.
Every price change goes to the manager with the new price, the automatic price at that moment and the differences. The entered price should stay within 30 EGP of the automatic one.

## Owner decisions (2026-12-03)
1. Range 30 EGP (buy and sell each against the automatic price): **not a block.** Outside the range the price is saved and the manager gets an **urgent** review. When the automatic price is not available the price is saved and the review says «بدون مقارنة».
2. 18K and 24K (and the derived 22K) come from the automatic price **adjusted by the same difference as 21K** (entered 21K minus automatic 21K, buy and sell separately).
3. Every employee may enter it: cashier, salesperson, manager, owner (new permission).
4. The manager review of the price change is **added to** the existing per-invoice MANUAL_PRICE review (which stays as it is).

## Goals / non-goals / anti-goals
- Goals: two fields in the sidebar card; entered price is the invoice price; the automatic price visible but never used for invoices; a review per change; every change audited with the actor from the AppSession.
- Non-goals: no change to invoice, Exchange or Return calculations (they keep reading the active price set); no change to Settings → provider settings or Test Connection; no historical quote or activation is rewritten.
- Anti-goals: an employee must never be able to set a price for another user; a typo must not go unnoticed (the live difference is shown before saving).

## What exists and is reused
`GoldPriceService.activate_manual(buy21, sell21, reason)` (publishes a MANUAL activation, mode MANUAL, 18K/24K by the fixed ratio karat/21, 22K derived, needs SETTINGS_MANAGE and a reason); the reference quotes of migration 113 (`reference_prices`, recorded while the engine is in MANUAL mode); the invoice-time MANUAL_PRICE review and `management_reviews` (`invoice_id` is nullable); the sidebar card and the manual price dialog in `qml/Main.qml`; `GoldPriceViewModel`.

## Approaches considered
- A (picked): a new service method on the existing engine publishes the MANUAL activation, so billing snapshots, provenance, history and the invoice review work unchanged.
- B: a separate shop-price table outside the engine. Rejected: a third pricing architecture.

## Design
- Migration 114: permission `GOLD_PRICE_SET` granted to OWNER, MANAGER, CASHIER, SALESPERSON; `chk_management_review_type` gains `PRICE_CHANGE`; guarded rollback; SHA256SUMS; chain tooling. No data statement on prices.
- `GoldPriceService.set_shop_price(buy21, sell21, reason="", *, _expected_actor=None)`: right `GOLD_PRICE_SET` rechecked in the transaction; validates like `_manual_quotes` (sell not below buy, sane range); reads the latest automatic quotes (not older than 15 min); builds 18K/24K as automatic plus the 21K difference (falls back to the ratio when an automatic 18K/24K is missing); publishes the MANUAL activation and sets mode MANUAL; inserts one `PRICE_CHANGE` review in the same transaction with: new prices, automatic prices and their time, differences, `out_of_range` (any |difference| above 30), the previous price, the actor. The reason is optional.
- The 30 EGP limit is a named constant `PRICE_RANGE_EGP = Decimal("30")`.
- `GoldPriceViewModel`: `canSetPrice`, `autoBuy21`, `autoSell21`, `autoAgeText`, `previewDifference(buy, sell)` (text computed in Python, differences in words, never `+ - %`), `setShopPrice(buy, sell)` (strings in, no actor from QML).
- Sidebar card: the entered price (what invoices use) with its age, a line «التلقائي (للمعلومية): شراء … بيع …», two fields, a live difference line (warning colour beyond 30), one button «اعتماد». The تلقائي / يدوي switch is removed from the sidebar and «العودة للتلقائي» is hidden (the method stays). Fits 1440x900, 1280x800 and 1080x680.
- Management review page and the iPad list: `PRICE_CHANGE` is a simple review closed by «تمت المراجعة»; an out-of-range one is titled «تنبيه عاجل».

## Needs the owner's attention
- **Automatic pricing is retired for invoices.** The first entry switches the engine to MANUAL for good; the automatic quotes only feed the information line and the comparison. (AUTO/MANUAL was not to be switched without approval.)
- **18K/24K change from today's fixed ratio** to «automatic plus the 21K difference», as decided; it needs an automatic 18K/24K, otherwise the ratio is used.
- **Review volume:** with employee-entered prices every invoice is a manual-price invoice, so every invoice also creates a MANUAL_PRICE review (decision 4). Expect many reviews; it can be reduced later.
- Exchange and Return keep using the active price set.

## Left to the builder
Exact Arabic wording, the sidebar layout, the colour of the out-of-range warning (red only for danger), the review card layout.

## Owner rulings after the independent review (2026-12-03)
- An entered price is valid until it is changed: a MANUAL set is never stale.
- Typo guard: a price more than 10 percent away from the automatic price (else from the price in force) is refused; the 30 EGP line still only warns. The manager's dialog stays as the override.
- The per-invoice MANUAL_PRICE review stays (many reviews expected).
