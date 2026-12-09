import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

Item {
    id: settingsPageRoot
    objectName: "settingsPage"
    property string pageTitle: ""
    // Owner request 2026-10-31: every settings area is a CARD; opening a card shows only its settings, with the unified «رجوع Esc» button.
    // "" = the cards; "gold" / "printing" / "password" / "categories" = that area.
    property string openSection: ""
    // true while the page was opened by Billing's «إعدادات الطباعة» (a cashier without a bill printer): the printing section is then reachable without the manager lock, and leaving it goes back to the invoice.
    property bool fromBilling: false
    function leaveSection() {
        var backToBilling = fromBilling && openSection === "printing"
        if (backToBilling) root.currentPage = 1                  // first, so the lock never flashes in between
        fromBilling = false
        openSection = ""
    }
    Shortcut { sequence: "Esc"; enabled: settingsPageRoot.visible && settingsPageRoot.openSection !== ""; onActivated: settingsPageRoot.leaveSection() }
    Rectangle { anchors.fill: parent; color: theme.bgPrimary }
    onVisibleChanged: {
        if (!visible) {
            fromBilling = false                                   // leaving the page ends the no-lock visit
            return
        }
        if (typeof userAdminVM !== "undefined" && userAdminVM.canManage) userAdminVM.refresh()
        if (typeof systemSettingsVM !== "undefined" && systemSettingsVM.canManage) systemSettingsVM.refresh()
        if (typeof cashCategoryVM !== "undefined" && cashCategoryVM.canManage) cashCategoryVM.refresh()
    }
    // The Test Connection result card is the last item on this page:
    // once the layout settles, scroll to the end so the whole card shows.
    Connections {
        target: typeof goldSettingsVM !== "undefined" ? goldSettingsVM : null
        function onTestCompleted() { settingsResultScroll.restart() }
    }
    // Billing's "إعدادات الطباعة": الطباعة is the last section, so scroll to the end.
    Connections {
        target: typeof invoiceVM !== "undefined" ? invoiceVM : null
        ignoreUnknownSignals: true
        function onPrintingSettingsRequested() { settingsPageRoot.openSection = "printing"; settingsPageRoot.fromBilling = true; printingScroll.restart() }
    }
    Timer {
        id: settingsResultScroll
        interval: 50
        onTriggered: {
            // Bring the whole Test Connection result card into view (it is no longer the last card).
            var flick = settingsScroll.contentItem
            var card = goldProvider.resultCard
            var bottom = card.mapToItem(flick.contentItem, 0, card.height).y
            flick.contentY = Math.max(0, Math.min(flick.contentHeight - flick.height, bottom - flick.height + 12))
        }
    }
    Timer {
        id: printingScroll
        interval: 60
        onTriggered: {
            var flick = settingsScroll.contentItem
            var top = printingSettings.mapToItem(flick.contentItem, 0, 0).y
            flick.contentY = Math.max(0, Math.min(flick.contentHeight - flick.height, top - 8))
        }
    }
    ScrollView {
        id: settingsScroll; objectName: "settingsScroll"
        anchors.fill: parent; anchors.margins: 16; clip: true
        contentWidth: availableWidth
        contentHeight: settingsBody.implicitHeight
        ScrollBar.horizontal.policy: ScrollBar.AlwaysOff
        ColumnLayout {
            id: settingsBody
            width: Math.min(settingsScroll.availableWidth, 1180)
            x: settingsScroll.availableWidth - width
            spacing: 12
            RowLayout {
                objectName: "settingsSectionBar"
                Layout.fillWidth: true; visible: settingsPageRoot.openSection !== ""; layoutDirection: Qt.RightToLeft; spacing: 10
                GoldPriceLabel {
                    Layout.fillWidth: true; color: theme.gold; font.pixelSize: theme.fontPageTitle; font.bold: true
                    value: ({"gold": "مصدر أسعار الذهب", "printing": "الطباعة", "password": "كلمة المرور", "categories": "تصنيفات المصروفات والإيرادات", "theme": "المظهر", "webreports": "تقارير الأيباد"})[settingsPageRoot.openSection] || ""
                }
                GoldPriceButton { objectName: "settingsSectionBack"; text: "رجوع  ⁦Esc⁩"; onClicked: settingsPageRoot.leaveSection() }
            }
            RowLayout {
                Layout.fillWidth: true; visible: settingsPageRoot.openSection === ""; layoutDirection: Qt.RightToLeft; spacing: 10
                GoldPriceLabel {
                    Layout.fillWidth: true; value: "الإعدادات والبيانات الأساسية"
                    color: theme.gold; font.pixelSize: theme.fontPageTitle; font.bold: true
                }
                GoldPriceButton { objectName: "settingsBack"; text: "←  الإدارة"; onClicked: root.currentPage = 10 }
            }
            GoldPriceLabel { Layout.fillWidth: true; visible: settingsPageRoot.openSection === ""; value: "إدارة بيانات المحل ومصدر أسعار الذهب"; color: theme.textMuted }
            GridLayout {
                visible: settingsPageRoot.openSection === ""
                Layout.fillWidth: true; columns: width < 520 ? 1 : (width < 700 ? 2 : 4)
                layoutDirection: Qt.RightToLeft; columnSpacing: 10; rowSpacing: 10
                SettingsCard {
                    objectName: "settingsCategories"
                    title: "الفئات"; value: masterDataVM.categoryCount.toString()
                    subtitle: masterDataVM.disabledCategoryCount > 0 ? masterDataVM.disabledCategoryCount + " فئة معطلة" : masterDataVM.categoryCodes
                    accentColor: theme.gold; clickable: true; Layout.preferredHeight: 92
                    onClicked: { masterDataVM.refresh(); root.currentPage = 9 }
                }
                SettingsCard {
                    objectName: "settingsFactories"
                    title: "المصانع"; value: masterDataVM.factoryCount.toString()
                    subtitle: masterDataVM.disabledFactoryCount > 0 ? masterDataVM.disabledFactoryCount + " مصنع معطل" : "إدارة المصانع"
                    accentColor: theme.blue; clickable: true; Layout.preferredHeight: 92
                    onClicked: { masterDataVM.refresh(); root.currentPage = 7 }
                }
                // Owner only (USERS_MANAGE, re-checked by the service on every call).
                SettingsCard {
                    objectName: "settingsUsers"
                    visible: typeof userAdminVM !== "undefined" && userAdminVM.canManage
                    title: "المستخدمون والصلاحيات"; value: userAdminVM.users.length.toString()
                    subtitle: "المستخدمون وأدوارهم وصلاحيات كل دور"
                    accentColor: theme.accountReceivable; clickable: true; Layout.preferredHeight: 92
                    onClicked: { userAdminVM.refresh(); root.currentPage = 13 }
                }
                SettingsCard {
                    objectName: "settingsItemTypes"
                    title: "الأصناف"; value: masterDataVM.itemTypeCount.toString()
                    subtitle: masterDataVM.disabledItemTypeCount > 0 ? masterDataVM.disabledItemTypeCount + " صنف معطل" : "إدارة أنواع الأصناف"
                    accentColor: theme.green; clickable: true; Layout.preferredHeight: 92
                    onClicked: { masterDataVM.refresh(); root.currentPage = 8 }
                }
                // Owner only (SYSTEM_SETTINGS_MANAGE, re-checked by the service on every call).
                SettingsCard {
                    objectName: "settingsSystemSettingsCard"
                    visible: typeof systemSettingsVM !== "undefined" && systemSettingsVM.canManage
                    title: "إعدادات النظام"
                    value: typeof systemSettingsVM !== "undefined" ? systemSettingsVM.settings.length.toString() : "0"
                    subtitle: "اسم المحل والهاتف وقيم إعدادية عامة"
                    accentColor: theme.blue; clickable: true; Layout.preferredHeight: 92
                    onClicked: systemSettingsDialog.open()
                }
                SettingsCard {
                    objectName: "settingsSuppliersCard"
                    visible: typeof supplierVM !== "undefined" && supplierVM.canManage
                    title: "إدارة الموردين"; value: ""
                    subtitle: "تعديل مورد أو إيقافه أو حذفه"
                    accentColor: theme.accountReceivable; clickable: true; Layout.preferredHeight: 92
                    onClicked: { suppliersPageItem.manageMode = true; supplierVM.refresh(); root.currentPage = 14 }
                }
                SettingsCard {
                    objectName: "settingsThemeCard"
                    visible: typeof themeVM !== "undefined"
                    title: "المظهر"; value: ""
                    subtitle: "اختيار ألوان البرنامج"
                    accentColor: theme.gold; clickable: true; Layout.preferredHeight: 92
                    onClicked: settingsPageRoot.openSection = "theme"
                }
                SettingsCard {
                    objectName: "settingsGoldCard"
                    title: "أسعار الذهب"; value: "GoldTimo"
                    subtitle: "مصدر الأسعار ومفاتيح API واختبار الاتصال"
                    accentColor: theme.priceSell; clickable: true; Layout.preferredHeight: 92
                    onClicked: settingsPageRoot.openSection = "gold"
                }
                SettingsCard {
                    objectName: "settingsPrintingCard"
                    title: "الطباعة"; value: ""
                    subtitle: "طابعة الفواتير وطابعة الملصقات"
                    accentColor: theme.blue; clickable: true; Layout.preferredHeight: 92
                    onClicked: settingsPageRoot.openSection = "printing"
                }
                SettingsCard {
                    objectName: "settingsPasswordCard"
                    title: "كلمة المرور"; value: ""
                    subtitle: "تغيير كلمة مرور حسابك"
                    accentColor: theme.green; clickable: true; Layout.preferredHeight: 92
                    onClicked: settingsPageRoot.openSection = "password"
                }
                SettingsCard {
                    objectName: "settingsCategoriesCard"
                    visible: typeof cashCategoryVM !== "undefined" && cashCategoryVM.canManage
                    title: "تصنيفات المصروفات"; value: ""
                    subtitle: "تصنيفات المصروفات والإيرادات"
                    accentColor: theme.gold; clickable: true; Layout.preferredHeight: 92
                    onClicked: settingsPageRoot.openSection = "categories"
                }
                SettingsCard {
                    objectName: "settingsBackupCard"
                    visible: typeof backupLocationVM !== "undefined" && backupLocationVM.canManage
                    title: "النسخ الاحتياطي"; value: ""
                    subtitle: "مكان النسخ الاحتياطي التلقائي"
                    accentColor: theme.gold; clickable: true; Layout.preferredHeight: 92
                    onClicked: settingsPageRoot.openSection = "backup"
                }
                SettingsCard {
                    objectName: "settingsWebReportsCard"
                    visible: typeof webReportsVM !== "undefined" && webReportsVM.canManage
                    title: "تقارير الأيباد"; value: ""
                    subtitle: "عنوان التقارير على الأيباد"
                    accentColor: theme.priceBuy; clickable: true; Layout.preferredHeight: 92
                    onClicked: settingsPageRoot.openSection = "webreports"
                }
            }
            SettingsSectionCard {
                visible: settingsPageRoot.openSection === ""
                Layout.fillWidth: true
                accentColor: masterDataVM.errorMessage.length > 0 ? theme.priceError : theme.green
                content: RowLayout {
                    Layout.fillWidth: true; layoutDirection: Qt.RightToLeft; spacing: 12
                    Rectangle { implicitWidth: 8; implicitHeight: 8; radius: 4; color: masterDataVM.errorMessage.length > 0 ? theme.priceError : theme.green }
                    GoldPriceLabel {
                        Layout.fillWidth: true
                        value: masterDataVM.errorMessage.length > 0 ? masterDataVM.errorMessage : "البيانات متصلة بقاعدة البيانات"
                        color: masterDataVM.errorMessage.length > 0 ? theme.priceError : theme.textMuted
                    }
                    GoldPriceButton { text: "تحديث"; onClicked: masterDataVM.refresh() }
                }
            }
            GoldProviderSettings { id: goldProvider; Layout.fillWidth: true; visible: settingsPageRoot.openSection === "gold" }
            CurrencyRatesSettings { id: currencyRatesSection; Layout.fillWidth: true; visible: settingsPageRoot.openSection === "gold" && !!currencyRatesSection.vm && currencyRatesSection.vm.canManage }
            PrintingSettings { id: printingSettings; Layout.fillWidth: true; visible: settingsPageRoot.openSection === "printing" }
            PasswordSettings { id: passwordSettings; Layout.fillWidth: true; visible: settingsPageRoot.openSection === "password" }
            SettingsSectionCard {
                objectName: "settingsThemeSection"
                Layout.fillWidth: true
                visible: settingsPageRoot.openSection === "theme" && typeof themeVM !== "undefined"
                sectionTitle: "المظهر"
                content: [
                    GoldPriceLabel { Layout.fillWidth: true; color: theme.textMuted; value: "اختر ألوان البرنامج. يُحفظ الاختيار على هذا الجهاز فقط ويتغير شكل البرنامج كله فورًا." },
                    Flow {
                        Layout.fillWidth: true; spacing: 10; layoutDirection: Qt.RightToLeft
                        Repeater {
                            model: typeof themeVM !== "undefined" ? themeVM.themes : []
                            delegate: Rectangle {
                                id: themeChoice
                                required property var modelData
                                readonly property var colors: theme.palettes[modelData.code]
                                readonly property bool selected: typeof themeVM !== "undefined" && themeVM.name === modelData.code
                                objectName: "themeChoice_" + modelData.code
                                width: 190; height: 96; radius: theme.radiusCard
                                color: colors.bg1
                                border.width: selected ? 2 : 1
                                border.color: selected ? colors.a0 : colors.card
                                Column {
                                    anchors.centerIn: parent; spacing: 8
                                    Row {
                                        anchors.horizontalCenter: parent.horizontalCenter; spacing: 6
                                        Rectangle { width: 22; height: 22; radius: 11; color: themeChoice.colors.bg0; border.color: themeChoice.colors.line }
                                        Rectangle { width: 22; height: 22; radius: 11; color: themeChoice.colors.bg2; border.color: themeChoice.colors.line }
                                        Rectangle { width: 22; height: 22; radius: 11; color: themeChoice.colors.a0 }
                                        Rectangle { width: 22; height: 22; radius: 11; color: themeChoice.colors.a1 }
                                    }
                                    GoldPriceLabel { anchors.horizontalCenter: parent.horizontalCenter; value: themeChoice.modelData.label + (themeChoice.selected ? "  ✓" : ""); color: themeChoice.colors.a1; font.bold: true }
                                }
                                MouseArea { anchors.fill: parent; cursorShape: Qt.PointingHandCursor; onClicked: themeVM.setTheme(themeChoice.modelData.code) }
                            }
                        }
                    }
                ]
            }
            // تصنيفات المصروفات والإيرادات: نُقلت من الخزنة (حوار بزر 🗂) إلى هنا كما طلب المالك.
            WebReportsSettings { id: webReportsSection; Layout.fillWidth: true; visible: settingsPageRoot.openSection === "webreports" && !!webReportsSection.vm && webReportsSection.vm.canManage }
            BackupLocationSettings { id: backupSection; Layout.fillWidth: true; visible: settingsPageRoot.openSection === "backup" && !!backupSection.vm && backupSection.vm.canManage }
            CashCategorySettings { id: cashCategoriesSection; Layout.fillWidth: true; visible: settingsPageRoot.openSection === "categories" && !!cashCategoriesSection.vm && cashCategoriesSection.vm.canManage }
        }
    }
}
