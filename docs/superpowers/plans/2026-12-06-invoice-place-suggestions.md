# Invoice «المنطقة» suggestions Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: superpowers:executing-plans (Native, TDD).

**Goal:** the invoice header «المنطقة» box suggests existing places (design: `docs/superpowers/specs/2026-12-06-invoice-place-suggestions-design.md`).

**Spec:** that file. **Tech:** Python / PySide6 / QML, MySQL read only.

## Global Constraints
- No SQL in QML/ViewModel; read-only; no migration; Arabic RTL; Cairo; tokens from `theme`; 1440×900, 1280×800, 1080×680.

## Review Focus
- A place typed with another hamza / ta marbuta finds the stored one.
- A brand-new place can still be typed and saved (Enter does not auto-pick).
- Stale answers (older search arriving late) must not reopen the list after a pick.
- Inactive / merged / placeholder customers never feed the list.

### Task 1: service + repository
- `repositories/customer_repository.py` → `CustomerRepository.place_counts() -> list[dict]` rows `{place, customers}` (exact spellings, `GROUP BY BINARY place`).
- `services/invoice_service.py` → `InvoiceService.search_places(text, *, _expected_actor=None) -> list[{"place","customers"}]` (folding, merge, order, limit 8, authorization).
- Tests: `tests/test_invoice_service.py` fake `CustomerRepo.place_counts`; `tests/test_invoice_workflow_service.py` `PlaceSuggestionTests`.

### Task 2: view model
- `InvoiceViewModel.searchPlaces(text)` slot, `placeSuggestions` property (`place`, `countText`), cleared on `chooseCustomer` / `clearCustomer`; `"places"` is not a busy op.
- Tests: `tests/test_invoice_viewmodel.py` (+ `Service.search_places` fake).

### Task 3: QML
- `qml/InvoicePage.qml`: `placeDebounce`, `placeSuggestionsPopup` (`placeSuggestions`, `placeSuggestionList`, `placeSuggestion_<i>`), key handling.
- Test: `tests/test_invoice_page_qml.py` real clicks at the three sizes + screenshot.

### Task 4: docs + full checks
- `docs/feature-history.md` bullet; run the related test modules each in its own process; check the real query read-only.
