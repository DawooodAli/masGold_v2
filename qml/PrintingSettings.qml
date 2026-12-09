import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

SettingsSectionCard {
    id: printing
    objectName: "settingsPrinting"
    sectionTitle: "الطباعة"
    accentColor: theme.gold
    readonly property var vm: typeof printerSettingsVM !== "undefined" ? printerSettingsVM : null
    content: [
        GoldPriceLabel {
            Layout.fillWidth: true
            value: "اختيار الطابعة خاص بهذا الجهاز؛ طابعة الفواتير مستقلة تماماً عن طابعة الباركود."
            color: theme.textMuted; font.pixelSize: theme.fontTableHeader
        },
        PrinterChoice { kind: "bill"; Layout.fillWidth: true },
        PrinterChoice { kind: "label"; Layout.fillWidth: true },
        RowLayout {
            Layout.fillWidth: true; layoutDirection: Qt.RightToLeft; spacing: 8
            GoldPriceLabel {
                objectName: "printingMessage"
                Layout.fillWidth: true
                visible: value.length > 0
                value: printing.vm ? printing.vm.message : ""
                color: printing.vm && printing.vm.messageIsError ? theme.priceError : theme.green
            }
            GoldPriceButton {
                objectName: "refreshPrinters"
                text: "تحديث قائمة الطابعات"
                onClicked: printing.vm.refreshPrinters()
            }
        }
    ]
}
