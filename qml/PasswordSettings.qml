import QtQuick
import QtQuick.Controls
import QtQuick.Controls.Material
import QtQuick.Layouts

SettingsSectionCard {
    id: passwordCard
    objectName: "settingsPassword"
    sectionTitle: "كلمة مرور الدخول والإدارة"
    accentColor: theme.gold
    readonly property var vm: typeof managerGateVM !== "undefined" ? managerGateVM : null
    content: [
        GoldPriceLabel {
            Layout.fillWidth: true; wrapMode: Text.WordWrap
            value: "هذه هي كلمة مرور دخولك نفسها، وهي التي تفتح الإدارة (المراجعات والتقارير والموردون وعهدة السوق والإعدادات). اكتب الحالية ثم الجديدة مرتين (٦ أحرف على الأقل)."
            color: theme.textMuted; font.pixelSize: theme.fontTableHeader
        },
        GridLayout {
            Layout.fillWidth: true; columns: 2; layoutDirection: Qt.RightToLeft; columnSpacing: 10; rowSpacing: 8
            GoldPriceLabel { value: "كلمة المرور الحالية"; color: theme.textSecondary }
            TextField { id: currentPassword; objectName: "passwordCurrent"; Layout.fillWidth: true; echoMode: TextInput.Password; horizontalAlignment: TextInput.AlignRight; font.family: "Cairo"
                        onTextEdited: if (passwordCard.vm) passwordCard.vm.clearChangeMessage() }
            GoldPriceLabel { value: "كلمة المرور الجديدة"; color: theme.textSecondary }
            TextField { id: newPassword; objectName: "passwordNew"; Layout.fillWidth: true; echoMode: TextInput.Password; horizontalAlignment: TextInput.AlignRight; font.family: "Cairo" }
            GoldPriceLabel { value: "تأكيد الجديدة"; color: theme.textSecondary }
            TextField { id: confirmPassword; objectName: "passwordConfirm"; Layout.fillWidth: true; echoMode: TextInput.Password; horizontalAlignment: TextInput.AlignRight; font.family: "Cairo"
                        onAccepted: changePasswordButton.clicked() }
        },
        GoldPriceLabel {
            objectName: "passwordMessage"
            Layout.fillWidth: true; wrapMode: Text.WordWrap
            visible: value.length > 0
            value: passwordCard.vm ? passwordCard.vm.changeMessage : ""
            color: passwordCard.vm && passwordCard.vm.changeIsError ? theme.red : theme.green
            font.bold: true
        },
        RowLayout {
            Layout.fillWidth: true; layoutDirection: Qt.RightToLeft
            GoldPriceButton {
                id: changePasswordButton
                objectName: "passwordChange"
                text: "تغيير كلمة المرور"
                enabled: !!passwordCard.vm && !passwordCard.vm.changeBusy && currentPassword.text.length > 0 && newPassword.text.length > 0 && confirmPassword.text.length > 0
                onClicked: if (enabled) { passwordCard.vm.changePassword(currentPassword.text, newPassword.text, confirmPassword.text); currentPassword.text = ""; newPassword.text = ""; confirmPassword.text = "" }
            }
            Item { Layout.fillWidth: true }
        }
    ]
}
