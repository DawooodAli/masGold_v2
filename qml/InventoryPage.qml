import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Item {
    id: inventoryPage

    property string pageTitle: ""

    // Bulk barcode selection.
    property var selectedItemIds: []

    // Inventory list filters used for bulk barcode work.
    // Empty date = all dates.
    property string entryDateFilter: ""
    // 0 = all, 1 = without barcode, 2 = with barcode.
    property int barcodeFilterMode: 0


    function pad2(value) {
        return value < 10
            ? "0" + value
            : String(value)
    }


    function todayText() {
        var now = new Date()

        return (
            now.getFullYear()
            + "-"
            + pad2(now.getMonth() + 1)
            + "-"
            + pad2(now.getDate())
        )
    }


    function dateOnly(value) {
        if (
            value === null
            || value === undefined
        ) {
            return ""
        }

        var textValue =
            String(value)

        return textValue.length >= 10
            ? textValue.substring(0, 10)
            : textValue
    }


    function filteredItems() {
        var result = []
        var source = inventoryVM.items

        for (
            var index = 0;
            index < source.length;
            index++
        ) {
            var item = source[index]

            if (
                entryDateFilter.length > 0
                && dateOnly(
                    item.acquired_at
                ) !== entryDateFilter
            ) {
                continue
            }

            if (
                barcodeFilterMode === 1
                && item.barcode_value
            ) {
                continue
            }

            if (
                barcodeFilterMode === 2
                && !item.barcode_value
            ) {
                continue
            }

            result.push(item)
        }

        return result
    }


    function itemId(value) {
        return Number(value || 0)
    }


    function isSelected(value) {
        return selectedItemIds.indexOf(
            itemId(value)
        ) >= 0
    }


    function setSelected(value, selected) {
        var idValue = itemId(value)

        if (idValue <= 0) {
            return
        }

        if (selected) {
            var source = inventoryVM.items

            for (var i = 0; i < source.length; i++) {
                if (
                    itemId(source[i].inventory_item_id) === idValue
                    && !hasBarcode(source[i])
                ) {
                    return
                }
            }
        }

        var copy =
            selectedItemIds.slice()

        var index =
            copy.indexOf(idValue)

        if (
            selected
            && index < 0
        ) {
            copy.push(idValue)
        }

        if (
            !selected
            && index >= 0
        ) {
            copy.splice(index, 1)
        }

        selectedItemIds = copy
    }


    function clearSelection() {
        selectedItemIds = []
    }


    // A piece without a stored barcode (بدون باركود) is never printable: it has no checkbox,
    // Select All skips it and it can never enter Review & Print (the service refuses it too).
    function hasBarcode(item) {
        return Boolean(item && item.barcode_value)
    }


    function statusText(value) {
        if (value === "IN_STOCK")
            return "في المخزون"
        if (value === "RETURNED_PENDING")
            return "بانتظار الفحص"
        return value || "—"
    }


    function selectAllVisible() {
        var ids = []
        var items = filteredItems()

        for (
            var index = 0;
            index < items.length;
            index++
        ) {
            if (!hasBarcode(items[index]))
                continue

            ids.push(
                itemId(
                    items[index]
                    .inventory_item_id
                )
            )
        }

        selectedItemIds = ids
    }


    function openBarcodeQueue() {
        if (
            selectedItemIds.length === 0
        ) {
            return
        }

        if (
            barcodeVM.prepareQueue(
                selectedItemIds
            )
        ) {
            barcodePrintQueueDialog.open()
        }
    }


    function weightText(value) {

        var number = Number(value || 0)

        return number.toFixed(2)
    }


    Rectangle {
        anchors.fill: parent
        color: theme.bgPrimary
    }


    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 22
        spacing: 14


        // =================================================
        // HEADER
        // =================================================

        RowLayout {
            Layout.fillWidth: true


            ColumnLayout {
                spacing: 2


                Label {
                    Layout.fillWidth: true

                    text: "📦 إدارة المخزون"

                    color: theme.gold

                    font.family: "Cairo"
                    font.pixelSize: theme.fontPageTitle
                    font.bold: true

                    horizontalAlignment:
                        Text.AlignRight
                }


                Label {
                    Layout.fillWidth: true

                    text:
                        "البضاعة الجديدة والقديمة والقطع بدون باركود"

                    color: theme.textMuted

                    font.family: "Cairo"
                    font.pixelSize: theme.fontBody

                    horizontalAlignment:
                        Text.AlignRight
                }
            }


            Item {
                Layout.fillWidth: true
            }


            Button {
                objectName: "newInventoryItemButton"
                text: "＋  إدخال قطعة جديدة"

                // Convenience only: the services re-check INVENTORY_MANAGE / OLD_GOLD_MANAGE.
                visible: inventoryVM.canManage || oldGoldConversionVM.canManage

                font.family: "Cairo"
                font.bold: true

                onClicked:
                    newInventoryItemDialog.openForNewItem()
            }


            Button {
                objectName: "openStockBalanceButton"
                text: "📊  بيان المخزون"
                font.family: "Cairo"
                onClicked: root.currentPage = 11
            }


            Button {
                objectName: "openStocktakeButton"
                text: "🔎  الجرد بالباركود"
                font.family: "Cairo"
                onClicked: root.currentPage = 12
            }


            Button {
                text: "↻  تحديث"

                font.family: "Cairo"

                onClicked:
                    inventoryVM.refresh()
            }
        }

        // إعدادات المخزون: each opens its own window (SETTINGS_MANAGE is rechecked by the services).
        RowLayout {
            Layout.fillWidth: true
            layoutDirection: Qt.RightToLeft
            spacing: 8
            visible: (typeof categoryCostVM !== "undefined" && categoryCostVM.canManage) || (typeof stockMinLevelVM !== "undefined" && stockMinLevelVM.canManage) || (typeof claspStockVM !== "undefined" && claspStockVM.canView)
            Button {
                objectName: "openClaspStockButton"
                visible: typeof claspStockVM !== "undefined" && claspStockVM.canView
                text: "🧷  رصيد الرفايع"
                font.family: "Cairo"
                onClicked: claspStockDialog.open()
            }
            Button {
                objectName: "openCategoryCostsButton"
                visible: typeof categoryCostVM !== "undefined" && categoryCostVM.canManage
                text: "🏷  تكلفة المصنعية للحروف"
                font.family: "Cairo"
                onClicked: categoryCostsDialog.open()
            }
            Button {
                objectName: "openStockMinLevelsButton"
                visible: typeof stockMinLevelVM !== "undefined" && stockMinLevelVM.canManage
                text: "📉  الحد الأدنى للمخزون"
                font.family: "Cairo"
                onClicked: stockMinLevelsDialog.open()
            }
            Item { Layout.fillWidth: true }
        }


        // =================================================
        // SUMMARY
        // =================================================

        RowLayout {
            Layout.fillWidth: true
            spacing: 10


            SummaryBox {
                title: "إجمالي القطع"

                value:
                    inventoryVM.itemCount.toString()

                accentColor:
                    theme.gold
            }


            SummaryBox {
                title: "بضاعة جديدة"

                value:
                    inventoryVM.newStockCount.toString()

                accentColor:
                    theme.green
            }


            SummaryBox {
                title: "بضاعة قديمة"

                value:
                    inventoryVM.oldStockCount.toString()

                accentColor:
                    theme.blue
            }


            SummaryBox {
                title: "بدون باركود"

                value:
                    inventoryVM.withoutBarcodeCount.toString()

                accentColor:
                    inventoryVM.withoutBarcodeCount > 0
                    ? theme.amber
                    : theme.textMuted
            }
        }


        // =================================================
        // SEARCH
        // =================================================

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: 66

            color: theme.bgSecondary

            radius: theme.radiusSmall

            border.color: theme.border
            border.width: 1


            RowLayout {
                anchors.fill: parent

                anchors.leftMargin: 12
                anchors.rightMargin: 12

                spacing: 8


                BarcodeField {
                    id: inventorySearchField
                    mixed: true            // names in Arabic, or a scanned barcode

                    Layout.fillWidth: true
                    Layout.preferredHeight: 44

                    placeholderText:
                        "ابحث بالباركود، رقم القطعة، الوزن، الصنف، المصنع أو الفئة..."

                    font.family: "Cairo"

                    horizontalAlignment:
                        TextInput.AlignRight

                    onAccepted:
                        inventoryVM.search(text)
                }


                Button {
                    text: "🔍  بحث"

                    font.family: "Cairo"

                    onClicked:
                        inventoryVM.search(
                            inventorySearchField.text
                        )
                }


                Button {
                    text: "مسح"

                    font.family: "Cairo"

                    enabled:
                        inventorySearchField.text.length > 0

                    onClicked: {

                        inventorySearchField.text = ""

                        inventoryVM.clearSearch()
                    }
                }
            }
        }


        // =================================================
        // BULK BARCODE PRINT
        // =================================================

        Rectangle {
            Layout.fillWidth: true
            Layout.preferredHeight: Math.max(158, bulkPrintColumn.implicitHeight + 18)     // grows when the filter row wraps (1080 px)

            color: theme.bgSecondary

            radius: theme.radiusSmall

            border.color:
                inventoryPage.selectedItemIds.length > 0
                ? theme.goldDark
                : theme.border

            border.width: 1


            ColumnLayout {
                id: bulkPrintColumn
                anchors.fill: parent

                anchors.leftMargin: 12
                anchors.rightMargin: 12
                anchors.topMargin: 9
                anchors.bottomMargin: 9

                spacing: 7


                // -----------------------------------------
                // KARAT + ITEM TYPE (server-side, combine with the search)
                // -----------------------------------------

                RowLayout {
                    objectName: "inventoryKaratTypeFilters"
                    Layout.fillWidth: true
                    layoutDirection: Qt.RightToLeft
                    spacing: 8

                    Label {
                        text: "العيار"
                        color: theme.textSecondary
                        font.family: "Cairo"
                        font.pixelSize: theme.fontTableHeader
                    }

                    ComboBox {
                        id: inventoryKaratFilter
                        objectName: "inventoryKaratFilter"
                        Layout.preferredWidth: 92
                        Layout.preferredHeight: 34
                        font.family: "Cairo"
                        textRole: "name"
                        model: [{ "id": 0, "name": "الكل" }].concat(
                            masterDataVM.karats.map(function(k) {
                                return { "id": k.id, "name": String(k.karat_value) } }))
                        onActivated: inventoryVM.setFilters(
                            Number(model[currentIndex].id),
                            Number(inventoryItemTypeFilter.model[inventoryItemTypeFilter.currentIndex].id))
                    }

                    Label {
                        text: "الصنف"
                        color: theme.textSecondary
                        font.family: "Cairo"
                        font.pixelSize: theme.fontTableHeader
                    }

                    ComboBox {
                        id: inventoryItemTypeFilter
                        objectName: "inventoryItemTypeFilter"
                        Layout.preferredWidth: 120
                        Layout.preferredHeight: 34
                        font.family: "Cairo"
                        textRole: "name"
                        model: [{ "id": 0, "name": "الكل" }].concat(
                            masterDataVM.itemTypes.map(function(t) {
                                return { "id": t.id, "name": t.name } }))
                        onActivated: inventoryVM.setFilters(
                            Number(inventoryKaratFilter.model[inventoryKaratFilter.currentIndex].id),
                            Number(model[currentIndex].id))
                    }

                    Item { Layout.fillWidth: true }
                }


                // -----------------------------------------
                // DATE + BARCODE FILTERS
                // -----------------------------------------

                // Responsive (Task 06): a right-to-left Flow, not one RowLayout. The old row's minimum width was the sum of its eleven children (1039 px),
                // which stretched the whole filter card past the page at 1280 and 1080. Each label stays with its control; the groups wrap as a unit.
                Flow {
                    id: inventoryDateBarcodeFlow
                    Layout.fillWidth: true
                    layoutDirection: Qt.RightToLeft
                    spacing: 6

                    RowLayout {
                        id: inventoryDateGroup
                        layoutDirection: Qt.RightToLeft
                        spacing: 6

                        Label {
                            text: "تاريخ إدخال القطعة"

                            color: theme.textSecondary

                            font.family: "Cairo"
                            font.pixelSize: theme.fontTableHeader

                            horizontalAlignment:
                                Text.AlignRight
                        }

                        TextField {
                            id: entryDateFilterField

                            Layout.preferredWidth: 120
                            Layout.preferredHeight: 38

                            text:
                                inventoryPage.entryDateFilter

                            placeholderText:
                                "YYYY-MM-DD"

                            font.family: "Cairo"

                            horizontalAlignment:
                                TextInput.AlignRight

                            onEditingFinished: {
                                inventoryPage.entryDateFilter =
                                    text.trim()

                                inventoryPage.clearSelection()
                            }
                        }

                        Button {
                            text: "اليوم"

                            font.family: "Cairo"

                            onClicked: {
                                inventoryPage.entryDateFilter =
                                    inventoryPage.todayText()

                                entryDateFilterField.text =
                                    inventoryPage.entryDateFilter

                                inventoryPage.clearSelection()
                            }
                        }

                        Button {
                            text: "كل التواريخ"

                            font.family: "Cairo"

                            onClicked: {
                                inventoryPage.entryDateFilter = ""
                                entryDateFilterField.text = ""
                                inventoryPage.clearSelection()
                            }
                        }

                    }

                    RowLayout {
                        height: inventoryDateGroup.implicitHeight          // same line height as the button groups, so the label and combo stay centred
                        layoutDirection: Qt.RightToLeft
                        spacing: 6

                        Label {
                            text: "حالة الباركود"

                            color: theme.textSecondary

                            font.family: "Cairo"
                            font.pixelSize: theme.fontTableHeader

                            horizontalAlignment:
                                Text.AlignRight
                        }

                        ComboBox {

                            Layout.preferredWidth: 125
                            Layout.preferredHeight: 38

                            model: [
                                "الكل",
                                "بدون باركود",
                                "بباركود"
                            ]

                            currentIndex:
                                inventoryPage.barcodeFilterMode

                            font.family: "Cairo"

                            onActivated: {
                                inventoryPage.barcodeFilterMode =
                                    currentIndex

                                inventoryPage.clearSelection()
                            }
                        }

                    }

                    RowLayout {
                        height: inventoryDateGroup.implicitHeight
                        layoutDirection: Qt.RightToLeft

                        Label {
                            text:
                                "الظاهر: "
                                + inventoryPage.filteredItems().length
                                + " قطعة"

                            color: theme.textMuted

                            font.family: "Cairo"
                            font.pixelSize: theme.fontCaption

                            horizontalAlignment:
                                Text.AlignRight
                        }

                    }

                    Button {
                        objectName: "inventoryResetFilters"
                        text: "↺ إعادة ضبط"
                        font.family: "Cairo"
                        onClicked: {
                            inventoryKaratFilter.currentIndex = 0
                            inventoryItemTypeFilter.currentIndex = 0
                            inventoryPage.entryDateFilter = ""
                            entryDateFilterField.text = ""
                            inventoryPage.barcodeFilterMode = 0
                            inventorySearchField.text = ""
                            inventoryVM.clearSearch()
                            inventoryVM.setScrapOnly(false)
                            inventoryVM.setFilters(0, 0)
                            inventoryPage.clearSelection()
                        }
                    }

                    Button {
                        objectName: "inventoryScrapOnly"
                        text: "♻ قطع من الكسر"
                        checkable: true
                        checked: inventoryVM.scrapOnly
                        font.family: "Cairo"
                        onClicked: inventoryVM.setScrapOnly(checked)
                    }

                    Button {
                        text: "🧾 سجل الطباعة"

                        font.family: "Cairo"

                        onClicked:
                            barcodePrintHistoryDialog.openForToday()
                    }

                }


                // -----------------------------------------
                // SELECTION ACTIONS
                // -----------------------------------------

                RowLayout {
                    Layout.fillWidth: true

                    layoutDirection:
                        Qt.RightToLeft

                    spacing: 8


                    Button {
                        text: "تحديد الظاهر"

                        font.family: "Cairo"

                        enabled:
                            inventoryPage.filteredItems().length > 0

                        onClicked:
                            inventoryPage.selectAllVisible()
                    }


                    Button {
                        text: "إلغاء التحديد"

                        font.family: "Cairo"

                        enabled:
                            inventoryPage.selectedItemIds.length > 0

                        onClicked:
                            inventoryPage.clearSelection()
                    }

                    Button {
                        objectName: "inventoryRemoveSelectedButton"
                        text: "🗑  حذف المحدد"
                        font.family: "Cairo"
                        font.bold: true
                        // Convenience only: the service re-checks INVENTORY_MANAGE.
                        enabled: inventoryPage.selectedItemIds.length > 0 && !inventoryVM.busy
                        onClicked: inventoryRemoveDialog.begin(inventoryPage.selectedItemIds)
                    }


                    Item {
                        Layout.fillWidth: true
                    }


                    Label {
                        text:
                            "تم تحديد "
                            + inventoryPage.selectedItemIds.length
                            + " قطعة"

                        color:
                            inventoryPage.selectedItemIds.length > 0
                            ? theme.gold
                            : theme.textMuted

                        font.family: "Cairo"
                        font.bold:
                            inventoryPage.selectedItemIds.length > 0

                        horizontalAlignment:
                            Text.AlignRight
                    }


                    Button {
                        objectName: "barcodeReviewPrintButton"
                        text: "🖨  مراجعة وطباعة"

                        font.family: "Cairo"
                        font.bold: true

                        enabled:
                            inventoryPage.selectedItemIds.length > 0
                            && !barcodeVM.busy

                        onClicked:
                            inventoryPage.openBarcodeQueue()
                    }
                }
            }
        }


        // =================================================
        // ERROR
        // =================================================

        Rectangle {
            visible:
                inventoryVM.errorMessage.length > 0

            Layout.fillWidth: true
            Layout.preferredHeight: 48

            radius: theme.radiusSmall

            color: theme.redBackground

            border.color: theme.red
            border.width: 1


            Label {
                anchors.fill: parent
                anchors.margins: 10

                text:
                    inventoryVM.errorMessage

                color: theme.red

                font.family: "Cairo"

                horizontalAlignment:
                    Text.AlignRight

                verticalAlignment:
                    Text.AlignVCenter
            }
        }


        // =================================================
        // LIST PANEL
        // =================================================

        Rectangle {
            Layout.fillWidth: true
            Layout.fillHeight: true

            color: theme.bgSecondary

            radius: theme.radiusSmall

            border.color: theme.border
            border.width: 1


            // ---------------------------------------------
            // EMPTY STATE
            // ---------------------------------------------

            // An exact barcode / item number that is no longer current stock (e.g. SOLD):
            // read-only traceability, never part of the current-stock list or totals.
            Rectangle {
                objectName: "inventoryHistoryCard"
                visible: inventoryVM.hasHistoryPiece
                z: 2                                   // above the (empty) stock list
                anchors.centerIn: parent
                width: Math.min(parent.width - 24, 560)
                height: historyColumn.implicitHeight + 24
                radius: theme.radiusSmall
                color: theme.bgTertiary
                border.color: theme.amber
                border.width: 1

                ColumnLayout {
                    id: historyColumn
                    anchors.left: parent.left
                    anchors.right: parent.right
                    anchors.top: parent.top
                    anchors.margins: 12
                    spacing: 4

                    Label {
                        objectName: "inventoryHistoryTitle"
                        Layout.fillWidth: true
                        text: "القطعة " + (inventoryVM.historyPiece.itemNumber || "")
                              + " — " + (inventoryVM.historyPiece.status || "")
                              + " (ليست ضمن المخزون الحالي)"
                        color: theme.amber
                        font.family: "Cairo"
                        font.bold: true
                        horizontalAlignment: Text.AlignRight
                    }
                    Label {
                        objectName: "inventoryHistoryDetails"
                        Layout.fillWidth: true
                        text: "الباركود: " + (inventoryVM.historyPiece.barcode || "—")
                              + "  •  " + (inventoryVM.historyPiece.itemType || "")
                              + "  •  عيار " + (inventoryVM.historyPiece.karat || "")
                              + "  •  " + (inventoryVM.historyPiece.weight || "") + " جرام"
                              + "  •  المصنع: " + (inventoryVM.historyPiece.factory || "—")
                              + "  •  الفئة: " + (inventoryVM.historyPiece.category || "—")
                        color: theme.textPrimary
                        font.family: "Cairo"
                        wrapMode: Text.WordWrap
                        horizontalAlignment: Text.AlignRight
                    }
                    Label {
                        objectName: "inventoryHistorySale"
                        Layout.fillWidth: true
                        visible: (inventoryVM.historyPiece.invoiceNumber || "").length > 0
                        text: "الفاتورة: " + (inventoryVM.historyPiece.invoiceNumber || "")
                              + "  •  " + (inventoryVM.historyPiece.invoiceDate || "")
                              + "  •  العميل: " + (inventoryVM.historyPiece.customer || "—")
                        color: theme.textSecondary
                        font.family: "Cairo"
                        wrapMode: Text.WordWrap
                        horizontalAlignment: Text.AlignRight
                    }
                    Button {
                        objectName: "inventoryHistoryRestore"
                        Layout.alignment: Qt.AlignRight
                        visible: (inventoryVM.historyPiece.statusCode === "REMOVED" || inventoryVM.historyPiece.statusCode === "SOLD")
                                 && typeof stocktakeAdjustVM !== "undefined" && stocktakeAdjustVM.canAdjust
                        text: "إعادة القطعة للمخزون"
                        font.family: "Cairo"
                        onClicked: inventoryRestoreDialog.begin()
                    }
                    Button {
                        objectName: "inventoryHistoryOpenInvoice"
                        Layout.alignment: Qt.AlignRight
                        visible: (inventoryVM.historyPiece.invoiceId || "").length > 0
                        text: "فتح الفاتورة"
                        font.family: "Cairo"
                        onClicked: {
                            root.currentPage = 1
                            billingWorkspace.currentTab = 1
                            invoiceHistoryVM.openInvoice(inventoryVM.historyPiece.invoiceId)
                        }
                    }
                    Label {
                        visible: (inventoryVM.historyPiece.invoices || []).length > 1
                        Layout.fillWidth: true
                        text: "فواتير أخرى سبق أن بيعت بها القطعة:"
                        color: theme.textSecondary
                        font.family: "Cairo"
                        horizontalAlignment: Text.AlignRight
                    }
                    Repeater {
                        model: (inventoryVM.historyPiece.invoices || []).slice(1)
                        delegate: RowLayout {
                            Layout.fillWidth: true
                            objectName: "inventoryHistoryOtherInvoice"
                            Button {
                                text: "فتح الفاتورة"
                                font.family: "Cairo"
                                onClicked: {
                                    root.currentPage = 1
                                    billingWorkspace.currentTab = 1
                                    invoiceHistoryVM.openInvoice(modelData.invoiceId)
                                }
                            }
                            Label {
                                Layout.fillWidth: true
                                text: "الفاتورة: " + modelData.invoiceNumber + "  •  " + modelData.invoiceDate + "  •  العميل: " + modelData.customer
                                color: theme.textSecondary
                                font.family: "Cairo"
                                wrapMode: Text.WordWrap
                                horizontalAlignment: Text.AlignRight
                            }
                        }
                    }
                }
            }

            ColumnLayout {
                visible:
                    inventoryPage.filteredItems().length === 0
                    && inventoryVM.errorMessage.length === 0
                    && !inventoryVM.hasHistoryPiece

                anchors.centerIn: parent

                spacing: 8


                Label {
                    text: "📦"

                    font.pixelSize: 40

                    Layout.alignment:
                        Qt.AlignHCenter
                }


                Label {
                    text:
                        (
                            inventorySearchField.text.length > 0
                            || inventoryPage.entryDateFilter.length > 0
                            || inventoryPage.barcodeFilterMode !== 0
                            || inventoryVM.karatFilterId > 0
                            || inventoryVM.itemTypeFilterId > 0
                        )
                        ? "لا توجد قطع مطابقة للفلاتر الحالية"
                        : "المخزون فارغ حالياً"

                    color: theme.textMuted

                    font.family: "Cairo"
                    font.pixelSize: theme.fontSection

                    Layout.alignment:
                        Qt.AlignHCenter
                }


                Label {
                    visible:
                        inventorySearchField.text.length === 0
                        && inventoryPage.entryDateFilter.length === 0
                        && inventoryPage.barcodeFilterMode === 0

                    text:
                        "سيتم تسجيل القطع هنا عند بدء إدخال المخزون."

                    color: theme.textDisabled

                    font.family: "Cairo"
                    font.pixelSize: theme.fontTableHeader

                    Layout.alignment:
                        Qt.AlignHCenter
                }
            }


            // ---------------------------------------------
            // ITEMS
            // ---------------------------------------------

            ListView {
                id: inventoryList

                anchors.fill: parent
                anchors.margins: 12

                clip: true
                spacing: 8

                // Owner 2026-10-30: the default wheel scrolling was jumpy. A fixed step (about 3 rows per notch, proportional on a touchpad, no kinetic drift), stops at both ends, and a visible bar.
                boundsBehavior: Flickable.StopAtBounds
                ScrollBar.vertical: ScrollBar { policy: ScrollBar.AsNeeded }
                WheelHandler {
                    objectName: "inventoryListWheel"
                    acceptedDevices: PointerDevice.Mouse | PointerDevice.TouchPad
                    onWheel: function(event) {
                        var step = -event.angleDelta.y * 1.25
                        var maxY = Math.max(0, inventoryList.contentHeight - inventoryList.height)
                        inventoryList.contentY = Math.max(0, Math.min(maxY, inventoryList.contentY + step))
                    }
                }

                model:
                    inventoryPage.filteredItems()


                delegate: Rectangle {
                    id: inventoryRow

                    required property var modelData

                    readonly property bool printable:
                        inventoryPage.hasBarcode(modelData)

                    width:
                        inventoryList.width

                    // One compact line (factory / category elide, the barcode box fits any value).
                    height: 42

                    color:
                        inventoryMouse.containsMouse
                        ? theme.panelHover
                        : theme.bgTertiary

                    radius:
                        theme.radiusSmall

                    border.color:
                        inventoryPage.isSelected(
                            modelData.inventory_item_id
                        )
                        ? theme.gold
                        : theme.border

                    border.width:
                        inventoryPage.isSelected(
                            modelData.inventory_item_id
                        )
                        ? 2
                        : 1


                    RowLayout {
                        anchors.fill: parent

                        anchors.leftMargin: 12
                        anchors.rightMargin: 46

                        layoutDirection: Qt.RightToLeft

                        spacing: 10


                        Label {
                            objectName: "inventoryItemNumber"
                            Layout.preferredWidth: 52

                            text: "#" + modelData.inventory_item_id

                            color: theme.gold

                            font.family: "Cairo"
                            font.pixelSize: theme.fontBodyStrong
                            font.bold: true

                            horizontalAlignment: Text.AlignRight
                        }


                        Label {
                            Layout.preferredWidth: 104

                            text:
                                modelData.item_type_name
                                || "صنف غير محدد"

                            color: theme.textPrimary

                            font.family: "Cairo"
                            font.pixelSize: theme.fontBodyStrong
                            font.bold: true

                            elide: Text.ElideLeft
                            horizontalAlignment: Text.AlignRight
                        }


                        Label {
                            objectName: "inventoryKaratWeight"
                            Layout.preferredWidth: 138

                            text:
                                "عيار "
                                + (modelData.karat_value || "—")
                                + "  •  "
                                + inventoryPage.weightText(
                                    modelData.weight_grams
                                )
                                + " جرام"

                            color: theme.textSecondary

                            font.family: "Cairo"
                            font.pixelSize: theme.fontBody

                            elide: Text.ElideLeft
                            horizontalAlignment: Text.AlignRight
                        }


                        Label {
                            Layout.fillWidth: true

                            text:
                                (modelData.factory_name || "—")
                                + "  •  "
                                + (modelData.category_code || "—")
                                + (
                                    modelData.size !== null
                                    && modelData.size !== undefined
                                    && String(modelData.size).length > 0
                                    ? "  •  مقاس " + modelData.size
                                    : ""
                                )

                            color: theme.textMuted

                            font.family: "Cairo"
                            font.pixelSize: theme.fontTableHeader

                            elide: Text.ElideLeft
                            horizontalAlignment: Text.AlignRight
                        }


                        Rectangle {
                            Layout.preferredWidth: 84
                            Layout.preferredHeight: 24

                            radius: 6

                            color:
                                modelData.stock_classification
                                === "OLD_STOCK"
                                ? "#29241A"
                                : "#16271F"

                            border.color:
                                modelData.stock_classification
                                === "OLD_STOCK"
                                ? theme.amber
                                : theme.green

                            border.width: 1


                            Label {
                                anchors.centerIn: parent

                                text:
                                    modelData.stock_classification
                                    === "OLD_STOCK"
                                    ? "بضاعة قديمة"
                                    : "بضاعة جديدة"

                                color:
                                    modelData.stock_classification
                                    === "OLD_STOCK"
                                    ? theme.amber
                                    : theme.green

                                font.family: "Cairo"
                                font.pixelSize: theme.fontCaption
                                font.bold: true
                            }
                        }


                        Rectangle {
                            objectName: "inventoryBarcodeBox"
                            Layout.preferredWidth: 150
                            Layout.maximumWidth: 150
                            Layout.preferredHeight: 26

                            // A long barcode never spills over its neighbours or the checkbox:
                            // the text fits (down to 9 px), then elides in the middle; the full
                            // value stays stored and is shown on hover.
                            clip: true
                            ToolTip.visible: Boolean(modelData.barcode_value) && barcodeHover.hovered
                            ToolTip.text: modelData.barcode_value || ""
                            HoverHandler { id: barcodeHover }

                            radius: 6

                            color:
                                modelData.barcode_value
                                ? theme.bgSecondary
                                : "#29241A"

                            border.color:
                                modelData.barcode_value
                                ? theme.border
                                : theme.amber

                            border.width: 1


                            Label {
                                visible: !modelData.barcode_value

                                anchors.centerIn: parent

                                text: "⚠ بدون باركود"

                                color: theme.amber

                                font.family: "Cairo"
                                font.pixelSize: theme.fontTableHeader
                                font.bold: true
                            }


                            Label {
                                visible:
                                    Boolean(
                                        modelData.barcode_value
                                    )

                                objectName: "inventoryBarcodeText"
                                anchors.centerIn: parent
                                width: parent.width - 12
                                horizontalAlignment: Text.AlignHCenter

                                text:
                                    modelData.barcode_value
                                    || ""

                                color:
                                    theme.textPrimary

                                font.family: "Cairo"
                                font.pixelSize: theme.fontBody
                                fontSizeMode: Text.HorizontalFit
                                minimumPixelSize: 9
                                elide: Text.ElideMiddle
                            }
                        }


                        Label {
                            objectName: "inventoryStatusText"
                            Layout.preferredWidth: 78

                            text:
                                inventoryPage.statusText(
                                    modelData.inventory_status
                                )

                            color:
                                modelData.inventory_status === "IN_STOCK"
                                ? theme.green
                                : theme.amber

                            font.family: "Cairo"
                            font.pixelSize: theme.fontTableHeader

                            horizontalAlignment: Text.AlignRight
                        }
                    }


                    MouseArea {
                        id: inventoryMouse

                        anchors.fill: parent

                        hoverEnabled: true

                        cursorShape:
                            Qt.PointingHandCursor

                        onClicked: {
                            root.selectedInventoryItem = modelData
                            inventoryItemDetailsDialog.open()
                        }
                    }


                    CheckBox {
                        id: inventorySelectBox
                        objectName: "inventorySelectBox"

                        // بدون باركود: no checkbox at all (nothing to print, no label consumed).
                        visible: inventoryRow.printable
                        enabled: inventoryRow.printable

                        z: 5

                        anchors.right:
                            parent.right

                        anchors.rightMargin: 14

                        anchors.verticalCenter:
                            parent.verticalCenter

                        checked:
                            inventoryPage.isSelected(
                                modelData.inventory_item_id
                            )

                        onToggled:
                            inventoryPage.setSelected(
                                modelData.inventory_item_id,
                                checked
                            )

                        ToolTip.visible:
                            hovered

                        ToolTip.text:
                            checked
                            ? "إلغاء تحديد القطعة"
                            : "تحديد للطباعة"
                    }
                }
            }
        }
    }
}
