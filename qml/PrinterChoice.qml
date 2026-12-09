import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

SettingsSectionCard {
    id: printerChoice
    property string kind: "bill"                 // bill | label
    readonly property var vm: typeof printerSettingsVM !== "undefined" ? printerSettingsVM : null
    readonly property var choice: vm ? (kind === "bill" ? vm.billPrinter : vm.labelPrinter) : ({})
    color: theme.bgTertiary
    accentColor: kind === "bill" ? theme.gold : theme.blue
    sectionTitle: kind === "bill" ? "طابعة الفواتير" : "طابعة الباركود / الليبل"
    content: [
        RowLayout {
            Layout.fillWidth: true; layoutDirection: Qt.RightToLeft; spacing: 10
            GoldPriceLabel { value: "الطابعة"; color: theme.textSecondary }
            ComboBox {
                objectName: printerChoice.kind === "bill" ? "billPrinterCombo" : "labelPrinterCombo"
                Layout.preferredWidth: 300
                font.family: "Cairo"
                model: printerChoice.vm ? printerChoice.vm.printers : []
                currentIndex: model.indexOf ? model.indexOf(printerChoice.choice.name || "") : -1
                displayText: currentIndex >= 0 ? currentText
                             : (printerChoice.choice.name ? printerChoice.choice.name + " (غير متاحة)" : "اختر الطابعة")
                onActivated: function(index) {
                    if (printerChoice.kind === "bill")
                        printerChoice.vm.setBillPrinter(model[index])
                    else
                        printerChoice.vm.setLabelPrinter(model[index])
                }
            }
            GoldPriceLabel {
                objectName: printerChoice.kind === "bill" ? "billPrinterStatus" : "labelPrinterStatus"
                value: !printerChoice.choice.name ? "لم تُحدد" : printerChoice.choice.status || ""
                color: printerChoice.choice.available ? theme.green : theme.amber
                font.bold: true
            }
            Item { Layout.fillWidth: true }
        },
        RowLayout {
            Layout.fillWidth: true; layoutDirection: Qt.RightToLeft; spacing: 10
            visible: printerChoice.kind === "bill"
            GoldPriceLabel { value: "شكل الفاتورة"; color: theme.textSecondary }
            ComboBox {
                id: billStyleCombo
                objectName: "billStyleCombo"
                Layout.preferredWidth: 300
                font.family: "Cairo"
                textRole: "text"
                valueRole: "code"
                model: [{ "code": "variant_c", "text": "الشكل الحالي (قيم أوضح)" }, { "code": "prototype", "text": "مثل البرنامج القديم" }]
                currentIndex: printerChoice.vm && printerChoice.vm.billStyle === "prototype" ? 1 : 0
                onActivated: function(index) { printerChoice.vm.setBillStyle(model[index].code) }
            }
            Item { Layout.fillWidth: true }
        },
        RowLayout {
            Layout.fillWidth: true; layoutDirection: Qt.RightToLeft; spacing: 10
            visible: printerChoice.kind === "label"
            GoldPriceLabel { value: "شكل اللاصق"; color: theme.textSecondary }
            ComboBox {
                id: labelStyleCombo
                objectName: printerChoice.kind === "label" ? "labelStyleCombo" : "labelStyleComboOfBillCard"      // the card is shared by both printers: only the label card's combo is the real one
                Layout.preferredWidth: 300
                font.family: "Cairo"
                textRole: "text"
                valueRole: "code"
                model: [{ "code": "v2", "text": "الجديد (Code 128 • مجوهرات ماس)" }, { "code": "legacy", "text": "القديم" }]
                currentIndex: printerChoice.vm && printerChoice.vm.labelStyle === "legacy" ? 1 : 0
                onActivated: function(index) { printerChoice.vm.setLabelStyle(model[index].code) }
            }
            Item { Layout.fillWidth: true }
        },
        GoldPriceLabel {
            Layout.fillWidth: true
            value: "الورق: " + (printerChoice.vm ? (printerChoice.kind === "bill" ? printerChoice.vm.billFormat
                                                                                : printerChoice.vm.labelFormat) : "")
            color: theme.textMuted; font.pixelSize: theme.fontTableHeader
        },
        RowLayout {
            Layout.fillWidth: true; layoutDirection: Qt.RightToLeft; spacing: 8
            GoldPriceButton {
                objectName: printerChoice.kind === "bill" ? "testBillPrint" : "testLabelPrint"
                text: printerChoice.kind === "bill" ? (printerChoice.vm && printerChoice.vm.billTestBusy
                                                       ? "جاري إرسال الطباعة..." : "طباعة فاتورة تجريبية")
                                                    : "طباعة ليبل تجريبي"
                enabled: !!printerChoice.choice.available
                         && !(printerChoice.kind === "bill" && printerChoice.vm && printerChoice.vm.billTestBusy)
                onClicked: printerChoice.kind === "bill" ? printerChoice.vm.testBillPrint()
                                                         : printerChoice.vm.testLabelPrint()
            }
            Item { Layout.fillWidth: true }
        }
    ]
}
