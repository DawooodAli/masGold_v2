# Invoice «المنطقة» suggestions — design (approved by the owner 2026-12-06, «نفذ»)

## Intent
The invoice header has three customer boxes: name, phone, area. Name and phone already open a list of existing customers while typing; the area box is plain, so the cashier types any spelling and the places in the customer cards drift (القناطلر، بهاد، اجهورر…). The area box should suggest the places already in the customer cards, so the same place is picked, not retyped.

## Behaviour
- After two letters typed in «المنطقة», a small list opens under the box with existing places from active customers' cards, each with how many customers have it («عميل واحد / عميلان / ٥ عملاء / ١١ عميل»).
- Places differing only in hamza / ta marbuta / ya forms / marks / spaces are ONE entry; the spelling shown is the most used one (ties: the alphabetically first). Search uses the same Arabic folding as customer search, so «اجهور» finds «أجهور» and «اجهور الكبري».
- Order: places that START with the typed text first (the article «ال» does not count, so «قناطر» ranks «القناطر» ahead of a rare «قناطر» spelling by customers), then by number of customers, then by name. At most 8.
- Escape closes the list (the box handles it: the list does not own the keyboard); a closed list never reopens by itself until the cashier types again.
- Picking (click, or Down then Enter) fills the box. Plain Enter keeps what was typed and moves to the barcode: a new village can still be typed (no auto-pick, unlike the name box).
- Choosing an existing customer still fills his place as today. Escape / leaving the box closes the list.

## Non-goals / constraints
- No database change, no migration; nothing is written. The places are read from `customers.place` (active, not merged, not LEGACY_PLACEHOLDER).
- The saved place text is exactly what the box holds (no silent rewriting of what is typed).
- Authorized like the customer suggestions (`INVOICE_CREATE` / `INVOICE_FINALIZE`, re-checked service side).
- Architecture: QML → InvoiceViewModel.searchPlaces / placeSuggestions → InvoiceService.search_places → CustomerRepository.place_counts. No SQL in QML.

## Approaches considered
1. Suggestions from the customers' existing places (chosen): fixes the cause, no new data.
2. A separate «places» table the manager maintains: more control, but a schema change and a new admin screen — not asked for.
3. Auto-correct on save: rewrites what the cashier typed without showing it — rejected.
