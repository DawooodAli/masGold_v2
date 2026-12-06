import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import "ChartKit.js" as Chart
import MasGold.Reports 1.0

// التقارير الأساسية: المبيعات والمرتجعات، المخزون المتاح، حركة المخزون والذهب، العملاء، الموردون، الخزنة والبنوك.
// Read only. Every figure arrives formatted from ReportsViewModel (exact Decimal computed by ReportService over the WHOLE filtered result);
// QML renders, filters, pages and asks the main window to open the source document. It never sums or classifies anything.
Item {
    id: page
    objectName: "reportsPage"

    property string pageTitle: ""
    readonly property alias vm: reportsVM
    readonly property bool canView: reportsVM.canView
    signal invoiceRequested(string invoiceId)
    signal customerRequested(string customerId)
    signal tripRequested(string tripId)
    signal backRequested()

    Theme { id: theme }

    ReportsViewModel {
        id: reportsVM
        objectName: "reportsVM"
        session: typeof appSession !== "undefined" ? appSession : null
        onOpenRequested: function (kind, identifier, extra) {
            if (kind === "INVOICE") page.invoiceRequested(identifier)
            else if (kind === "CUSTOMER") page.customerRequested(identifier)
            else if (kind === "TRIP") page.tripRequested(identifier)
        }
    }

    onVisibleChanged: if (visible && reportsVM.canView) { if (reportsVM.report === "") reportsVM.select(reportsVM.reports[0].key); else reportsVM.refreshPeriod() }

    function ltr(text) {
        return text === undefined || text === null || text === "" ? "" : "⁦" + text + "⁩"
    }
    // the karat colors of the whole app (the top bar balances); 0 = no karat
    function karatColor(k) {
        return k === 18 ? theme.balanceKarat18 : k === 21 ? theme.balanceKarat21 : k === 22 ? theme.balanceKarat22 : k === 24 ? theme.balanceKarat24 : theme.gold
    }
    // the colour of one line of a line chart: «total» is green, a «y0..yN» series (the places report; the iPad app maps the same keys) takes the chart palette by that number, every other series is gold
    readonly property var linePalette: ["#DDB961", "#70B0F1", "#5EC3CE", "#A5B2C3", "#77C599", "#E7AA5B"]
    function lineColor(tone, index) {
        return /^y\d+$/.test(tone || "") ? linePalette[Number(tone.slice(1)) % linePalette.length] : tone === "total" ? "" + theme.priceBuy : "" + theme.gold
    }
    // the tone of an owed-amount card: what WE owe (payable) and what THEY owe (receivable), the same account colors as the rest of the app
    function toneColor(t) {
        return t === "payable" ? theme.accountPayable : t === "receivable" ? theme.accountReceivable : t === "deadcash" ? theme.amber : ""
    }
    // a card value that carries an Arabic unit ("6 قطعة", "69.400 جرام") keeps the Arabic reading order; a plain number stays LTR
    function cardValue(text) {
        return /[\u0600-\u06FF]/.test(String(text)) ? String(text) : ltr(text)
    }
    // the heatmap ramp: ONE hue (the theme accent) from the surface to a strong tint, light -> dark by value; the ratio 0..1 comes from the service, only the colour mapping is done here
    function heatColor(ratio) {
        return Qt.tint(theme.bgSecondary, Qt.rgba(theme.gold.r, theme.gold.g, theme.gold.b, 0.12 + 0.72 * Math.max(0, Math.min(1, ratio))))
    }
    // the totals grouped for the grid rows (a card keeps its global order for its object name)
    readonly property var totalGroups: {
        var out = [], index = {}
        var totals = reportsVM.result.totals || []
        for (var i = 0; i < totals.length; ++i) {
            var g = totals[i].group || ""
            if (!(g in index)) { index[g] = out.length; out.push([]) }
            out[index[g]].push({ label: totals[i].label, value: totals[i].value, note: totals[i].note, karat: totals[i].karat || 0, tone: totals[i].tone || "", order: i })
        }
        return out
    }

    Rectangle { anchors.fill: parent; color: theme.bgPrimary }

    // ---------------------------------------------------------------- the sales line chart of one year (months or ISO weeks) with the year before for comparison
    Popup {
        id: demandChartDialog
        objectName: "reportDemandChartDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(900, page.width - 24)
        height: Math.min(Overlay.overlay ? Overlay.overlay.height - 24 : 500, 500)
        modal: true
        padding: 14
        closePolicy: Popup.CloseOnEscape
        onClosed: reportsVM.closeDemandChart()
        Connections {
            target: reportsVM
            function onChanged() { if (!!reportsVM.demandChart.granularity && !demandChartDialog.opened) demandChartDialog.open(); demandCanvas.requestPaint() }
        }
        background: Rectangle { color: theme.bgSecondary; radius: theme.radiusCard; border.color: theme.cardBorder }
        contentItem: ColumnLayout {
            spacing: 8
            Label { objectName: "reportDemandChartTitle"; Layout.fillWidth: true; font.bold: true; font.pixelSize: theme.fontSection; color: theme.gold; horizontalAlignment: Text.AlignRight
                    text: (reportsVM.demandChart.granularity === "W" ? "المبيعات الأسبوعية" : "المبيعات الشهرية") + " على مدار السنة (جرام، كل الأعيار)" }
            RowLayout {
                Layout.fillWidth: true
                layoutDirection: Qt.RightToLeft
                spacing: 6
                Btn { objectName: "reportDemandMonths"; text: "شهري"; primary: reportsVM.demandChart.granularity === "M"; onClicked: reportsVM.showDemandChart("M", (reportsVM.demandChart.selected || []).join(",")) }
                Btn { objectName: "reportDemandWeeks"; text: "أسبوعي"; primary: reportsVM.demandChart.granularity === "W"; onClicked: reportsVM.showDemandChart("W", (reportsVM.demandChart.selected || []).join(",")) }
                Label { color: theme.textMuted; text: "قارن السنوات:" }
                Repeater {
                    model: reportsVM.demandChart.available || []
                    delegate: Btn {
                        required property var modelData
                        objectName: "reportDemandYear_" + modelData
                        text: modelData
                        primary: (reportsVM.demandChart.selected || []).indexOf(modelData) >= 0
                        onClicked: {
                            var now = (reportsVM.demandChart.selected || []).slice()
                            var at = now.indexOf(modelData)
                            if (at >= 0) { if (now.length > 1) now.splice(at, 1) } else now.push(modelData)
                            reportsVM.showDemandChart(reportsVM.demandChart.granularity, now.join(","))
                        }
                    }
                }
                Item { Layout.fillWidth: true }
                Repeater {
                    model: reportsVM.demandChart.lines || []
                    delegate: Label { required property var modelData; required property int index; objectName: "reportDemandLegend_" + modelData.year; text: "━ " + modelData.year; font.bold: true
                                      color: demandCanvas.palette[index % demandCanvas.palette.length] }
                }
            }
            Label { objectName: "reportDemandChartLoading"; Layout.fillWidth: true; visible: !!reportsVM.demandChart.loading; color: theme.textMuted; text: "جارٍ التحميل…"; horizontalAlignment: Text.AlignRight }
            Label { objectName: "reportDemandChartError"; Layout.fillWidth: true; visible: !!reportsVM.demandChart.error; color: theme.red; text: reportsVM.demandChart.error || ""; wrapMode: Text.WordWrap }
            Label { objectName: "reportDemandChartEmpty"; Layout.fillWidth: true; visible: !reportsVM.demandChart.loading && !reportsVM.demandChart.error && reportsVM.demandChart.hasData === false; color: theme.textMuted
                    text: "لا توجد بيانات مبيعات بأوزان معروفة لهذه السنة."; horizontalAlignment: Text.AlignRight }
            Item {
                id: demandBox
                Layout.fillWidth: true
                Layout.fillHeight: true
                property int hover: -1
                Canvas {
                    id: demandCanvas
                    objectName: "reportDemandChartCanvas"
                    anchors.fill: parent
                    readonly property var palette: ["#DDB961", "#70B0F1", "#5EC3CE", "#A5B2C3", "#77C599", "#E7AA5B"]
                    property int hover: demandBox.hover
                    property var geo: null
                    onHoverChanged: requestPaint()
                    onPaint: {
                        var ctx = getContext("2d")
                        ctx.reset()
                        var labels = reportsVM.demandChart.labels || []
                        if (labels.length < 2) return
                        var lines = reportsVM.demandChart.lines || []
                        var f = Chart.frame(ctx, width, height, 0, reportsVM.demandChart.high > 0 ? reportsVM.demandChart.high : 1, { count: labels.length, labels: labels, maxLabels: labels.length > 20 ? 12 : 12, zeroBase: true, grid: "" + theme.border, text: "" + theme.textMuted })
                        geo = f
                        var surface = "" + theme.bgSecondary
                        if (lines.length > 0) Chart.wash(ctx, f, lines[0].values, palette[0])      // the newest year carries the wash
                        for (var li = lines.length - 1; li >= 0; --li) Chart.line(ctx, f, lines[li].values, palette[li % palette.length], li === 0 ? [] : [6, 4])
                        for (var ei = 0; ei < lines.length; ++ei) Chart.endDot(ctx, f, lines[ei].values, palette[ei % palette.length], surface)
                        if (hover >= 0 && hover < labels.length) {
                            Chart.crosshair(ctx, f, hover, "" + theme.textMuted)
                            for (var hi = 0; hi < lines.length; ++hi) {
                                var hv = lines[hi].values[hover]
                                if (hv !== null && hv !== undefined) Chart.dot(ctx, f.x(hover), f.y(hv), palette[hi % palette.length], surface)
                            }
                        }
                    }
                }
                MouseArea {
                    anchors.fill: parent
                    hoverEnabled: true
                    onPositionChanged: function (m) { demandBox.hover = demandCanvas.geo ? Chart.indexAt(demandCanvas.geo, m.x, (reportsVM.demandChart.labels || []).length) : -1 }
                    onExited: demandBox.hover = -1
                }
                ChartTip {
                    shown: demandBox.hover >= 0 && (reportsVM.demandChart.labels || []).length > demandBox.hover
                    anchorX: shown && demandCanvas.geo ? demandCanvas.geo.x(demandBox.hover) : 0
                    title: shown ? reportsVM.demandChart.labels[demandBox.hover] : ""
                    rows: {
                        if (!shown) return []
                        var out = [], lines = reportsVM.demandChart.lines || []
                        for (var i = 0; i < lines.length; ++i) {
                            var v = lines[i].values[demandBox.hover]
                            if (v !== null && v !== undefined) out.push({ name: lines[i].year, value: Chart.fmt(v, 0) + " جرام", color: demandCanvas.palette[i % demandCanvas.palette.length] })
                        }
                        return out
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                layoutDirection: Qt.RightToLeft
                Btn { objectName: "reportDemandChartClose"; text: "إغلاق"; accent: theme.textSecondary; onClicked: demandChartDialog.close() }
                Item { Layout.fillWidth: true }
                Label { color: theme.textSecondary; text: "أعلى نقطة " + (reportsVM.demandChart.highText || "") + " جرام" }
            }
        }
    }

    // ---------------------------------------------------------------- the pieces (barcodes) of one weight band of the weight stocktake
    Popup {
        id: piecesDialog
        objectName: "reportPiecesDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(640, page.width - 24)
        height: Math.min(Overlay.overlay ? Overlay.overlay.height - 24 : 520, 520)
        modal: true
        padding: 14
        closePolicy: Popup.CloseOnEscape
        onClosed: reportsVM.closePieces()
        Connections {
            target: reportsVM
            function onChanged() { if (!!reportsVM.pieces.open && !piecesDialog.opened) piecesDialog.open() }
        }
        background: Rectangle { color: theme.bgSecondary; radius: theme.radiusCard; border.color: theme.cardBorder }
        contentItem: ColumnLayout {
            spacing: 8
            Label { objectName: "reportPiecesTitle"; Layout.fillWidth: true; text: reportsVM.pieces.title || ""; color: theme.gold; font.bold: true; font.pixelSize: theme.fontSection; horizontalAlignment: Text.AlignRight }
            Label { objectName: "reportPiecesLoading"; Layout.fillWidth: true; visible: !!reportsVM.pieces.loading; color: theme.textMuted; text: "جارٍ التحميل…"; horizontalAlignment: Text.AlignRight }
            Label { objectName: "reportPiecesError"; Layout.fillWidth: true; visible: !!reportsVM.pieces.error; color: theme.red; text: reportsVM.pieces.error || ""; wrapMode: Text.WordWrap; horizontalAlignment: Text.AlignRight }
            Label { objectName: "reportPiecesTotal"; Layout.fillWidth: true; visible: !reportsVM.pieces.loading && !reportsVM.pieces.error; color: theme.textSecondary
                    text: (reportsVM.pieces.count || "0") + " قطعة • " + (reportsVM.pieces.weight || ""); horizontalAlignment: Text.AlignRight }
            ListView {
                objectName: "reportPiecesList"
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 3
                model: reportsVM.pieces.rows || []
                ScrollBar.vertical: ScrollBar {}
                delegate: Label {
                    required property var modelData
                    width: ListView.view.width - 12
                    horizontalAlignment: Text.AlignRight
                    color: theme.textSecondary
                    textFormat: Text.PlainText
                    text: modelData.barcode + "  •  " + modelData.weight + "  •  مقاس " + modelData.size + "  •  " + modelData.category + "  •  " + modelData.factory
                }
            }
            RowLayout {
                Layout.fillWidth: true
                layoutDirection: Qt.RightToLeft
                Btn { objectName: "reportPiecesClose"; text: "إغلاق"; accent: theme.textSecondary; onClicked: piecesDialog.close() }
                Item { Layout.fillWidth: true }
            }
        }
    }

    // ---------------------------------------------------------------- the monthly sales chart of one item type (follows the report's filters)
    Popup {
        id: chartDialog
        objectName: "reportChartDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(760, page.width - 24)
        height: Math.min(Overlay.overlay ? Overlay.overlay.height - 24 : 460, 460)
        modal: true
        padding: 14
        closePolicy: Popup.CloseOnEscape
        onClosed: reportsVM.closeChart()
        Connections {
            target: reportsVM
            function onChanged() { if (!!reportsVM.chart.type && !chartDialog.opened) chartDialog.open() }
        }
        background: Rectangle { color: theme.bgSecondary; radius: theme.radiusCard; border.color: theme.cardBorder }
        contentItem: ColumnLayout {
            spacing: 8
            Label { objectName: "reportChartTitle"; Layout.fillWidth: true; text: "المبيعات الشهرية — " + (reportsVM.chart.type || ""); color: theme.gold; font.bold: true; font.pixelSize: theme.fontSection; horizontalAlignment: Text.AlignRight }
            Label { objectName: "reportChartApplied"; Layout.fillWidth: true; color: theme.textMuted; font.pixelSize: theme.fontTableHeader; wrapMode: Text.WordWrap; horizontalAlignment: Text.AlignRight
                    visible: !!reportsVM.chart.applied; text: (reportsVM.chart.applied || []).join(" • ") }
            Label { objectName: "reportChartLoading"; Layout.fillWidth: true; visible: !!reportsVM.chart.loading; color: theme.textMuted; text: "جارٍ التحميل…"; horizontalAlignment: Text.AlignRight }
            Label { objectName: "reportChartError"; Layout.fillWidth: true; visible: !!reportsVM.chart.error; color: theme.red; text: reportsVM.chart.error || ""; wrapMode: Text.WordWrap; horizontalAlignment: Text.AlignRight }
            Label { objectName: "reportChartTotal"; Layout.fillWidth: true; visible: !reportsVM.chart.loading && !reportsVM.chart.error && !!reportsVM.chart.type; color: theme.textSecondary
                    text: "الإجمالي: " + (reportsVM.chart.weight || "") + " • " + (reportsVM.chart.count || "0") + " قطعة"; horizontalAlignment: Text.AlignRight }
            Flickable {
                Layout.fillWidth: true
                Layout.fillHeight: true
                contentWidth: Math.max(width, barRow.implicitWidth)
                clip: true
                ScrollBar.horizontal: ScrollBar {}
                Row {
                    id: barRow
                    objectName: "reportChartBars"
                    height: parent.height - 14
                    spacing: 10
                    layoutDirection: Qt.LeftToRight
                    Repeater {
                        model: reportsVM.chart.points || []
                        delegate: Item {
                            required property var modelData
                            objectName: "reportChartBar_" + modelData.month
                            width: 86
                            height: barRow.height
                            Column {
                                anchors.fill: parent
                                spacing: 3
                                Item { width: parent.width; height: parent.height - 78
                                    Rectangle {
                                        anchors.bottom: parent.bottom; anchors.horizontalCenter: parent.horizontalCenter
                                        width: 40; height: Math.max(modelData.ratio > 0 ? 3 : 0, parent.height * modelData.ratio)
                                        color: theme.gold; radius: 3
                                    }
                                }
                                Label { width: parent.width; horizontalAlignment: Text.AlignHCenter; text: modelData.weight; color: theme.gold; font.pixelSize: theme.fontTableHeader; font.bold: true; wrapMode: Text.WordWrap }
                                Label { width: parent.width; horizontalAlignment: Text.AlignHCenter; text: modelData.count + " قطعة"; color: theme.textSecondary; font.pixelSize: theme.fontTableHeader }
                                Label { width: parent.width; horizontalAlignment: Text.AlignHCenter; text: modelData.month; color: theme.textMuted; font.pixelSize: theme.fontTableHeader }
                            }
                        }
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                layoutDirection: Qt.RightToLeft
                Btn { objectName: "reportChartClose"; text: "إغلاق"; accent: theme.textSecondary; onClicked: chartDialog.close() }
                Item { Layout.fillWidth: true }
            }
        }
    }

    component Txt: Label {
        color: theme.textPrimary
        font.family: "Cairo"
        font.pixelSize: theme.fontBody
        horizontalAlignment: Text.AlignRight
        verticalAlignment: Text.AlignVCenter
        wrapMode: Text.WordWrap
        textFormat: Text.PlainText
    }

    // Unified app button (same look as the invoice-history «Btn»): a real hover state, a
    // pressed state, short colour transitions and breathing padding. The primary action is
    // gold text on a dark gold-tinted chip; a plain action stays quiet until it is hovered.
    // The Material insets stay cleared (a 6 px inset shrinks a custom background).
    component Btn: Button {
        id: btn
        property bool primary: false
        property color accent: theme.gold
        font.family: "Cairo"
        font.pixelSize: theme.fontBody
        implicitHeight: 32
        topInset: 0; bottomInset: 0; leftInset: 0; rightInset: 0
        hoverEnabled: true
        padding: 12
        contentItem: Label {
            text: btn.text
            font.family: btn.font.family
            font.pixelSize: btn.font.pixelSize
            font.bold: btn.primary
            color: !btn.enabled ? theme.textDisabled
                   : btn.primary ? (btn.hovered ? theme.goldBright : btn.accent)
                   : btn.accent.toString() !== theme.gold.toString() ? (btn.hovered ? theme.textPrimary : btn.accent)
                   : btn.hovered ? theme.textPrimary : theme.textSecondary
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            Behavior on color { ColorAnimation { duration: 120 } }
        }
        background: Rectangle {
            radius: theme.radiusSmall
            color: !btn.enabled ? theme.bgSecondary
                   : btn.primary ? (btn.down ? Qt.darker(btn.accent, 1.3) : btn.hovered ? "#3A2F1A" : "#2A2214")
                   : btn.down ? theme.bgPrimary : btn.hovered ? theme.panelHover : theme.bgTertiary
            border.width: 1
            border.color: !btn.enabled ? theme.border
                          : btn.primary || btn.accent.toString() !== theme.gold.toString() ? (btn.down ? theme.goldBright : btn.accent)
                          : (btn.hovered || btn.activeFocus) ? theme.goldDark : theme.border
            Behavior on color { ColorAnimation { duration: 120 } }
            Behavior on border.color { ColorAnimation { duration: 120 } }
        }
    }

    component BarcodeEntry: BarcodeField {
        mixed: true
        font.family: "Cairo"
        font.pixelSize: theme.fontBody
        color: theme.textPrimary
        placeholderTextColor: theme.textDisabled
        horizontalAlignment: TextInput.AlignRight
        selectByMouse: true
        implicitHeight: 32
        background: Rectangle { radius: 4; color: theme.bgPrimary; border.color: parent.activeFocus ? theme.gold : theme.border }
    }

    component Field: TextField {
        id: field
        font.family: "Cairo"
        font.pixelSize: theme.fontBody
        color: theme.textPrimary
        placeholderTextColor: theme.textDisabled
        horizontalAlignment: TextInput.AlignRight
        selectByMouse: true
        implicitHeight: 32
        background: Rectangle { radius: 4; color: theme.bgPrimary; border.color: field.activeFocus ? theme.gold : theme.border }
    }

    component Combo: ComboBox {
        id: combo
        font.family: "Cairo"
        font.pixelSize: theme.fontBody
        implicitHeight: 32
        delegate: ItemDelegate {
            width: combo.width
            height: 32
            contentItem: Label { text: modelData[combo.textRole]; font.family: "Cairo"; font.pixelSize: theme.fontBody; color: theme.textPrimary
                                 horizontalAlignment: Text.AlignRight; verticalAlignment: Text.AlignVCenter; elide: Text.ElideLeft }
        }
        indicator: Label { x: 10; y: (combo.height - height) / 2; text: "▾"; color: theme.gold }
        contentItem: Label { text: combo.displayText; font: combo.font; color: theme.textPrimary; horizontalAlignment: Text.AlignRight
                             verticalAlignment: Text.AlignVCenter; rightPadding: 10; leftPadding: 28; elide: Text.ElideLeft }
        background: Rectangle { radius: 4; color: theme.bgPrimary; border.color: combo.activeFocus || combo.popup.visible ? theme.gold : theme.border }
    }

    Flickable {
        id: scroller
        objectName: "reportsScroller"
        anchors.fill: parent
        anchors.margins: 18
        contentWidth: width
        contentHeight: body.implicitHeight + 24
        clip: true
        ScrollBar.vertical: ScrollBar {}

        ColumnLayout {
            id: body
            width: scroller.width - 14
            spacing: 10

            // ---------------------------------------------------------------- header + report choice
            RowLayout {
                Layout.fillWidth: true
                layoutDirection: Qt.RightToLeft
                Txt { text: "📊 التقارير"; color: theme.gold; font.bold: true; font.pixelSize: theme.fontPageTitle }
                Item { Layout.fillWidth: true }
                Btn { objectName: "reportsBack"; text: "←  الإدارة"; onClicked: page.backRequested() }
            }
            Txt { Layout.fillWidth: true; color: theme.textMuted; font.pixelSize: theme.fontTableHeader
                  text: "للعرض فقط — الأرقام من دفاتر البرنامج وكل إجمالي يشمل كامل نتائج الفلتر وليس الصفحة المعروضة فقط." }
            // الأزرار في ثلاث مجموعات: الذهب • النقدية • العام
            Repeater {
                model: [{ "name": "الذهب", "keys": ["goldflow", "stock", "alerts", "stockweights", "indicators", "gold", "scrapcost", "demand", "profit", "market"] },
                        { "name": "النقدية", "keys": ["treasury", "cashflow", "makingprofit", "deadcash"] },
                        { "name": "عام", "keys": [] }]
                delegate: RowLayout {
                    id: groupRow
                    required property var modelData
                    required property int index
                    readonly property var members: reportsVM.reports.filter(function(r) {
                        if (groupRow.index < 2) return groupRow.modelData.keys.indexOf(r.key) >= 0
                        return groupRow.modelData.keys.length === 0 && ["goldflow", "stock", "alerts", "stockweights", "indicators", "gold", "scrapcost", "demand", "profit", "market", "treasury", "cashflow", "makingprofit", "deadcash"].indexOf(r.key) < 0
                    })
                    visible: members.length > 0
                    Layout.fillWidth: true
                    layoutDirection: Qt.RightToLeft
                    spacing: 8
                    Txt { Layout.preferredWidth: 64; Layout.alignment: Qt.AlignTop; text: groupRow.modelData.name; color: theme.gold; font.bold: true }
                    Flow {
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1
                        layoutDirection: Qt.RightToLeft
                        spacing: 6
                        Repeater {
                            model: groupRow.members
                            delegate: Btn {
                                required property var modelData
                                objectName: "reportChoice_" + modelData.key
                                text: modelData.title
                                primary: reportsVM.report === modelData.key
                                onClicked: reportsVM.select(modelData.key)
                            }
                        }
                    }
                }
            }
            Txt { objectName: "reportsNoAccess"; Layout.fillWidth: true; visible: !reportsVM.canView; color: theme.amber; text: "ليس لديك صلاحية عرض أي تقرير." }

            // ---------------------------------------------------------------- filters
            Rectangle {
                Layout.fillWidth: true
                visible: reportsVM.report !== ""
                implicitHeight: filterFlow.implicitHeight + 16
                radius: theme.radiusCard; color: theme.bgSecondary; border.color: theme.cardBorder
                Flow {
                    id: filterFlow
                    anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                    anchors.margins: 8
                    layoutDirection: Qt.RightToLeft
                    spacing: 8
                    Txt { text: "من"; height: 32; visible: reportsVM.periodUsed }
                    DateField { objectName: "reportFrom"; visible: reportsVM.periodUsed; value: reportsVM.filters.from || ""; onPicked: function (v) { reportsVM.setFilter("from", v) } }
                    Txt { text: "إلى"; height: 32; visible: reportsVM.periodUsed }
                    DateField { objectName: "reportTo"; visible: reportsVM.periodUsed; value: reportsVM.filters.to || ""; onPicked: function (v) { reportsVM.setFilter("to", v) } }
                    BarcodeEntry { objectName: "reportText"; width: 190; placeholderText: "بحث (رقم، اسم، باركود…)"; text: reportsVM.filters.text || ""
                            onTextEdited: reportsVM.setFilter("text", text); onAccepted: reportsVM.apply() }
                    Repeater {
                        model: reportsVM.filterSpecs
                        delegate: Row {
                            id: specRow
                            required property var modelData
                            layoutDirection: Qt.RightToLeft
                            spacing: 4
                            Txt { text: specRow.modelData.label; height: 32 }
                            Field {
                                objectName: "reportFilterText_" + specRow.modelData.key
                                visible: specRow.modelData.type === "text"
                                width: 110
                                text: reportsVM.filters[specRow.modelData.key] || ""
                                inputMethodHints: Qt.ImhFormattedNumbersOnly
                                onTextEdited: reportsVM.setFilter(specRow.modelData.key, text)
                                onAccepted: reportsVM.apply()
                            }
                            Combo {
                                objectName: "reportFilter_" + specRow.modelData.key
                                visible: specRow.modelData.type !== "text"
                                width: 170
                                model: specRow.modelData.options
                                textRole: "text"
                                currentIndex: {
                                    var current = reportsVM.filters[specRow.modelData.key]
                                    for (var i = 0; i < specRow.modelData.options.length; ++i) if (specRow.modelData.options[i].value === current) return i
                                    return 0
                                }
                                onActivated: function (i) { reportsVM.setFilter(specRow.modelData.key, specRow.modelData.options[i].value) }
                            }
                        }
                    }
                    Btn { objectName: "reportApply"; text: "عرض"; primary: true; enabled: !reportsVM.busy; onClicked: reportsVM.apply() }
                    Btn { objectName: "reportExport"; text: "تصدير CSV"; enabled: !reportsVM.busy && !!reportsVM.result.tables; onClicked: reportsVM.exportCsv() }
                }
            }

            Txt { objectName: "reportApplied"; Layout.fillWidth: true; visible: !!reportsVM.result.applied && reportsVM.result.applied.length > 0; color: theme.textMuted
                  font.pixelSize: theme.fontTableHeader; text: "الفلاتر المطبقة: " + (reportsVM.result.applied || []).join(" • ") }

            // ---------------------------------------------------------------- states
            Txt { objectName: "reportLoading"; Layout.fillWidth: true; visible: reportsVM.busy; color: theme.textMuted; text: "جارٍ التحميل…" }
            Txt { objectName: "reportError"; Layout.fillWidth: true; visible: reportsVM.errorMessage !== ""; color: theme.red; text: reportsVM.errorMessage }
            Txt { objectName: "reportMessage"; Layout.fillWidth: true; visible: reportsVM.message !== ""; color: theme.green; text: reportsVM.message }

            // ---------------------------------------------------------------- meaning + totals
            // the totals: one uniform grid per group (the cards of a group share a row), as many columns as fit
            Repeater {
                model: page.totalGroups
                delegate: GridLayout {
                    id: totalsGrid
                    required property var modelData
                    Layout.fillWidth: true
                    layoutDirection: Qt.RightToLeft
                    columns: Math.max(1, Math.floor((body.width + 8) / 280))
                    columnSpacing: 8
                    rowSpacing: 8
                    Repeater {
                        model: totalsGrid.modelData
                        delegate: Rectangle {
                            id: totalCard
                            required property var modelData
                            objectName: "reportTotal_" + modelData.order
                            Layout.fillWidth: true
                            Layout.preferredWidth: 1
                            Layout.fillHeight: true
                            implicitHeight: totalColumn.implicitHeight + 20
                            radius: theme.radiusCard; color: theme.panel
                            border.color: totalCard.modelData.karat ? page.karatColor(totalCard.modelData.karat) : totalCard.modelData.tone ? page.toneColor(totalCard.modelData.tone) : theme.border
                            border.width: totalCard.modelData.karat || totalCard.modelData.tone ? 2 : 1
                            ColumnLayout {
                                id: totalColumn
                                anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                                anchors.leftMargin: 10; anchors.rightMargin: 10; anchors.topMargin: 8
                                spacing: 2
                                Txt { Layout.fillWidth: true; text: totalCard.modelData.label; color: theme.textSecondary; font.pixelSize: theme.fontBodyStrong; wrapMode: Text.WordWrap; elide: Text.ElideNone }
                                Txt { objectName: "reportTotalValue_" + totalCard.modelData.order; Layout.fillWidth: true; text: page.cardValue(totalCard.modelData.value)
                                      color: totalCard.modelData.karat ? page.karatColor(totalCard.modelData.karat) : totalCard.modelData.tone ? page.toneColor(totalCard.modelData.tone) : theme.gold; font.bold: true; font.pixelSize: theme.fontPageTitle }
                                Txt { Layout.fillWidth: true; visible: totalCard.modelData.note !== ""; text: totalCard.modelData.note; color: theme.textMuted; font.pixelSize: theme.fontBody; wrapMode: Text.WordWrap; elide: Text.ElideNone }
                            }
                        }
                    }
                }
            }

            // ---------------------------------------------------------------- the daily price chart of karat 21, a card under the figures (indicators report only)
            Rectangle {
                id: priceChartCard
                objectName: "reportPriceChartCard"
                visible: reportsVM.report === "indicators" && !!reportsVM.priceChart.karat
                Layout.fillWidth: true
                Layout.preferredHeight: 420
                radius: theme.radiusCard; color: theme.panel
                border.color: theme.cardBorder; border.width: 1
                Connections {
                    target: reportsVM
                    function onChanged() {
                        if (reportsVM.report === "indicators" && reportsVM.result.report === "indicators" && !reportsVM.busy && !reportsVM.priceChart.karat) reportsVM.showPriceChart("21", 90)
                        priceCanvas.requestPaint()
                    }
                }
                ColumnLayout {
                anchors.fill: parent; anchors.margins: 12
                    spacing: 8
                    Label { objectName: "reportPriceChartTitle"; Layout.fillWidth: true; text: "سعر الذهب اليومي — عيار " + (reportsVM.priceChart.karat || ""); color: page.karatColor(parseInt(reportsVM.priceChart.karat || 0)); font.bold: true
                            font.pixelSize: theme.fontSection; horizontalAlignment: Text.AlignRight }
                    RowLayout {
                        Layout.fillWidth: true
                        layoutDirection: Qt.RightToLeft
                        spacing: 6
                        Repeater {
                            model: [{ days: 30, text: "30 يوم" }, { days: 90, text: "90 يوم" }, { days: 365, text: "سنة" }, { days: 0, text: "الكل" }]
                            delegate: Btn {
                                required property var modelData
                                objectName: "reportPriceRange_" + modelData.days
                                text: modelData.text
                                primary: reportsVM.priceChart.days === modelData.days
                                onClicked: reportsVM.showPriceChart(reportsVM.priceChart.karat, modelData.days)
                            }
                        }
                        Item { Layout.fillWidth: true }
                        Label { color: theme.textMuted; font.pixelSize: theme.fontTableHeader; text: "ذهبي = بيع المحل • أخضر مزرق = شراء المحل • رمادي متقطع = متوسط 30 يوم" }
                    }
                    Label { objectName: "reportPriceChartLoading"; Layout.fillWidth: true; visible: !!reportsVM.priceChart.loading; color: theme.textMuted; text: "جارٍ التحميل…"; horizontalAlignment: Text.AlignRight }
                    Label { objectName: "reportPriceChartError"; Layout.fillWidth: true; visible: !!reportsVM.priceChart.error; color: theme.red; text: reportsVM.priceChart.error || ""; wrapMode: Text.WordWrap }
                    Item {
                        id: priceBox
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        property int hover: -1
                        Canvas {
                            id: priceCanvas
                            objectName: "reportPriceChartCanvas"
                            anchors.fill: parent
                            property int hover: priceBox.hover
                            property var geo: null
                            onHoverChanged: requestPaint()
                            onPaint: {
                                var ctx = getContext("2d")
                                ctx.reset()
                                var points = reportsVM.priceChart.points || []
                                if (points.length < 2) return
                                var labels = [], sells = [], buys = [], avgs = []
                                for (var i = 0; i < points.length; ++i) { labels.push(points[i].date.slice(5).replace("-", "/")); sells.push(points[i].sell); buys.push(points[i].buy); avgs.push(points[i].average) }
                                var f = Chart.frame(ctx, width, height, reportsVM.priceChart.low, reportsVM.priceChart.high > reportsVM.priceChart.low ? reportsVM.priceChart.high : reportsVM.priceChart.low + 1,
                                                    { count: points.length, labels: labels, maxLabels: 8, grid: "" + theme.border, text: "" + theme.textMuted })
                                geo = f
                                var surface = "" + theme.bgSecondary, sell = "" + theme.priceSell, buy = "" + theme.priceBuy
                                Chart.wash(ctx, f, buys, buy)
                                Chart.line(ctx, f, avgs, "" + theme.textMuted, [6, 4])
                                Chart.line(ctx, f, sells, sell)
                                Chart.line(ctx, f, buys, buy)
                                Chart.endDot(ctx, f, sells, sell, surface)
                                Chart.endDot(ctx, f, buys, buy, surface)
                                if (hover >= 0 && hover < points.length) {
                                    Chart.crosshair(ctx, f, hover, "" + theme.textMuted)
                                    Chart.dot(ctx, f.x(hover), f.y(sells[hover]), sell, surface)
                                    Chart.dot(ctx, f.x(hover), f.y(buys[hover]), buy, surface)
                                }
                            }
                        }
                        MouseArea {
                            anchors.fill: parent
                            hoverEnabled: true
                            onPositionChanged: function (m) { priceBox.hover = priceCanvas.geo ? Chart.indexAt(priceCanvas.geo, m.x, (reportsVM.priceChart.points || []).length) : -1 }
                            onExited: priceBox.hover = -1
                        }
                        ChartTip {
                            shown: priceBox.hover >= 0 && (reportsVM.priceChart.points || []).length > priceBox.hover
                            anchorX: shown && priceCanvas.geo ? priceCanvas.geo.x(priceBox.hover) : 0
                            title: shown ? reportsVM.priceChart.points[priceBox.hover].date : ""
                            rows: {
                                if (!shown) return []
                                var p = reportsVM.priceChart.points[priceBox.hover], out = [{ name: "بيع المحل", value: Chart.fmt(p.sell, 0) + " ج", color: "" + theme.priceSell }, { name: "شراء المحل", value: Chart.fmt(p.buy, 0) + " ج", color: "" + theme.priceBuy }]
                                if (p.average !== null && p.average !== undefined) out.push({ name: "متوسط 30 يوم", value: Chart.fmt(p.average, 0) + " ج", color: "" + theme.textMuted })
                                return out
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        layoutDirection: Qt.RightToLeft
                        Label { color: theme.textSecondary; text: (reportsVM.priceChart.first || "") + " → " + (reportsVM.priceChart.last || "") + "  •  أدنى " + (reportsVM.priceChart.lowText || "") + " • أعلى " + (reportsVM.priceChart.highText || "") }
                    }
                }
            }

            // ---------------------------------------------------------------- the live gold chart (TradingView XAUUSD embedded; a link when the embedded browser is unavailable), indicators report only
            ColumnLayout {
                objectName: "reportLiveGoldChart"
                visible: reportsVM.report === "indicators"
                Layout.fillWidth: true
                spacing: 4
                Label { Layout.fillWidth: true; text: "الشارت المباشر للذهب (XAUUSD)"; color: theme.gold; font.bold: true; font.pixelSize: theme.fontSection; horizontalAlignment: Text.AlignRight }
                GoldWebChart { Layout.fillWidth: true; Layout.preferredHeight: 380 }
            }

            // ---------------------------------------------------------------- line charts (the gold-in-the-shop report: one point per day, does the gold grow or shrink)
            Repeater {
                model: reportsVM.result.lines || []
                delegate: ColumnLayout {
                    id: lineGroup
                    required property var modelData
                    objectName: "reportLines_" + modelData.key
                    Layout.fillWidth: true
                    spacing: 4
                    Txt { Layout.fillWidth: true; text: lineGroup.modelData.title; color: theme.gold; font.bold: true; font.pixelSize: theme.fontSection }
                    Flow {                                                                                          // wraps: a long place name never pushes the legend out of the card
                        Layout.fillWidth: true
                        layoutDirection: Qt.RightToLeft
                        spacing: 14
                        Repeater {
                            model: lineGroup.modelData.series
                            delegate: RowLayout {
                                required property var modelData
                                required property int index
                                spacing: 5
                                Rectangle { objectName: "reportLineSwatch_" + lineGroup.modelData.key + "_" + parent.index; Layout.preferredWidth: 14; Layout.preferredHeight: 4; radius: 2
                                            color: page.lineColor(parent.modelData.tone, parent.index) }
                                Txt { text: parent.modelData.name; color: theme.textSecondary }
                            }
                        }
                    }
                    Item {
                        id: lineBox
                        Layout.fillWidth: true
                        Layout.preferredHeight: 300
                        property int hover: -1
                        Canvas {
                            id: lineCanvas
                            objectName: "reportLineCanvas_" + lineGroup.modelData.key
                            anchors.fill: parent
                            property int hover: lineBox.hover
                            property var geo: null
                            onWidthChanged: requestPaint()
                            onHoverChanged: requestPaint()
                            Connections { target: reportsVM; function onChanged() { lineCanvas.requestPaint() } }
                            onPaint: {
                                var ctx = getContext("2d")
                                ctx.reset()
                                var labels = lineGroup.modelData.labels || []
                                if (labels.length < 2) return
                                var series = lineGroup.modelData.series || []
                                var f = Chart.frame(ctx, width, height, lineGroup.modelData.low, lineGroup.modelData.high, { count: labels.length, labels: labels, maxLabels: 12, grid: "" + theme.border, text: "" + theme.textMuted })
                                geo = f
                                var surface = "" + theme.bgPrimary
                                for (var si = 0; si < series.length; ++si) {
                                    var color = page.lineColor(series[si].tone, si)
                                    if (si === 0) Chart.wash(ctx, f, series[si].values, color)
                                    Chart.line(ctx, f, series[si].values, color)
                                    Chart.endDot(ctx, f, series[si].values, color, surface)
                                }
                                if (hover >= 0 && hover < labels.length) {
                                    Chart.crosshair(ctx, f, hover, "" + theme.textMuted)
                                    for (var hi = 0; hi < series.length; ++hi) {
                                        var hv = series[hi].values[hover]
                                        if (hv !== null && hv !== undefined) Chart.dot(ctx, f.x(hover), f.y(hv), page.lineColor(series[hi].tone, hi), surface)
                                    }
                                }
                            }
                        }
                        MouseArea {
                            anchors.fill: parent
                            hoverEnabled: true
                            onPositionChanged: function (m) { lineBox.hover = lineCanvas.geo ? Chart.indexAt(lineCanvas.geo, m.x, (lineGroup.modelData.labels || []).length) : -1 }
                            onExited: lineBox.hover = -1
                        }
                        ChartTip {
                            objectName: "reportLineTip_" + lineGroup.modelData.key
                            shown: lineBox.hover >= 0 && (lineGroup.modelData.labels || []).length > lineBox.hover
                            anchorX: shown && lineCanvas.geo ? lineCanvas.geo.x(lineBox.hover) : 0
                            title: shown ? lineGroup.modelData.labels[lineBox.hover] : ""
                            rows: {
                                if (!shown) return []
                                var out = [], series = lineGroup.modelData.series || []
                                for (var i = 0; i < series.length; ++i) {
                                    var v = series[i].values[lineBox.hover]
                                    if (v !== null && v !== undefined) out.push({ name: series[i].name, value: Chart.fmt(v, 3), color: page.lineColor(series[i].tone, i) })
                                }
                                return out
                            }
                        }
                    }
                }
            }

            // ---------------------------------------------------------------- bar charts (the cash-flow report: one chart for the expenses and one for the income, by their stored category)
            Repeater {
                model: reportsVM.result.bars || []
                delegate: ColumnLayout {
                    id: barGroup
                    required property var modelData
                    objectName: "reportBars_" + modelData.key
                    Layout.fillWidth: true
                    spacing: 4
                    Txt { Layout.fillWidth: true; text: barGroup.modelData.title; color: barGroup.modelData.karat > 0 ? page.karatColor(barGroup.modelData.karat) : barGroup.modelData.tone === "payable" ? theme.priceSell : theme.priceBuy; font.bold: true
                          font.pixelSize: theme.fontSection }
                    Txt { Layout.fillWidth: true; visible: barGroup.modelData.rows.length === 0; text: "لا توجد حركات في هذه الفترة."; color: theme.textMuted }
                    Repeater {
                        model: barGroup.modelData.rows
                        delegate: RowLayout {
                            required property var modelData
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            spacing: 8
                            Txt { Layout.preferredWidth: 150; text: parent.modelData.label; elide: Text.ElideLeft }
                            Item {
                                Layout.fillWidth: true
                                Layout.preferredHeight: 22
                                Rectangle {
                                    anchors.right: parent.right
                                    height: parent.height
                                    width: Math.max(parent.parent.modelData.ratio > 0 ? 3 : 0, parent.width * parent.parent.modelData.ratio)
                                    radius: 3
                                    color: barGroup.modelData.karat > 0 ? page.karatColor(barGroup.modelData.karat) : barGroup.modelData.tone === "payable" ? theme.priceSell : theme.priceBuy
                                }
                            }
                            Txt { Layout.preferredWidth: 110; text: parent.modelData.text; font.bold: true; horizontalAlignment: Text.AlignLeft }
                        }
                    }
                }
            }

            // ---------------------------------------------------------------- tables
            Repeater {
                model: reportsVM.result.tables || []
                delegate: ColumnLayout {
                    id: tableBlock
                    required property var modelData
                    required property int index
                    Layout.fillWidth: true
                    spacing: 3
                    Item { Layout.preferredHeight: tableBlock.index > 0 ? 10 : 0 }                                  // a gap that separates the tables
                    RowLayout {
                        Layout.fillWidth: true
                        layoutDirection: Qt.RightToLeft
                        spacing: 8
                        Rectangle { visible: tableBlock.modelData.karat > 0; Layout.preferredWidth: 6; Layout.preferredHeight: 22; radius: 3; color: page.karatColor(tableBlock.modelData.karat) }
                        Txt { Layout.fillWidth: true; text: tableBlock.modelData.title + (tableBlock.modelData.paged ? "  (" + tableBlock.modelData.rowCount + ")" : "")
                              color: tableBlock.modelData.karat > 0 ? page.karatColor(tableBlock.modelData.karat) : theme.gold; font.bold: true; font.pixelSize: theme.fontSection }
                    }
                    Txt { objectName: "reportTableUnavailable_" + tableBlock.index; Layout.fillWidth: true; visible: !tableBlock.modelData.available; color: theme.amber
                          text: "غير متاح: " + tableBlock.modelData.reason }
                    Txt { objectName: "reportTableEmpty_" + tableBlock.index; Layout.fillWidth: true; visible: tableBlock.modelData.available && tableBlock.modelData.rows.length === 0
                          color: theme.textMuted; text: "لا توجد بيانات مطابقة." }
                    RowLayout {
                        Layout.fillWidth: true
                        visible: tableBlock.modelData.available && tableBlock.modelData.rows.length > 0
                        layoutDirection: Qt.RightToLeft
                        spacing: 4
                        Repeater {
                            model: tableBlock.modelData.columns
                            delegate: Txt { required property var modelData; Layout.fillWidth: true; Layout.preferredWidth: 1; text: modelData.title; color: theme.textMuted
                                            font.pixelSize: theme.fontBodyStrong; font.bold: true; horizontalAlignment: modelData.kind === "text" ? Text.AlignRight : Text.AlignHCenter }
                        }
                        Item { Layout.preferredWidth: 78 }
                    }
                    Repeater {
                        model: tableBlock.modelData.rows
                        delegate: Rectangle {
                            id: dataRow
                            required property var modelData
                            required property int index
                            objectName: "reportRow_" + tableBlock.index + "_" + index
                            Layout.fillWidth: true
                            implicitHeight: rowLine.implicitHeight + 10
                            radius: 3; color: index % 2 ? theme.bgSecondary : theme.panel
                            opacity: modelData.dim ? 0.6 : 1
                            RowLayout {
                                id: rowLine
                                anchors.left: parent.left; anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter
                                anchors.leftMargin: 6; anchors.rightMargin: 6
                                layoutDirection: Qt.RightToLeft
                                spacing: 4
                                Repeater {
                                    model: dataRow.modelData.cells
                                    delegate: Txt {
                                        required property string modelData
                                        required property int index
                                        Layout.fillWidth: true; Layout.preferredWidth: 1
                                        text: tableBlock.modelData.columns[index].kind === "text" ? modelData : page.cardValue(modelData)
                                        font.pixelSize: theme.fontBodyStrong
                                        horizontalAlignment: tableBlock.modelData.columns[index].kind === "text" ? Text.AlignRight : Text.AlignHCenter
                                    }
                                }
                                Btn {
                                    objectName: "reportOpen_" + tableBlock.index + "_" + dataRow.index
                                    Layout.preferredWidth: 78
                                    visible: !!dataRow.modelData.ref.type
                                    text: dataRow.modelData.refText || "فتح"
                                    accent: theme.textSecondary
                                    implicitHeight: 26
                                    onClicked: reportsVM.open(dataRow.modelData.ref.type, dataRow.modelData.ref.id, dataRow.modelData.ref.extra || "")
                                }
                                Item { Layout.preferredWidth: dataRow.modelData.ref.type ? 0 : 78 }
                            }
                        }
                    }
                    RowLayout {
                        Layout.fillWidth: true
                        visible: tableBlock.modelData.paged && (tableBlock.modelData.page > 1 || tableBlock.modelData.hasMore)
                        layoutDirection: Qt.RightToLeft
                        spacing: 8
                        Btn { objectName: "reportNext"; text: "التالي ←"; enabled: tableBlock.modelData.hasMore && !reportsVM.busy; onClicked: reportsVM.run(tableBlock.modelData.page + 1) }
                        Txt { objectName: "reportPageLabel"; text: "صفحة " + tableBlock.modelData.page + " من " + Math.max(1, Math.ceil(tableBlock.modelData.rowCount / tableBlock.modelData.pageSize)) }
                        Btn { objectName: "reportPrevious"; text: "→ السابق"; enabled: tableBlock.modelData.page > 1 && !reportsVM.busy; onClicked: reportsVM.run(tableBlock.modelData.page - 1) }
                    }
                }
            }

            // ---------------------------------------------------------------- weekday x month-part heatmap (demand report, after the weekday and month-part tables): mean daily grams per cell, drawn from the service's ready cells
            Rectangle {
                id: heatCard
                objectName: "reportHeatmapCard"
                readonly property var heat: reportsVM.result.heatmap || ({})
                visible: reportsVM.report === "demand" && !!heat.title
                Layout.fillWidth: true
                implicitHeight: heatColumn.implicitHeight + 24
                radius: theme.radiusCard; color: theme.panel
                border.color: theme.cardBorder; border.width: 1
                ColumnLayout {
                    id: heatColumn
                    anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                    anchors.margins: 12
                    spacing: 6
                    Txt { objectName: "reportHeatmapTitle"; Layout.fillWidth: true; text: heatCard.heat.title || ""; color: theme.gold; font.bold: true; font.pixelSize: theme.fontSection }
                    Txt { objectName: "reportHeatmapUnavailable"; Layout.fillWidth: true; visible: heatCard.heat.available === false; color: theme.textMuted; text: heatCard.heat.note || "" }
                    Item {
                        id: heatWrap
                        objectName: "reportHeatmapGrid"
                        visible: heatCard.heat.available === true
                        Layout.fillWidth: true
                        Layout.maximumWidth: 820
                        Layout.alignment: Qt.AlignRight
                        implicitHeight: heatGrid.implicitHeight
                        property var hovered: null
                        GridLayout {
                            id: heatGrid
                            anchors.left: parent.left; anchors.right: parent.right; anchors.top: parent.top
                            columns: 5
                            columnSpacing: 3
                            rowSpacing: 3
                            layoutDirection: Qt.RightToLeft
                            Item { Layout.preferredWidth: 64; Layout.preferredHeight: 22 }
                            Repeater {
                                model: heatCard.heat.parts || []
                                delegate: Txt { required property string modelData; Layout.fillWidth: true; Layout.preferredWidth: 1; Layout.preferredHeight: 22; text: modelData; color: theme.textMuted
                                                font.pixelSize: theme.fontTableHeader; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.NoWrap; elide: Text.ElideRight }
                            }
                            Repeater {
                                model: (heatCard.heat.rows || []).length * 5
                                delegate: Item {
                                    id: heatSlot
                                    required property int index
                                    readonly property int row: Math.floor(index / 5)
                                    readonly property int col: index % 5 - 1
                                    readonly property var cell: col < 0 ? null : (heatCard.heat.cells || [])[row * 4 + col]
                                    Layout.fillWidth: col >= 0
                                    Layout.preferredWidth: col < 0 ? 64 : 1
                                    Layout.preferredHeight: 36
                                    Txt { anchors.fill: parent; visible: heatSlot.col < 0; text: heatSlot.col < 0 ? heatCard.heat.rows[heatSlot.row].name : ""; font.pixelSize: theme.fontBodyStrong; color: theme.textSecondary }
                                    Rectangle {
                                        id: heatCell
                                        objectName: heatSlot.col < 0 ? "" : "reportHeatCell_" + heatSlot.row + "_" + heatSlot.col
                                        anchors.fill: parent
                                        visible: heatSlot.col >= 0
                                        radius: 4
                                        color: heatSlot.cell && heatSlot.cell.enough ? page.heatColor(heatSlot.cell.ratio) : theme.bgTertiary
                                        border.width: 1
                                        border.color: heatWrap.hovered === heatCell ? theme.textSecondary : theme.cardBorder
                                        Txt { objectName: heatSlot.col < 0 ? "" : "reportHeatCellText_" + heatSlot.row + "_" + heatSlot.col; anchors.fill: parent; anchors.margins: 2; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.NoWrap; elide: Text.ElideRight
                                              text: heatSlot.cell ? (heatSlot.cell.enough ? page.ltr(heatSlot.cell.text) : heatSlot.cell.text) : ""
                                              font.bold: !!heatSlot.cell && heatSlot.cell.enough
                                              font.pixelSize: heatSlot.cell && heatSlot.cell.enough ? theme.fontBodyStrong : theme.fontCaption
                                              color: !heatSlot.cell || !heatSlot.cell.enough ? theme.textMuted : heatSlot.cell.ratio >= 0.55 ? theme.bgPrimary : theme.textPrimary }
                                        MouseArea {
                                            anchors.fill: parent
                                            hoverEnabled: true
                                            onEntered: heatWrap.hovered = heatCell
                                            onExited: if (heatWrap.hovered === heatCell) heatWrap.hovered = null
                                        }
                                    }
                                }
                            }
                        }
                        ChartTip {
                            objectName: "reportHeatmapTip"
                            readonly property var picked: heatWrap.hovered ? heatCard.heat.cells[heatWrap.hovered.parent.row * 4 + heatWrap.hovered.parent.col] : null
                            shown: !!picked
                            anchorX: heatWrap.hovered ? heatWrap.hovered.mapToItem(heatWrap, heatWrap.hovered.width / 2, 0).x : 0
                            y: heatWrap.hovered ? Math.min(heatWrap.height - height, heatWrap.hovered.mapToItem(heatWrap, 0, heatWrap.hovered.height + 2).y) : 4
                            title: picked ? picked.weekday + " • " + picked.part : ""
                            rows: !picked ? [] : picked.enough ? [{ name: "المتوسط اليومي", value: picked.meanText + " جرام", color: "" + theme.gold }, { name: "عدد الأيام", value: "" + picked.days, color: "" + theme.textMuted }]
                                                                : [{ name: "بيانات غير كافية", value: picked.days + " أيام", color: "" + theme.textMuted }]
                        }
                    }
                    RowLayout {
                        visible: heatCard.heat.available === true
                        Layout.fillWidth: true
                        layoutDirection: Qt.RightToLeft
                        spacing: 8
                        Txt { text: "أقل"; color: theme.textMuted; font.pixelSize: theme.fontTableHeader }
                        Rectangle {
                            Layout.preferredWidth: 140; Layout.preferredHeight: 10
                            radius: 3; border.width: 1; border.color: theme.cardBorder
                            gradient: Gradient {
                                orientation: Gradient.Horizontal
                                GradientStop { position: 0.0; color: page.heatColor(1) }
                                GradientStop { position: 1.0; color: page.heatColor(0) }
                            }
                        }
                        Txt { text: "أعلى"; color: theme.textMuted; font.pixelSize: theme.fontTableHeader }
                        Item { Layout.fillWidth: true }
                    }
                    Txt { objectName: "reportHeatmapNote"; Layout.fillWidth: true; visible: heatCard.heat.available === true; text: heatCard.heat.note || ""; color: theme.textMuted; font.pixelSize: theme.fontTableHeader }
                }
            }
        }
    }
}
