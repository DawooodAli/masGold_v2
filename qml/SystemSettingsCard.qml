import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

SettingsSectionCard {
    id: systemSettings
    objectName: "settingsSystemSettings"
    sectionTitle: "إعدادات النظام"
    accentColor: theme.gold
    readonly property var vm: typeof systemSettingsVM !== "undefined" ? systemSettingsVM : null
    visible: !!vm && vm.canManage
    Component.onCompleted: if (vm && vm.canManage) vm.refresh()
    content: [
        GoldPriceLabel {
            Layout.fillWidth: true; wrapMode: Text.WordWrap
            value: "قيم إعدادية عامة للمحل (الاسم، الهاتف، رمز العملة…) تُستخدم في الواجهة والتقارير. كل تغيير يُسجَّل في سجل التدقيق باسمك، ولا يُحذف أي إعداد."
            color: theme.textMuted; font.pixelSize: theme.fontTableHeader
        },
        // The same login password the manager reviews ask for; the service checks it again, so this field is not the protection.
        RowLayout {
            Layout.fillWidth: true; layoutDirection: Qt.RightToLeft; spacing: 8
            GoldPriceLabel { value: "كلمة مرور المدير للحفظ"; color: theme.gold; font.bold: true }
            TextField {
                id: settingsPasswordField
                objectName: "settingsPasswordField"
                Layout.preferredWidth: 220; Layout.preferredHeight: 34
                font.family: "Cairo"
                horizontalAlignment: Text.AlignRight
                echoMode: TextInput.Password
                placeholderText: "كلمة المرور"
                color: theme.textPrimary
                background: Rectangle {
                    color: theme.bgTertiary
                    border.color: parent.activeFocus ? theme.gold : theme.border
                    radius: theme.radiusSmall
                }
            }
        },
        Repeater {
            model: systemSettings.vm ? systemSettings.vm.settings : []
            delegate: RowLayout {
                id: settingRow
                required property var modelData
                objectName: "settingRow_" + modelData.key
                Layout.fillWidth: true; layoutDirection: Qt.RightToLeft; spacing: 8

                // The Arabic description is the title (it says what the value does); the technical key stays small under it.
                ColumnLayout {
                    Layout.fillWidth: true; spacing: 0
                    GoldPriceLabel {
                        objectName: "settingTitle_" + settingRow.modelData.key
                        Layout.fillWidth: true
                        value: settingRow.modelData.description.length > 0 ? settingRow.modelData.description : settingRow.modelData.key
                        color: theme.gold; font.bold: true
                        wrapMode: Text.WordWrap
                    }
                    GoldPriceLabel {
                        objectName: "settingKey_" + settingRow.modelData.key
                        Layout.fillWidth: true
                        value: settingRow.modelData.key + "  •  " + settingRow.modelData.type_text
                        color: theme.textMuted; font.pixelSize: theme.fontCaption
                        elide: Text.ElideLeft
                    }
                }
                // STRING / INT / DECIMAL: a plain field (GoldPriceInput would block Arabic letters).
                TextField {
                    id: valueField
                    objectName: "settingValue_" + settingRow.modelData.key
                    visible: settingRow.modelData.type !== "BOOL" && settingRow.modelData.type !== "JSON"
                    Layout.preferredWidth: 190; Layout.preferredHeight: 34
                    font.family: "Cairo"
                    horizontalAlignment: Text.AlignRight
                    selectByMouse: true
                    text: String(settingRow.modelData.value)
                    color: theme.textPrimary
                    background: Rectangle {
                        color: theme.bgTertiary
                        border.color: parent.activeFocus ? theme.gold : theme.border
                        radius: theme.radiusSmall
                    }
                }
                ComboBox {
                    id: boolCombo
                    objectName: "settingBool_" + settingRow.modelData.key
                    visible: settingRow.modelData.type === "BOOL"
                    Layout.preferredWidth: 120; Layout.preferredHeight: 34
                    font.family: "Cairo"
                    model: ["مفعل", "معطل"]
                    currentIndex: (settingRow.modelData.value === true || settingRow.modelData.value === "1"
                                   || settingRow.modelData.value === 1) ? 0 : 1
                }
                GoldPriceLabel {
                    visible: settingRow.modelData.type === "JSON"
                    Layout.preferredWidth: 190
                    value: "قيمة JSON — لا تُعدَّل من هنا"
                    color: theme.textMuted; font.pixelSize: theme.fontTableHeader
                }
                GoldPriceLabel {
                    visible: settingRow.modelData.public
                    Layout.preferredWidth: 44
                    value: "عام"
                    color: theme.green; font.pixelSize: theme.fontTableHeader
                }
                GoldPriceButton {
                    objectName: "settingSave_" + settingRow.modelData.key
                    text: "حفظ"
                    visible: settingRow.modelData.type !== "JSON"
                    enabled: !!systemSettings.vm && !systemSettings.vm.busy
                    onClicked: {
                        var newValue = settingRow.modelData.type === "BOOL"
                            ? (boolCombo.currentIndex === 0 ? "1" : "0")
                            : valueField.text
                        systemSettings.vm.save(settingRow.modelData.key, newValue,
                                               settingRow.modelData.type,
                                               settingRow.modelData.description,
                                               settingRow.modelData.public,
                                               settingsPasswordField.text)
                        settingsPasswordField.text = ""
                    }
                }
            }
        },
        GoldPriceLabel {
            objectName: "systemSettingsMessage"; Layout.fillWidth: true; visible: value.length > 0
            value: systemSettings.vm ? systemSettings.vm.message : ""
            color: systemSettings.vm && systemSettings.vm.messageIsError ? theme.priceError : theme.green
        }
    ]
}
