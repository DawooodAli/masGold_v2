import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// Billing V2 (canonical invoices) — point-of-sale page in the masGold prototype
// layout: thin header strip (salesperson, customer), sale and old-gold entry rows
// above their side-by-side tables with per-karat gram totals, and the money strip
// at the bottom in three lines: prices+total, payment legs, customer account.
// Every amount shown comes from invoiceVM (recalculated by InvoiceService);
// this page only forwards employee input. Gold prices are shown in the
// MainWindow top bar, not here.
Item {
    id: invoicePage
    objectName: "invoicePage"

    property string pageTitle: ""
    property bool activated: false
    readonly property bool overlayOpen: searchPanel.visible || manualPanel.visible || stockPanel.visible
                                        || approvalPopup.opened
    readonly property bool keysActive: visible && !confirmDialog.opened && !overlayOpen
    readonly property bool compact: width < 900
    // Visual pass: the sale table columns share the width by weight, but never get narrower than their header word / typical value
    // (item, barcode, karat, weight, factory, size, notes), so no header or value is cut at 1080x680. Header band and rows use the same list.
    readonly property var saleColumnMin: [44, 52, 28, 52, 50, 54, 60]

    Theme { id: theme }

    onVisibleChanged: {
        if (visible && !activated) {
            activated = true
            invoiceVM.activate()
        } else if (visible) {
            invoiceVM.refreshReference()       // payment methods / accounts activated meanwhile
        }
        if (visible)
            focusBarcode()
    }

    // BUG-BILL-08: the ONE draft reset (فاتورة جديدة, تصفير الفاتورة, after a save) rebinds every
    // money field, so a value typed in the previous draft can never survive or be sent again.
    Connections {
        target: invoiceVM
        function onDraftReset() {
            accountField.text = Qt.binding(function() { return invoiceVM.accountAmount })
            settlementReason.text = Qt.binding(function() { return invoiceVM.settlementReason })
            invoicePage.clearCustomerFields()
            oldGoldWeight.text = ""
        }
    }
    Component.onCompleted: {
        if (visible && !activated) {
            activated = true
            invoiceVM.activate()
        }
    }

    // ---------------- overlays: F3 search, F5 manual, F7 from old-gold stock
    function closeOverlays() {
        searchPanel.visible = false
        manualPanel.visible = false
        stockPanel.visible = false
        searchDebounce.stop()
    }
    function openItemSearch() {
        if (!visible || confirmDialog.opened)
            return
        closeOverlays()
        searchPanel.visible = true
        searchText.forceActiveFocus()
        searchText.selectAll()
        invoiceVM.resetSearch()
        searchWeight.text = ""
        searchSize.text = ""
        runItemSearch()
    }
    function closeItemSearch() {
        searchPanel.visible = false
        searchDebounce.stop()
        invoiceVM.clearItemSearch()
        focusBarcode()
    }
    function runItemSearch() {
        searchDebounce.stop()
        searchPanel.chosenIndex = -1
        invoiceVM.searchStock(searchText.text, searchWeight.text, searchTolerance.text, searchSize.text)
    }
    function resetItemSearch() {
        searchText.text = ""
        searchWeight.text = ""
        searchSize.text = ""
        searchTolerance.text = "0.05"
        invoiceVM.resetSearch()
        runItemSearch()
        searchText.forceActiveFocus()
    }
    // Explicit choice only: the employee picked this row and confirmed it.
    function confirmSearchedItem() {
        var rows = invoiceVM.searchResults
        var row = searchPanel.chosenIndex
        if (row < 0 || row >= rows.length)
            return
        if (invoiceVM.addSearchedItem(rows[row].inventoryItemId))
            closeItemSearch()
    }
    function openManual() {
        if (!visible || confirmDialog.opened)
            return
        closeOverlays()
        manualPanel.reset()
        manualPanel.visible = true
        manualType.forceActiveFocus()
    }
    function openStockSale() {
        if (!visible || confirmDialog.opened)
            return
        closeOverlays()
        stockPanel.reset()
        stockPanel.rafayea = false
        stockPanel.visible = true
        stockType.forceActiveFocus()                    // the first field; الوصف comes last
    }
    // رفايع: the same panel in its weight-only mode (no type / factory / size; the typed kind is mandatory and the grams leave the clasp stock).
    function openRafayea() {
        if (!visible || confirmDialog.opened)
            return
        closeOverlays()
        stockPanel.reset()
        stockPanel.rafayea = true
        stockPanel.visible = true
        stockDescription.forceActiveFocus()
    }

    function focusLastLegMethod() {
        const combo = invoicePage.findVisual(invoicePage, "legMethod_" + (invoiceVM.paymentLegsModel.rowCount() - 1))
        if (combo)
            combo.forceActiveFocus()
    }
    function focusPayment() {
        const field = invoicePage.findVisual(invoicePage, "legAmount_0")
        if (field)
            field.forceActiveFocus()
    }
    function findVisual(node, name) {
        if (node.objectName === name)
            return node
        for (let i = 0; i < node.children.length; ++i) {
            const found = findVisual(node.children[i], name)
            if (found)
                return found
        }
        return null
    }
    function focusBarcode() {
        barcodeField.forceActiveFocus()
        barcodeField.selectAll()
    }
    // Prototype flow: scan + Enter adds and refocuses; Enter on an empty field
    // moves on to the real money.
    function barcodeEnter() {
        if (barcodeField.text.length === 0) {
            if (invoiceVM.saleCount > 0 || invoiceVM.oldGoldCount > 0)
                invoicePage.focusPayment()
            return
        }
        addBarcode()
    }
    function addBarcode() {
        invoiceVM.addBarcode(barcodeField.text)
        barcodeField.text = ""
        focusBarcode()
    }
    function addOldGold() {
        if (invoiceVM.oldGoldKaratId < 0 || oldGoldWeight.text.length === 0)
            return
        if (invoiceVM.scrapKind !== "")
            invoiceVM.setScrapCashback(cashbackField.text)
        invoiceVM.addOldGold(invoiceVM.oldGoldKaratId, oldGoldWeight.text)
        oldGoldWeight.text = ""
        oldGoldWeight.forceActiveFocus()
    }
    function chooseKarat(karat) {
        var rows = invoiceVM.priceRows
        for (var i = 0; i < rows.length; ++i)
            if (rows[i].karat === karat)
                invoiceVM.setOldGoldKarat(rows[i].karatId)
        oldGoldWeight.forceActiveFocus()
    }
    // One confirmation panel; stale-price / Dead Cash acknowledgements are ticks inside it.
    function commitMoneyFields() {
        for (let i = 0; i < 3; ++i) {
            const leg = invoicePage.findVisual(invoicePage, "legAmount_" + i)
            if (leg)
                leg.commit()
        }
        accountField.commit()
    }
    function startFinalize() {
        // A discount or an amount still being typed is committed first (a rejected value is never saved).
        discountField.commit()
        commitMoneyFields()
        if (!invoiceVM.canFinalize) {
            // No anonymous invoice: take the employee straight to the missing customer name.
            if (invoiceVM.customerMissing)
                customerName.forceActiveFocus()
            return
        }
        staleCheck.checked = false
        deadCashCheck.checked = false
        saleTotalCheck.checked = false             // only when the customer asks, never remembered
        confirmDialog.open()
    }
    function removeRow(list, row) {
        if (row < 0 || row >= list.count)
            return
        if (list === saleList)
            invoiceVM.removeSaleLine(row)
        else
            invoiceVM.removeOldGoldLine(row)
        list.currentIndex = Math.min(row, list.count - 1)
    }
    function selectRow(list, row) {
        list.currentIndex = row
        list.forceActiveFocus()
    }
    function clearCustomerFields() {
        customerName.text = ""
        customerMobile.text = ""
        customerPlace.text = ""
        suggestionsPopup.close()
    }
    function startNewInvoice() {
        invoiceVM.newInvoice()
        clearCustomerFields()
        barcodeField.text = ""
        oldGoldWeight.text = ""
        closeOverlays()
        focusBarcode()
    }
    function typedCustomer() {
        // Typed details describe a new customer until an existing one is chosen.
        invoiceVM.setNewCustomer(customerName.text, customerMobile.text, customerPlace.text)
    }
    function choosePlace(row) {
        // A place picked from the list: the box holds exactly that spelling, the list closes and the cashier moves on to the barcode.
        var rows = invoiceVM.placeSuggestions
        if (row < 0 || row >= rows.length)
            return
        customerPlace.text = rows[row].place
        invoicePage.typedCustomer()
        placeSuggestionsPopup.close()
        invoiceVM.searchPlaces("")
        focusBarcode()
    }
    function chooseSuggestion(row) {
        var rows = invoiceVM.customerSuggestions
        if (row < 0 || row >= rows.length)
            return
        customerName.text = rows[row].name
        customerMobile.text = rows[row].mobile
        customerPlace.text = rows[row].place
        invoiceVM.chooseCustomer(rows[row].customerId)
        suggestionsPopup.close()
        focusBarcode()
    }

    Menu {
        id: rowMenu
        objectName: "rowMenu"
        property var list: null
        property int row: -1
        MenuItem {
            objectName: "rowMenuDelete"
            text: "حذف"
            font.family: "Cairo"
            onTriggered: invoicePage.removeRow(rowMenu.list, rowMenu.row)
        }
    }

    Connections {
        target: invoiceVM
        function onFinalized(invoiceNumber) {
            invoicePage.clearCustomerFields()
            oldGoldWeight.text = ""
            // Sold items, old gold and reviews change other pages.
            if (typeof inventoryVM !== "undefined" && inventoryVM)
                inventoryVM.refresh()
            if (typeof oldGoldConversionVM !== "undefined" && oldGoldConversionVM)
                oldGoldConversionVM.refreshBalances()
            if (typeof reviewsVM !== "undefined" && reviewsVM)
                reviewsVM.refresh()
            invoicePage.focusBarcode()
        }
    }

    // ---------------------------------------------------- keyboard (locked map)
    // F2 فاتورة جديدة • F3 بحث عن قطعة • F4 العميل • F5 إدخال يدوي • F6 الكسر • F7 بيع من الكسر
    // F8 المبلغ بالكامل (كسر فقط) • F9 / Ctrl+S حفظ • Ctrl+M المبلغ • Alt+1/2/3 العيار • Esc إغلاق
    Shortcut { sequence: "F2"; enabled: invoicePage.keysActive; onActivated: invoicePage.startNewInvoice() }
    Shortcut { sequence: "F3"; enabled: invoicePage.visible && !confirmDialog.opened; onActivated: invoicePage.openItemSearch() }
    Shortcut { sequence: "F5"; enabled: invoicePage.visible && !confirmDialog.opened; onActivated: invoicePage.openManual() }
    Shortcut { sequence: "F7"; enabled: invoicePage.visible && !confirmDialog.opened; onActivated: invoicePage.openStockSale() }
    Shortcut {
        sequence: "Esc"
        enabled: invoicePage.visible && (searchPanel.visible || manualPanel.visible || stockPanel.visible)
        onActivated: { invoicePage.closeOverlays(); invoiceVM.clearItemSearch(); invoicePage.focusBarcode() }
    }
    Shortcut { sequence: "F4"; enabled: invoicePage.keysActive; onActivated: customerName.forceActiveFocus() }
    Shortcut { sequence: "F6"; enabled: invoicePage.keysActive; onActivated: oldGoldWeight.forceActiveFocus() }
    Shortcut { sequence: "Ctrl+M"; enabled: invoicePage.keysActive; onActivated: invoicePage.focusPayment() }
    // F8: the full amount, only when one exists (old gold only); inactive otherwise (Ctrl+M reaches the amount).
    Shortcut { sequence: "F8"; enabled: invoicePage.keysActive && invoiceVM.fullAmountAvailable; onActivated: { invoiceVM.payFullAmount(); invoicePage.focusPayment() } }
    Shortcut { sequences: ["F9", "Ctrl+S"]; enabled: invoicePage.keysActive; onActivated: invoicePage.startFinalize() }
    Shortcut { sequence: "Alt+1"; enabled: invoicePage.keysActive; onActivated: invoicePage.chooseKarat("18") }
    Shortcut { sequence: "Alt+2"; enabled: invoicePage.keysActive; onActivated: invoicePage.chooseKarat("21") }
    Shortcut { sequence: "Alt+3"; enabled: invoicePage.keysActive; onActivated: invoicePage.chooseKarat("24") }

    Rectangle {
        anchors.fill: parent
        color: theme.bgPrimary
    }

    // ---------------------------------------------------- components
    component Strip: Rectangle {
        id: strip
        property color accent: theme.border
        color: theme.bgSecondary
        radius: theme.radiusMedium        // visual pass: 10 (was 4), the same corner language as the cards of the other pages
    }

    component FieldLabel: Label {
        color: theme.textMuted
        font.family: "Cairo"
        font.pixelSize: theme.fontBody
        horizontalAlignment: Text.AlignRight
    }

    component Value: Label {
        color: theme.textPrimary
        font.family: "Cairo"
        font.pixelSize: theme.fontSection
        font.bold: true
    }

    component AmountField: TextField {
        Layout.preferredHeight: 30
        topPadding: 3
        bottomPadding: 3
        color: theme.textPrimary
        placeholderTextColor: theme.textDisabled
        font.family: "Cairo"
        font.pixelSize: theme.fontBodyStrong
        horizontalAlignment: TextInput.AlignRight
        inputMethodHints: Qt.ImhFormattedNumbersOnly
        selectByMouse: true
        // The value when this edit began: a refused final value goes back to it (never a typed prefix).
        property string editStart: ""
        onActiveFocusChanged: if (activeFocus) { editStart = text; selectAll() }
    }

    component TextInputField: TextField {
        Layout.preferredHeight: 30
        topPadding: 3
        bottomPadding: 3
        color: theme.textPrimary
        placeholderTextColor: theme.textDisabled
        font.family: "Cairo"
        font.pixelSize: theme.fontBodyStrong
        horizontalAlignment: TextInput.AlignRight
        selectByMouse: true
    }

    component PrimaryButton: Button {
        id: primary
        font.family: "Cairo"
        font.bold: true
        contentItem: Label {
            text: primary.text
            font: primary.font
            color: primary.enabled ? theme.bgPrimary : theme.textDisabled
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        background: Rectangle {
            implicitHeight: 34
            radius: theme.radiusSmall
            color: !primary.enabled ? theme.bgTertiary : primary.down ? theme.goldDark : theme.gold
            border.color: primary.enabled ? theme.goldBright : theme.border
            border.width: 1
        }
    }

    component SmallButton: Button {
        id: small
        property bool checkedLook: false
        property color checkedColor: theme.gold
        font.family: "Cairo"
        font.pixelSize: theme.fontBody
        focusPolicy: Qt.TabFocus
        leftPadding: 8
        rightPadding: 8
        contentItem: Label {
            text: small.text
            font: small.font
            color: small.checkedLook ? theme.bgPrimary : small.enabled ? theme.textPrimary : theme.textDisabled
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
            elide: Text.ElideRight
        }
        background: Rectangle {
            implicitHeight: 30
            implicitWidth: 44
            radius: theme.radiusSmall
            color: small.checkedLook ? small.checkedColor : small.down ? theme.panelHover : theme.bgTertiary
            border.color: small.checkedLook ? small.checkedColor : small.enabled ? theme.goldDark : theme.border
            border.width: 1
        }
    }

    component RemoveButton: ToolButton {
        id: removeButton
        text: "حذف"
        font.family: "Cairo"
        font.pixelSize: theme.fontTableHeader
        implicitHeight: 24
        focusPolicy: Qt.NoFocus
        contentItem: Label {
            text: removeButton.text
            font: removeButton.font
            color: theme.red
            horizontalAlignment: Text.AlignHCenter
            verticalAlignment: Text.AlignVCenter
        }
    }

    component Cell: Label {
        Layout.fillWidth: true
        Layout.preferredWidth: 1
        color: theme.textPrimary
        font.family: "Cairo"
        font.pixelSize: theme.fontSection
        horizontalAlignment: Text.AlignRight
        verticalAlignment: Text.AlignVCenter
        elide: Text.ElideLeft
    }

    component HeadCell: Cell {
        // A distinct gold header band so the two tables read at a glance.
        color: theme.gold
        font.pixelSize: theme.fontSection
        font.bold: true
        background: Rectangle {
            color: theme.bgTertiary
            radius: theme.radiusSmall
        }
    }

    component KaratChip: SmallButton {
        property bool selected: false
        Layout.preferredWidth: 36
        focusPolicy: Qt.NoFocus
        checkedLook: selected
        checkedColor: theme.priceBuy
        font.bold: selected
    }

    component ChoiceCombo: ComboBox {
        id: combo
        property string placeholder: ""
        Layout.preferredHeight: 30
        font.family: "Cairo"
        font.pixelSize: theme.fontBody
        textRole: "name"
        valueRole: "id"
        displayText: currentIndex < 0 ? placeholder : currentText
    }

    // مباع / مشترى grams per karat: always visible, dim at zero, strong when used.
    component WeightStrip: RowLayout {
        id: weights
        property string title: ""
        property var totals: ({})
        property color accent: theme.textPrimary
        layoutDirection: Qt.RightToLeft
        spacing: 6
        Repeater {
            model: ["18", "21", "22", "24"]
            Rectangle {
                readonly property string value: weights.totals[modelData] || "—"
                Layout.fillWidth: true
                Layout.preferredHeight: 24
                radius: 3
                color: value === "—" ? "transparent" : theme.bgTertiary
                border.color: value === "—" ? theme.border : weights.accent
                Label {
                    objectName: weights.objectName + "_" + modelData
                    anchors.centerIn: parent
                    width: parent.width - 6                      // a long figure shrinks to fit its box instead of spilling out of it
                    horizontalAlignment: Text.AlignHCenter
                    fontSizeMode: Text.HorizontalFit
                    minimumPixelSize: 8
                    text: weights.title + " " + modelData + "K: " + parent.value + (parent.value === "—" ? "" : " جرام")
                    color: parent.value === "—" ? theme.textDisabled : weights.accent
                    font.family: "Cairo"
                    font.pixelSize: theme.fontBody
                    font.bold: parent.value !== "—"
                }
            }
        }
    }

    // A floating panel over the sales table (the invoice layout underneath never moves).
    component Overlay: Rectangle {
        visible: false
        z: 20
        color: theme.bgPrimary
        radius: 6
        border.color: theme.gold
        border.width: 1
    }

    // ---------------------------------------------------- page
    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 8
        spacing: 6

        // ---------------- header strip: salesperson • customer (name / phone / area) • account
        Strip {
            objectName: "invoiceHeaderStrip"
            Layout.fillWidth: true
            Layout.preferredHeight: 44
            accent: theme.blue

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 8
                anchors.rightMargin: 12
                layoutDirection: Qt.RightToLeft
                spacing: 6

                FieldLabel { text: "البائع" }
                ComboBox {
                    id: salespersonCombo
                    objectName: "invoiceSalesperson"
                    Layout.preferredWidth: invoicePage.compact ? 104 : 140
                    Layout.preferredHeight: 32
                    font.family: "Cairo"
                    font.pixelSize: theme.fontBody
                    model: invoiceVM.salespeople
                    textRole: "name"
                    valueRole: "employeeId"
                    displayText: currentIndex < 0 ? "اختر البائع" : currentText
                    currentIndex: {
                        var rows = invoiceVM.salespeople
                        for (var i = 0; i < rows.length; ++i)
                            if (rows[i].employeeId === invoiceVM.salespersonId)
                                return i
                        return -1
                    }
                    onActivated: function(index) {
                        invoiceVM.setSalesperson(invoiceVM.salespeople[index].employeeId)
                    }
                }

                FieldLabel { text: "العميل F4" }
                TextInputField {
                    id: customerName
                    objectName: "customerNameField"
                    Layout.fillWidth: true
                    Layout.maximumWidth: 200
                    Layout.minimumWidth: 110
                    placeholderText: text.length > 0 ? "" : "الاسم أو التليفون"
                    onTextEdited: {
                        customerDebounce.target = customerName
                        customerDebounce.restart()
                        invoicePage.typedCustomer()
                    }
                    Keys.onDownPressed: if (suggestionsPopup.opened) suggestionList.forceActiveFocus()
                    onAccepted: suggestionsPopup.opened && invoiceVM.customerSuggestions.length > 0
                                ? invoicePage.chooseSuggestion(0) : invoicePage.focusBarcode()
                }
                TextInputField {
                    id: customerMobile
                    objectName: "customerMobileField"
                    Layout.preferredWidth: invoicePage.compact ? 112 : 124
                    placeholderText: text.length > 0 ? "" : "التليفون"
                    inputMethodHints: Qt.ImhDialableCharactersOnly
                    onTextEdited: {
                        customerDebounce.target = customerMobile
                        customerDebounce.restart()
                        invoicePage.typedCustomer()
                    }
                    onAccepted: invoicePage.focusBarcode()
                }
                TextInputField {
                    id: customerPlace
                    objectName: "customerPlaceField"
                    Layout.preferredWidth: invoicePage.compact ? 84 : 100
                    placeholderText: text.length > 0 ? "" : "المنطقة"
                    onTextEdited: {
                        invoicePage.typedCustomer()
                        placeDebounce.restart()
                    }
                    Keys.onDownPressed: if (placeSuggestionsPopup.opened) placeSuggestionList.forceActiveFocus()
                    Keys.onEscapePressed: function(event) {
                        // The list does not own the keyboard, so Escape is handled here; with no list open Escape keeps its other meanings.
                        event.accepted = placeSuggestionsPopup.opened
                        placeSuggestionsPopup.close()
                    }
                    // Plain Enter keeps what was typed (a new village is allowed); only the list picks a suggestion.
                    onAccepted: {
                        placeSuggestionsPopup.close()
                        invoicePage.focusBarcode()
                    }
                    onActiveFocusChanged: Qt.callLater(function() {
                        if (!customerPlace.activeFocus && !placeSuggestionList.activeFocus)
                            placeSuggestionsPopup.close()
                    })
                }
                Timer {
                    id: placeDebounce
                    interval: 250
                    onTriggered: {
                        placeSuggestionsPopup.wanted = true
                        invoiceVM.searchPlaces(customerPlace.text)
                    }
                }
                Timer {
                    id: customerDebounce
                    property var target: null
                    interval: 250
                    onTriggered: {
                        // Suggestions arrive from a background search; the popup opens when they do.
                        suggestionsPopup.anchorField = target
                        invoiceVM.searchCustomers(target ? target.text : "")
                    }
                }
                ColumnLayout {
                    spacing: 0
                    visible: invoiceVM.customerInfo.state !== "NONE"
                    Label {
                        objectName: "customerAccount"
                        text: invoiceVM.customerInfo.accountText
                        color: invoiceVM.customerInfo.state === "NEW" ? theme.blue : theme.textPrimary
                        font.family: "Cairo"
                        font.pixelSize: invoiceVM.customerInfo.state === "NEW" ? theme.fontTableHeader : theme.fontBodyStrong
                        font.bold: true
                    }
                    Label {
                        visible: text.length > 0
                        text: invoiceVM.customerInfo.code || (invoiceVM.customerInfo.sameMobile
                              ? "يوجد عميل بنفس الرقم: " + invoiceVM.customerInfo.sameMobile : "")
                        color: invoiceVM.customerInfo.sameMobile ? theme.statusWarning : theme.textMuted
                        font.family: "Cairo"
                        font.pixelSize: theme.fontCaption
                    }
                }
                Rectangle {
                    objectName: "customerWarningBanner"
                    visible: (invoiceVM.customerInfo.warnings || []).length > 0
                    Layout.preferredHeight: 22
                    Layout.preferredWidth: manualWarningText.implicitWidth + 10
                    color: "transparent"
                    radius: 4
                    border.color: theme.statusWarning
                    Label {
                        id: manualWarningText
                        anchors.centerIn: parent
                        text: "⚠️ " + (invoiceVM.customerInfo.warnings || []).join(" • ")
                        color: theme.statusWarning
                        font.family: "Cairo"
                        font.pixelSize: theme.fontCaption
                        font.bold: true
                    }
                }
                Rectangle {
                    objectName: "deadCashBanner"
                    visible: invoiceVM.customerInfo.deadCash === true
                    Layout.preferredHeight: 22
                    Layout.preferredWidth: deadCashText.implicitWidth + 10
                    // A caution, never a sales block (red stays reserved for errors).
                    color: "transparent"
                    radius: 4
                    border.color: theme.statusWarning
                    Label {
                        id: deadCashText
                        anchors.centerIn: parent
                        text: "⚠️ تنبيه: سبق شطب رصيد لهذا العميل."
                        color: theme.statusWarning
                        font.family: "Cairo"
                        font.pixelSize: theme.fontCaption
                        font.bold: true
                    }
                }
                SmallButton {
                    objectName: "customerClear"
                    visible: invoiceVM.customerInfo.state !== "NONE" || customerName.text.length > 0
                    text: "مسح"
                    onClicked: { invoicePage.clearCustomerFields(); invoiceVM.clearCustomer() }
                }
                Item { Layout.fillWidth: true }
                Label {
                    objectName: "invoicePriceStatus"
                    visible: text.length > 0
                    text: invoiceVM.priceStale ? invoiceVM.priceStatusText : ""
                    color: theme.statusWarning
                    font.family: "Cairo"
                    font.pixelSize: theme.fontTableHeader
                    font.bold: true
                }
            }
        }

        Label {
            objectName: "invoiceProblems"
            Layout.fillWidth: true
            // Owner decision (2026-10-28): the top copy is hidden — the same warnings flash once
            // in the card's problems line (stripProblems); the text stays for the tests that read it.
            visible: false
            text: invoiceVM.blockingProblems.length > 0 ? invoiceVM.blockingProblems.join(" • ")
                                                        : invoiceVM.previewError
            color: theme.statusWarning
            font.family: "Cairo"
            font.pixelSize: theme.fontBody
            horizontalAlignment: Text.AlignRight
            elide: Text.ElideLeft
        }


        // ---------------- one-line messages (only when present)
        Rectangle {
            objectName: "invoiceSuccessBanner"
            Layout.fillWidth: true
            Layout.preferredHeight: 26
            visible: invoiceVM.hasSuccess
            color: theme.bgSecondary
            radius: 4
            border.color: theme.green
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 6
                anchors.rightMargin: 10
                layoutDirection: Qt.RightToLeft
                spacing: 12
                Label {
                    objectName: "successInvoiceNumber"
                    text: "تم حفظ الفاتورة رقم " + (invoiceVM.success.invoiceNumber || "")
                    color: theme.green
                    font.family: "Cairo"
                    font.pixelSize: theme.fontBodyStrong
                    font.bold: true
                }
                Label {
                    Layout.fillWidth: true
                    text: [invoiceVM.success.netText || "", invoiceVM.success.residualText || "",
                           invoiceVM.success.notes || ""].filter(function(v) { return v.length > 0 }).join(" • ")
                    color: theme.textSecondary
                    font.family: "Cairo"
                    font.pixelSize: theme.fontBody
                    horizontalAlignment: Text.AlignRight
                    elide: Text.ElideLeft
                }
                RemoveButton {
                    objectName: "successDismiss"
                    text: "إغلاق"
                    onClicked: invoiceVM.dismissSuccess()
                }
            }
        }

        // Printing is a separate, non-blocking step after the save above: a failure here
        // never means the invoice itself failed — إعادة المحاولة sends it again, any time.
        Rectangle {
            objectName: "printStatusBanner"
            Layout.fillWidth: true
            Layout.preferredHeight: 26
            visible: invoiceVM.hasSuccess && (invoiceVM.printBusy || invoiceVM.printFailed || invoiceVM.printSucceeded)
            color: theme.bgSecondary
            radius: 4
            border.color: invoiceVM.printFailed ? theme.statusWarning : theme.green
            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 6
                anchors.rightMargin: 10
                layoutDirection: Qt.RightToLeft
                spacing: 12
                BusyIndicator {
                    objectName: "printBusyIndicator"
                    visible: invoiceVM.printBusy
                    running: visible
                    Layout.preferredWidth: 20
                    Layout.preferredHeight: 20
                }
                Label {
                    objectName: "printStatusText"
                    Layout.fillWidth: true
                    text: invoiceVM.printStatusText
                    color: invoiceVM.printFailed ? theme.statusWarning : theme.textSecondary
                    font.family: "Cairo"
                    font.pixelSize: theme.fontBody
                    horizontalAlignment: Text.AlignRight
                    elide: Text.ElideLeft
                }
                SmallButton {
                    objectName: "printRetry"
                    visible: invoiceVM.printFailed && !invoiceVM.printBusy
                    // Fits the one-line banner (Material insets would otherwise overflow it).
                    Layout.preferredHeight: 22
                    topInset: 0
                    bottomInset: 0
                    topPadding: 0
                    bottomPadding: 0
                    font.pixelSize: theme.fontTableHeader
                    text: "إعادة المحاولة"
                    onClicked: invoiceVM.retryPrint()
                }
                RemoveButton {
                    objectName: "printDismiss"
                    visible: !invoiceVM.printBusy
                    text: "إغلاق"
                    onClicked: invoiceVM.dismissPrintResult()
                }
            }
        }

        Rectangle {
            objectName: "invoiceErrorBanner"
            Layout.fillWidth: true
            Layout.preferredHeight: 26
            visible: invoiceVM.errorMessage.length > 0
            color: theme.redBackground
            radius: 4
            border.color: theme.red
            RowLayout {
                anchors.fill: parent
                anchors.margins: 2
                anchors.rightMargin: 10
                layoutDirection: Qt.RightToLeft
                Label {
                    objectName: "invoiceErrorText"
                    Layout.fillWidth: true
                    text: invoiceVM.errorMessage
                    color: theme.red
                    font.family: "Cairo"
                    font.pixelSize: theme.fontBody
                    horizontalAlignment: Text.AlignRight
                    elide: Text.ElideLeft
                }
                SmallButton {
                    objectName: "barcodeNotFoundSearch"
                    visible: invoiceVM.barcodeNotFound
                    Layout.preferredHeight: 22
                    text: "بحث عن قطعة F3"
                    onClicked: { invoiceVM.clearError(); invoicePage.openItemSearch() }
                }
                SmallButton {
                    objectName: "barcodeNotFoundManual"
                    visible: invoiceVM.barcodeNotFound
                    Layout.preferredHeight: 22
                    text: "إدخال يدوي F5"
                    onClicked: { invoiceVM.clearError(); invoicePage.openManual() }
                }
                RemoveButton {
                    text: "إغلاق"
                    onClicked: invoiceVM.clearError()
                }
            }
        }

        // ---------------- body: sales (right) and old gold (left), side by side
        RowLayout {
            id: middleRow
            Layout.fillWidth: true
            Layout.fillHeight: true
            layoutDirection: Qt.RightToLeft
            spacing: 6

            // ======== sales
            Item {
                id: salePane
                objectName: "salePanel"
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredWidth: 3

                ColumnLayout {
                    anchors.fill: parent
                    spacing: 4

                    Strip {
                        id: saleEntry
                        Layout.fillWidth: true
                        Layout.preferredHeight: 46
                        accent: theme.priceSell

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 6
                            anchors.rightMargin: 10
                            layoutDirection: Qt.RightToLeft
                            spacing: 4
                            Label {
                                visible: !invoicePage.compact          // the field's own placeholder says «الباركود ثم Enter»: the strip is full when the page is compact
                                text: "الباركود"
                                color: theme.priceSell
                                font.family: "Cairo"
                                font.pixelSize: theme.fontBodyStrong
                                font.bold: true
                            }
                            BarcodeField {
                                id: barcodeField
                                objectName: "invoiceBarcodeField"
                                Layout.fillWidth: true
                                Layout.maximumWidth: 320
                                Layout.minimumWidth: invoicePage.compact ? 110 : 160
                                Layout.preferredHeight: 40
                                topPadding: 5
                                bottomPadding: 5
                                placeholderText: activeFocus || text.length > 0 ? "" : "الباركود ثم Enter"
                                color: theme.textPrimary
                                placeholderTextColor: theme.textMuted
                                font.family: "Cairo"
                                font.pixelSize: theme.fontSection
                                horizontalAlignment: TextInput.AlignRight
                                selectByMouse: true
                                onAccepted: invoicePage.barcodeEnter()
                                // A clearly visible input: dark field, gold rim, brighter on focus.
                                background: Rectangle {
                                    radius: theme.radiusSmall
                                    color: barcodeField.activeFocus ? theme.bgSecondary : theme.bgPrimary
                                    border.color: theme.gold
                                    border.width: barcodeField.activeFocus ? 2 : 1
                                }
                            }
                            SmallButton {
                                objectName: "invoiceAddBarcode"
                                Layout.minimumWidth: implicitWidth
                                text: "إضافة"
                                enabled: barcodeField.text.length > 0
                                onClicked: invoicePage.addBarcode()
                            }
                            SmallButton {
                                objectName: "openItemSearch"
                                Layout.minimumWidth: implicitWidth
                                text: "بحث F3"
                                onClicked: invoicePage.openItemSearch()
                            }
                            SmallButton {
                                objectName: "openManualEntry"
                                Layout.minimumWidth: implicitWidth
                                text: "يدوي F5"
                                onClicked: invoicePage.openManual()
                            }
                            SmallButton {
                                objectName: "openStockSale"
                                Layout.minimumWidth: implicitWidth
                                text: "من الكسر F7"
                                onClicked: invoicePage.openStockSale()
                            }
                            SmallButton {
                                objectName: "openRafayea"
                                Layout.minimumWidth: implicitWidth
                                text: "رفايع"
                                onClicked: invoicePage.openRafayea()
                            }
                            Item { Layout.fillWidth: true }
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        color: theme.bgSecondary
                        radius: theme.radiusMedium

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 4
                            anchors.topMargin: 6
                            spacing: 2

                            RowLayout {
                                Layout.fillWidth: true
                                Layout.rightMargin: 6
                                Layout.leftMargin: 34
                                layoutDirection: Qt.RightToLeft
                                spacing: 6
                                // No per-line total for the employee (the saved lines keep every value).
                                HeadCell { text: "الصنف"; Layout.preferredWidth: 5; Layout.minimumWidth: invoicePage.saleColumnMin[0] }
                                HeadCell { text: "الباركود"; Layout.preferredWidth: 3; Layout.minimumWidth: invoicePage.saleColumnMin[1] }
                                HeadCell { text: "عيار"; Layout.preferredWidth: 1; Layout.minimumWidth: invoicePage.saleColumnMin[2] }
                                HeadCell { text: "الوزن"; Layout.preferredWidth: 2; Layout.minimumWidth: invoicePage.saleColumnMin[3] }
                                HeadCell { text: "المصنع"; Layout.preferredWidth: 2; Layout.minimumWidth: invoicePage.saleColumnMin[4] }
                                HeadCell { text: "المقاس"; Layout.preferredWidth: 2; Layout.minimumWidth: invoicePage.saleColumnMin[5] }
                                HeadCell { text: "ملاحظات"; Layout.preferredWidth: 3; Layout.minimumWidth: invoicePage.saleColumnMin[6] }
                            }

                            ListView {
                                id: saleList
                                objectName: "saleList"
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                clip: true
                                spacing: 2
                                model: invoiceVM.saleLinesModel
                                boundsBehavior: Flickable.StopAtBounds
                                ScrollBar.vertical: ScrollBar {}
                                onCountChanged: positionViewAtEnd()
                                currentIndex: -1
                                activeFocusOnTab: true
                                highlightFollowsCurrentItem: false
                                Keys.onDeletePressed: invoicePage.removeRow(saleList, currentIndex)

                                delegate: Rectangle {
                                    id: saleRow
                                    objectName: "saleRow_" + index
                                    readonly property bool selected: ListView.isCurrentItem && saleList.activeFocus
                                    width: saleList.width
                                    height: 32
                                    color: selected ? theme.panelHover : (index % 2 ? theme.bgSecondary : theme.bgTertiary)
                                    border.color: selected ? theme.goldDark : "transparent"
                                    radius: 3

                                    // Row selection (Delete removes it) and right-click → حذف.
                                    MouseArea {
                                        anchors.fill: parent
                                        acceptedButtons: Qt.LeftButton | Qt.RightButton
                                        onPressed: function(mouse) {
                                            invoicePage.selectRow(saleList, index)
                                            if (mouse.button === Qt.RightButton) {
                                                rowMenu.list = saleList
                                                rowMenu.row = index
                                                rowMenu.popup()
                                            }
                                        }
                                    }

                                    RowLayout {
                                        anchors.fill: parent
                                        anchors.rightMargin: 6
                                        anchors.leftMargin: 2
                                        layoutDirection: Qt.RightToLeft
                                        spacing: 6
                                        RowLayout {
                                            Layout.fillWidth: true
                                            Layout.preferredWidth: 5
                                            Layout.minimumWidth: invoicePage.saleColumnMin[0]
                                            layoutDirection: Qt.RightToLeft
                                            spacing: 4
                                            Label {
                                                Layout.fillWidth: true
                                                text: model.itemName
                                                color: theme.textPrimary
                                                font.family: "Cairo"
                                                font.pixelSize: theme.fontBodyStrong
                                                font.bold: true
                                                horizontalAlignment: Text.AlignRight
                                                elide: Text.ElideLeft
                                            }
                                            Rectangle {
                                                objectName: "saleTag_" + index
                                                visible: model.tag.length > 0
                                                Layout.preferredHeight: 18
                                                Layout.preferredWidth: tagText.implicitWidth + 8
                                                radius: 3
                                                color: "transparent"
                                                border.color: model.kind === "UNIDENTIFIED" ? theme.amber : theme.priceBuy
                                                Label {
                                                    id: tagText
                                                    anchors.centerIn: parent
                                                    text: model.tag
                                                    color: model.kind === "UNIDENTIFIED" ? theme.amber : theme.priceBuy
                                                    font.family: "Cairo"
                                                    font.pixelSize: theme.fontCaption
                                                }
                                            }
                                        }
                                        Cell {
                                            Layout.preferredWidth: 3
                                            Layout.minimumWidth: invoicePage.saleColumnMin[1]
                                            text: model.barcode || "—"
                                            color: theme.textMuted
                                            font.pixelSize: theme.fontTableHeader
                                            elide: Text.ElideRight
                                        }
                                        Cell { Layout.preferredWidth: 1; Layout.minimumWidth: invoicePage.saleColumnMin[2]; text: model.karat; color: theme.balanceKaratColor(model.karat); font.bold: true }
                                        Cell { Layout.preferredWidth: 2; Layout.minimumWidth: invoicePage.saleColumnMin[3]; text: model.weight; font.bold: true }
                                        Cell { Layout.preferredWidth: 2; Layout.minimumWidth: invoicePage.saleColumnMin[4]; text: model.factory || "—"; color: theme.textSecondary }
                                        Cell {
                                            objectName: "saleSize_" + index
                                            Layout.preferredWidth: 2
                                            Layout.minimumWidth: invoicePage.saleColumnMin[5]
                                            text: model.size || "—"
                                            color: theme.textSecondary
                                        }
                                        Cell {
                                            objectName: "saleNotes_" + index
                                            Layout.preferredWidth: 3
                                            Layout.minimumWidth: invoicePage.saleColumnMin[6]
                                            text: model.notes
                                            color: theme.textSecondary
                                            font.pixelSize: theme.fontBody
                                            ToolTip.visible: notesHover.hovered && truncated
                                            ToolTip.text: model.notes
                                            HoverHandler { id: notesHover }
                                        }
                                        RemoveButton {
                                            objectName: "removeSale_" + index
                                            Layout.preferredWidth: 30
                                            onClicked: invoiceVM.removeSaleLine(index)
                                        }
                                    }
                                }

                                Label {
                                    anchors.centerIn: parent
                                    visible: saleList.count === 0
                                    text: "امسح الباركود — أو F3 بحث • F5 يدوي • F7 من الكسر"
                                    color: theme.textDisabled
                                    font.family: "Cairo"
                                    font.pixelSize: theme.fontBody
                                }
                            }

                            WeightStrip {
                                objectName: "soldWeights"
                                Layout.fillWidth: true
                                Layout.margins: 2
                                title: "مباع"
                                totals: invoiceVM.weightTotals.sold
                                accent: theme.priceSell
                            }
                        }
                    }
                }

                // ---- F3 بحث عن قطعة: الصنف → العيار → المصنع → الوزن أو المقاس
                Overlay {
                    id: searchPanel
                    objectName: "itemSearchPanel"
                    property int chosenIndex: -1
                    anchors.top: parent.top
                    anchors.topMargin: saleEntry.height + 4
                    anchors.right: parent.right
                    anchors.left: parent.left
                    anchors.leftMargin: Math.max(0, parent.width - 600)
                    height: Math.min(parent.height - saleEntry.height - 4, 400)

                    Connections {
                        target: invoiceVM
                        function onChanged() {
                            if (searchPanel.chosenIndex >= invoiceVM.searchResults.length)
                                searchPanel.chosenIndex = -1
                        }
                    }
                    Timer {
                        id: searchDebounce
                        interval: 250
                        onTriggered: invoicePage.runItemSearch()
                    }

                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 8
                        spacing: 4

                        RowLayout {
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            spacing: 6
                            TextInputField {
                                id: searchText
                                objectName: "itemSearchText"
                                Layout.fillWidth: true
                                placeholderText: text.length > 0 ? "" : "ابحث باسم الصنف / المصنع / الباركود (اختياري)"
                                // Names in Arabic, or a scanned barcode: only a scanner burst (Enter-terminated)
                                // is rebuilt from its physical scan codes (see BarcodeField / app/barcode_input.py).
                                property var strokes: []
                                Keys.onPressed: function(event) {
                                    if (typeof barcodeInput === "undefined"
                                            || (event.modifiers & (Qt.ControlModifier | Qt.AltModifier)))
                                        return
                                    if (event.key === Qt.Key_Return || event.key === Qt.Key_Enter) {
                                        const scanned = barcodeInput.fromBurst(strokes)
                                        if (scanned.length > 0) {
                                            text = scanned
                                            searchPanel.chosenIndex = -1      // search the real barcode, not the Arabic text
                                        }
                                        strokes = []
                                        return
                                    }
                                    if (!event.text || event.text.length === 0) { strokes = []; return }
                                    const now = Date.now()
                                    const last = strokes.length ? strokes[strokes.length - 1].t : now
                                    strokes = (now - last > 100 ? [] : strokes).concat([{ t: now, code: event.nativeScanCode,
                                        shift: (event.modifiers & Qt.ShiftModifier) !== 0 }])
                                }
                                onTextEdited: searchDebounce.restart()
                                onAccepted: searchPanel.chosenIndex >= 0 ? invoicePage.confirmSearchedItem()
                                                                         : invoicePage.runItemSearch()
                                Keys.onDownPressed: {
                                    if (searchResultsList.count > 0) {
                                        searchPanel.chosenIndex = 0
                                        searchResultsList.forceActiveFocus()
                                    }
                                }
                            }
                            SmallButton {
                                objectName: "itemSearchReset"
                                text: "مسح البحث"
                                onClicked: invoicePage.resetItemSearch()
                            }
                            RemoveButton {
                                objectName: "itemSearchClose"
                                text: "إغلاق Esc"
                                onClicked: invoicePage.closeItemSearch()
                            }
                        }

                        // Each level lists only what IN_STOCK stock actually has; choosing a
                        // higher level resets the levels below it.
                        Flow {
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            spacing: 4
                            FieldLabel { text: "الصنف:"; height: 28; verticalAlignment: Text.AlignVCenter }
                            Repeater {
                                model: invoiceVM.searchFacets.itemTypes
                                SmallButton {
                                    objectName: "searchType_" + modelData.id
                                    height: 28
                                    text: modelData.name + " (" + modelData.count + ")"
                                    checkedLook: invoiceVM.searchTypeId === modelData.id
                                    onClicked: {
                                        invoiceVM.setSearchType(invoiceVM.searchTypeId === modelData.id ? 0 : modelData.id)
                                        invoicePage.runItemSearch()
                                    }
                                }
                            }
                        }
                        Flow {
                            Layout.fillWidth: true
                            visible: invoiceVM.searchTypeId > 0
                            layoutDirection: Qt.RightToLeft
                            spacing: 4
                            FieldLabel { text: "العيار:"; height: 28; verticalAlignment: Text.AlignVCenter }
                            Repeater {
                                model: invoiceVM.searchFacets.karats
                                SmallButton {
                                    objectName: "searchKarat_" + modelData.name
                                    height: 28
                                    text: modelData.name + " (" + modelData.count + ")"
                                    checkedLook: invoiceVM.searchKaratId === modelData.id
                                    onClicked: {
                                        invoiceVM.setSearchKarat(invoiceVM.searchKaratId === modelData.id ? 0 : modelData.id)
                                        invoicePage.runItemSearch()
                                    }
                                }
                            }
                        }
                        Flow {
                            Layout.fillWidth: true
                            visible: invoiceVM.searchKaratId > 0
                            layoutDirection: Qt.RightToLeft
                            spacing: 4
                            FieldLabel { text: "المصنع:"; height: 28; verticalAlignment: Text.AlignVCenter }
                            Repeater {
                                model: invoiceVM.searchFacets.factories
                                SmallButton {
                                    objectName: "searchFactory_" + modelData.id
                                    height: 28
                                    text: modelData.name + " (" + modelData.count + ")"
                                    checkedLook: invoiceVM.searchFactoryId === modelData.id
                                    onClicked: {
                                        invoiceVM.setSearchFactory(invoiceVM.searchFactoryId === modelData.id ? 0 : modelData.id)
                                        invoicePage.runItemSearch()
                                    }
                                }
                            }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            spacing: 4
                            FieldLabel { text: "الوزن" }
                            AmountField {
                                id: searchWeight
                                objectName: "itemSearchWeight"
                                Layout.preferredWidth: 64
                                placeholderText: ""
                                onTextEdited: searchDebounce.restart()
                                onAccepted: invoicePage.runItemSearch()
                            }
                            FieldLabel { text: "±" }
                            AmountField {
                                id: searchTolerance
                                objectName: "itemSearchTolerance"
                                Layout.preferredWidth: 54
                                placeholderText: ""
                                text: "0.05"
                                onTextEdited: searchDebounce.restart()
                                onAccepted: invoicePage.runItemSearch()
                            }
                            FieldLabel { text: "أو المقاس" }
                            AmountField {
                                id: searchSize
                                objectName: "itemSearchSize"
                                Layout.preferredWidth: 44
                                placeholderText: ""
                                inputMethodHints: Qt.ImhNone
                                onTextEdited: searchDebounce.restart()
                                onAccepted: invoicePage.runItemSearch()
                            }
                            Label {
                                objectName: "itemSearchPath"
                                Layout.fillWidth: true
                                text: invoiceVM.searchPath
                                color: theme.gold
                                font.family: "Cairo"
                                font.pixelSize: theme.fontTableHeader
                                font.bold: true
                                horizontalAlignment: Text.AlignLeft
                                elide: Text.ElideRight
                            }
                        }

                        Label {
                            objectName: "itemSearchMessage"
                            Layout.fillWidth: true
                            visible: text.length > 0
                            text: invoiceVM.searchBusy ? "جارٍ البحث…" : invoiceVM.searchMessage
                            color: theme.textMuted
                            font.family: "Cairo"
                            font.pixelSize: theme.fontTableHeader
                            horizontalAlignment: Text.AlignRight
                            elide: Text.ElideLeft
                        }

                        ListView {
                            id: searchResultsList
                            objectName: "itemSearchResults"
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            clip: true
                            spacing: 2
                            model: invoiceVM.searchResults
                            boundsBehavior: Flickable.StopAtBounds
                            ScrollBar.vertical: ScrollBar {}
                            activeFocusOnTab: true
                            // Nothing is chosen until the employee clicks a row or moves to it with the arrows.
                            onCountChanged: searchPanel.chosenIndex = -1
                            Keys.onDownPressed: {
                                searchPanel.chosenIndex = Math.min(count - 1, searchPanel.chosenIndex + 1)
                                positionViewAtIndex(searchPanel.chosenIndex, ListView.Contain)
                            }
                            Keys.onUpPressed: {
                                if (searchPanel.chosenIndex <= 0) {
                                    searchPanel.chosenIndex = -1
                                    searchText.forceActiveFocus()
                                    return
                                }
                                searchPanel.chosenIndex -= 1
                                positionViewAtIndex(searchPanel.chosenIndex, ListView.Contain)
                            }
                            Keys.onReturnPressed: invoicePage.confirmSearchedItem()
                            Keys.onEnterPressed: invoicePage.confirmSearchedItem()

                            delegate: Rectangle {
                                objectName: "itemSearchRow_" + index
                                readonly property bool chosen: searchPanel.chosenIndex === index
                                width: searchResultsList.width
                                height: 34
                                radius: 4
                                color: chosen ? theme.panelHover : (index % 2 ? theme.bgSecondary : theme.bgTertiary)
                                border.color: chosen ? theme.gold : "transparent"
                                border.width: chosen ? 2 : 0

                                MouseArea {
                                    anchors.fill: parent
                                    onClicked: {
                                        searchPanel.chosenIndex = index
                                        searchResultsList.forceActiveFocus()
                                    }
                                    onDoubleClicked: {
                                        searchPanel.chosenIndex = index
                                        invoicePage.confirmSearchedItem()
                                    }
                                }
                                RowLayout {
                                    anchors.fill: parent
                                    anchors.leftMargin: 8
                                    anchors.rightMargin: 8
                                    layoutDirection: Qt.RightToLeft
                                    spacing: 8
                                    Cell { Layout.preferredWidth: 3; text: modelData.itemName; font.pixelSize: theme.fontBodyStrong; font.bold: true }
                                    Cell { Layout.preferredWidth: 2; text: modelData.weightText; font.pixelSize: theme.fontBodyStrong; font.bold: true; color: theme.goldBright }
                                    Cell { Layout.preferredWidth: 2; text: modelData.karatText }
                                    Cell { Layout.preferredWidth: 4; text: modelData.detailText; color: theme.textSecondary; font.pixelSize: theme.fontBody }
                                    Cell { Layout.preferredWidth: 2; text: modelData.barcodeText; color: theme.textMuted; font.pixelSize: theme.fontTableHeader }
                                }
                            }
                        }

                        RowLayout {
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            spacing: 8
                            PrimaryButton {
                                objectName: "itemSearchConfirm"
                                Layout.preferredWidth: 150
                                text: "اختيار هذه القطعة"
                                enabled: searchPanel.chosenIndex >= 0
                                onClicked: invoicePage.confirmSearchedItem()
                            }
                            SmallButton {
                                objectName: "itemSearchToManual"
                                text: "لم أجد القطعة — إدخال يدوي F5"
                                onClicked: invoicePage.openManual()
                            }
                            Item { Layout.fillWidth: true }
                        }
                    }
                }

                // ---- F5 إدخال يدوي: the piece is sold, stock identity is reviewed later
                Overlay {
                    id: manualPanel
                    objectName: "manualPanel"
                    property int karatId: -1
                    property string reason: ""
                    function reset() {
                        manualType.currentIndex = -1
                        manualFactory.currentIndex = -1
                        manualWeight.text = ""
                        manualSize.text = ""
                        manualNotes.text = ""
                        karatId = -1
                        reason = ""
                        manualError.text = ""
                    }
                    function add() {
                        var typeId = manualType.currentIndex >= 0 ? invoiceVM.itemTypes[manualType.currentIndex].id : 0
                        var factoryId = manualFactory.currentIndex >= 0 ? invoiceVM.factories[manualFactory.currentIndex].id : 0
                        var error = invoiceVM.addManualLine(typeId, karatId, factoryId, manualWeight.text, manualSize.text,
                                                            manualNotes.text, reason)
                        manualError.text = error
                        if (error.length === 0) {
                            visible = false
                            invoicePage.focusBarcode()
                        }
                    }
                    anchors.top: parent.top
                    anchors.topMargin: saleEntry.height + 4
                    anchors.right: parent.right
                    anchors.left: parent.left
                    anchors.leftMargin: Math.max(0, parent.width - 520)
                    height: manualColumn.implicitHeight + 20

                    ColumnLayout {
                        id: manualColumn
                        anchors.fill: parent
                        anchors.margins: 10
                        spacing: 6
                        RowLayout {
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            Label {
                                text: "إدخال يدوي — القطعة تُسجل للمراجعة"
                                color: theme.amber
                                font.family: "Cairo"
                                font.pixelSize: theme.fontBodyStrong
                                font.bold: true
                            }
                            Item { Layout.fillWidth: true }
                            RemoveButton { text: "إغلاق Esc"; onClicked: { manualPanel.visible = false; invoicePage.focusBarcode() } }
                        }
                        Label {
                            objectName: "manualHint"
                            Layout.fillWidth: true
                            text: "إذا أمكن تحديد القطعة من البحث F3، استخدم القطعة المسجلة بدل الإدخال اليدوي."
                            wrapMode: Text.WordWrap
                            color: theme.textMuted
                            font.family: "Cairo"
                            font.pixelSize: theme.fontTableHeader
                            horizontalAlignment: Text.AlignRight
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            spacing: 6
                            FieldLabel { text: "الصنف" }
                            ChoiceCombo { id: manualType; objectName: "manualType"; Layout.preferredWidth: 130; model: invoiceVM.itemTypes; placeholder: "اختر الصنف" }
                            FieldLabel { text: "العيار" }
                            Repeater {
                                model: invoiceVM.priceRows
                                KaratChip {
                                    objectName: "manualKarat_" + modelData.karat
                                    text: modelData.karat
                                    selected: manualPanel.karatId === modelData.karatId
                                    onClicked: manualPanel.karatId = modelData.karatId
                                }
                            }
                            Item { Layout.fillWidth: true }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            spacing: 6
                            FieldLabel { text: "الوزن" }
                            AmountField { id: manualWeight; objectName: "manualWeight"; Layout.preferredWidth: 70; placeholderText: ""; onAccepted: manualPanel.add() }
                            FieldLabel { text: "المصنع" }
                            ChoiceCombo { id: manualFactory; objectName: "manualFactory"; Layout.preferredWidth: 110; model: invoiceVM.factories; placeholder: "غير معروف" }
                            FieldLabel { text: "المقاس" }
                            AmountField { id: manualSize; objectName: "manualSize"; Layout.preferredWidth: 46; placeholderText: ""; inputMethodHints: Qt.ImhNone }
                            Item { Layout.fillWidth: true }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            spacing: 4
                            FieldLabel { text: "السبب"; Layout.alignment: Qt.AlignTop }
                            // Why the exact piece could not be identified.
                            Flow {
                                Layout.fillWidth: true
                                layoutDirection: Qt.RightToLeft
                                spacing: 4
                                Repeater {
                                    model: invoiceVM.manualReasons
                                    SmallButton {
                                        objectName: "manualReason_" + modelData.code
                                        text: modelData.text
                                        checkedLook: manualPanel.reason === modelData.code
                                        checkedColor: theme.amber
                                        onClicked: manualPanel.reason = modelData.code
                                    }
                                }
                            }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            spacing: 6
                            TextInputField { id: manualNotes; objectName: "manualNotes"; Layout.fillWidth: true; placeholderText: text.length > 0 ? "" : manualPanel.reason === "OTHER" ? "اكتب السبب (مطلوب)" : "وصف / ملاحظات (اختياري)"; onAccepted: manualPanel.add() }
                            PrimaryButton { objectName: "manualAdd"; Layout.preferredWidth: 90; text: "إضافة"; onClicked: manualPanel.add() }
                        }
                        Label { id: manualError; objectName: "manualError"; Layout.fillWidth: true; visible: text.length > 0; color: theme.statusWarning; font.family: "Cairo"; font.pixelSize: theme.fontTableHeader; horizontalAlignment: Text.AlignRight }
                    }
                }

                // ---- F7 بيع من الكسر: weight sold from the old-gold stock (no piece identity)
                Overlay {
                    id: stockPanel
                    objectName: "stockSalePanel"
                    property int karatId: -1
                    property bool rafayea: false
                    function reset() {
                        stockType.currentIndex = -1
                        stockFactory.currentIndex = -1
                        stockDescription.text = ""
                        stockWeight.text = ""
                        stockSize.text = ""
                        stockNotes.text = ""
                        karatId = -1
                        stockError.text = ""
                    }
                    function add() {
                        var typeId = stockType.currentIndex >= 0 ? invoiceVM.itemTypes[stockType.currentIndex].id : 0
                        var factoryId = stockFactory.currentIndex >= 0 ? invoiceVM.factories[stockFactory.currentIndex].id : 0
                        var error = rafayea ? invoiceVM.addRafayeaLine(stockDescription.text, karatId, stockWeight.text, stockNotes.text)
                                            : invoiceVM.addOldGoldStockLine(typeId, stockDescription.text, karatId, factoryId,
                                                                            stockWeight.text, stockSize.text, stockNotes.text)
                        stockError.text = error
                        if (error.length === 0) {
                            visible = false
                            invoicePage.focusBarcode()
                        }
                    }
                    anchors.top: parent.top
                    anchors.topMargin: saleEntry.height + 4
                    anchors.right: parent.right
                    anchors.left: parent.left
                    anchors.leftMargin: Math.max(0, parent.width - 520)
                    height: stockColumn.implicitHeight + 20

                    ColumnLayout {
                        id: stockColumn
                        anchors.fill: parent
                        anchors.margins: 10
                        spacing: 6
                        RowLayout {
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            Label {
                                text: stockPanel.rafayea ? "بيع رفايع — يُخصم الوزن من رصيد الرفايع" : "بيع من الكسر — يُخصم الوزن من رصيد الكسر"
                                color: theme.priceBuy
                                font.family: "Cairo"
                                font.pixelSize: theme.fontBodyStrong
                                font.bold: true
                            }
                            Item { Layout.fillWidth: true }
                            RemoveButton { text: "إغلاق Esc"; onClicked: { stockPanel.visible = false; invoicePage.focusBarcode() } }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            spacing: 6
                            // Entry order: الصنف → العيار → الوزن → المصنع → المقاس → الملاحظات → الوصف → إضافة
                            visible: !stockPanel.rafayea
                            FieldLabel { text: "الصنف" }
                            ChoiceCombo { id: stockType; objectName: "stockType"; Layout.preferredWidth: 130; model: invoiceVM.itemTypes; placeholder: "اختياري" }
                            Item { Layout.fillWidth: true }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            spacing: 4
                            FieldLabel { text: "العيار" }
                            Repeater {
                                model: invoiceVM.priceRows
                                KaratChip {
                                    objectName: "stockKarat_" + modelData.karat
                                    text: modelData.karat
                                    selected: stockPanel.karatId === modelData.karatId
                                    onClicked: stockPanel.karatId = modelData.karatId
                                }
                            }
                            Label {
                                objectName: "stockAvailable"
                                visible: !stockPanel.rafayea
                                text: {
                                    var rows = invoiceVM.oldGoldStock
                                    for (var i = 0; i < rows.length; ++i)
                                        if (rows[i].karatId === stockPanel.karatId)
                                            return "المتاح: " + rows[i].grams
                                    return ""
                                }
                                color: theme.priceBuy
                                font.family: "Cairo"
                                font.pixelSize: theme.fontBody
                                font.bold: true
                            }
                            Item { Layout.fillWidth: true }
                        }
                        // Weight held for a manager decision is physically in Scrap but not usable (032).
                        Label {
                            objectName: "stockHeldBreakdown"
                            Layout.fillWidth: true
                            visible: text.length > 0 && !stockPanel.rafayea
                            text: {
                                var rows = invoiceVM.oldGoldStock
                                for (var i = 0; i < rows.length; ++i)
                                    if (rows[i].karatId === stockPanel.karatId)
                                        return rows[i].breakdown || ""
                                return ""
                            }
                            color: theme.amber
                            font.family: "Cairo"
                            font.pixelSize: theme.fontBody
                            horizontalAlignment: Text.AlignRight
                            wrapMode: Text.WordWrap
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            spacing: 6
                            FieldLabel { text: "الوزن" }
                            AmountField { id: stockWeight; objectName: "stockWeight"; Layout.preferredWidth: 70; placeholderText: ""; onAccepted: stockPanel.add() }
                            FieldLabel { visible: !stockPanel.rafayea; text: "المصنع" }
                            ChoiceCombo { id: stockFactory; objectName: "stockFactory"; visible: !stockPanel.rafayea; Layout.preferredWidth: 110; model: invoiceVM.factories; placeholder: "اختياري" }
                            FieldLabel { visible: !stockPanel.rafayea; text: "المقاس" }
                            AmountField { id: stockSize; objectName: "stockSize"; visible: !stockPanel.rafayea; Layout.preferredWidth: 46; placeholderText: ""; inputMethodHints: Qt.ImhNone }
                            Item { Layout.fillWidth: true }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            spacing: 6
                            FieldLabel { text: "ملاحظات" }
                            TextInputField { id: stockNotes; objectName: "stockNotes"; Layout.fillWidth: true; placeholderText: text.length > 0 ? "" : "اختياري"; onAccepted: stockPanel.add() }
                        }
                        // الوصف: the last input, immediately before إضافة.
                        RowLayout {
                            objectName: "stockDescriptionRow"
                            Layout.fillWidth: true
                            layoutDirection: Qt.RightToLeft
                            spacing: 6
                            FieldLabel { text: "الوصف" }
                            TextInputField { id: stockDescription; objectName: "stockDescription"; Layout.fillWidth: true; placeholderText: text.length > 0 ? "" : (stockPanel.rafayea ? "النوع (إجباري): قفل، دلاية..." : "مثال: دبلة سادة"); onAccepted: stockPanel.add() }
                            PrimaryButton { objectName: "stockAdd"; Layout.preferredWidth: 90; text: "إضافة"; onClicked: stockPanel.add() }
                        }
                        Label { id: stockError; objectName: "stockError"; Layout.fillWidth: true; visible: text.length > 0; color: theme.statusWarning; font.family: "Cairo"; font.pixelSize: theme.fontTableHeader; horizontalAlignment: Text.AlignRight }
                    }
                }
            }

            // ======== old gold from the customer
            Item {
                id: oldGoldPanel
                objectName: "oldGoldPanel"
                readonly property bool tight: width < 560      // the scrap strip is full: shorter combo, no title, a smaller weight box
                Layout.fillWidth: true
                Layout.fillHeight: true
                Layout.preferredWidth: 2

                ColumnLayout {
                    anchors.fill: parent
                    spacing: 4

                    Strip {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 46                    // the same height as the sale entry strip: the chips and the weight field are not clipped and both tables start level
                        accent: theme.priceBuy

                        RowLayout {
                            anchors.fill: parent
                            anchors.leftMargin: 6
                            anchors.rightMargin: 10
                            layoutDirection: Qt.RightToLeft
                            spacing: 2
                            Label {
                                visible: !oldGoldPanel.tight       // the strip is full when the panel is narrow; F6 still focuses the weight
                                text: "كسر F6"
                                color: theme.priceBuy
                                font.family: "Cairo"
                                font.pixelSize: theme.fontBodyStrong
                                font.bold: true
                                Layout.leftMargin: 4
                            }
                            // One click (or Alt+1/2/3) per karat; no karat is ever preselected.
                            Repeater {
                                model: invoiceVM.priceRows
                                delegate: KaratChip {
                                    objectName: "karatChip_" + modelData.karat
                                    Layout.preferredWidth: oldGoldPanel.tight ? 30 : 36        // room for the «متنوع» combo, which showed only «د» in a narrow panel
                                    text: modelData.karat
                                    selected: invoiceVM.oldGoldKaratId === modelData.karatId
                                    onClicked: invoicePage.chooseKarat(modelData.karat)
                                }
                            }
                            // متنوع = ordinary scrap (percent discount); جنيهات (karat 21) / سبائك (karat 24) = a cashback instead of a discount.
                            ComboBox {
                                id: scrapKindCombo
                                objectName: "scrapKindCombo"
                                Layout.preferredWidth: oldGoldPanel.tight ? 78 : 92
                                Layout.preferredHeight: 32
                                font.family: "Cairo"
                                font.pixelSize: theme.fontBody
                                model: [{"code": "", "text": "متنوع"}, {"code": "POUND", "text": "جنيهات"}, {"code": "BAR", "text": "سبائك"}]
                                textRole: "text"
                                // follows the view model (another karat chip puts it back on «متنوع»)
                                currentIndex: invoiceVM.scrapKind === "POUND" ? 1 : invoiceVM.scrapKind === "BAR" ? 2 : 0
                                onActivated: function(index) { invoiceVM.setScrapKind(model[index].code) }
                            }
                            AmountField {
                                id: cashbackField
                                objectName: "cashbackField"
                                visible: invoiceVM.scrapKind !== ""
                                Layout.preferredWidth: oldGoldPanel.tight ? 54 : 84
                                Layout.preferredHeight: 40
                                font.pixelSize: theme.fontSection
                                placeholderText: "كاش باك/جرام"
                                text: invoiceVM.scrapCashback            // starts at the default (System Settings) and again after every added line
                                onTextEdited: invoiceVM.setScrapCashback(text)
                                onAccepted: oldGoldWeight.forceActiveFocus()
                            }
                            AmountField {
                                id: oldGoldWeight
                                objectName: "oldGoldWeight"
                                Layout.fillWidth: true
                                Layout.minimumWidth: oldGoldPanel.tight ? 44 : 70
                                // The same height and text size as the barcode field: this is the
                                // other field the salesman types into, and it must read the same.
                                Layout.preferredHeight: 40
                                font.pixelSize: theme.fontSection
                                placeholderText: text.length > 0 ? ""
                                                 : (invoiceVM.oldGoldKaratId < 0 ? (oldGoldPanel.tight ? "العيار" : "العيار أولاً")
                                                                                  : (oldGoldPanel.tight ? "الوزن" : "الوزن ثم Enter"))
                                onAccepted: invoicePage.addOldGold()
                            }
                            SmallButton {
                                objectName: "addOldGold"
                                text: "إضافة"
                                enabled: invoiceVM.oldGoldKaratId >= 0 && oldGoldWeight.text.length > 0
                                onClicked: invoicePage.addOldGold()
                            }
                        }
                    }

                    Rectangle {
                        Layout.fillWidth: true
                        Layout.fillHeight: true
                        color: theme.bgSecondary
                        radius: theme.radiusMedium

                        ColumnLayout {
                            anchors.fill: parent
                            anchors.margins: 4
                            anchors.topMargin: 6
                            spacing: 2

                            RowLayout {
                                Layout.fillWidth: true
                                Layout.rightMargin: 6
                                Layout.leftMargin: 34
                                layoutDirection: Qt.RightToLeft
                                spacing: 6
                                HeadCell { text: "العيار"; Layout.preferredWidth: 2 }
                                HeadCell { text: "الوزن"; Layout.preferredWidth: 2 }
                                HeadCell { text: "القيمة"; Layout.preferredWidth: 3 }
                            }

                            ListView {
                                id: oldGoldList
                                objectName: "oldGoldList"
                                Layout.fillWidth: true
                                Layout.fillHeight: true
                                clip: true
                                spacing: 2
                                model: invoiceVM.oldGoldLinesModel
                                boundsBehavior: Flickable.StopAtBounds
                                ScrollBar.vertical: ScrollBar {}
                                onCountChanged: positionViewAtEnd()
                                currentIndex: -1
                                activeFocusOnTab: true
                                highlightFollowsCurrentItem: false
                                Keys.onDeletePressed: invoicePage.removeRow(oldGoldList, currentIndex)

                                delegate: Rectangle {
                                    objectName: "oldGoldRow_" + index
                                    readonly property bool selected: ListView.isCurrentItem && oldGoldList.activeFocus
                                    width: oldGoldList.width
                                    height: 32
                                    color: selected ? theme.panelHover : (index % 2 ? theme.bgSecondary : theme.bgTertiary)
                                    border.color: selected ? theme.goldDark : "transparent"
                                    radius: 3

                                    MouseArea {
                                        anchors.fill: parent
                                        acceptedButtons: Qt.LeftButton | Qt.RightButton
                                        onPressed: function(mouse) {
                                            invoicePage.selectRow(oldGoldList, index)
                                            if (mouse.button === Qt.RightButton) {
                                                rowMenu.list = oldGoldList
                                                rowMenu.row = index
                                                rowMenu.popup()
                                            }
                                        }
                                    }

                                    RowLayout {
                                        anchors.fill: parent
                                        anchors.rightMargin: 6
                                        anchors.leftMargin: 2
                                        layoutDirection: Qt.RightToLeft
                                        spacing: 6
                                        Cell {
                                            objectName: "oldGoldKarat_" + index
                                            Layout.preferredWidth: 2
                                            text: model.kindText.length > 0 ? model.karat + " " + model.kindText : model.karat
                                            color: theme.balanceKaratColor(model.karat); font.bold: true
                                        }
                                        Cell { Layout.preferredWidth: 2; text: model.weight; font.bold: true }
                                        Cell {
                                            objectName: "oldGoldLineTotal_" + index
                                            Layout.preferredWidth: 3
                                            text: model.lineTotal
                                            color: theme.priceBuy
                                            font.bold: true
                                        }
                                        RemoveButton {
                                            objectName: "removeOldGold_" + index
                                            Layout.preferredWidth: 30
                                            onClicked: invoiceVM.removeOldGoldLine(index)
                                        }
                                    }
                                }

                                Label {
                                    anchors.centerIn: parent
                                    visible: oldGoldList.count === 0
                                    text: "لا يوجد كسر"
                                    color: theme.textDisabled
                                    font.family: "Cairo"
                                    font.pixelSize: theme.fontBody
                                }
                            }

                            WeightStrip {
                                objectName: "boughtWeights"
                                Layout.fillWidth: true
                                Layout.margins: 2
                                title: "مشترى"
                                totals: invoiceVM.weightTotals.bought
                                accent: theme.priceBuy
                            }

                            // Owner 2026-12-14: «إقرار بيع مشغولات ذهبية» for the customer to sign (white A5, nothing saved).
                            RowLayout {
                                visible: invoiceVM.oldGoldCount > 0
                                Layout.fillWidth: true
                                Layout.margins: 2
                                layoutDirection: Qt.RightToLeft
                                spacing: 6
                                SmallButton {
                                    objectName: "printScrapDeclaration"
                                    text: "طباعة إقرار بيع"
                                    implicitHeight: 30
                                    onClicked: {
                                        declarationNote.text = invoiceVM.printScrapDeclaration()
                                        declarationNoteTimer.restart()
                                    }
                                }
                                Label {
                                    id: declarationNote
                                    objectName: "declarationNote"
                                    Layout.fillWidth: true
                                    color: theme.textMuted
                                    font.family: "Cairo"
                                    font.pixelSize: theme.fontCaption
                                    horizontalAlignment: Text.AlignRight
                                    elide: Text.ElideLeft
                                    ToolTip.visible: noteHover.hovered && truncated
                                    ToolTip.text: text
                                    HoverHandler { id: noteHover }
                                }
                                Timer { id: declarationNoteTimer; interval: 8000; onTriggered: declarationNote.text = "" }
                            }
                        }
                    }
                }
            }
        }

        // ---------------- money strip: new gold • old gold • real money | final amount + save
        // No price is typed: the real money decides the sale (effective = O + P_in − P_out + L).
        Strip {
            objectName: "invoiceSummaryBar"
            Layout.fillWidth: true
            Layout.preferredHeight: Math.max(moneyColumn.implicitHeight, finalPanel.implicitHeight) + 10
            accent: theme.gold

            RowLayout {
                anchors.fill: parent
                anchors.leftMargin: 8
                anchors.rightMargin: 12
                anchors.topMargin: 5
                anchors.bottomMargin: 5
                layoutDirection: Qt.RightToLeft
                spacing: 10

                ColumnLayout {
                    id: moneyColumn
                    Layout.fillWidth: true
                    spacing: 6
                    // Three fixed horizontal lines: prices -> total+legs -> customer account, under
                    // a flashing problems line when something required is still missing.
                    // على العميل = receivable (cool), للعميل = payable (warm); the words stay explicit.
                    readonly property color tone: invoiceVM.accountDirection === "CUSTOMER_OWES"
                                                  ? theme.accountReceivable
                                                  : invoiceVM.accountDirection === "SHOP_OWES"
                                                    ? theme.accountPayable : theme.textSecondary

                    // Blocking problems (salesperson / customer name / …): clear text, top-right of
                    // the card, flashing until they are resolved.
                    RowLayout {
                        Layout.fillWidth: true
                        layoutDirection: Qt.RightToLeft
                        spacing: 8
                        visible: invoiceVM.blockingProblems.length > 0 || invoiceVM.previewError.length > 0
                                    || invoiceVM.summary.makingNotice.length > 0
                        Label {
                            objectName: "stripProblems"
                            Layout.fillWidth: true
                            Layout.minimumWidth: 0
                            // Everything that stops or questions the save: required fields
                            // (salesperson, customer name, …), the last preview error and the
                            // making notice, in one flashing line.
                            text: {
                                var all = invoiceVM.blockingProblems.slice()
                                if (invoiceVM.previewError.length > 0)
                                    all.push(invoiceVM.previewError)
                                if (invoiceVM.summary.makingNotice.length > 0)
                                    all.push(invoiceVM.summary.makingNotice)
                                return all.join(" • ")
                            }
                            color: theme.red
                            font.family: "Cairo"
                            font.pixelSize: theme.fontSection
                            font.bold: true
                            elide: Text.ElideRight
                            horizontalAlignment: Text.AlignRight
                            SequentialAnimation on opacity {
                                running: stripProblems.visible && invoicePage.visible
                                loops: Animation.Infinite
                                NumberAnimation { to: 0.25; duration: 450 }
                                NumberAnimation { to: 1.0; duration: 450 }
                            }
                        }
                    }

                    // Line 1: sale prices and the old-gold discount.
                    Flow {
                        Layout.fillWidth: true
                        Layout.minimumWidth: 0
                        layoutDirection: Qt.RightToLeft
                        spacing: 8
                        // Sale money (right) and old gold bought (left, only when present) share the row.
                        RowLayout {
                            id: salePricingBlock
                            objectName: "salePricingBlock"
                            Layout.fillWidth: true
                            visible: invoiceVM.saleCount > 0
                            layoutDirection: Qt.RightToLeft
                            spacing: 6
                            FieldLabel { text: invoicePage.compact ? "ذهب الجديد" : "قيمة ذهب الجديد" }
                            Value { objectName: "summaryGoldValue"; text: invoiceVM.summary.goldValue || "—"; color: theme.textSecondary; font.pixelSize: theme.fontSection }
                            FieldLabel { text: invoicePage.compact ? "سعر البيع" : "سعر البيع الفعلي" }
                            Value { objectName: "summaryEffectiveSale"; text: invoiceVM.summary.effectiveSale || "—"; color: theme.textSecondary; font.pixelSize: theme.fontSection }
                            // The one making figure the salesman needs: average per gram.
                            Rectangle {
                                Layout.preferredHeight: 30
                                Layout.preferredWidth: averageRow.implicitWidth + 14
                                radius: theme.radiusSmall
                                color: theme.bgTertiary
                                border.color: invoiceVM.summary.makingStatus === "OUT_OF_RANGE" ? theme.statusWarning : theme.goldDark
                                RowLayout {
                                    id: averageRow
                                    anchors.centerIn: parent
                                    layoutDirection: Qt.RightToLeft
                                    spacing: 6
                                    FieldLabel { text: invoicePage.compact ? "م. المصنعية" : "متوسط المصنعية"; color: theme.textSecondary }
                                    Value {
                                        objectName: "summaryAverageMaking"
                                        text: invoiceVM.summary.averageMaking || "—"
                                        color: theme.goldBright
                                        font.pixelSize: theme.fontPageTitle
                                    }
                                }
                            }
                            Rectangle {
                                objectName: "summarySmallPieces"
                                visible: invoiceVM.summary.smallPieceText.length > 0
                                Layout.preferredHeight: 30
                                Layout.preferredWidth: smallPiecesLabel.implicitWidth + 14
                                radius: theme.radiusSmall
                                color: theme.bgTertiary
                                border.color: theme.goldDark
                                FieldLabel {
                                    id: smallPiecesLabel
                                    anchors.centerIn: parent
                                    text: invoiceVM.summary.smallPieceText
                                    color: theme.textSecondary
                                }
                            }
                            SmallButton {
                                objectName: "requestMakingApproval"
                                visible: invoiceVM.makingNeedsApproval
                                text: invoiceVM.makingCanConfirm ? "اعتماد المصنعية" : "موافقة المدير (المصنعية)"
                                // The right to approve never approves by itself: an explicit confirmation.
                                onClicked: invoiceVM.makingCanConfirm ? makingConfirmDialog.open() : approvalPopup.open()
                            }
                            Label {
                                objectName: "makingReviewFlag"
                                // Owner decision (2026-10-28): the notice flashes in the card's
                                // problems line above instead of here; the text stays for the tests.
                                visible: false
                                // The one flexible item of this row: it gives way (elides) before anything
                                // else, so a long notice can never push the row onto a second line.
                                Layout.fillWidth: true
                                Layout.minimumWidth: 0
                                Layout.preferredWidth: Math.min(implicitWidth, 240)
                                Layout.maximumWidth: 240
                                elide: Text.ElideLeft
                                ToolTip.visible: truncated && makingFlagHover.hovered
                                ToolTip.text: text
                                HoverHandler { id: makingFlagHover }
                                text: invoiceVM.summary.makingNotice
                                color: invoiceVM.summary.makingStatus === "OUT_OF_RANGE" ? theme.statusWarning : theme.textMuted
                                font.family: "Cairo"
                                font.pixelSize: theme.fontSection
                                font.bold: invoiceVM.summary.makingStatus === "OUT_OF_RANGE"
                            }
                        }
                        Rectangle {
                            visible: oldGoldBlock.visible && salePricingBlock.visible
                            width: 1
                            height: 22
                            color: theme.border
                        }
                        RowLayout {
                            id: oldGoldBlock
                            objectName: "oldGoldBlock"
                            visible: invoiceVM.oldGoldCount > 0
                            layoutDirection: Qt.RightToLeft
                            spacing: 6
                            Label {
                                objectName: "settlementWarningInline"
                                visible: invoiceVM.settlementWarning.length > 0
                                text: "⚠ " + invoiceVM.settlementWarning
                                color: theme.statusWarning
                                font.family: "Cairo"
                                font.pixelSize: theme.fontBodyStrong
                                font.bold: true
                            }
                            FieldLabel { text: "خصم %"; visible: invoiceVM.discountedOldGoldCount > 0 }
                            AmountField {
                                id: discountField
                                visible: invoiceVM.discountedOldGoldCount > 0
                                objectName: "oldGoldDiscountField"
                                // Room for 1.25 / 2.00 / 5.00 without shrinking the font (default padding
                                // alone ate most of the old 50 px).
                                Layout.preferredWidth: 72
                                leftPadding: 6
                                rightPadding: 6
                                placeholderText: ""
                                font.pixelSize: theme.fontSection
                                color: invoiceVM.summary.discountChanged ? theme.amber : theme.textPrimary
                                text: invoiceVM.oldGoldDiscountPercent
                                // Validated only when committed (Enter, focus lost, before save); an invalid
                                // value is replaced by the last valid one and never reaches the preview.
                                function commit() {
                                    if (text !== invoiceVM.oldGoldDiscountPercent)
                                        invoiceVM.commitOldGoldDiscount(text)
                                    text = Qt.binding(function() { return invoiceVM.oldGoldDiscountPercent })
                                }
                                onEditingFinished: commit()
                                onAccepted: invoicePage.focusPayment()
                            }
                            Label {
                                objectName: "discountWarning"
                                visible: text.length > 0 && invoiceVM.discountedOldGoldCount > 0
                                text: invoiceVM.discountWarning
                                color: theme.statusWarning
                                font.family: "Cairo"
                                font.pixelSize: theme.fontSection
                            }
                            FieldLabel { text: invoicePage.compact ? "الصافي" : "صافي الكسر" }
                            Value { objectName: "summaryOldGold"; text: invoiceVM.summary.oldGoldTotal || "—"; color: theme.priceBuy }
                            Label {
                                objectName: "discountChangedFlag"
                                visible: invoiceVM.summary.discountChanged && invoiceVM.discountedOldGoldCount > 0
                                text: invoicePage.compact ? "مُعدّل" : "خصم مُعدّل"
                                color: theme.amber
                                font.family: "Cairo"
                                font.pixelSize: theme.fontSection
                            }
                        }
                    }

                    // Line 2: the invoice total and every payment leg on ONE line, right-aligned.
                    Item {
                        Layout.fillWidth: true
                        implicitHeight: legsFlow.implicitHeight
                        RowLayout {
                            id: legsFlow
                            objectName: "paymentLegsFlow"
                            // Content-sized and pinned to the right so every card row lines up.
                            anchors.right: parent.right
                            width: Math.min(implicitWidth, parent.width)
                            layoutDirection: Qt.RightToLeft
                            spacing: 8
                            // إجمالي الفاتورة: the ONE commercial total (with sold pieces). The payment legs and
                            // the customer account below only allocate it; they never change it.
                            RowLayout {
                                objectName: "invoiceTotalRow"
                                visible: invoiceVM.totalMode
                                Layout.fillWidth: true
                                layoutDirection: Qt.RightToLeft
                                spacing: 6
                                Label {
                                    objectName: "remainingNow"
                                    visible: text.length > 0
                                    text: invoiceVM.remainingText
                                    color: theme.amber
                                    font.family: "Cairo"
                                    font.pixelSize: theme.fontSection
                                    font.bold: true
                                }
                                Label {
                                    objectName: "totalRoundedNote"
                                    visible: text.length > 0
                                    text: invoiceVM.totalRoundedNote
                                    color: theme.amber
                                    font.family: "Cairo"
                                    font.pixelSize: theme.fontSection
                                }
                                Label {
                                    objectName: "paymentWarning"
                                    visible: text.length > 0
                                    Layout.fillWidth: true
                                    // Bounded so a long warning stays inside the single money row.
                                    Layout.minimumWidth: 0
                                    Layout.preferredWidth: Math.min(implicitWidth, 320)
                                    Layout.maximumWidth: 320
                                    text: invoiceVM.paymentWarning
                                    color: theme.red
                                    font.family: "Cairo"
                                    font.pixelSize: theme.fontSection
                                    elide: Text.ElideLeft
                                    horizontalAlignment: Text.AlignRight
                                }
                                Item { Layout.fillWidth: !invoiceVM.paymentWarning }
                            }
                            // Real money: the direction in words and one group per payment leg; the
                            // additions (+ طريقة / + إضافة) stay on THIS line.
                            Repeater {
                                id: legRepeater
                                model: invoiceVM.paymentLegsModel
                                RowLayout {
                                    id: legRow
                                    objectName: "paymentLeg_" + legIndex
                                    required property int legIndex
                                    required property string method
                                    required property string account
                                    required property string amount
                                    required property bool needsAccount
                                    required property var accounts
                                    required property string unavailableText
                                    Layout.fillWidth: true
                                    layoutDirection: Qt.RightToLeft
                                    spacing: 6

                                    // Direction: fixed words, or an explicit choice for an exchange.
                                    Label {
                                        objectName: "paymentDirectionLabel"
                                        visible: legRow.legIndex === 0
                                        text: invoiceVM.paymentLabel
                                        color: invoiceVM.paymentDirection === "OUT" ? theme.priceBuy : theme.priceSell
                                        font.family: "Cairo"
                                        font.pixelSize: theme.fontSection
                                        elide: Text.ElideLeft
                                        font.bold: true
                                    }
                                    SmallButton {
                                        objectName: "directionIn"
                                        Layout.preferredHeight: 38
                                        visible: legRow.legIndex === 0 && invoiceVM.directionChoosable
                                        text: "المستلم من العميل"
                                        font.pixelSize: theme.fontBodyStrong
                                        checkedLook: invoiceVM.paymentDirection === "IN"
                                        onClicked: invoiceVM.setPaymentDirection("IN")
                                    }
                                    SmallButton {
                                        objectName: "directionOut"
                                        Layout.preferredHeight: 38
                                        visible: legRow.legIndex === 0 && invoiceVM.directionChoosable
                                        text: "المدفوع للعميل"
                                        font.pixelSize: theme.fontBodyStrong
                                        checkedLook: invoiceVM.paymentDirection === "OUT"
                                        checkedColor: theme.priceBuy
                                        onClicked: invoiceVM.setPaymentDirection("OUT")
                                    }
                                    Item { visible: legRow.legIndex > 0; Layout.preferredWidth: 20 }
                                    ChoiceCombo {
                                        id: methodCombo
                                        Layout.preferredHeight: 36
                                        Layout.minimumWidth: 0
                                        Layout.fillWidth: true
                                        objectName: "legMethod_" + legRow.legIndex
                                        popup.onAboutToShow: invoiceVM.refreshReference()
                                        Layout.preferredWidth: invoicePage.compact ? 140 : 170
                                        // All four supported methods stay visible; one without an active
                                        // account is shown dimmed and cannot be saved.
                                        model: invoiceVM.paymentMethods
                                        textRole: "text"
                                        valueRole: "code"
                                        popup.width: Math.max(width, 170)
                                        delegate: ItemDelegate {
                                            required property var modelData
                                            required property int index
                                            objectName: "legMethodOption_" + modelData.code
                                            width: methodCombo.popup.width
                                            text: modelData.available ? modelData.text : modelData.text + " • غير مفعّل"
                                            font.family: "Cairo"
                                            font.pixelSize: theme.fontSection
                                            opacity: modelData.available ? 1 : 0.55
                                            highlighted: methodCombo.highlightedIndex === index
                                        }
                                        currentIndex: {
                                            const rows = invoiceVM.paymentMethods
                                            for (let i = 0; i < rows.length; ++i)
                                                if (rows[i].code === legRow.method)
                                                    return i
                                            return -1
                                        }
                                        onActivated: invoiceVM.setLegMethod(legRow.legIndex, currentValue)
                                    }
                                    ChoiceCombo {
                                        objectName: "legAccount_" + legRow.legIndex
                                        Layout.preferredHeight: 36
                                        Layout.minimumWidth: 0
                                        Layout.fillWidth: true
                                        visible: legRow.needsAccount
                                        Layout.preferredWidth: invoicePage.compact ? 124 : 184
                                        model: legRow.accounts
                                        popup.width: Math.max(width, 200)          // full account names in the list
                                        placeholder: "اختر الحساب"
                                        currentIndex: {
                                            const rows = legRow.accounts
                                            for (let i = 0; i < rows.length; ++i)
                                                if (rows[i].id === legRow.account)
                                                    return i
                                            return -1
                                        }
                                        onActivated: invoiceVM.setLegAccount(legRow.legIndex, currentValue)
                                    }
                                    Label {
                                        objectName: "legUnavailable_" + legRow.legIndex
                                        visible: legRow.unavailableText.length > 0
                                        Layout.fillWidth: true
                                        text: legRow.unavailableText
                                        color: theme.statusWarning
                                        font.family: "Cairo"
                                        font.pixelSize: theme.fontSection
                                        elide: Text.ElideLeft
                                    }
                                    AmountField {
                                        id: legAmount
                                        Layout.preferredHeight: 38
                                        Layout.minimumWidth: 0
                                        Layout.fillWidth: true
                                        objectName: "legAmount_" + legRow.legIndex
                                        validator: RegularExpressionValidator { regularExpression: /^[0-9]{0,12}$/ }   // whole pounds only
                                        Layout.preferredWidth: invoicePage.compact ? 118 : 168
                                        placeholderText: ""
                                        font.bold: true
                                        font.pixelSize: theme.fontSection
                                        text: legRow.amount
                                        // Every keystroke recalculates at once (remaining, على العميل, Save). A value
                                        // that would exceed إجمالي الفاتورة is refused; when editing ends the field
                                        // shows the last valid value again.
                                        function commit() {
                                            if (text !== legRow.amount) {
                                                invoiceVM.setLegAmount(legRow.legIndex, text)
                                                if (text !== legRow.amount)        // refused: back to before this edit
                                                    invoiceVM.revertLegAmount(legRow.legIndex, editStart)
                                            }
                                            text = Qt.binding(function() { return legRow.amount })
                                        }
                                        onTextEdited: invoiceVM.setLegAmount(legRow.legIndex, text)
                                        onEditingFinished: commit()
                                        Connections {
                                            target: invoiceVM
                                            function onDraftReset() { legAmount.text = Qt.binding(function() { return legRow.amount }) }
                                        }
                                        onAccepted: invoicePage.startFinalize()
                                    }
                                    RemoveButton {
                                        objectName: "removeLeg_" + legRow.legIndex
                                        Layout.preferredHeight: 32
                                        visible: legRow.legIndex > 0
                                        onClicked: invoiceVM.removePaymentLeg(legRow.legIndex)
                                    }
                                    SmallButton {
                                        objectName: "payFullButton"
                                        Layout.preferredHeight: 38
                                        // Only when a full amount exists (old gold only); never a dead button.
                                        visible: legRow.legIndex === 0 && invoiceVM.fullAmountAvailable
                                        text: "كامل F8"
                                        font.pixelSize: theme.fontBody
                                        enabled: invoiceVM.fullAmountAvailable
                                        onClicked: { invoiceVM.payFullAmount(); legAmount.forceActiveFocus() }
                                    }
                                    SmallButton {
                                        objectName: "addPaymentLeg"
                                        Layout.preferredHeight: 38
                                        visible: legRow.legIndex === legRepeater.count - 1 && legRepeater.count < 3
                                        enabled: invoiceVM.canAddPayment
                                        text: invoiceVM.totalMode ? "+ إضافة" : "+ طريقة"
                                        font.pixelSize: theme.fontBodyStrong
                                        onClicked: {
                                            // Adding a leg rebuilds these rows (this button included): keep the page,
                                            // then focus the NEW leg's method once the rows exist.
                                            const page = invoicePage
                                            invoiceVM.addPaymentLeg()
                                            Qt.callLater(page.focusLastLegMethod)
                                        }
                                    }
                                    Item { Layout.fillWidth: true }
                                }
                            }
                        }
                    }

                    // The customer account is a different concept from the money above: a thin rule
                    // keeps the two blocks visually apart.
                    Rectangle {
                        objectName: "accountSeparator"
                        Layout.fillWidth: true
                        Layout.preferredHeight: 1
                        color: theme.border
                    }

                    // Line 3: the customer account. Owner request (2026-11-02): kept on the FAR physical LEFT of the money block, away from the payment amount fields,
                    // because the staff typed the paid amount here by mistake.
                    Rectangle {
                        objectName: "accountBox"
                        Layout.fillWidth: true
                        Layout.topMargin: 14
                        implicitHeight: accountTitle.implicitHeight + accountFlow.implicitHeight + 20
                        color: "transparent"
                        radius: 6
                        border.width: 1
                        border.color: theme.accountReceivable
                        Label {
                            id: accountTitle
                            objectName: "accountTitle"
                            anchors.left: parent.left
                            anchors.leftMargin: 10
                            anchors.top: parent.top
                            anchors.topMargin: 4
                            text: "حساب العميل — مديونية أو رصيد على الحساب، وليس مبلغًا مدفوعًا"
                            color: theme.accountReceivable
                            font.family: "Cairo"
                            font.pixelSize: theme.fontBody
                            font.bold: true
                        }
                        RowLayout {
                            id: accountFlow
                            objectName: "accountRow"
                            // Content-sized, inside the framed box, pinned to the physical left, apart from the payment legs.
                            anchors.left: parent.left
                            anchors.leftMargin: 10
                            anchors.top: accountTitle.bottom
                            anchors.topMargin: 4
                            width: Math.min(implicitWidth, parent.width - 20)
                            layoutDirection: Qt.RightToLeft
                            spacing: 8
                            // حساب العميل: a separate ledger entry with its own direction; it never changes
                            // the sale price, the making or the money above.
                            FieldLabel { text: "حساب العميل"; color: theme.textPrimary; font.bold: true; font.pixelSize: theme.fontBody }
                            SmallButton {
                                objectName: "accountCustomerOwes"
                                Layout.preferredHeight: 36
                                text: "على العميل"
                                font.pixelSize: theme.fontBody
                                // The account part follows the money direction: only one side is offered.
                                enabled: invoiceVM.accountDirection === "CUSTOMER_OWES"
                                checkedLook: enabled
                                checkedColor: theme.accountReceivable
                                onClicked: invoiceVM.setAccountDirection("CUSTOMER_OWES")
                            }
                            SmallButton {
                                objectName: "accountShopOwes"
                                Layout.preferredHeight: 36
                                text: "للعميل"
                                font.pixelSize: theme.fontBody
                                enabled: invoiceVM.accountDirection === "SHOP_OWES"
                                checkedLook: enabled
                                checkedColor: theme.accountPayable
                                onClicked: invoiceVM.setAccountDirection("SHOP_OWES")
                            }
                            FieldLabel { text: "المبلغ"; font.pixelSize: theme.fontBody }
                            AmountField {
                                id: accountField
                                Layout.preferredHeight: 38
                                Layout.minimumWidth: 0
                                Layout.fillWidth: true
                                objectName: "accountAmountField"
                                validator: RegularExpressionValidator { regularExpression: /^[0-9]{0,12}$/ }   // whole pounds only
                                Layout.preferredWidth: invoicePage.compact ? 104 : 130
                                placeholderText: ""
                                font.pixelSize: theme.fontSection
                                text: invoiceVM.accountAmount
                                // على العميل = total − real payments, recalculated automatically (owner rule).
                                readOnly: invoiceVM.accountAutomatic
                                function commit() {
                                    if (text !== invoiceVM.accountAmount)
                                        invoiceVM.setAccountAmount(text)
                                    text = Qt.binding(function() { return invoiceVM.accountAmount })
                                }
                                onTextEdited: if (!invoiceVM.accountAutomatic) invoiceVM.setAccountAmount(text)
                                onEditingFinished: commit()
                                onAccepted: invoicePage.startFinalize()
                            }
                            Label {
                                objectName: "requiredNow"
                                visible: text.length > 0
                                Layout.fillWidth: true
                                text: invoiceVM.requiredNowText
                                color: theme.amber
                                font.family: "Cairo"
                                font.pixelSize: theme.fontBody
                                font.bold: true
                                elide: Text.ElideLeft
                            }
                            Label {
                                objectName: "accountEffect"
                                visible: text.length > 0 && !invoiceVM.hasDifference
                                Layout.fillWidth: true
                                text: invoiceVM.accountEffectText
                                color: moneyColumn.tone
                                font.family: "Cairo"
                                font.pixelSize: theme.fontBody
                                elide: Text.ElideLeft
                            }
                            Label {
                                text: "الباقي:"
                                visible: invoiceVM.hasDifference
                                Layout.fillWidth: true
                                color: theme.amber
                                font.family: "Cairo"
                                font.pixelSize: theme.fontBodyStrong
                                font.bold: true
                                elide: Text.ElideLeft
                            }
                            Label {
                                objectName: "settlementDifference"
                                visible: invoiceVM.hasDifference
                                Layout.fillWidth: true
                                text: invoiceVM.summary.differenceAmount
                                color: theme.amber
                                font.family: "Cairo"
                                font.pixelSize: theme.fontSection
                                font.bold: true
                            }
                            SmallButton {
                                objectName: "differenceToAccount"
                                visible: invoiceVM.hasDifference
                                Layout.fillWidth: true
                                text: invoicePage.compact ? "للحساب" : "إضافته للحساب"
                                checkedColor: theme.blue
                                onClicked: invoiceVM.setSettlementChoice("ACCOUNT")
                            }
                            TextInputField {
                                id: settlementReason
                                objectName: "settlementReason"
                                visible: invoiceVM.settlementNeedsReason
                                Layout.preferredWidth: 110
                                Layout.minimumWidth: 0
                                Layout.fillWidth: true
                                width: 110
                                placeholderText: text.length > 0 ? "" : "سبب التسوية"
                                text: invoiceVM.settlementReason
                                onTextEdited: invoiceVM.setSettlementReason(text)
                            }
                            SmallButton {
                                objectName: "requestApproval"
                                visible: invoiceVM.settlementNeedsReason && !invoiceVM.approverOk && invoiceVM.settlementNeedsApproval
                                Layout.fillWidth: true
                                text: "موافقة المدير"
                                onClicked: approvalPopup.open()
                            }
                            Label {
                                objectName: "approverText"
                                visible: text.length > 0
                                Layout.fillWidth: true
                                text: invoiceVM.approverText
                                color: invoiceVM.approverOk ? theme.green : theme.red
                                font.family: "Cairo"
                                font.pixelSize: theme.fontBody
                                elide: Text.ElideLeft
                            }
                        }
                    }
                }

                Rectangle { Layout.preferredWidth: 1; Layout.fillHeight: true; color: theme.border }

                // Final action: the money direction and amount, then save (physical left).
                ColumnLayout {
                    id: finalPanel
                    objectName: "summaryDueBox"
                    property string title: invoiceVM.summary.dueLabel
                    Layout.preferredWidth: invoicePage.compact ? 200 : 240
                    // RowLayout prefers a child's implicitWidth when it is larger; the long warning
                    // texts would otherwise swallow the whole strip and crush the money column.
                    Layout.maximumWidth: invoicePage.compact ? 200 : 240
                    Layout.minimumWidth: 160
                    Layout.alignment: Qt.AlignVCenter
                    spacing: 1
                    // إجمالي الفاتورة: the commercial amount (P + L) the making is based on.
                    RowLayout {
                        Layout.fillWidth: true
                        layoutDirection: Qt.RightToLeft
                        visible: invoiceVM.invoiceTotalText.length > 0
                        Label {
                            text: "إجمالي الفاتورة"
                            color: theme.textSecondary
                            font.family: "Cairo"
                            font.pixelSize: theme.fontSection
                            font.bold: true
                        }
                        Item { Layout.fillWidth: true }
                        Label {
                            objectName: "summaryInvoiceTotal"
                            text: invoiceVM.invoiceTotalText
                            color: theme.textPrimary
                            font.family: "Cairo"
                            font.pixelSize: invoicePage.compact ? 16 : 19
                            font.bold: true
                        }
                    }
                    Label {
                        objectName: "summaryDueLabel"
                        Layout.fillWidth: true
                        text: finalPanel.title
                        color: invoiceVM.paymentDirection === "OUT" ? theme.priceBuy : theme.priceSell
                        font.family: "Cairo"
                        font.pixelSize: theme.fontSection
                        font.bold: true
                        horizontalAlignment: Text.AlignRight
                    }
                    Label {
                        objectName: "summaryDue"
                        Layout.fillWidth: true
                        text: invoiceVM.summary.dueAmount || "—"
                        color: invoiceVM.paymentDirection === "OUT" ? theme.priceBuy : theme.goldBright
                        font.family: "Cairo"
                        font.pixelSize: invoicePage.compact ? 21 : 25
                        font.bold: true
                        horizontalAlignment: Text.AlignRight
                        fontSizeMode: Text.HorizontalFit
                        minimumPixelSize: 14
                    }
                    // How the invoice total is allocated: only the methods used, then the account part.
                    Flow {
                        id: breakdownFlow
                        objectName: "paymentBreakdown"
                        Layout.fillWidth: true
                        Layout.preferredWidth: 1            // the panel keeps its own width; a long row wraps instead of pushing it
                        Layout.minimumWidth: 0
                        visible: invoiceVM.paymentBreakdown.length > 0
                        layoutDirection: Qt.RightToLeft
                        spacing: 6
                        Repeater {
                            model: invoiceVM.paymentBreakdown
                            Label {
                                required property var modelData
                                required property int index
                                objectName: "breakdownRow_" + index
                                width: Math.min(implicitWidth, breakdownFlow.width)
                                wrapMode: Text.WordWrap
                                horizontalAlignment: Text.AlignRight
                                // RLM: a row starting with "InstaPay" stays right-to-left.
                                text: "‏" + modelData.label + ": " + modelData.amount
                                color: modelData.kind === "CUSTOMER_OWES" ? theme.accountReceivable
                                     : modelData.kind === "SHOP_OWES" ? theme.accountPayable : theme.textSecondary
                                font.family: "Cairo"
                                font.pixelSize: theme.fontBody
                                font.bold: modelData.kind !== "MONEY"
                            }
                        }
                    }
                    Label {
                        objectName: "makingApprovalNote"
                        Layout.fillWidth: true
                        visible: text.length > 0
                        text: invoiceVM.makingApprovalNote
                        color: theme.statusWarning
                        font.family: "Cairo"
                        font.pixelSize: theme.fontSection
                        wrapMode: Text.WordWrap
                        horizontalAlignment: Text.AlignRight
                    }
                    // تصفير الفاتورة: the same reset as F2 فاتورة جديدة, after a confirmation.
                    SmallButton {
                        objectName: "clearInvoiceButton"
                        Layout.fillWidth: true
                        text: "تصفير الفاتورة"
                        onClicked: clearInvoiceDialog.open()
                    }
                    PrimaryButton {
                        objectName: "finalizeInvoice"
                        Layout.fillWidth: true
                        Layout.preferredHeight: 36
                        font.pixelSize: theme.fontPageTitle
                        text: invoiceVM.finalizing ? "جارٍ الحفظ…" : "حفظ F9"
                        enabled: invoiceVM.canFinalize
                        onClicked: invoicePage.startFinalize()
                    }
                }
            }
        }

    }

    Dialog {
        id: makingConfirmDialog
        objectName: "makingConfirmDialog"
        modal: true
        anchors.centerIn: parent
        width: Math.min(440, invoicePage.width - 40)
        closePolicy: Popup.CloseOnEscape
        background: Rectangle { color: theme.panel; radius: 10; border.color: theme.amber; border.width: 1 }
        contentItem: Label {
            objectName: "makingConfirmText"
            text: invoiceVM.makingConfirmText
            color: theme.textPrimary
            font.family: "Cairo"
            wrapMode: Text.WordWrap
            horizontalAlignment: Text.AlignRight
        }
        footer: RowLayout {
            layoutDirection: Qt.RightToLeft
            spacing: 8
            Item { Layout.preferredWidth: 6; Layout.preferredHeight: 48 }
            PrimaryButton {
                objectName: "makingConfirmApprove"
                text: "اعتماد البيع"
                onClicked: { invoiceVM.confirmMaking(); makingConfirmDialog.close() }
            }
            Button {
                objectName: "makingConfirmCancel"
                text: "إلغاء"
                font.family: "Cairo"
                flat: true
                onClicked: makingConfirmDialog.close()
            }
            Item { Layout.fillWidth: true }
        }
    }

    Dialog {
        id: clearInvoiceDialog
        objectName: "clearInvoiceDialog"
        modal: true
        anchors.centerIn: parent
        width: Math.min(420, invoicePage.width - 40)
        closePolicy: Popup.CloseOnEscape
        background: Rectangle { color: theme.panel; radius: 10; border.color: theme.amber; border.width: 1 }
        contentItem: Label {
            text: "سيتم مسح جميع بيانات الفاتورة الحالية. هل تريد المتابعة؟"
            color: theme.textPrimary
            font.family: "Cairo"
            wrapMode: Text.WordWrap
            horizontalAlignment: Text.AlignRight
        }
        footer: RowLayout {
            layoutDirection: Qt.RightToLeft
            spacing: 8
            Item { Layout.preferredWidth: 6; Layout.preferredHeight: 48 }
            PrimaryButton {
                objectName: "clearInvoiceConfirm"
                text: "تصفير"
                onClicked: { clearInvoiceDialog.close(); invoicePage.startNewInvoice() }
            }
            Button {
                objectName: "clearInvoiceCancel"
                text: "إلغاء"
                font.family: "Cairo"
                flat: true
                onClicked: clearInvoiceDialog.close()
            }
            Item { Layout.fillWidth: true }
        }
    }

    // ---------------------------------------------------- customer suggestions (under the typed field)
    Popup {
        id: suggestionsPopup
        objectName: "customerSuggestions"
        property var anchorField: null
        function openBelow(field) {
            var point = field.mapToItem(invoicePage, 0, field.height + 2)
            x = Math.max(8, Math.min(point.x + field.width - width, invoicePage.width - width - 8))
            y = point.y
            if (invoiceVM.customerSuggestions.length > 0)
                open()
        }
        width: 340
        height: Math.min(suggestionList.contentHeight + 12, 260)
        padding: 6
        focus: false
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
        background: Rectangle { color: theme.bgSecondary; border.color: theme.goldDark; radius: 4 }
        Connections {
            target: invoiceVM
            function onChanged() {
                var field = suggestionsPopup.anchorField
                if (suggestionsPopup.opened && invoiceVM.customerSuggestions.length === 0)
                    suggestionsPopup.close()
                else if (!suggestionsPopup.opened && field && field.activeFocus && field.text.length >= 2
                         && invoiceVM.customerSuggestions.length > 0 && invoiceVM.customerInfo.state !== "EXISTING")
                    suggestionsPopup.openBelow(field)
            }
        }
        ListView {
            id: suggestionList
            objectName: "customerSuggestionList"
            anchors.fill: parent
            clip: true
            spacing: 2
            model: invoiceVM.customerSuggestions
            Keys.onReturnPressed: invoicePage.chooseSuggestion(currentIndex)
            delegate: Rectangle {
                objectName: "customerSuggestion_" + index
                width: suggestionList.width
                height: 40
                radius: 3
                color: suggestionList.currentIndex === index && suggestionList.activeFocus ? theme.panelHover : theme.bgTertiary
                MouseArea { anchors.fill: parent; onClicked: invoicePage.chooseSuggestion(index) }
                ColumnLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 8
                    anchors.rightMargin: 8
                    spacing: 0
                    RowLayout {
                        Layout.fillWidth: true
                        layoutDirection: Qt.RightToLeft
                        Label { text: modelData.name; color: theme.textPrimary; font.family: "Cairo"; font.pixelSize: theme.fontBodyStrong; font.bold: true }
                        Item { Layout.fillWidth: true }
                        Label { text: modelData.accountText; color: theme.textPrimary; font.family: "Cairo"; font.pixelSize: theme.fontBody; font.bold: true }
                    }
                    Label {
                        Layout.fillWidth: true
                        text: [modelData.mobile, modelData.place, modelData.code, modelData.deadCash ? "⚠️ سبق شطب رصيد" : "",
                               (modelData.warnings || []).length > 0 ? "⚠️ " + modelData.warnings.join(" • ") : ""]
                              .filter(function(v) { return v.length > 0 }).join(" • ")
                        color: (modelData.deadCash || (modelData.warnings || []).length > 0) ? theme.statusWarning : theme.textMuted
                        font.family: "Cairo"
                        font.pixelSize: theme.fontCaption
                        horizontalAlignment: Text.AlignRight
                    }
                }
            }
        }
    }

    // ---------------------------------------------------- place suggestions (under the «المنطقة» box; owner 2026-12-06)
    Popup {
        id: placeSuggestionsPopup
        objectName: "placeSuggestions"
        // True from the moment the cashier types until the list is closed: a closed list (Escape, pick, leaving the box) never reopens by itself.
        property bool wanted: false
        function openBelow(field) {
            var point = field.mapToItem(invoicePage, 0, field.height + 2)
            x = Math.max(8, Math.min(point.x + field.width - width, invoicePage.width - width - 8))
            y = point.y
            if (invoiceVM.placeSuggestions.length > 0)
                open()
        }
        width: 240
        height: Math.min(placeSuggestionList.contentHeight + 12, 260)
        padding: 6
        focus: false
        closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutsideParent
        onOpenedChanged: if (!opened) wanted = false           // `opened` turns false when the closing starts; `closed` only after the exit animation
        background: Rectangle { color: theme.bgSecondary; border.color: theme.goldDark; radius: 4 }
        Connections {
            target: invoiceVM
            function onChanged() {
                if (placeSuggestionsPopup.opened && invoiceVM.placeSuggestions.length === 0)
                    placeSuggestionsPopup.close()
                else if (!placeSuggestionsPopup.opened && placeSuggestionsPopup.wanted && customerPlace.activeFocus
                         && customerPlace.text.length >= 2 && invoiceVM.placeSuggestions.length > 0)
                    placeSuggestionsPopup.openBelow(customerPlace)
            }
        }
        ListView {
            id: placeSuggestionList
            objectName: "placeSuggestionList"
            anchors.fill: parent
            clip: true
            spacing: 2
            model: invoiceVM.placeSuggestions
            Keys.onReturnPressed: invoicePage.choosePlace(currentIndex)
            Keys.onEnterPressed: invoicePage.choosePlace(currentIndex)
            Keys.onEscapePressed: {
                placeSuggestionsPopup.close()
                customerPlace.forceActiveFocus()
            }
            delegate: Rectangle {
                objectName: "placeSuggestion_" + index
                width: placeSuggestionList.width
                height: 32
                radius: 3
                color: placeSuggestionList.currentIndex === index && placeSuggestionList.activeFocus ? theme.panelHover : theme.bgTertiary
                MouseArea { anchors.fill: parent; onClicked: invoicePage.choosePlace(index) }
                RowLayout {
                    anchors.fill: parent
                    anchors.leftMargin: 8
                    anchors.rightMargin: 8
                    layoutDirection: Qt.RightToLeft
                    spacing: 8
                    Label {
                        objectName: "placeSuggestionText_" + index
                        Layout.fillWidth: true
                        text: modelData.place
                        elide: Text.ElideLeft
                        horizontalAlignment: Text.AlignRight
                        color: theme.textPrimary
                        font.family: "Cairo"
                        font.pixelSize: theme.fontBodyStrong
                        font.bold: true
                    }
                    Label {
                        objectName: "placeSuggestionCount_" + index
                        text: modelData.countText
                        color: theme.textMuted
                        font.family: "Cairo"
                        font.pixelSize: theme.fontCaption
                    }
                }
            }
        }
    }

    // ---------------------------------------------------- manager approval (settlement above the limit)
    Popup {
        id: approvalPopup
        objectName: "approvalPopup"
        modal: true
        anchors.centerIn: parent
        width: 300
        padding: 14
        onOpened: { approverPassword.text = ""; approverUser.forceActiveFocus() }
        background: Rectangle { color: theme.bgSecondary; border.color: theme.amber; radius: theme.radiusSmall }
        ColumnLayout {
            anchors.fill: parent
            spacing: 6
            Label { Layout.fillWidth: true; text: "موافقة المدير على التسوية"; color: theme.amber; font.family: "Cairo"; font.pixelSize: theme.fontSection; font.bold: true; horizontalAlignment: Text.AlignRight }
            TextInputField { id: approverUser; objectName: "approverUser"; Layout.fillWidth: true; placeholderText: text.length > 0 ? "" : "اسم المستخدم" }
            TextInputField { id: approverPassword; objectName: "approverPassword"; Layout.fillWidth: true; echoMode: TextInput.Password; placeholderText: text.length > 0 ? "" : "كلمة المرور"; onAccepted: approveButton.clicked() }
            RowLayout {
                Layout.fillWidth: true
                layoutDirection: Qt.RightToLeft
                PrimaryButton {
                    id: approveButton
                    objectName: "approverConfirm"
                    text: "موافقة"
                    onClicked: {
                        invoiceVM.verifyApprover(approverUser.text, approverPassword.text)
                        approverPassword.text = ""
                        approvalPopup.close()
                    }
                }
                Button { text: "إلغاء"; flat: true; font.family: "Cairo"; onClicked: approvalPopup.close() }
                Item { Layout.fillWidth: true }
            }
        }
    }

    // ---------------------------------------------------- one confirmation panel
    Dialog {
        id: confirmDialog
        objectName: "confirmFinalizeDialog"
        readonly property bool acknowledged: (!invoiceVM.requiresPriceAcknowledgement || staleCheck.checked)
                                             && (!invoiceVM.requiresDeadCashConfirmation || deadCashCheck.checked)
        function confirm(wantPrint) {
            if (!acknowledged || !invoiceVM.canFinalize)
                return
            close()
            invoiceVM.finalizeInvoice(staleCheck.checked, deadCashCheck.checked, !!wantPrint,
                                      !!wantPrint && invoiceVM.mixed && saleTotalCheck.checked)
        }
        title: "حفظ الفاتورة"
        modal: true
        anchors.centerIn: parent
        width: Math.min(460, invoicePage.width - 40)
        padding: 14
        font.family: "Cairo"
        onOpened: { billPrinterMissing.text = ""; confirmButton.forceActiveFocus() }
        onClosed: invoicePage.focusBarcode()
        header: Label {
            text: confirmDialog.title
            color: theme.gold
            font.family: "Cairo"
            font.pixelSize: theme.fontSection
            font.bold: true
            horizontalAlignment: Text.AlignRight
            topPadding: 12
            leftPadding: 14
            rightPadding: 14
        }
        background: Rectangle {
            color: theme.bgSecondary
            border.color: theme.goldDark
            radius: theme.radiusSmall
        }
        contentItem: ColumnLayout {
            spacing: 4
            Repeater {
                model: [["سعر البيع الفعلي", invoiceVM.saleCount > 0 ? invoiceVM.summary.saleTotal : ""],
                        ["صافي الكسر", invoiceVM.oldGoldCount > 0 ? invoiceVM.summary.oldGoldTotal : ""],
                        ["متوسط المصنعية", invoiceVM.summary.averageMaking],
                        [invoiceVM.summary.paidLabel, invoiceVM.summary.paidAmount],
                        [invoiceVM.settlementChoice === "SETTLE" ? "تنازل من العميل"
                                                                 : invoiceVM.summary.remainingLabel,
                         invoiceVM.settlementChoice === "SETTLE" ? invoiceVM.summary.differenceAmount
                                                                 : invoiceVM.summary.remainingAmount]]
                delegate: RowLayout {
                    Layout.fillWidth: true
                    visible: (modelData[1] || "").length > 0 || index === 4
                    layoutDirection: Qt.RightToLeft
                    Label {
                        text: modelData[0]
                        color: theme.textMuted
                        font.family: "Cairo"
                        font.pixelSize: theme.fontBodyStrong
                    }
                    Item { Layout.fillWidth: true }
                    Label {
                        text: modelData[1] || ""
                        color: index === 3 ? theme.goldBright : theme.textPrimary
                        font.family: "Cairo"
                        font.pixelSize: index === 3 ? theme.fontPageTitle : theme.fontSection
                        font.bold: true
                    }
                }
            }
            // Old gold only: what was not paid and not put on the customer account is waived by the customer.
            Label {
                objectName: "settlementWaiverWarning"
                Layout.fillWidth: true
                visible: invoiceVM.settlementWarning.length > 0
                wrapMode: Text.WordWrap
                text: "⚠ " + invoiceVM.settlementWarning
                color: theme.amber
                font.family: "Cairo"
                font.pixelSize: theme.fontBodyStrong
                font.bold: true
                horizontalAlignment: Text.AlignRight
            }
            CheckBox {
                id: staleCheck
                objectName: "staleAcknowledge"
                Layout.fillWidth: true
                visible: invoiceVM.requiresPriceAcknowledgement
                text: "أسعار الذهب غير محدثة — أوافق على الحفظ بهذه الأسعار"
                font.family: "Cairo"
                LayoutMirroring.enabled: true
            }
            // حفظ وطباعة needs a usable Bill printer: said BEFORE anything is saved.
            RowLayout {
                objectName: "billPrinterMissingRow"
                Layout.fillWidth: true
                visible: billPrinterMissing.text.length > 0
                layoutDirection: Qt.RightToLeft
                spacing: 8
                Label {
                    id: billPrinterMissing
                    objectName: "billPrinterMissing"
                    Layout.fillWidth: true
                    wrapMode: Text.WordWrap
                    color: theme.statusWarning
                    font.family: "Cairo"
                    font.pixelSize: theme.fontBody
                    font.bold: true
                    horizontalAlignment: Text.AlignRight
                }
                SmallButton {
                    objectName: "openPrintingSettings"
                    text: "إعدادات الطباعة"
                    font.pixelSize: theme.fontTableHeader
                    onClicked: { confirmDialog.close(); invoiceVM.openPrintingSettings() }
                }
            }
            // A sale with the customer's old gold: the paper may show the FULL sale total (the customer asked); the saved invoice is the same.
            CheckBox {
                id: saleTotalCheck
                objectName: "printSaleTotal"
                Layout.fillWidth: true
                visible: invoiceVM.mixed && invoiceVM.printable
                text: "اطبع إجمالي البيع كامل (بدون خصم الكسر)"
                font.family: "Cairo"
                LayoutMirroring.enabled: true
            }
            CheckBox {
                id: deadCashCheck
                objectName: "deadCashAcknowledge"
                Layout.fillWidth: true
                visible: invoiceVM.requiresDeadCashConfirmation
                text: "العميل عليه ديون معدومة — أؤكد تسجيل المتبقي على حسابه"
                font.family: "Cairo"
                LayoutMirroring.enabled: true
            }
        }
        footer: RowLayout {
            layoutDirection: Qt.RightToLeft
            spacing: 8
            Item { Layout.preferredWidth: 6; Layout.preferredHeight: 52 }
            // Owner decision (2026-10-31): when the invoice is printable, «حفظ وطباعة» is the DEFAULT action
            // (the highlighted button and Enter); «حفظ فقط» stays one click away. An old-gold-only
            // invoice has nothing to print, so its single button is a plain save.
            PrimaryButton {
                id: confirmButton
                objectName: invoiceVM.printable ? "confirmSaveAndPrint" : "confirmFinalize"
                text: invoiceVM.printable ? "حفظ وطباعة (Enter)" : "حفظ (Enter)"
                Layout.preferredWidth: Math.max(150, implicitWidth)       // never «حفظ وطباعة (Ent…»: the bold label needs more than 150 px
                enabled: confirmDialog.acknowledged
                function act() {
                    if (!invoiceVM.printable) { confirmDialog.confirm(false); return }
                    // No Bill printer: say so and save nothing (حفظ فقط still works).
                    billPrinterMissing.text = invoiceVM.billPrinterProblem()
                    if (billPrinterMissing.text.length === 0)
                        confirmDialog.confirm(true)
                }
                onClicked: act()
                Keys.onReturnPressed: act()
                Keys.onEnterPressed: act()
            }
            SmallButton {
                objectName: invoiceVM.printable ? "confirmFinalize" : "confirmSaveOnlyHidden"
                visible: invoiceVM.printable           // old gold only: save only, there is nothing to print
                text: "حفظ فقط"
                Layout.preferredWidth: 100
                enabled: confirmDialog.acknowledged
                onClicked: confirmDialog.confirm(false)
            }
            Button {
                objectName: "confirmBack"
                text: "إلغاء (Esc)"
                font.family: "Cairo"
                flat: true
                onClicked: confirmDialog.close()
            }
            Item { Layout.fillWidth: true }
        }
    }
}
