import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

SettingsSectionCard {
    id: costs
    objectName: "settingsCategoryCosts"
    sectionTitle: "تكلفة المصنعية للحروف"
    accentColor: theme.gold
    readonly property var vm: typeof categoryCostVM !== "undefined" ? categoryCostVM : null
    visible: !!vm && vm.canManage
    Component.onCompleted: if (vm && vm.canManage) vm.refresh()
    content: [
        GoldPriceLabel {
            Layout.fillWidth: true; wrapMode: Text.WordWrap
            value: "التكلفة الفعلية لمصنعية الجرام لكل حرف (رقم واحد لكل الأعيار)، وحد موافقة المدير: بيع بمصنعية جرام أقل منه يحتاج موافقة المدير (فاضي = بدون حد). لما تغيّر الرقم يسري على كل القطع في «ربح المصنعية» (القديمة والجديدة)، لأن القطعة البديلة هتكلّف بالسعر الجديد."
            color: theme.textMuted; font.pixelSize: theme.fontTableHeader
        },
        Repeater {
            model: costs.vm ? costs.vm.categories : []
            delegate: RowLayout {
                required property var modelData
                objectName: "costRow_" + modelData.code
                Layout.fillWidth: true; layoutDirection: Qt.RightToLeft; spacing: 8
                GoldPriceLabel { Layout.preferredWidth: 60; value: modelData.code; font.bold: true; color: theme.gold }
                GoldPriceInput {
                    id: costField; objectName: "costField_" + modelData.code
                    Layout.preferredWidth: 130; Layout.preferredHeight: 34
                    text: modelData.cost; placeholderText: "غير محدد"
                }
                GoldPriceLabel { Layout.preferredWidth: 60; value: "ج/جرام"; color: theme.textSecondary }
                GoldPriceLabel { Layout.preferredWidth: 110; value: "موافقة المدير أقل من"; color: theme.amber; font.pixelSize: theme.fontTableHeader }
                GoldPriceInput {
                    id: approvalField; objectName: "approvalField_" + modelData.code
                    Layout.preferredWidth: 100; Layout.preferredHeight: 34
                    text: modelData.approval; placeholderText: "بدون حد"
                }
                GoldPriceLabel { Layout.fillWidth: true; value: modelData.range; color: theme.textMuted; font.pixelSize: theme.fontTableHeader; elide: Text.ElideLeft }
                GoldPriceButton {
                    objectName: "costSave_" + modelData.code; text: "حفظ"
                    enabled: !costs.vm.busy && (costField.text.trim().length > 0 || approvalField.text.trim() !== modelData.approval)
                    onClicked: costs.vm.save(modelData.id, costField.text, approvalField.text)
                }
                GoldPriceButton {
                    objectName: "costClear_" + modelData.code; text: "مسح"; visible: modelData.hasCost
                    enabled: !costs.vm.busy
                    onClicked: costs.vm.clearCost(modelData.id)
                }
            }
        },
        GoldPriceLabel {
            objectName: "costMessage"; Layout.fillWidth: true; visible: value.length > 0
            value: costs.vm ? costs.vm.message : ""
            color: costs.vm && costs.vm.messageIsError ? theme.priceError : theme.green
        }
    ]
}
