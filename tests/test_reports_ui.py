"""The reports page on the real Main.qml with real clicks (packet26): navigation by right, report choice, filters, Arabic search, totals that cover every page, paging,
opening the source document, load / empty / failure states, the session change and reachability at the three sizes. The service is the real ReportService over the fixtures of
tests/test_report_service.py (no database); the QML-created view model gets it injected, exactly as the other pages do."""
from contextlib import contextmanager
from datetime import date
from decimal import Decimal as D
import unittest

from PySide6.QtCore import QMetaObject, QObject, QPoint, QPointF
from PySide6.QtTest import QTest

from services.report_service import ReportService
from tests import test_invoice_page_qml as harness
from tests.auth_fakes import FakeAuthorization
from tests.test_report_service import ALL, FakeRepo, TODAY


class ReportsPageTests(harness.InvoicePageTests):
    def setUp(self):
        super().setUp()
        FakeRepo.extra_invoices = 0
        FakeRepo.legacy = False
        FakeRepo.recons, FakeRepo.recon_docs, FakeRepo.groups, FakeRepo.calls = [], [], None, []
        self.broken = False
        from app.viewmodels import reports_viewmodel as _vm_module
        _real_today = _vm_module._today
        _vm_module._today = lambda: TODAY                                                          # the fixtures are dated around TODAY, not the real clock
        self.addCleanup(setattr, _vm_module, "_today", _real_today)

        @contextmanager
        def snapshot():
            yield object()
        service_self = self

        from tests.test_report_market import MarketRepo

        class Repo(MarketRepo):
            def sales_returns(self, start, end):
                if service_self.broken:
                    raise RuntimeError("read failed")
                return super().sales_returns(start, end)
        session = self.controller.session
        self.service = ReportService(session, transaction_factory=snapshot, repository=Repo, authorization=FakeAuthorization(session), today=lambda: TODAY)

    # ------------------------------------------------------------ helpers
    def page(self):
        return self.root.findChild(QObject, "reportsPage")

    def rvm(self):
        vm = self.root.findChild(QObject, "reportsVM")
        vm._service = self.service
        return vm

    def open_reports(self, permissions=ALL):
        self.grant(*permissions)
        vm = self.rvm()
        vm.changed.emit()
        QTest.qWait(80)
        self.root.setProperty("currentPage", 5)
        QTest.qWait(250)
        return vm

    def wait_report(self, vm, label="report loaded"):
        self.wait_until(lambda: not vm.busy and bool(vm.result.get("tables") or vm.result.get("totals") or vm.errorMessage), label)
        QTest.qWait(150)

    def type_in(self, name, text):
        self.click(name)
        self.type_text(text)
        QTest.qWait(60)

    def total_values(self):
        out = []
        index = 0
        while True:
            item = self.visible_item(f"reportTotalValue_{index}")
            if item is None:
                return out
            out.append(str(item.property("text")).replace("⁦", "").replace("⁩", ""))
            index += 1

    # ------------------------------------------------------------ tests
    def test_the_reports_button_follows_the_reports_right_and_lives_inside_the_manager_reviews(self):
        self.grant(revoke=("REPORTS_VIEW",))
        self.assertIsNone(self.visual_item("reportsNavButton"))                                         # no sidebar button any more
        self.root.setProperty("currentPage", 10)
        QTest.qWait(300)
        self.assertIsNone(self.visible_item("reviewsOpenReports"))
        self.grant("REPORTS_VIEW")
        self.rvm().changed.emit()
        QTest.qWait(300)
        self.assertIsNotNone(self.visible_item("reviewsOpenReports"))
        self.click("reviewsOpenReports")
        self.wait_until(lambda: self.root.property("currentPage") == 5, "reports opened from the manager reviews")
        self.click("reportsBack")
        self.wait_until(lambda: self.root.property("currentPage") == 10, "back to the manager reviews")
        vm = self.open_reports()
        self.assertEqual([r["key"] for r in vm.reports], ["sales", "stock", "alerts", "stockweights", "indicators", "gold", "employees", "makingprofit", "scrapcost", "demand", "customers", "deadcash", "suppliers", "treasury", "cashflow", "market", "kpi", "places"])
        self.assertEqual(self.warnings, [])

    def test_the_report_buttons_are_grouped_into_gold_cash_and_general_rows(self):
        vm = self.open_reports()
        def y(key):
            item = self.item("reportChoice_" + key)
            return round(item.mapToScene(item.boundingRect().topLeft()).y())
        gold = {y(k) for k in ("stock", "alerts", "gold")}
        cash = {y(k) for k in ("treasury", "cashflow")}
        general = {y(k) for k in ("sales", "customers", "suppliers")}
        self.assertTrue(gold.isdisjoint(cash) and gold.isdisjoint(general) and cash.isdisjoint(general), (gold, cash, general))   # three separate rows, never mixed
        self.assertLess(min(gold), min(cash))
        self.assertLess(min(cash), min(general))
        self.assertEqual(self.warnings, [])

    def test_the_sales_report_shows_totals_only_without_the_documents_table(self):
        vm = self.open_reports()
        self.wait_report(vm)
        self.assertEqual(vm.report, "sales")                                                       # the first report opens on entry
        self.assertIn("قيمة البيع", " ".join(t["label"] for t in vm.result["totals"]))
        self.assertNotIn("(فعّال)", " ".join(t["label"] for t in vm.result["totals"]))             # the word is not shown on a card (owner review)
        self.assertIn("18,000 ج", " ".join(self.total_values()))                              # the independent figure of test_report_service
        self.assertEqual(vm.result["tables"], [])                                                  # the documents table was removed from the screen
        self.assertIsNone(self.visible_item("reportRow_0_0"))
        self.assertIsNone(self.visible_item("reportMeaning_0"))                                    # the explanatory box was removed (owner review)
        self.assertIsNone(self.visible_item("reportNext"))                                         # nothing to page

    def test_arabic_search_filter_and_apply_change_the_totals(self):
        vm = self.open_reports()
        self.wait_report(vm)
        before = list(vm.result["totals"])
        self.type_in("reportText", "عميل ب")
        self.click("reportApply")
        self.wait_until(lambda: not vm.busy and vm.result["totals"] != before, "the search narrowed the totals")
        self.assertIn("البحث: عميل ب", vm.result["applied"])
        narrowed = list(vm.result["totals"])
        self.pick("reportFilter_state", 3)                                                          # ملغاة
        self.click("reportApply")
        self.wait_until(lambda: not vm.busy and vm.result["totals"] != narrowed, "voided + text changes the totals again")

    def pick(self, name, index):
        combo = self.item(name)
        self.click(combo)
        QTest.qWait(80)
        for child in combo.findChildren(QObject):
            if child.metaObject().indexOfMethod("close()") >= 0 and child.property("visible"):
                QMetaObject.invokeMethod(child, "close")
                QTest.qWait(150)
        combo.setProperty("currentIndex", index)
        combo.activated[int].emit(index)
        QTest.qWait(150)

    def test_other_reports_show_their_sections_and_the_unavailable_state(self):
        vm = self.open_reports()
        self.wait_report(vm)
        for key in ("stock", "customers", "deadcash", "suppliers", "treasury", "cashflow"):
            self.click(f"reportChoice_{key}")
            self.wait_until(lambda key=key: not vm.busy and vm.result.get("report") == key and (vm.result["tables"] or vm.result["totals"]), f"{key} loaded")
            QTest.qWait(100)
            self.assertIsNone(self.visible_item("reportMeaning_0"), key)                  # the explanatory box was removed (owner review)

    def test_the_market_report_shows_only_the_loss_totals(self):
        self.root.setWidth(1080)
        self.root.setHeight(680)
        vm = self.open_reports()
        self.wait_report(vm)
        self.reveal(self.item("reportChoice_market"))
        self.click("reportChoice_market")
        self.wait_until(lambda: not vm.busy and vm.result.get("report") == "market" and vm.result["totals"], "market report loaded")
        QTest.qWait(150)
        self.assertEqual(vm.result["tables"], [])                                                    # cards only: no table on the screen
        self.assertEqual([x["label"] for x in vm.result["totals"]], ["فاقد السبك", "خسية البوتقة", "خسية السوق", "إجمالي الفقد والخسية"])
        self.assertIsNone(self.visible_item("reportMeaning_0"))                          # the explanatory box was removed (owner review)
        self.assertEqual(self.warnings, [])

    def test_a_failed_read_is_shown_as_a_failure_and_clears_the_old_report(self):
        vm = self.open_reports()
        self.wait_report(vm)
        self.broken = True
        self.click("reportApply")
        self.wait_until(lambda: not vm.busy and vm.errorMessage != "", "failure shown")
        self.assertIsNotNone(self.visible_item("reportError"))
        self.assertEqual(vm.result, {})                                                             # not the old numbers, not an empty success
        self.assertIsNone(self.visible_item("reportRow_0_0"))

    def test_unknown_legacy_values_and_partial_totals_are_shown_as_such(self):
        FakeRepo.legacy = True
        vm = self.open_reports()
        self.wait_report(vm)
        self.assertEqual(vm.result["tables"], [])                                                    # the documents table is not shown; the unknown cells stay in the CSV (service tests)
        self.assertTrue(any("جزئي" in t["label"] for t in vm.result["totals"]))
        self.assertIsNotNone(self.visible_item("reportApplied"))
        self.assertIn("الفترة:", self.text("reportApplied"))

    def test_the_gold_movement_report_filters_by_factory_and_weight_and_shows_the_two_tables(self):
        self.root.setWidth(1080)
        self.root.setHeight(680)
        vm = self.open_reports()
        self.wait_report(vm)
        self.reveal(self.item("reportChoice_gold"))
        self.click("reportChoice_gold")
        self.wait_until(lambda: not vm.busy and vm.result.get("report") == "gold" and vm.result["tables"], "gold loaded")
        QTest.qWait(150)
        self.assertEqual([t["key"] for t in vm.result["tables"]], ["sales_24", "sales_21", "sales_18", "scrap"])             # a table per karat, then the scrap
        self.assertEqual(vm.result["title"], "حركة الأصناف")
        self.assertIn("مبيع عيار 21", [x["label"] for x in vm.result["totals"]])
        self.assertEqual([s["key"] for s in vm.filterSpecs], ["karat", "factory", "weight_min", "weight_max"])
        self.assertEqual([o["text"] for o in vm.filterSpecs[1]["options"]], ["الكل", "مصنع الأمل", "مصنع النور"])      # the factories come from the service
        self.assertIsNotNone(self.visible_item("reportFilterText_weight_min"))
        self.type_in("reportFilterText_weight_min", "5")
        self.pick("reportFilter_factory", 2)                                                        # مصنع النور
        self.click("reportApply")
        self.wait_until(lambda: not vm.busy and "الوزن من: 5" in vm.result.get("applied", []), "filtered")
        self.assertIn("المصنع: مصنع النور", vm.result["applied"])
        sales = [r for t in vm.result["tables"] if t["key"].startswith("sales_") for r in t["rows"]]
        self.assertTrue(sales and all(float(r["cells"][2].replace(",", "").split()[0]) >= 5 for r in sales))             # one row per TYPE inside each karat table
        self.assertEqual({r["refText"] for r in sales}, {"رسم بياني"})                                                 # every row has the chart button
        # the monthly chart of the first type, under the SAME filters (factory النور, weight from 5)
        self.reveal(self.item("reportOpen_0_0"))
        self.click("reportOpen_0_0")
        self.wait_until(lambda: not vm.chart.get("loading", True) and bool(vm.chart.get("points")), "chart loaded")
        QTest.qWait(200)
        self.wait_until(lambda: self.item("reportChartDialog").property("opened"), "chart dialog opened")
        self.assertIn("المبيعات الشهرية", self.text("reportChartTitle"))
        self.assertIn("المصنع: مصنع النور", " ".join(vm.chart["applied"]))
        self.assertIsNotNone(self.visible_item("reportChartBar_2026-10"))
        self.assert_inside_window(self.item("reportChartClose"))
        self.click("reportChartClose")
        self.wait_until(lambda: not vm.chart, "chart closed")
        self.assertEqual(self.warnings, [])

    def test_the_indicators_report_shows_karat_cards_and_the_price_chart_opens_by_a_real_click(self):
        vm = self.open_reports()
        self.wait_report(vm)
        vm.select("indicators")
        self.wait_until(lambda: not vm.busy and vm.result.get("report") == "indicators", "indicators loaded")
        self.assertEqual(vm.result["title"], "مؤشرات الذهب")
        self.assertTrue(any("سعر شراء المحل" in t["label"] for t in vm.result["totals"]))
        self.wait_until(lambda: not vm.priceChart.get("loading", True) and bool(vm.priceChart.get("points")), "price chart loaded by itself")
        QTest.qWait(200)
        self.assertIn("سعر الذهب اليومي", self.text("reportPriceChartTitle"))
        self.assertTrue(self.item("reportPriceChartCard").property("visible"))      # the chart is a card under the figures (karat 21 only)
        self.assertEqual(vm.priceChart.get("karat"), "21")
        self.assertEqual(self.warnings, [])

    def test_a_weight_band_opens_its_pieces_with_barcodes_by_a_real_click(self):
        vm = self.open_reports()
        self.wait_report(vm)
        vm.select("stockweights")
        self.wait_until(lambda: not vm.busy and vm.result.get("report") == "stockweights" and vm.result["tables"], "weight stocktake loaded")
        QTest.qWait(200)
        table = vm.result["tables"][0]
        index = next(i for i, r in enumerate(table["rows"]) if r["refText"] == "عرض القطع")
        name = f"reportOpen_0_{index}"
        self.reveal(self.item(name))
        self.click(name)
        self.wait_until(lambda: not vm.pieces.get("loading", True) and bool(vm.pieces.get("rows")), "pieces loaded")
        QTest.qWait(200)
        self.wait_until(lambda: self.item("reportPiecesDialog").property("opened"), "pieces dialog opened")
        self.assertTrue(vm.pieces["rows"][0]["barcode"].startswith("B"))
        self.assert_inside_window(self.item("reportPiecesClose"))
        self.click("reportPiecesClose")
        self.wait_until(lambda: not vm.pieces, "pieces closed")
        self.assertEqual(self.warnings, [])

    def test_the_demand_report_opens_the_monthly_and_weekly_line_chart_by_real_clicks(self):
        vm = self.open_reports()
        self.wait_report(vm)
        vm.select("demand")
        self.wait_until(lambda: not vm.busy and vm.result.get("report") == "demand", "demand loaded")
        self.assertEqual(vm.result["title"], "الموسمية والطلب")
        self.assertEqual([t["key"] for t in vm.result["tables"]][:2], ["charts", "monthly"])
        self.reveal(self.item("reportOpen_0_0"))
        self.click("reportOpen_0_0")                                                              # the monthly line chart
        self.wait_until(lambda: not vm.demandChart.get("loading", True) and bool(vm.demandChart.get("labels")), "monthly chart loaded")
        QTest.qWait(200)
        self.assertIn("المبيعات الشهرية", self.text("reportDemandChartTitle"))
        self.assertEqual((len(vm.demandChart["labels"]), vm.demandChart["selected"]), (12, ["2026", "2025"]))        # the default comparison: the latest year and the one before it
        self.click("reportDemandWeeks")
        self.wait_until(lambda: vm.demandChart.get("granularity") == "W" and not vm.demandChart.get("loading", True), "weekly chart loaded")
        self.assertEqual((len(vm.demandChart["labels"]), len(vm.demandChart["lines"])), (53, 2))
        self.click("reportDemandYear_2025")                                                         # the owner removes 2025 from the comparison
        self.wait_until(lambda: vm.demandChart.get("selected") == ["2026"] and not vm.demandChart.get("loading", True), "one year only")
        QTest.qWait(300)
        self.click("reportDemandYear_2025")                                                         # ... and adds it back
        self.wait_until(lambda: vm.demandChart.get("selected") == ["2026", "2025"] and not vm.demandChart.get("loading", True), "two years again")
        self.assert_inside_window(self.item("reportDemandChartClose"))
        self.click("reportDemandChartClose")
        self.wait_until(lambda: not vm.demandChart, "chart closed")
        self.assertEqual(self.warnings, [])

    def shot(self, name):
        import os
        from pathlib import Path
        target = os.getenv("MASGOLD_UI_REVIEW_DIR")
        if target:
            Path(target).mkdir(parents=True, exist_ok=True)
            self.root.grabWindow().save(str(Path(target) / f"reports-{name}.png"))

    def dense_demand_history(self):
        """Eighteen months of a bill every day: Saturdays sell 30 g, every other day 10 g (the new system adds nothing), so the heatmap has every cell."""
        from datetime import timedelta
        from unittest import mock
        rows = [{"day": d, "bills": 1, "bills_with_weight": 1, "grams": D("30") if d.weekday() == 5 else D("10")} for d in (date(2025, 2, 1) + timedelta(days=i) for i in range(576))]
        for name, value in (("sales_history_legacy", lambda repo: rows), ("sales_new_daily", lambda repo, since: [])):
            patcher = mock.patch.object(self.service._repository, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_demand_heatmap_says_not_enough_data_when_the_history_is_sparse(self):
        vm = self.open_reports()
        self.wait_report(vm)
        vm.select("demand")
        self.wait_until(lambda: not vm.busy and vm.result.get("report") == "demand", "demand loaded")
        self.assertEqual([t["key"] for t in vm.result["tables"] if t["key"] == "heatmap"], [])                       # the table is only in the CSV
        self.reveal(self.item("reportHeatmapCard"))
        QTest.qWait(150)
        note = self.visible_item("reportHeatmapUnavailable")
        self.assertIsNotNone(note)
        self.assertIn("بيانات غير كافية", str(note.property("text")))
        self.assertIsNone(self.visible_item("reportHeatCell_0_0"))                                                     # no cell is drawn, nothing looks like a zero
        self.assertEqual(self.warnings, [])

    def test_the_demand_heatmap_fits_at_the_three_sizes_shows_every_value_and_has_a_hover_tooltip(self):
        self.dense_demand_history()
        vm = self.open_reports()
        self.wait_report(vm)
        vm.select("demand")
        self.wait_until(lambda: not vm.busy and vm.result.get("report") == "demand", "demand loaded")
        self.assertTrue(vm.result["heatmap"]["available"])
        for width, height in ((1440, 900), (1280, 800), (1080, 680)):
            with self.subTest(size=f"{width}x{height}"):
                self.root.setWidth(width)
                self.root.setHeight(height)
                QTest.qWait(300)
                card = self.item("reportHeatmapCard")
                self.reveal(card)
                QTest.qWait(150)
                scroller = self.item("reportsScroller")
                self.assertLessEqual(scroller.property("contentWidth"), scroller.property("width") + 1)               # the page never scrolls sideways
                card_left = card.mapToScene(QPointF(0, 0)).x()
                for row in range(7):
                    for col in range(4):
                        cell = self.visual_item(f"reportHeatCell_{row}_{col}")
                        self.assertIsNotNone(cell, f"cell {row}_{col}")
                        self.assertTrue(cell.property("visible"))
                        left = cell.mapToScene(QPointF(0, 0)).x()
                        self.assertGreaterEqual(left, card_left - 1)
                        self.assertLessEqual(left + cell.width(), card_left + card.width() + 1)
                        self.assertGreater(cell.width(), 50)                                                         # wide enough to read its value
                        label = self.visual_item(f"reportHeatCellText_{row}_{col}")
                        self.assertEqual(str(label.property("text")).replace("⁦", "").replace("⁩", ""), "30.0" if row == 0 else "10.0")      # Saturday first
                        self.assertLessEqual(label.property("contentWidth"), label.property("width") + 1)           # the value is not clipped
                for name in ("reportHeatmapTitle", "reportHeatmapNote"):
                    self.assertTrue(self.visible_item(name).property("visible"))
                # a real mouse hover on the darkest cell (Saturday, 22-end) opens the tooltip with weekday, part, mean and days
                cell = self.visual_item("reportHeatCell_0_3")
                self.reveal(cell)
                QTest.qWait(100)
                point = cell.mapToScene(QPointF(cell.width() / 2, cell.height() / 2)).toPoint()
                QTest.mouseMove(self.root, point + QPoint(-3, 0))
                QTest.mouseMove(self.root, point)
                self.wait_until(lambda: self.visual_item("reportHeatmapTip").property("shown"), "heatmap tooltip")
                tip = self.visual_item("reportHeatmapTip")
                self.assertIn("السبت", tip.property("title"))
                self.assertIn("من 22 إلى آخر الشهر", tip.property("title"))
                self.assertEqual([r["name"] for r in tip.property("rows").toVariant()], ["المتوسط اليومي", "عدد الأيام"])
                tip_left = tip.mapToScene(QPointF(0, 0)).x()
                self.assertGreaterEqual(tip_left, -1)
                self.assertLessEqual(tip_left + tip.width(), width + 1)
                self.shot(f"heatmap-{width}x{height}")
                QTest.mouseMove(self.root, QPoint(2, 2))
        self.assertEqual(self.warnings, [])

    def test_the_default_period_follows_the_calendar_until_the_employee_edits_a_date(self):
        from app.viewmodels import reports_viewmodel as module
        real = module._today
        try:
            module._today = lambda: date(2026, 10, 20)
            vm = self.open_reports()
            self.wait_report(vm)
            self.assertEqual((vm.filters["from"], vm.filters["to"]), ("2026-10-01", "2026-10-20"))             # month start .. today
            module._today = lambda: date(2026, 11, 3)                                                           # the app stayed open: a new month begins
            vm.refreshPeriod()
            self.wait_until(lambda: not vm.busy and vm.result.get("filters", {}).get("from") == "2026-11-01", "the automatic period moved with the calendar")
            self.assertEqual((vm.filters["from"], vm.filters["to"]), ("2026-11-01", "2026-11-03"))
            vm.setFilter("from", "2026-01-01")                                                                   # the employee chooses his own period
            module._today = lambda: date(2026, 12, 9)
            vm.refreshPeriod()
            QTest.qWait(150)
            self.assertEqual((vm.filters["from"], vm.filters["to"]), ("2026-01-01", "2026-11-03"))              # an edited period is never moved
            self.click("reportApply")
            self.wait_until(lambda: not vm.busy and vm.result.get("filters", {}).get("from") == "2026-01-01", "the edited period is used")
        finally:
            module._today = real

    def test_the_automatic_period_applies_to_every_report(self):
        from app.viewmodels import reports_viewmodel as module
        real = module._today
        try:
            module._today = lambda: date(2026, 10, 20)
            vm = self.open_reports()
            self.wait_report(vm)
            for key in [r["key"] for r in vm.reports]:
                vm.select(key)
                self.wait_until(lambda key=key: not vm.busy and vm.result.get("report") == key, f"{key} loaded")
                self.assertEqual((vm.filters["from"], vm.filters["to"]), ("2026-10-14", "2026-10-20") if key in ("scrapcost", "kpi") else ("2026-01-01", "2026-10-20") if key == "places" else ("2026-10-01", "2026-10-20"), key)         # month start .. today; the scrap cost report and the KPI: the last 7 days
            module._today = lambda: date(2026, 11, 3)
            for key in [r["key"] for r in vm.reports]:
                vm.select(key)
                self.wait_until(lambda key=key: not vm.busy and vm.result.get("report") == key, f"{key} reloaded")
                self.assertEqual((vm.filters["from"], vm.filters["to"]), ("2026-10-28", "2026-11-03") if key in ("scrapcost", "kpi") else ("2026-01-01", "2026-11-03") if key == "places" else ("2026-11-01", "2026-11-03"), key)         # and it follows the calendar on each of them
        finally:
            module._today = real

    def test_the_places_report_groups_by_month_or_year_and_ignores_an_unknown_filter(self):
        vm = self.open_reports()
        self.wait_report(vm)
        vm.select("places")
        self.wait_until(lambda: not vm.busy and vm.result.get("report") == "places", "places loaded")
        self.assertEqual(vm.filters["group"], "month")                                                # monthly by default, the whole year so far
        vm.setFilter("group", "year")
        vm.setFilter("bogus", "x")
        self.assertEqual(vm.filters["group"], "year")
        self.assertNotIn("bogus", vm.filters)
        vm.run(1)
        self.wait_until(lambda: not vm.busy and vm.result.get("report") == "places", "places reloaded")
        self.assertEqual(vm.errorMessage, "")

    def places_service(self):
        from tests.test_report_service import PlaceRepo, place_invoice
        PlaceRepo.places = {1: "اجهور", 2: "القناطر", 3: "طهطا"}
        PlaceRepo.invoices = [place_invoice(1, 1, 8, 2, "1250000"), place_invoice(2, 2, 9, 2, "820000"), place_invoice(3, 3, 10, 2, "415000"), place_invoice(4, 1, 10, 3, "230000")]
        PlaceRepo.returns = []
        session = self.controller.session

        @contextmanager
        def snapshot():
            yield object()
        return ReportService(session, transaction_factory=snapshot, repository=PlaceRepo, authorization=FakeAuthorization(session), today=lambda: TODAY)

    def open_places(self):
        vm = self.open_reports()
        self.wait_report(vm)
        vm._service = self.places_service()
        vm.select("places")
        self.wait_until(lambda: not vm.busy and vm.result.get("report") == "places" and bool(vm.result.get("tables")), "places loaded")
        return vm

    def test_the_places_report_draws_a_ranking_and_a_multicolour_line_chart_at_every_size(self):
        vm = self.open_places()
        self.assertEqual([s["name"] for s in vm.result["lines"][0]["series"]], ["اجهور", "القناطر", "طهطا"])
        for width, height in harness.SIZES:
            with self.subTest(size=(width, height)):
                self.root.setWidth(width)
                self.root.setHeight(height)
                QTest.qWait(250)
                for name in ("reportFilter_group", "reportBars_places_rank", "reportLineCanvas_places_time"):
                    self.assert_inside_window(self.item(name))
                self.shot(f"places-{width}x{height}")
                scroller = self.item("reportsScroller")
                scroller.setProperty("contentY", max(0, scroller.property("contentHeight") - scroller.property("height")))              # the foot of the page: the per-month table
                QTest.qWait(300)
                self.shot(f"places-foot-{width}x{height}")
        colours = {self.item(f"reportLineSwatch_places_time_{i}").property("color").name() for i in range(3)}
        self.assertEqual(len(colours), 3)                                                              # three places, three different colours (not gold / green only)
        self.assertEqual(self.warnings, [])

    def test_hovering_the_places_line_chart_shows_every_place_of_that_month(self):
        vm = self.open_places()
        canvas = self.item("reportLineCanvas_places_time")
        self.assert_inside_window(canvas)
        QTest.qWait(500)                                                                                     # the scroll that brought the chart into view settles
        centre = canvas.mapToScene(QPointF(canvas.width() / 2, canvas.height() / 2)).toPoint()
        QTest.mouseMove(self.root, centre)
        QTest.mouseMove(self.root, centre + QPoint(1, 0))
        QTest.qWait(150)
        tip = self.item("reportLineTip_places_time")
        self.wait_until(lambda: bool(tip.property("visible")), "tooltip shown")
        self.assertEqual(len(tip.property("rows").toVariant() if hasattr(tip.property("rows"), "toVariant") else tip.property("rows")), 3)

    def test_one_month_has_the_ranking_and_the_table_but_no_line_chart(self):
        vm = self.open_places()
        vm.setFilter("from", "2026-10-01")
        vm.setFilter("to", "2026-10-31")
        vm.run(1)
        self.wait_until(lambda: not vm.busy and not vm.result.get("lines"), "single month loaded")
        QTest.qWait(150)
        self.assertIsNone(self.root.findChild(QObject, "reportLines_places_time"))
        self.assertIsNotNone(self.item("reportBars_places_rank"))

    def test_the_period_fields_exist_only_on_the_reports_that_use_a_period(self):
        vm = self.open_reports()
        self.wait_report(vm)
        for key, used in (("sales", True), ("gold", True), ("treasury", True), ("market", True), ("stock", False), ("alerts", False), ("customers", False), ("deadcash", False), ("suppliers", False)):
            self.click(f"reportChoice_{key}")
            self.wait_until(lambda key=key: not vm.busy and vm.result.get("report") == key, f"{key} loaded")
            QTest.qWait(120)
            self.assertEqual(vm.periodUsed, used, key)
            self.assertEqual(self.visible_item("reportFrom") is not None, used, key)
            self.assertEqual(self.visible_item("reportTo") is not None, used, key)

    def test_the_suppliers_screen_shows_the_totals_table_and_no_movements(self):
        vm = self.open_reports()
        self.wait_report(vm)
        self.click("reportChoice_suppliers")
        self.wait_until(lambda: not vm.busy and vm.result.get("report") == "suppliers" and vm.result["tables"], "suppliers loaded")
        QTest.qWait(150)
        self.assertEqual([t["key"] for t in vm.result["tables"]], ["suppliers"])                                  # the movements table is not shown
        self.assertIn("إجمالي مصنعيات علينا للموردين", [x["label"] for x in vm.result["totals"]])
        self.assertFalse(any(line.startswith("الفترة") for line in vm.result["applied"]))

    def test_money_in_a_table_reads_the_number_then_the_unit(self):
        vm = self.open_reports()
        self.wait_report(vm)
        self.click("reportChoice_customers")
        self.wait_until(lambda: not vm.busy and vm.result.get("report") == "customers" and vm.result["tables"], "customers loaded")
        QTest.qWait(150)
        cells = vm.result["tables"][0]["rows"][0]["cells"]
        self.assertTrue(any(c.endswith(" ج") for c in cells))                                                   # the text itself is "4,000.00 ج" (number first)
        self.assertFalse(any("⁦" in c for c in cells if c.endswith(" ج")))                                  # no LTR isolate forces the unit to the other side

    def test_the_session_change_clears_everything(self):
        vm = self.open_reports()
        self.wait_report(vm)
        self.controller.session.changed.emit()
        QTest.qWait(80)
        self.assertEqual((vm.report, vm.result), ("", {}))

    def test_the_controls_are_reachable_at_every_target_size(self):
        vm = self.open_reports()
        self.wait_report(vm)
        for width, height in harness.SIZES:
            with self.subTest(size=(width, height)):
                self.root.setWidth(width)
                self.root.setHeight(height)
                QTest.qWait(200)
                for name in ("reportApply", "reportExport", "reportChoice_sales", "reportChoice_treasury"):
                    self.assert_inside_window(self.item(name))
        self.assertEqual(self.warnings, [])

    def test_export_writes_the_whole_result(self):
        import tempfile
        from pathlib import Path
        FakeRepo.extra_invoices = 60
        vm = self.open_reports()
        self.wait_report(vm)
        with tempfile.TemporaryDirectory() as folder:
            original = self.service.export_csv
            self.service.export_csv = lambda report, filters, **kw: original(report, filters, folder, **kw)
            self.click("reportExport")
            self.wait_until(lambda: vm.message.startswith("تم حفظ الملف"), "exported")
            written = list(Path(folder).glob("sales-*.csv"))
            self.assertEqual(len(written), 1)
            self.assertGreater(written[0].read_text(encoding="utf-8-sig").count("INV"), 60)


for _name in dir(harness.InvoicePageTests):                                                         # the inherited billing tests belong to their own module
    if _name.startswith("test_") and _name not in ReportsPageTests.__dict__:
        setattr(ReportsPageTests, _name, None)


if __name__ == "__main__":
    unittest.main()
