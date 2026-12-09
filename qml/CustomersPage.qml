import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Item {
    id: customersPage
    objectName: "customersPage"
    property string pageTitle: ""
    property int historyTab: 0
    property bool skipEntryRefresh: false
    property bool showProfile: false
    function revealDetails() {
        historyTab = 0
        customerBodyScroll.contentItem.contentY = Math.max(0, customerProfileCard.y)
    }
    readonly property var customer: customerVM.selectedCustomer || ({})
    readonly property var statement: customerVM.statementSummary || ({})
    readonly property var filterTypes: [{"id": 0, "label": "كل أنواع العملاء"}].concat(customerVM.customerTypes)

    // كشف الحساب / الفواتير live inside the customer's file: the account view model follows the selected customer.
    function showAccountTab(tab) {
        customersPage.historyTab = tab
        var id = customerVM.selectedCustomerId
        if (id && (!customerAccountVM.isOpen || customerAccountVM.customerId !== id))
            customerAccountVM.open(id)
        if (customerAccountVM.isOpen)
            customerAccountVM.setTab(tab === 3 ? 1 : 0)
    }
    Connections {
        target: customerVM
        function onSelectionChanged() {
            if (customersPage.visible && customerVM.selectedCustomerId
                    && (customersPage.historyTab === 0 || customersPage.historyTab === 3))
                customersPage.showAccountTab(customersPage.historyTab)
        }
    }

    function initialize() {
        if (visible) {
            if (skipEntryRefresh) { skipEntryRefresh = false; customerVM.refreshList(); return }
            customerVM.refresh()
            customerAccountVM.refresh()
        }
    }

    function typeIndex(rows, typeId) {
        for (var i = 0; i < rows.length; ++i) {
            if (rows[i].id === typeId)
                return i
        }
        return 0
    }

    function applyFilters() {
        customerVM.setFilters(
            customerStatusFilter.currentValue || "ALL",
            customerTypeFilter.currentValue || 0,
            customerBalanceFilter.currentValue || "ALL"
        )
    }

    function requestStatusChange() {
        var customerId = customerVM.selectedCustomerId
        // Refresh the profile and warnings immediately before confirmation.
        if (!customerVM.selectCustomer(customerId))
            return
        customerStatusDialog.customerId = customerId
        customerStatusDialog.customerName = String(customerVM.selectedCustomer.name || "")
        customerStatusDialog.deactivating = !!customerVM.selectedCustomer.is_active
        customerStatusDialog.hasBalance = !!customerVM.selectedCustomer.balance_nonzero
        customerStatusDialog.balanceText = String(customerVM.selectedCustomer.balance_text || "")
        customerStatusDialog.balanceMeaning = String(customerVM.selectedCustomer.balance_meaning || "")
        customerStatusDialog.flagCount = customerVM.activeFlags.length
        customerVM.clearActionMessage()
        customerStatusDialog.open()
    }

    onVisibleChanged: initialize()
    Component.onCompleted: initialize()

    ColumnLayout {
        anchors.fill: parent
        anchors.margins: 16
        spacing: 9

        RowLayout {
            Layout.fillWidth: true
            CustomerButton {
                text: "\u0643\u0634\u0641 \u062d\u0633\u0627\u0628 / \u062a\u0633\u0648\u064a\u0629"
                enabled: !!customerVM.selectedCustomerId
                onClicked: { customersPage.showProfile = false; customersPage.revealDetails(); customersPage.showAccountTab(0) }
            }
            CustomerButton {
                objectName: "addCustomerButton"
                text: "إضافة عميل"
                enabled: !customerVM.busy
                onClicked: customerFormDialog.openCreate()
            }
            CustomerButton {
                text: "تحديث"
                enabled: !customerVM.busy
                onClicked: customerVM.refresh()
            }
            CustomerButton {
                objectName: "writeoffListButton"
                text: "المشطوب"
                enabled: !customerVM.busy
                onClicked: { customerVM.loadWriteoffList(); writeoffListDialog.open() }
            }
            Item { Layout.fillWidth: true }
            CustomerLabel {
                value: customerVM.busy ? "جارٍ التحميل…" : "بيانات العملاء وحساباتهم"
                color: theme.gold
                font.pixelSize: theme.fontPageTitle
                font.bold: true
            }
        }

        RowLayout {
            Layout.fillWidth: true
            Item { Layout.fillWidth: true }
            CustomerPicker {
                objectName: "customersQuickPicker"
                Layout.fillWidth: true
                Layout.fillHeight: false
                Layout.maximumHeight: implicitHeight
                Layout.maximumWidth: 580
                placeholderText: "ابحث واختر عميلاً لفتح ملفه"
                onCustomerSelected: function(customerId) {
                    customersPage.historyTab = 0
                    customerVM.selectCustomer(customerId)
                }
            }
            CustomerLabel {
                value: "انتقال إلى عميل"
                color: theme.textSecondary
            }
        }

        RowLayout {
            Layout.fillWidth: true
            CustomerButton {
                text: "مسح البحث"
                enabled: !customerVM.busy
                onClicked: {
                    customerSearchField.clear()
                    customerVM.clearSearch()
                }
            }
            CustomerButton {
                text: "بحث"
                enabled: !customerVM.busy
                onClicked: customerVM.search(customerSearchField.text)
            }
            CustomerField {
                id: customerSearchField
                objectName: "customerSearchField"
                Layout.fillWidth: true
                placeholderText: "بحث بالاسم أو الهاتف أو المكان أو الكود أو رقم العميل"
                maximumLength: 255
                onAccepted: customerVM.search(text)
            }
        }

        RowLayout {
            Layout.fillWidth: true
            CustomerButton {
                text: "إلغاء الفلاتر"
                enabled: !customerVM.busy
                onClicked: {
                    customerSearchField.clear()
                    customerStatusFilter.currentIndex = 0
                    customerTypeFilter.currentIndex = 0
                    customerBalanceFilter.currentIndex = 0
                    customerVM.resetFilters()
                }
            }
            CustomerCombo {
                id: customerBalanceFilter
                objectName: "customerBalanceFilter"
                Layout.fillWidth: true
                model: [
                    {"label": "كل الأرصدة", "value": "ALL"},
                    {"label": "على العميل للمحل", "value": "CUSTOMER_OWES_SHOP"},
                    {"label": "للعميل عند المحل", "value": "SHOP_OWES_CUSTOMER"},
                    {"label": "الحساب متزن", "value": "SETTLED"}
                ]
                enabled: !customerVM.busy
                onActivated: customersPage.applyFilters()
            }
            CustomerCombo {
                id: customerTypeFilter
                objectName: "customerTypeFilter"
                Layout.preferredWidth: 150
                model: customersPage.filterTypes
                valueRole: "id"
                enabled: !customerVM.busy
                onActivated: customersPage.applyFilters()
            }
            CustomerCombo {
                id: customerStatusFilter
                objectName: "customerStatusFilter"
                Layout.preferredWidth: 150
                model: [
                    {"label": "كل العملاء", "value": "ALL"},
                    {"label": "النشطون فقط", "value": "ACTIVE"},
                    {"label": "غير النشطين فقط", "value": "INACTIVE"}
                ]
                enabled: !customerVM.busy
                onActivated: customersPage.applyFilters()
            }
        }

        CustomerMessageBox { message: customerVM.errorMessage }
        CustomerMessageBox {
            message: customerVM.actionMessage
            success: customerVM.actionSuccess
        }

        ScrollView {
            id: customerBodyScroll
            objectName: "customerBodyScroll"
            implicitHeight: 0
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff

            GridLayout {
                id: customerBody
                width: customerBodyScroll.availableWidth
                columns: width >= 950 ? 2 : 1
                layoutDirection: Qt.RightToLeft
                columnSpacing: 12
                rowSpacing: 12
                readonly property bool wide: columns === 2

                CustomerCard {
                    Layout.fillWidth: true
                    Layout.preferredWidth: customerBody.wide ? customerBody.width * 0.42 : customerBody.width
                    Layout.alignment: Qt.AlignTop
                    Layout.preferredHeight: Math.max(300, customerBodyScroll.availableHeight)
                    ColumnLayout {
                        anchors.fill: parent
                        anchors.margins: 12
                        spacing: 8
                        CustomerLabel {
                            Layout.fillWidth: true
                            value: "العملاء — " + customerVM.customerCount + " في هذه الصفحة"
                            color: theme.gold
                            font.bold: true
                        }
                        ListView {
                            id: customerList
                            objectName: "customerList"
                            Layout.fillWidth: true
                            Layout.fillHeight: true
                            clip: true
                            spacing: 7
                            model: customerVM.customers
                            ScrollBar.vertical: ScrollBar {}
                            delegate: CustomerCard {
                                required property var modelData
                                width: customerList.width - 12
                                // Compact: two lines (identity / contact + balance) instead of eight.
                                height: customerRow.implicitHeight + 12
                                color: customerVM.selectedCustomerId === modelData.id ? theme.bgTertiary : theme.bgPrimary
                                border.color: customerVM.selectedCustomerId === modelData.id ? theme.gold : theme.border
                                ColumnLayout {
                                    id: customerRow
                                    anchors.fill: parent
                                    anchors.topMargin: 6
                                    anchors.bottomMargin: 6
                                    anchors.leftMargin: 10
                                    anchors.rightMargin: 10
                                    spacing: 1
                                    RowLayout {
                                        Layout.fillWidth: true
                                        layoutDirection: Qt.RightToLeft
                                        spacing: 8
                                        CustomerLabel {
                                            objectName: "customerRowName"
                                            Layout.fillWidth: true
                                            value: String(modelData.name || "")
                                            font.bold: true
                                            font.pixelSize: theme.fontBodyStrong
                                            wrapMode: Text.NoWrap
                                            elide: Text.ElideLeft
                                        }
                                        CustomerLabel {
                                            value: "#" + modelData.id + "  ·  " + (modelData.customer_code || "—")
                                            color: theme.gold
                                            font.pixelSize: theme.fontTableHeader
                                            wrapMode: Text.NoWrap
                                        }
                                        CustomerLabel {
                                            value: String(modelData.status_label || "")
                                            color: modelData.is_active ? theme.green : theme.textMuted
                                            font.pixelSize: theme.fontTableHeader
                                            wrapMode: Text.NoWrap
                                        }
                                    }
                                    RowLayout {
                                        Layout.fillWidth: true
                                        layoutDirection: Qt.RightToLeft
                                        spacing: 8
                                        CustomerLabel {
                                            objectName: "customerRowContact"
                                            Layout.fillWidth: true
                                            value: [modelData.mobile, modelData.type_label, modelData.place]
                                                   .filter(function(v) { return v && String(v).length > 0 }).join("  ·  ") || "—"
                                            color: theme.textSecondary
                                            font.pixelSize: theme.fontTableHeader
                                            wrapMode: Text.NoWrap
                                            elide: Text.ElideLeft
                                        }
                                        CustomerLabel {
                                            value: "آخر حركة: " + (modelData.last_transaction_text || "—")
                                            color: theme.textMuted
                                            font.pixelSize: theme.fontTableHeader
                                            wrapMode: Text.NoWrap
                                            elide: Text.ElideLeft
                                            Layout.maximumWidth: 150
                                        }
                                        CustomerLabel {
                                            objectName: "customerRowBalance"
                                            value: String(modelData.balance_text || "") + " — " + (modelData.balance_meaning || "")
                                            color: modelData.balance_nonzero ? theme.gold : theme.green
                                            font.pixelSize: theme.fontBody
                                            font.bold: true
                                            wrapMode: Text.NoWrap
                                        }
                                    }
                                }
                                MouseArea {
                                    anchors.fill: parent
                                    enabled: !customerVM.busy
                                    cursorShape: Qt.PointingHandCursor
                                    onClicked: {
                                        customersPage.historyTab = 0
                                        customerVM.selectCustomer(modelData.id)
                                    }
                                }
                            }
                            CustomerLabel {
                                anchors.fill: parent
                                anchors.margins: 12
                                visible: customerList.count === 0
                                value: customerVM.busy ? "جارٍ تحميل العملاء…" : customerVM.errorMessage.length ? "تعذر تحميل قائمة العملاء." : "لا توجد نتائج مطابقة."
                                color: theme.textMuted
                            }
                        }
                        RowLayout {
                            Layout.fillWidth: true
                            CustomerButton {
                                text: "التالي"
                                enabled: !customerVM.busy && customerVM.hasMoreCustomers
                                onClicked: customerVM.loadPage(customerVM.page + 1)
                            }
                            CustomerLabel {
                                Layout.fillWidth: true
                                value: "صفحة " + customerVM.page + " · حتى " + customerVM.pageSize + " عميل"
                                color: theme.textMuted
                                font.pixelSize: theme.fontTableHeader
                            }
                            CustomerButton {
                                text: "السابق"
                                enabled: !customerVM.busy && customerVM.page > 1
                                onClicked: customerVM.loadPage(customerVM.page - 1)
                            }
                        }
                    }
                }

                CustomerCard {
                    id: customerProfileCard
                    objectName: "customerProfileCard"
                    Layout.fillWidth: true
                    Layout.alignment: Qt.AlignTop
                    Layout.preferredWidth: customerBody.wide ? customerBody.width * 0.58 : customerBody.width
                    Layout.preferredHeight: Math.max(680, customerProfile.implicitHeight + 24)
                    ColumnLayout {
                        id: customerProfile
                        anchors.left: parent.left
                        anchors.right: parent.right
                        anchors.top: parent.top
                        anchors.margins: 12
                        spacing: 8
                        CustomerLabel {
                            objectName: "customerProfileName"
                            Layout.fillWidth: true
                            value: customerVM.hasSelection ? String(customersPage.customer.name || "") : "ملف العميل"
                            color: theme.gold
                            font.pixelSize: theme.fontPageTitle
                            font.bold: true
                        }
                        // رصيد قديم من دفتر ورقي: right under the customer's name (owner request); the dialog lives in the account page below.
                        RowLayout {
                            Layout.fillWidth: true
                            visible: typeof customerAccountVM !== "undefined" && customerAccountVM.isOpen && customerAccountVM.canLegacy
                            CustomerButton {
                                objectName: "customerProfileLegacy"
                                text: "إضافة رصيد قديم"
                                enabled: !customerVM.busy && !customerAccountVM.busy
                                onClicked: customerAccountHost.openLegacy()
                            }
                            CustomerLabel {
                                Layout.fillWidth: true
                                value: "رصيد من دفتر ورقي على العميل أو له، بدون أي حركة في الخزنة أو البنوك."
                                color: theme.textMuted
                                font.pixelSize: theme.fontTableHeader
                            }
                        }
                        CustomerMessageBox { message: customerVM.profileErrorMessage }
                        CustomerLabel {
                            Layout.fillWidth: true
                            visible: !customerVM.hasSelection
                            value: "اختر عميلاً من القائمة لعرض بياناته ورصيده وسجله."
                            color: theme.textMuted
                        }
                        ColumnLayout {
                            Layout.fillWidth: true
                            visible: customerVM.hasSelection || customerAccountVM.isOpen
                            spacing: 5
                            RowLayout {
                                Layout.fillWidth: true
                                CustomerButton {
                                    text: "تعديل البيانات"
                                    enabled: !customerVM.busy
                                    onClicked: customerFormDialog.openEdit(customerVM.selectedCustomerId)
                                }
                                CustomerButton {
                                    objectName: "customerMergeButton"
                                    text: "دمج / حذف"
                                    visible: customerVM.canMergeCustomers
                                    enabled: !customerVM.busy
                                    onClicked: if (customerVM.openMerge()) customerMergeDialog.begin()
                                }
                                CustomerButton {
                                    objectName: "customerStatusButton"
                                    text: customersPage.customer.is_active ? "تعطيل العميل" : "إعادة التفعيل"
                                    enabled: !customerVM.busy
                                    onClicked: customersPage.requestStatusChange()
                                }
                                CustomerLabel {
                                    Layout.fillWidth: true
                                    value: String(customersPage.customer.status_label || "")
                                    color: customersPage.customer.is_active ? theme.green : theme.textMuted
                                }
                            }
                            CustomerLabel {
                                objectName: "customerCompactFacts"
                                Layout.fillWidth: true
                                value: "رقم " + String(customersPage.customer.id || "") + "  ·  " + String(customersPage.customer.customer_code || "")
                                       + "  ·  " + String(customersPage.customer.type_label || "—")
                                       + "  ·  " + String(customersPage.customer.mobile || "—")
                                       + "  ·  " + String(customersPage.customer.place || "—")
                                color: theme.textSecondary
                                font.pixelSize: theme.fontBody
                            }
                            CustomerLabel {
                                Layout.fillWidth: true
                                value: "آخر حركة مالية: " + String(customersPage.customer.last_transaction_text || "—")
                                color: theme.textMuted
                                font.pixelSize: theme.fontTableHeader
                            }
                            CustomerLabel {
                                Layout.fillWidth: true
                                value: "الرصيد: " + (customersPage.customer.balance_text || "—") + " — " + (customersPage.customer.balance_meaning || "")
                                color: customersPage.customer.balance_nonzero ? theme.gold : theme.green
                                font.bold: true
                            }
                            CustomerCard {
                                objectName: "deadCashWarningBanner"
                                Layout.fillWidth: true
                                visible: !!customersPage.customer.has_dead_cash_history || !!customersPage.customer.has_active_dead_cash_warning
                                implicitHeight: deadCashBannerColumn.implicitHeight + 16
                                color: theme.bgPrimary
                                border.color: customersPage.customer.dead_cash_attention ? theme.amber : theme.border
                                ColumnLayout {
                                    id: deadCashBannerColumn
                                    anchors.fill: parent
                                    anchors.margins: 8
                                    spacing: 2
                                    CustomerLabel {
                                        objectName: "deadCashWarningText"
                                        Layout.fillWidth: true
                                        value: String(customersPage.customer.dead_cash_message || "")
                                        color: customersPage.customer.dead_cash_attention ? theme.amber : theme.textMuted
                                        font.bold: true
                                    }
                                    CustomerLabel {
                                        objectName: "deadCashSummaryText"
                                        Layout.fillWidth: true
                                        visible: (customerVM.deadCashSummary.count || 0) > 0
                                        value: (customerVM.deadCashSummary.countText || "") + "  |  " + (customerVM.deadCashSummary.totalText || "")
                                               + "  |  " + (customerVM.deadCashSummary.lastText || "")
                                        color: theme.textSecondary
                                        font.pixelSize: theme.fontTableHeader
                                    }
                                    CustomerLabel {
                                        Layout.fillWidth: true
                                        visible: !!customerVM.deadCashSummary.reversedText
                                        value: customerVM.deadCashSummary.reversedText || ""
                                        color: theme.textMuted
                                        font.pixelSize: theme.fontCaption
                                    }
                                }
                            }
                            CustomerDetail {
                                Layout.fillWidth: true
                                caption: "ملاحظات"
                                value: String(customersPage.customer.notes || "")
                            }
                            CustomerLabel {
                                Layout.fillWidth: true
                                visible: (customersPage.customer.active_warning_count || 0) > 0
                                value: "تنبيه: لدى العميل " + (customersPage.customer.active_warning_count || 0) + " تحذير نشط. راجع تبويب التحذيرات."
                                color: theme.amber
                            }
                            CustomerDetail {
                                Layout.fillWidth: true
                                caption: "التحذيرات النشطة"
                                captionWidth: 135
                                value: String(customersPage.customer.active_warning_count || 0)
                            }
                            RowLayout {
                                id: customerHistoryTabs
                                Layout.fillWidth: true
                                layoutDirection: Qt.RightToLeft
                                CustomerButton {
                                    objectName: "customerStatementTab"
                                    Layout.fillWidth: true
                                    text: "كشف الحساب"
                                    checked: customersPage.historyTab === 0
                                    onClicked: customersPage.showAccountTab(0)
                                }
                                CustomerButton {
                                    objectName: "customerWarningsTab"
                                    Layout.fillWidth: true
                                    text: "التحذيرات"
                                    checked: customersPage.historyTab === 1
                                    onClicked: customersPage.historyTab = 1
                                }
                                CustomerButton {
                                    objectName: "deadCashHistoryTab"
                                    Layout.fillWidth: true
                                    visible: customerVM.canViewDeadCash        // detail needs DEAD_CASH_VIEW
                                    text: "الرصيد المشطوب"
                                    checked: customersPage.historyTab === 2
                                    onClicked: customersPage.historyTab = 2
                                }
                                CustomerButton {
                                    objectName: "customerInvoicesHistoryTab"
                                    Layout.fillWidth: true
                                    text: "الفواتير"
                                    checked: customersPage.historyTab === 3
                                    onClicked: customersPage.showAccountTab(3)
                                }
                            }
                            CustomerLabel {
                                Layout.fillWidth: true
                                value: "السجل للعرض فقط"
                                color: theme.textMuted
                                font.pixelSize: theme.fontCaption
                            }
                        CustomerAccountPage {
                            id: customerAccountHost
                            embedded: true
                            Layout.fillWidth: true
                            Layout.preferredHeight: Math.max(380, customerBodyScroll.availableHeight - 330)   // fills the free space of a tall window; never below 380, the lists scroll inside
                            color: "transparent"
                            visible: typeof customerAccountVM !== "undefined" && customerAccountVM.isOpen && (customersPage.historyTab === 0 || customersPage.historyTab === 3)
                                    onInvoiceRequested: function(invoiceId) {
                                        root.currentPage = 1
                                        billingWorkspace.currentTab = 1
                                        invoiceHistoryVM.openInvoice(invoiceId)
                                    }
                                    onCorrectionRequested: function(settlementId) {
                                        root.currentPage = 1
                                        correctionVM.openCustomerSettlement(settlementId)
                                    }
                                    onDepositCorrectionRequested: function(depositId) {
                                        root.currentPage = 1
                                        correctionVM.openCustomerDeposit(depositId)
                                    }
                                    // The ONE write-off flow (customerVM.openWriteOff / writeOffDialog) acts on customerVM's selection,
                                    // so it is pinned to the account's immutable customer id first; any mismatch refuses to open it.
                                    // عكس الشطب from the write-off row itself: the ONE existing reversal dialog (reason + password).
                                    onDeadCashReversalRequested: function(customerId, deadCashId, reference, amountText) {
                                        if (!customerId || customerAccountVM.customerId !== customerId)
                                            return
                                        if (customerVM.selectedCustomerId !== customerId && !customerVM.selectCustomer(customerId))
                                            return
                                        if (customerVM.selectedCustomerId !== customerId || !customerVM.canReverseDeadCash)
                                            return
                                        reverseDeadCashDialog.begin(deadCashId, reference, amountText)
                                    }
                                    onDeadCashRequested: function(customerId) {
                                        if (!customerId || customerAccountVM.customerId !== customerId)
                                            return
                                        if (customerVM.selectedCustomerId !== customerId && !customerVM.selectCustomer(customerId))
                                            return
                                        if (customerVM.selectedCustomerId !== customerId || customerAccountVM.customerId !== customerId)
                                            return
                                        if (!customerVM.canWriteOff)
                                            return
                                        if (customerVM.openWriteOff() && customerVM.selectedCustomerId === customerId)
                                            writeOffDialog.begin()
                                        else
                                            customerVM.closeWriteOff()
                                    }
                                }
                            // التحذيرات: the owner's ticks — each ticked warning shows beside the customer when the name is entered in a new invoice.
                            CustomerCard {
                                objectName: "customerWarningsPanel"
                                Layout.fillWidth: true
                                visible: customersPage.historyTab === 1 && customerVM.canManageWarnings
                                implicitHeight: warningsColumn.implicitHeight + 20
                                color: theme.bgPrimary
                                ColumnLayout {
                                    id: warningsColumn
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    spacing: 4
                                    Repeater {
                                        id: warningChecks
                                        model: customerVM.warningOptions
                                        delegate: CheckBox {
                                            required property var modelData
                                            objectName: "warningCheck_" + modelData.code
                                            property string code: modelData.code
                                            checked: modelData.checked
                                            text: modelData.label
                                            font.family: "Cairo"
                                            contentItem: CustomerLabel {
                                                value: parent.text
                                                color: theme.textPrimary
                                                leftPadding: parent.indicator.width + 8
                                            }
                                        }
                                    }
                                    CustomerButton {
                                        objectName: "saveWarningsButton"
                                        text: "حفظ التحذيرات"
                                        enabled: !customerVM.busy
                                        onClicked: {
                                            var picked = []
                                            for (var i = 0; i < warningChecks.count; ++i) {
                                                var item = warningChecks.itemAt(i)
                                                if (item && item.checked) picked.push(item.code)
                                            }
                                            customerVM.saveWarnings(picked.join(","))
                                        }
                                    }
                                }
                            }
                            // الرصيد المشطوب: turn the Dead Cash warning off (the write-offs and the ledger stay as they are).
                            CustomerButton {
                                objectName: "clearDeadCashWarningButton"
                                Layout.fillWidth: true
                                visible: customersPage.historyTab === 2 && customerVM.hasDeadCashWarning
                                enabled: !customerVM.busy
                                text: "تعطيل تحذير الرصيد المشطوب لهذا العميل"
                                onClicked: customerVM.clearDeadCashWarning()
                            }
                            ListView {
                                id: customerHistory
                                visible: customersPage.historyTab === 1 || customersPage.historyTab === 2
                                objectName: "customerHistory"
                                Layout.fillWidth: true
                                Layout.preferredHeight: customersPage.historyTab === 0 ? 330 : 245
                                clip: true
                                spacing: 6
                                model: customersPage.historyTab === 0 ? customerVM.transactions : customersPage.historyTab === 1 ? customerVM.activeFlags : customerVM.deadCashHistory
                                ScrollBar.vertical: ScrollBar {}
                                delegate: CustomerCard {
                                    required property var modelData
                                    width: customerHistory.width - 12
                                    height: customerHistoryRow.implicitHeight + 20
                                    color: theme.bgPrimary
                                    ColumnLayout {
                                        id: customerHistoryRow
                                        anchors.fill: parent
                                        anchors.margins: 10
                                        spacing: 3
                                        CustomerLabel {
                                            Layout.fillWidth: true
                                            value: customersPage.historyTab === 0
                                                   ? (modelData.type_label || "حركة") + " — " + (modelData.amount_text || "—")
                                                   : customersPage.historyTab === 1
                                                     ? (modelData.type_label || "تحذير") + " — " + (modelData.severity_label || "")
                                                     : "المبلغ المشطوب: " + (modelData.amount_text || "—") + " — " + (modelData.status_label || "")
                                            color: customersPage.historyTab === 1 ? theme.amber : theme.gold
                                            font.bold: true
                                        }
                                        CustomerLabel {
                                            Layout.fillWidth: true
                                            value: customersPage.historyTab === 2
                                                   ? (modelData.reference || "") + "  |  " + (modelData.date_text || "—")
                                                   : "رقم السجل: " + modelData.id + "  |  " + (modelData.occurred_at || modelData.created_at || "—")
                                            color: theme.textMuted
                                            font.pixelSize: theme.fontTableHeader
                                        }
                                        CustomerLabel {
                                            Layout.fillWidth: true
                                            visible: customersPage.historyTab === 0
                                            value: "المرجع: " + (modelData.reference_code || modelData.reference_id || "—")
                                            color: theme.textSecondary
                                            font.pixelSize: theme.fontCaption
                                        }
                                        CustomerLabel {
                                            Layout.fillWidth: true
                                            visible: customersPage.historyTab === 0
                                            value: String(modelData.direction_label || "")
                                            color: theme.textSecondary
                                        }
                                        CustomerLabel {
                                            Layout.fillWidth: true
                                            visible: customersPage.historyTab === 0
                                            value: "الرصيد بعد الحركة: " + (modelData.running_balance_text || "—") + " — " + (modelData.running_balance_meaning || "")
                                            color: theme.gold
                                            font.bold: true
                                        }
                                        CustomerLabel {
                                            Layout.fillWidth: true
                                            visible: customersPage.historyTab === 2
                                            value: "الرصيد قبل الشطب: " + (modelData.balance_before_text || "—") + " | بعده: " + (modelData.balance_after_text || "—")
                                            color: theme.textSecondary
                                            font.pixelSize: theme.fontCaption
                                        }

                                        CustomerLabel {
                                            Layout.fillWidth: true
                                            value: String(modelData.reason || modelData.description || modelData.notes || "—")
                                        }
                                        CustomerLabel {
                                            Layout.fillWidth: true
                                            visible: customersPage.historyTab === 2
                                                     && !!modelData.notes
                                                     && modelData.notes !== (modelData.reason || modelData.description || modelData.notes)
                                            value: "ملاحظات: " + String(modelData.notes || "")
                                            color: theme.textSecondary
                                        }
                                        CustomerLabel {
                                            Layout.fillWidth: true
                                            visible: customersPage.historyTab === 2 && !!modelData.is_reversed
                                            value: "عُكس الشطب: " + (modelData.reversed_at || "—") + " | " + (modelData.reversal_reason || "—")
                                            color: theme.textMuted
                                            font.pixelSize: theme.fontCaption
                                        }
                                        CustomerButton {
                                            objectName: "reverseDeadCash_" + (modelData.reference || "")
                                            visible: customersPage.historyTab === 2 && !modelData.is_reversed && customerVM.canReverseDeadCash
                                            enabled: !customerVM.busy
                                            text: "عكس الشطب"
                                            onClicked: reverseDeadCashDialog.begin(modelData.id, modelData.reference, modelData.amount_text)
                                        }
                                    }
                                }
                                CustomerLabel {
                                    anchors.fill: parent
                                    anchors.margins: 10
                                    visible: customerHistory.count === 0
                                    value: customerVM.profileErrorMessage.length || (customersPage.historyTab === 0 && customerVM.statementErrorMessage.length && Object.keys(customersPage.statement).length === 0) ? "تعذر تحميل السجل." : customersPage.historyTab === 0 ? "لا توجد حركات مطابقة للفترة والنوع المحددين." : customersPage.historyTab === 1 ? "لا توجد تحذيرات نشطة." : "لا يوجد سجل شطب."
                                    color: theme.textMuted
                                }
                            }
                            RowLayout {
                                Layout.fillWidth: true
                                visible: customersPage.historyTab === 2
                                CustomerButton {
                                    text: "التالي"
                                    enabled: !customerVM.busy && (customersPage.historyTab === 0 ? Object.keys(customersPage.statement).length > 0 && customerVM.hasMoreTransactions : customerVM.hasMoreDeadCash)
                                    onClicked: {
                                        if (customersPage.historyTab === 0)
                                            customerVM.loadTransactionsPage(customerVM.transactionsPage + 1)
                                        else
                                            customerVM.loadDeadCashPage(customerVM.deadCashPage + 1)
                                    }
                                }
                                CustomerLabel {
                                    Layout.fillWidth: true
                                    value: "صفحة " + (customersPage.historyTab === 0 ? customerVM.transactionsPage : customerVM.deadCashPage)
                                    color: theme.textMuted
                                }
                                CustomerButton {
                                    text: "السابق"
                                    enabled: !customerVM.busy && (customersPage.historyTab !== 0 || Object.keys(customersPage.statement).length > 0) && (customersPage.historyTab === 0 ? customerVM.transactionsPage : customerVM.deadCashPage) > 1
                                    onClicked: {
                                        if (customersPage.historyTab === 0)
                                            customerVM.loadTransactionsPage(customerVM.transactionsPage - 1)
                                        else
                                            customerVM.loadDeadCashPage(customerVM.deadCashPage - 1)
                                    }
                                }
                            }
                        }
                    }
                }
            }
        }
    }

    Dialog {
        id: customerFormDialog
        objectName: "customerFormDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(650, root.width - 60)
        height: Math.min(690, root.height - 40)
        modal: true
        closePolicy: Popup.CloseOnEscape
        property string customerId: ""
        readonly property bool editing: customerId.length > 0
        property string storedCustomerCode: ""
        property int existingTypeId: 0
        readonly property var allowedTypes: {
            var rows = [{"id": 0, "label": "غير محدد"}]
            var types = customerVM.customerTypes
            var includesExisting = existingTypeId === 0
            for (var i = 0; i < types.length; ++i) {
                if (types[i].is_active || (editing && types[i].id === existingTypeId)) {
                    rows.push(types[i])
                    if (types[i].id === existingTypeId)
                        includesExisting = true
                }
            }
            // A failed/stale type lookup must never clear an existing type.
            if (editing && !includesExisting)
                rows.push({"id": existingTypeId, "label": "النوع الحالي (غير متاح في القائمة)"})
            return rows
        }

        function fill(row) {
            customerNameInput.text = String(row.name || "")
            storedCustomerCode = String(row.customer_code || "")
            customerMobileInput.text = String(row.mobile || "")
            customerPlaceInput.text = String(row.place || "")
            customerNotesInput.text = String(row.notes || "")
            existingTypeId = row.customer_type_id || 0
            customerFormType.currentIndex = customersPage.typeIndex(allowedTypes, existingTypeId)
        }

        function openCreate() {
            customerId = ""
            fill({})
            customerVM.clearActionMessage()
            open()
        }

        function openEdit(id) {
            if (!customerVM.beginEdit(id))
                return
            customerId = id
            fill(customerVM.editCustomer)
            customerVM.clearActionMessage()
            open()
        }

        background: CustomerCard { border.color: theme.goldDark }
        header: CustomerLabel {
            value: customerFormDialog.editing ? "تعديل بيانات العميل" : "إضافة عميل"
            padding: 16
            color: theme.gold
            font.pixelSize: theme.fontPageTitle
            font.bold: true
        }
        contentItem: ScrollView {
            id: customerFormScroll
            clip: true
            contentWidth: availableWidth
            ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
            ColumnLayout {
                width: customerFormScroll.availableWidth
                spacing: 10
                CustomerLabel {
                    Layout.fillWidth: true
                    visible: customerFormDialog.editing
                    value: "رقم العميل: " + customerFormDialog.customerId
                    color: theme.textMuted
                }
                CustomerFormRow {
                    id: customerNameInput
                    objectName: "customerNameInput"
                    Layout.fillWidth: true
                    caption: "الاسم *"
                    maximumLength: 150
                }
                CustomerDetail {
                    Layout.fillWidth: true
                    visible: customerFormDialog.editing
                    caption: "الكود"
                    value: customerFormDialog.storedCustomerCode
                }
                CustomerLabel {
                    Layout.fillWidth: true
                    visible: !customerFormDialog.editing
                    value: "يُنشأ كود العميل تلقائياً بعد الحفظ."
                    color: theme.textMuted
                    font.pixelSize: theme.fontCaption
                }
                CustomerFormRow {
                    id: customerMobileInput
                    Layout.fillWidth: true
                    caption: "الهاتف"
                    maximumLength: 50
                }
                CustomerFormRow {
                    id: customerPlaceInput
                    Layout.fillWidth: true
                    caption: "المكان"
                    maximumLength: 150
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    CustomerCombo {
                        id: customerFormType
                        Layout.fillWidth: true
                        model: customerFormDialog.allowedTypes
                        valueRole: "id"
                    }
                    CustomerLabel {
                        Layout.preferredWidth: 100
                        value: "النوع"
                        color: theme.textSecondary
                    }
                }
                RowLayout {
                    Layout.fillWidth: true
                    spacing: 12
                    ScrollView {
                        Layout.fillWidth: true
                        Layout.preferredHeight: 110
                        clip: true
                        TextArea {
                            id: customerNotesInput
                            font.family: "Cairo"
                            horizontalAlignment: Text.AlignRight
                            wrapMode: TextEdit.Wrap
                            selectByMouse: true
                            placeholderText: "ملاحظات العميل"
                            color: theme.textPrimary
                            background: Rectangle {
                                color: theme.bgPrimary
                                radius: theme.radiusSmall
                                border.color: customerNotesInput.activeFocus ? theme.gold : theme.border
                            }
                        }
                    }
                    CustomerLabel {
                        Layout.preferredWidth: 100
                        Layout.alignment: Qt.AlignTop
                        value: "ملاحظات"
                        color: theme.textSecondary
                    }
                }
                CustomerMessageBox {
                    message: customerVM.actionMessage
                    success: customerVM.actionSuccess
                }
                CustomerLabel {
                    Layout.fillWidth: true
                    value: "الاسم مطلوب. يمكن تكرار الأسماء؛ لكل عميل رقم مستقل."
                    color: theme.textMuted
                    font.pixelSize: theme.fontCaption
                }
            }
        }
        footer: RowLayout {
            spacing: 10
            CustomerButton {
                Layout.leftMargin: 16
                Layout.bottomMargin: 12
                text: "إلغاء"
                enabled: !customerVM.busy
                onClicked: customerFormDialog.close()
            }
            Item { Layout.fillWidth: true }
            CustomerButton {
                objectName: "saveCustomerButton"
                Layout.rightMargin: 16
                Layout.bottomMargin: 12
                text: "حفظ"
                enabled: !customerVM.busy && customerNameInput.text.trim().length > 0 && customerFormType.currentIndex >= 0
                onClicked: {
                    var saved
                    if (customerFormDialog.editing) {
                        saved = customerVM.updateCustomer(
                            customerFormDialog.customerId, customerNameInput.text,
                            customerMobileInput.text,
                            customerPlaceInput.text, customerFormType.currentValue,
                            customerNotesInput.text)
                    } else {
                        saved = customerVM.createCustomer(
                            customerNameInput.text,
                            customerMobileInput.text, customerPlaceInput.text,
                            customerFormType.currentValue, customerNotesInput.text)
                    }
                    if (saved)
                        customerFormDialog.close()
                }
            }
        }
    }

    Dialog {
        id: writeoffListDialog
        objectName: "writeoffListDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(640, root.width - 60)
        height: Math.min(520, root.height - 60)
        modal: true
        closePolicy: Popup.CloseOnEscape
        background: CustomerCard { border.color: theme.goldDark }
        header: CustomerLabel {
            value: "العملاء المشطوب رصيدهم"
            padding: 16
            color: theme.gold
            font.pixelSize: theme.fontPageTitle
            font.bold: true
        }
        contentItem: ColumnLayout {
            spacing: 8
            CustomerLabel {
                objectName: "writeoffListError"
                Layout.fillWidth: true
                visible: !!customerVM.writeoffList.error
                value: customerVM.writeoffList.error || ""
                color: theme.red
            }
            CustomerLabel {
                Layout.fillWidth: true
                visible: !customerVM.writeoffList.error && (customerVM.writeoffList.items || []).length === 0
                value: "لا يوجد عملاء مشطوب رصيدهم."
            }
            ListView {
                objectName: "writeoffListView"
                Layout.fillWidth: true
                Layout.fillHeight: true
                clip: true
                spacing: 6
                model: customerVM.writeoffList.items || []
                delegate: Rectangle {
                    width: ListView.view.width
                    height: 44
                    color: "transparent"
                    border.color: theme.goldDark
                    border.width: 1
                    radius: 6
                    RowLayout {
                        anchors.fill: parent
                        anchors.margins: 8
                        CustomerLabel { value: modelData.remaining; color: theme.amber; font.bold: true }
                        CustomerLabel { value: "مشطوب " + modelData.written_off + (modelData.recovered !== "0.00 ج" ? " • مُحصَّل " + modelData.recovered : "") }
                        Item { Layout.fillWidth: true }
                        CustomerLabel { value: modelData.name + " (" + modelData.code + ")"; font.bold: true }
                    }
                }
            }
            RowLayout {
                Layout.fillWidth: true
                visible: (customerVM.writeoffList.items || []).length > 0
                CustomerLabel { objectName: "writeoffListTotal"; value: "الإجمالي المتبقي مشطوباً: " + (customerVM.writeoffList.remaining || ""); color: theme.gold; font.bold: true }
                Item { Layout.fillWidth: true }
                CustomerLabel { value: "إجمالي المشطوب: " + (customerVM.writeoffList.written_off || "") + " • " + (customerVM.writeoffList.count || 0) + " عميل" }
            }
        }
        footer: RowLayout {
            CustomerButton {
                Layout.leftMargin: 16
                Layout.bottomMargin: 12
                objectName: "writeoffListClose"
                text: "إغلاق"
                onClicked: writeoffListDialog.close()
            }
            Item { Layout.fillWidth: true }
        }
    }

    Dialog {
        id: customerStatusDialog
        objectName: "customerStatusDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(570, root.width - 60)
        modal: true
        closePolicy: Popup.CloseOnEscape
        property string customerId: ""
        property string customerName: ""
        property bool deactivating: false
        property bool hasBalance: false
        property string balanceText: ""
        property string balanceMeaning: ""
        property int flagCount: 0
        background: CustomerCard { border.color: theme.goldDark }
        header: CustomerLabel {
            value: customerStatusDialog.deactivating ? "تأكيد تعطيل العميل" : "تأكيد إعادة التفعيل"
            padding: 16
            color: theme.gold
            font.pixelSize: theme.fontPageTitle
            font.bold: true
        }
        contentItem: ColumnLayout {
            spacing: 12
            CustomerLabel {
                Layout.fillWidth: true
                value: customerStatusDialog.customerName + " — رقم " + customerStatusDialog.customerId
                font.bold: true
            }
            CustomerLabel {
                Layout.fillWidth: true
                visible: customerStatusDialog.deactivating && customerStatusDialog.hasBalance
                value: "تحذير: لدى العميل رصيد غير صفري: " + customerStatusDialog.balanceText + " — " + customerStatusDialog.balanceMeaning
                color: theme.amber
            }
            CustomerLabel {
                Layout.fillWidth: true
                visible: customerStatusDialog.deactivating && customerStatusDialog.flagCount > 0
                value: "تحذير: لدى العميل " + customerStatusDialog.flagCount + " تحذير نشط."
                color: theme.amber
            }
            CustomerLabel {
                Layout.fillWidth: true
                value: customerStatusDialog.deactivating
                       ? "يمكن تعطيل العميل مع وجود رصيد أو تحذيرات. ستبقى بياناته ورصيده وجميع حركاته محفوظة. هل تريد المتابعة؟"
                       : "سيصبح العميل نشطاً مرة أخرى. هل تريد المتابعة؟"
            }
            CustomerMessageBox {
                message: customerVM.actionMessage
                success: customerVM.actionSuccess
            }
        }
        footer: RowLayout {
            spacing: 10
            CustomerButton {
                Layout.leftMargin: 16
                Layout.bottomMargin: 12
                text: "إلغاء"
                enabled: !customerVM.busy
                onClicked: customerStatusDialog.close()
            }
            Item { Layout.fillWidth: true }
            CustomerButton {
                objectName: "confirmCustomerStatusButton"
                Layout.rightMargin: 16
                Layout.bottomMargin: 12
                text: customerStatusDialog.deactivating ? "تأكيد التعطيل" : "إعادة التفعيل"
                enabled: !customerVM.busy
                onClicked: {
                    var saved = customerStatusDialog.deactivating
                            ? customerVM.deactivateCustomer(customerStatusDialog.customerId)
                            : customerVM.reactivateCustomer(customerStatusDialog.customerId)
                    if (saved)
                        customerStatusDialog.close()
                }
            }
        }
    }

    // تحويل إلى رصيد مشطوب: amount (default = full balance, editable) → review → password → تأكيد.
    Dialog {
        id: writeOffDialog
        objectName: "writeOffDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(600, root.width - 60)
        modal: true
        closePolicy: customerVM.busy ? Popup.NoAutoClose : Popup.CloseOnEscape
        property int step: 0                 // 0 = amount + reason, 1 = review + password
        readonly property var preview: customerVM.writeOffPreview(writeOffAmountRow.text)
        function begin() {
            step = 0
            writeOffAmountRow.text = customerVM.writeOff.defaultAmount || ""
            writeOffReasonRow.text = ""
            writeOffPassword.text = ""
            writeOffSilent.checked = true                  // the owner's default: no warning later
            open()
        }
        onClosed: { writeOffPassword.text = ""; customerVM.closeWriteOff() }
        background: CustomerCard { border.color: theme.amber }
        header: CustomerLabel {
            value: "⛔ تحويل إلى رصيد مشطوب"
            padding: 16
            color: theme.amber
            font.pixelSize: theme.fontPageTitle
            font.bold: true
        }
        contentItem: ColumnLayout {
            spacing: 10
            CustomerDetail { Layout.fillWidth: true; caption: "العميل"; value: customerVM.writeOff.name || "" }
            CustomerDetail {
                objectName: "writeOffBalance"
                Layout.fillWidth: true; caption: "على العميل"; value: customerVM.writeOff.balanceText || ""
            }
            CustomerFormRow {
                id: writeOffAmountRow
                objectName: "writeOffAmount"
                visible: writeOffDialog.step === 0
                Layout.fillWidth: true
                caption: "مبلغ الشطب *"
            }
            CustomerDetail {
                objectName: "writeOffAfter"
                Layout.fillWidth: true; caption: "المتبقي بعد الشطب"
                value: writeOffDialog.preview.valid ? writeOffDialog.preview.afterText : "—"
            }
            CustomerFormRow {
                id: writeOffReasonRow
                objectName: "writeOffReason"
                visible: writeOffDialog.step === 0
                Layout.fillWidth: true
                caption: "سبب شطب الرصيد *"
                maximumLength: 1000
            }
            CheckBox {
                id: writeOffSilent
                objectName: "writeOffSilent"
                Layout.fillWidth: true
                visible: writeOffDialog.step === 0
                checked: true
                text: "شطب صامت: لا يظهر أي تحذير عند اختيار هذا العميل في فاتورة جديدة"
                font.family: "Cairo"
                contentItem: CustomerLabel {
                    value: writeOffSilent.text
                    color: theme.textPrimary
                    leftPadding: writeOffSilent.indicator.width + 8
                }
            }
            CustomerLabel {
                Layout.fillWidth: true
                visible: writeOffDialog.step === 0
                value: "هذه العملية لا تحذف الفواتير أو التاريخ. سيتم تخفيض الرصيد النشط للعميل وتسجيل المبلغ في سجل الرصيد المشطوب."
                color: theme.textSecondary
                font.pixelSize: theme.fontTableHeader
            }
            CustomerLabel {
                objectName: "writeOffConfirmText"
                Layout.fillWidth: true
                visible: writeOffDialog.step === 1
                value: writeOffDialog.preview.confirmText || ""
                color: theme.amber
                font.bold: true
            }
            RowLayout {
                visible: writeOffDialog.step === 1
                Layout.fillWidth: true
                spacing: 12
                CustomerField {
                    id: writeOffPassword
                    objectName: "writeOffPassword"
                    Layout.fillWidth: true
                    echoMode: TextInput.Password
                    placeholderText: "كلمة مرورك الحالية"
                }
                CustomerLabel { Layout.preferredWidth: 100; value: "كلمة المرور *"; color: theme.textSecondary }
            }
            CustomerLabel {
                Layout.fillWidth: true
                visible: writeOffDialog.step === 0 && writeOffAmountRow.text.length > 0 && !writeOffDialog.preview.valid
                value: writeOffDialog.preview.message || ""
                color: theme.red
            }
            CustomerMessageBox {
                visible: !customerVM.actionSuccess && customerVM.actionMessage.length > 0
                message: customerVM.actionMessage
                success: false
            }
        }
        footer: RowLayout {
            spacing: 10
            CustomerButton {
                Layout.leftMargin: 16
                Layout.bottomMargin: 12
                text: writeOffDialog.step === 1 ? "رجوع" : "إلغاء"
                enabled: !customerVM.busy
                onClicked: writeOffDialog.step === 1 ? writeOffDialog.step = 0 : writeOffDialog.close()
            }
            Item { Layout.fillWidth: true }
            CustomerButton {
                objectName: "writeOffNext"
                visible: writeOffDialog.step === 0
                Layout.rightMargin: 16
                Layout.bottomMargin: 12
                text: "متابعة"
                enabled: writeOffDialog.preview.valid && writeOffReasonRow.text.trim().length > 0
                onClicked: writeOffDialog.step = 1
            }
            CustomerButton {
                objectName: "writeOffConfirm"
                visible: writeOffDialog.step === 1
                Layout.rightMargin: 16
                Layout.bottomMargin: 12
                text: customerVM.busy ? "جارٍ التنفيذ…" : "تأكيد الشطب"
                enabled: !customerVM.busy && writeOffPassword.text.length > 0
                onClicked: if (customerVM.submitWriteOff(writeOffAmountRow.text, writeOffReasonRow.text, writeOffPassword.text, writeOffSilent.checked))
                               writeOffDialog.close()
                            else writeOffPassword.text = ""
            }
        }
    }

    // دمج / حذف عميل: the open customer is merged INTO the picked one (all records move, this one is retired), or deleted when nothing points at it.
    Dialog {
        id: customerMergeDialog
        objectName: "customerMergeDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(640, root.width - 60)
        modal: true
        closePolicy: customerVM.busy ? Popup.NoAutoClose : Popup.CloseOnEscape
        property string confirming: ""                 // "" | MERGE | DELETE
        readonly property var details: customerVM.mergeDetails
        readonly property var preview: customerVM.mergePreview(mergePicker.selectedCustomerId)
        function begin() {
            confirming = ""
            mergeReasonRow.text = ""
            mergePicker.clear()
            open()
        }
        onClosed: { confirming = ""; customerVM.closeMerge() }
        background: CustomerCard { border.color: theme.goldDark }
        header: CustomerLabel {
            value: "دمج / حذف العميل"
            padding: 16
            color: theme.gold
            font.pixelSize: theme.fontPageTitle
            font.bold: true
        }
        contentItem: ColumnLayout {
            spacing: 10
            CustomerDetail { Layout.fillWidth: true; caption: "العميل الحالي"; value: customerMergeDialog.details.name || "" }
            CustomerDetail {
                objectName: "customerMergeUsage"
                Layout.fillWidth: true
                caption: "مرتبط به"
                value: {
                    var u = customerMergeDialog.details.usage || []
                    if (u.length === 0) return "لا شيء (لا فواتير ولا حركات)"
                    var out = []
                    for (var i = 0; i < u.length; ++i) out.push(u[i].label + " (" + u[i].count + ")")
                    return out.join("، ")
                }
            }
            CustomerLabel {
                Layout.fillWidth: true
                visible: customerMergeDialog.confirming === ""
                value: "الدمج: كل سجلات هذا العميل (الفواتير والحساب والعربون والتسويات) تنتقل للعميل الذي تختاره، ويتعطل هذا العميل."
                color: theme.textSecondary
                font.pixelSize: theme.fontTableHeader
            }
            RowLayout {
                visible: customerMergeDialog.confirming === ""
                Layout.fillWidth: true
                spacing: 12
                CustomerPicker {
                    id: mergePicker
                    objectName: "customerMergePicker"
                    Layout.fillWidth: true
                    placeholderText: "اختر العميل الذي سيبقى"
                }
                CustomerLabel { Layout.preferredWidth: 100; value: "ادمجه في"; color: theme.textSecondary }
            }
            CustomerFormRow {
                id: mergeReasonRow
                objectName: "customerMergeReason"
                visible: customerMergeDialog.confirming === ""
                Layout.fillWidth: true
                caption: "سبب الدمج *"
                maximumLength: 500
            }
            CustomerLabel {
                objectName: "customerMergePreview"
                Layout.fillWidth: true
                visible: mergePicker.hasSelection
                value: customerMergeDialog.preview.valid ? customerMergeDialog.preview.text : (customerMergeDialog.preview.message || "")
                color: customerMergeDialog.preview.valid ? theme.amber : theme.red
                font.bold: customerMergeDialog.preview.valid
            }
            CustomerLabel {
                objectName: "customerDeleteHint"
                Layout.fillWidth: true
                visible: customerMergeDialog.confirming === "" && !customerMergeDialog.details.deletable
                value: "الحذف غير متاح: عليه سجلات. استخدم الدمج أو التعطيل."
                color: theme.textMuted
                font.pixelSize: theme.fontTableHeader
            }
            CustomerLabel {
                Layout.fillWidth: true
                visible: customerMergeDialog.confirming === "DELETE"
                value: "سيتم حذف العميل نهائيًا ولا يمكن التراجع. هل أنت متأكد؟"
                color: theme.red
                font.bold: true
            }
            CustomerMessageBox {
                visible: !customerVM.actionSuccess && customerVM.actionMessage.length > 0
                message: customerVM.actionMessage
                success: false
            }
        }
        footer: RowLayout {
            spacing: 10
            CustomerButton {
                Layout.leftMargin: 16
                Layout.bottomMargin: 12
                text: customerMergeDialog.confirming === "" ? "إغلاق" : "رجوع"
                enabled: !customerVM.busy
                onClicked: customerMergeDialog.confirming === "" ? customerMergeDialog.close() : customerMergeDialog.confirming = ""
            }
            CustomerButton {
                objectName: "customerDeleteButton"
                Layout.bottomMargin: 12
                visible: customerMergeDialog.confirming !== "MERGE"
                text: customerMergeDialog.confirming === "DELETE" ? "تأكيد الحذف" : "حذف العميل"
                enabled: !customerVM.busy && !!customerMergeDialog.details.deletable
                onClicked: customerMergeDialog.confirming === "DELETE"
                           ? (customerVM.submitDelete() ? customerMergeDialog.close() : customerMergeDialog.confirming = "")
                           : customerMergeDialog.confirming = "DELETE"
            }
            Item { Layout.fillWidth: true }
            CustomerButton {
                objectName: "customerMergeConfirm"
                Layout.rightMargin: 16
                Layout.bottomMargin: 12
                visible: customerMergeDialog.confirming !== "DELETE"
                text: customerMergeDialog.confirming === "MERGE" ? "تأكيد الدمج" : "دمج"
                enabled: !customerVM.busy && customerMergeDialog.preview.valid && mergeReasonRow.text.trim().length > 0
                onClicked: customerMergeDialog.confirming === "MERGE"
                           ? (customerVM.submitMerge(mergePicker.selectedCustomerId, mergeReasonRow.text)
                              ? customerMergeDialog.close() : customerMergeDialog.confirming = "")
                           : customerMergeDialog.confirming = "MERGE"
            }
        }
    }

    // عكس الشطب: a mistake is reversed in full (reason + password); the write-off stays as معكوس.
    Dialog {
        id: reverseDeadCashDialog
        objectName: "reverseDeadCashDialog"
        parent: Overlay.overlay
        anchors.centerIn: parent
        width: Math.min(560, root.width - 60)
        modal: true
        closePolicy: customerVM.busy ? Popup.NoAutoClose : Popup.CloseOnEscape
        property string deadCashId: ""
        property string reference: ""
        property string amountText: ""
        function begin(id, reference, amountText) {
            deadCashId = id; reverseDeadCashDialog.reference = reference
            reverseDeadCashDialog.amountText = amountText
            reverseReasonRow.text = ""; reversePassword.text = ""
            open()
        }
        onClosed: reversePassword.text = ""
        background: CustomerCard { border.color: theme.goldDark }
        header: CustomerLabel {
            value: "عكس الشطب " + reverseDeadCashDialog.reference
            padding: 16
            color: theme.gold
            font.pixelSize: theme.fontPageTitle
            font.bold: true
        }
        contentItem: ColumnLayout {
            spacing: 10
            CustomerLabel {
                Layout.fillWidth: true
                value: "سيعود مبلغ " + reverseDeadCashDialog.amountText + " ج إلى رصيد العميل. يبقى سجل الشطب محفوظاً بحالة «معكوس»."
                color: theme.amber
            }
            CustomerFormRow { id: reverseReasonRow; objectName: "reverseDeadCashReason"; Layout.fillWidth: true; caption: "سبب العكس *"; maximumLength: 1000 }
            RowLayout {
                Layout.fillWidth: true
                spacing: 12
                CustomerField {
                    id: reversePassword
                    objectName: "reverseDeadCashPassword"
                    Layout.fillWidth: true
                    echoMode: TextInput.Password
                    placeholderText: "كلمة مرورك الحالية"
                }
                CustomerLabel { Layout.preferredWidth: 100; value: "كلمة المرور *"; color: theme.textSecondary }
            }
            CustomerMessageBox {
                visible: !customerVM.actionSuccess && customerVM.actionMessage.length > 0
                message: customerVM.actionMessage
                success: false
            }
        }
        footer: RowLayout {
            spacing: 10
            CustomerButton {
                Layout.leftMargin: 16
                Layout.bottomMargin: 12
                text: "إلغاء"
                enabled: !customerVM.busy
                onClicked: reverseDeadCashDialog.close()
            }
            Item { Layout.fillWidth: true }
            CustomerButton {
                objectName: "reverseDeadCashConfirm"
                Layout.rightMargin: 16
                Layout.bottomMargin: 12
                text: "تأكيد العكس"
                enabled: !customerVM.busy && reverseReasonRow.text.trim().length > 0 && reversePassword.text.length > 0
                onClicked: if (customerVM.reverseDeadCash(reverseDeadCashDialog.deadCashId, reverseReasonRow.text,
                                                          reversePassword.text))
                               reverseDeadCashDialog.close()
                           else reversePassword.text = ""
            }
        }
    }
}
